"""Operation-log validation and micro-operation translation (docs/MODEL.md 3.1-3.4)."""

from dataclasses import dataclass


SECTOR_SIZE = 512
_HEX_DIGITS = frozenset("0123456789abcdefABCDEF")


class _Sentinel:
    """Named singleton sentinel used for ABSENT and DIR values."""

    def __init__(self, name):
        self._name = name

    def __repr__(self):
        return self._name


ABSENT = _Sentinel("ABSENT")
DIR = _Sentinel("DIR")


class OpLogError(ValueError):
    """Raised when an operation log violates docs/MODEL.md sections 3.1 to 3.3."""


@dataclass(frozen=True)
class MicroOp:
    """One translated micro-operation (docs/MODEL.md section 3.3)."""

    op_id: int
    call_index: int
    kind: str
    group_id: int | None = None
    inode: int | None = None
    offset: int = 0
    data: bytes = b""
    size: int = 0
    dir_path: str = ""
    name: str = ""
    target: object = None


@dataclass(frozen=True)
class OpLog:
    """Validated operation log together with its durable base and micro-ops."""

    setup_dirs: tuple[str, ...]
    setup_files: tuple[tuple[str, bytes], ...]
    base_entries: tuple[tuple[tuple[str, str], object], ...]
    base_inodes: tuple[tuple[int, tuple[bytes, int]], ...]
    calls: tuple[dict, ...]
    micro_ops: tuple[MicroOp, ...]


def is_nonneg_int(value):
    """Return True if value is an int (not bool) and >= 0."""
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _is_pos_int(value):
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def validate_path(path, *, allow_root=False, label="path", call_index=None):
    """Validate a path against docs/MODEL.md M3.1 and return it."""
    prefix = f"call {call_index}: " if call_index is not None else ""
    if not isinstance(path, str):
        raise OpLogError(f"{prefix}{label} must be a string, got {path!r}")
    if path == "":
        if allow_root:
            return path
        raise OpLogError(f"{prefix}{label} must not be empty")
    if path.startswith("/") or path.endswith("/") or "\\" in path or "\x00" in path:
        raise OpLogError(f"{prefix}invalid {label} {path!r} (M3.1)")
    if any(part in ("", ".", "..") for part in path.split("/")):
        raise OpLogError(f"{prefix}invalid {label} {path!r} (M3.1)")
    return path


def split_path(path):
    """Split a non-empty M3.1 path into (dir_path, name)."""
    return path.rsplit("/", 1) if "/" in path else ("", path)


def dir_exists(entries, path):
    """Return True if path is root or resolves to an existing directory (M3.14)."""
    if path == "":
        return True
    cur_dir = ""
    for part in path.split("/"):
        if entries.get((cur_dir, part)) is not DIR:
            return False
        cur_dir = part if cur_dir == "" else f"{cur_dir}/{part}"
    return True


def decode_hex_obj(obj, *, label="data", call_index=None):
    """Validate and decode an M3.2 {'hex': '...'} binary object."""
    prefix = f"call {call_index}: " if call_index is not None else ""
    if not isinstance(obj, dict) or set(obj.keys()) != {"hex"}:
        raise OpLogError(f"{prefix}{label} must be a dict with only key 'hex' (M3.2)")
    raw = obj["hex"]
    if not isinstance(raw, str):
        raise OpLogError(f"{prefix}{label}.hex must be a string (M3.2)")
    if len(raw) % 2 != 0 or any(ch not in _HEX_DIGITS for ch in raw):
        raise OpLogError(f"{prefix}invalid hex string in {label}: {raw!r} (M3.2)")
    return bytes.fromhex(raw)


def _require_keys(call, call_index, required, optional=()):
    allowed = set(required) | set(optional)
    missing = sorted(set(required) - set(call.keys()))
    if missing:
        raise OpLogError(f"call {call_index} ({call['call']}): missing field(s) {missing}")
    extra = sorted(set(call.keys()) - allowed)
    if extra:
        raise OpLogError(f"call {call_index} ({call['call']}): unexpected field(s) {extra}")


def _validate_setup(raw_setup):
    if not isinstance(raw_setup, dict):
        raise OpLogError("setup must be a dict (M3.3)")
    extra_setup = sorted(set(raw_setup.keys()) - {"dirs", "files"})
    if extra_setup:
        raise OpLogError(f"setup: unexpected field(s) {extra_setup} (M3.17)")
    dirs_raw, files_raw = raw_setup.get("dirs"), raw_setup.get("files")
    if not isinstance(dirs_raw, list) or not isinstance(files_raw, dict):
        raise OpLogError("setup must contain list 'dirs' and dict 'files' (M3.3)")

    seen_dirs = set()
    entries = {}
    for d in dirs_raw:
        validate_path(d, allow_root=False, label="setup.dirs entry")
        if d in seen_dirs:
            raise OpLogError(f"duplicate directory {d!r} in setup.dirs (M3.3)")
        parent, name = split_path(d)
        if parent != "" and parent not in seen_dirs:
            raise OpLogError(f"directory {d!r} listed before parent {parent!r} in setup.dirs (M3.3)")
        seen_dirs.add(d)
        entries[(parent, name)] = DIR

    vol_sizes = {}
    setup_files = []
    for inode_id, path in enumerate(sorted(files_raw.keys()), start=1):
        validate_path(path, allow_root=False, label="setup.files path")
        if path in seen_dirs:
            raise OpLogError(f"setup.files path {path!r} collides with a directory (M3.3)")
        parent, name = split_path(path)
        if parent != "" and parent not in seen_dirs:
            raise OpLogError(f"setup.files path {path!r} missing parent dir {parent!r} (M3.3)")
        content = decode_hex_obj(files_raw[path], label=f"setup.files[{path!r}]")
        entries[(parent, name)] = inode_id
        vol_sizes[inode_id] = len(content)
        setup_files.append((path, content))

    base_inodes = tuple((i, (data, len(data))) for i, (_, data) in enumerate(setup_files, start=1))
    return tuple(dirs_raw), tuple(setup_files), entries, vol_sizes, base_inodes


def _require_known_inode(inode, vol_sizes, call_index):
    if not _is_pos_int(inode) or inode not in vol_sizes:
        raise OpLogError(f"call {call_index}: unknown inode {inode!r}")
    return inode


def _translate_namespace_call(call, call_index, state, emit, next_group_id):
    entries, vol_sizes, used_inodes, max_setup_inode = state
    name = call["call"]
    if name == "create":
        _require_keys(call, call_index, ("call", "path", "inode"))
        path = validate_path(call["path"], label="path", call_index=call_index)
        inode = call["inode"]
        if not _is_pos_int(inode) or inode <= max_setup_inode or inode in used_inodes:
            raise OpLogError(f"call {call_index}: invalid or reused create inode {inode!r} (M3.3)")
        parent, entry = split_path(path)
        if not dir_exists(entries, parent) or (parent, entry) in entries:
            raise OpLogError(f"call {call_index}: cannot create {path!r}")
        entries[(parent, entry)] = inode
        vol_sizes[inode] = 0
        used_inodes.add(inode)
        emit("L", dir_path=parent, name=entry, target=inode)
    elif name == "mkdir":
        _require_keys(call, call_index, ("call", "path"))
        path = validate_path(call["path"], label="path", call_index=call_index)
        parent, entry = split_path(path)
        if not dir_exists(entries, parent) or (parent, entry) in entries:
            raise OpLogError(f"call {call_index}: cannot mkdir {path!r}")
        entries[(parent, entry)] = DIR
        emit("L", dir_path=parent, name=entry, target=DIR)
    elif name == "unlink":
        _require_keys(call, call_index, ("call", "path"))
        path = validate_path(call["path"], label="path", call_index=call_index)
        parent, entry = split_path(path)
        if not isinstance(entries.get((parent, entry)), int):
            raise OpLogError(f"call {call_index}: unlink target {path!r} is not a regular file")
        del entries[(parent, entry)]
        emit("U", dir_path=parent, name=entry)
    elif name == "rmdir":
        _require_keys(call, call_index, ("call", "path"))
        path = validate_path(call["path"], label="path", call_index=call_index)
        parent, entry = split_path(path)
        if entries.get((parent, entry)) is not DIR:
            raise OpLogError(f"call {call_index}: rmdir target {path!r} is not a directory")
        if any(d == path for d, _ in entries):
            raise OpLogError(f"call {call_index}: rmdir target {path!r} is not empty")
        del entries[(parent, entry)]
        emit("U", dir_path=parent, name=entry)
    elif name == "rename":
        _require_keys(call, call_index, ("call", "src", "dst"))
        src = validate_path(call["src"], label="src", call_index=call_index)
        dst = validate_path(call["dst"], label="dst", call_index=call_index)
        src_dir, src_name = split_path(src)
        dst_dir, dst_name = split_path(dst)
        src_target = entries.get((src_dir, src_name))
        if not isinstance(src_target, int):
            raise OpLogError(f"call {call_index}: rename src {src!r} is not a regular file")
        if not dir_exists(entries, dst_dir) or entries.get((dst_dir, dst_name)) is DIR:
            raise OpLogError(f"call {call_index}: invalid rename dst {dst!r}")
        del entries[(src_dir, src_name)]
        entries[(dst_dir, dst_name)] = src_target
        gid = next_group_id
        next_group_id += 1
        emit("U", group_id=gid, dir_path=src_dir, name=src_name)
        emit("L", group_id=gid, dir_path=dst_dir, name=dst_name, target=src_target)
    return next_group_id


def _translate_call(call, call_index, state, ops, next_op_id, next_group_id):
    entries, vol_sizes, _, _ = state
    if not isinstance(call, dict) or not isinstance(call.get("call"), str):
        raise OpLogError(f"call {call_index}: call entry must be a dict with string 'call'")
    name = call["call"]

    def emit(kind, **kwargs):
        nonlocal next_op_id
        ops.append(MicroOp(op_id=next_op_id, call_index=call_index, kind=kind, **kwargs))
        next_op_id += 1

    if name in ("create", "mkdir", "unlink", "rmdir", "rename"):
        next_group_id = _translate_namespace_call(call, call_index, state, emit, next_group_id)
    elif name == "write":
        _require_keys(call, call_index, ("call", "inode", "offset", "data"))
        inode = _require_known_inode(call["inode"], vol_sizes, call_index)
        offset = call["offset"]
        if not is_nonneg_int(offset):
            raise OpLogError(f"call {call_index}: invalid write offset {offset!r}")
        data = decode_hex_obj(call["data"], label="data", call_index=call_index)
        if data:
            emit("W", inode=inode, offset=offset, data=data)
            end = offset + len(data)
            if end > vol_sizes[inode]:
                vol_sizes[inode] = end
                emit("S", inode=inode, size=end)
    elif name == "truncate":
        _require_keys(call, call_index, ("call", "inode", "size"))
        inode = _require_known_inode(call["inode"], vol_sizes, call_index)
        size = call["size"]
        if not is_nonneg_int(size):
            raise OpLogError(f"call {call_index}: invalid truncate size {size!r}")
        vol_sizes[inode] = size
        emit("S", inode=inode, size=size)
    elif name in ("fsync", "fdatasync"):
        _require_keys(call, call_index, ("call", "inode"), optional=("fail",))
        _require_known_inode(call["inode"], vol_sizes, call_index)
        if "fail" in call and not isinstance(call["fail"], bool):
            raise OpLogError(f"call {call_index}: 'fail' must be a bool")
    elif name == "fsyncdir":
        _require_keys(call, call_index, ("call", "path"))
        path = validate_path(call["path"], allow_root=True, label="path", call_index=call_index)
        if not dir_exists(entries, path):
            raise OpLogError(f"call {call_index}: fsyncdir path {path!r} does not exist")
    elif name == "ack":
        _require_keys(call, call_index, ("call", "token"))
        if not isinstance(call["token"], str) or not call["token"]:
            raise OpLogError(f"call {call_index}: ack token must be a non-empty string")
    else:
        raise OpLogError(f"call {call_index}: unsupported call {name!r}")
    return next_op_id, next_group_id


def load_oplog(raw):
    """Load, validate, and translate an operation log dict (sections 3.1-3.4)."""
    if not isinstance(raw, dict):
        raise OpLogError("operation log must be a dict")
    if "setup" not in raw or "calls" not in raw:
        raise OpLogError("operation log must contain 'setup' and 'calls' (M3.17)")
    extra_top = sorted(set(raw.keys()) - {"setup", "calls"})
    if extra_top:
        raise OpLogError(f"operation log: unexpected field(s) {extra_top} (M3.17)")
    if not isinstance(raw["calls"], list):
        raise OpLogError("calls must be a list")

    dirs, setup_files, vol_entries, vol_sizes, base_inodes = _validate_setup(raw["setup"])
    base_entries = tuple(sorted(vol_entries.items()))
    state = (vol_entries, vol_sizes, set(vol_sizes.keys()), len(setup_files))

    ops = []
    calls = []
    next_op_id = 0
    next_group_id = 0
    for idx, call in enumerate(raw["calls"]):
        next_op_id, next_group_id = _translate_call(call, idx, state, ops, next_op_id, next_group_id)
        calls.append(dict(call))

    return OpLog(
        setup_dirs=dirs,
        setup_files=setup_files,
        base_entries=base_entries,
        base_inodes=base_inodes,
        calls=tuple(calls),
        micro_ops=tuple(ops),
    )
