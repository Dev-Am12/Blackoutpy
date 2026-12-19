"""Slow, declarative oracle for the persistence rules in docs/MODEL.md."""

import argparse
import itertools
import json
import sys
import zlib
from pathlib import Path


LIMIT = 65536


class OpLogError(ValueError):
    """An operation log violates a precondition at a named call index."""


class TooManyWorlds(RuntimeError):
    """A crash point has too many declarative candidate persisted sets."""


def _path(value, index):
    if (not isinstance(value, str) or value.startswith("/") or value.endswith("/")
            or "\\" in value or any(part in ("", ".", "..")
                                     for part in value.split("/"))):
        if value == "":
            return value
        raise OpLogError(f"call {index}: invalid path {value!r}; use relative slash paths")
    return value


def _parent(path):
    return path.rpartition("/")[0]


def _name(path):
    return path.rpartition("/")[2]


def _named_path(value, index):
    path = _path(value, index)
    if not path:
        raise OpLogError(f"call {index}: file or directory path cannot be the root; use a child name")
    return path


def _decode_data(value, index):
    try:
        encoded = value["hex"]
        if (not isinstance(encoded, str) or len(encoded) % 2
                or any(char not in "0123456789abcdefABCDEF" for char in encoded)):
            raise ValueError
        return bytes.fromhex(encoded)
    except (KeyError, TypeError, ValueError):
        raise OpLogError(f"call {index}: invalid data; use an even-length hexadecimal string") from None


def _initial(log):
    setup = log.get("setup", {})
    if not isinstance(setup, dict):
        raise OpLogError("call -1: setup must be an object")
    setup_dirs, setup_files = setup.get("dirs", []), setup.get("files", {})
    if not isinstance(setup_dirs, list) or not isinstance(setup_files, dict):
        raise OpLogError("call -1: setup dirs must be a list and files must be an object")
    dirs = {""}
    ordered_dirs = []
    for directory in setup_dirs:
        directory = _path(directory, -1)
        if _parent(directory) not in dirs or directory in dirs:
            raise OpLogError(f"call -1: invalid setup directory {directory!r}")
        dirs.add(directory)
        ordered_dirs.append(directory)
    entries = {}
    for directory in ordered_dirs:
        entries[(_parent(directory), _name(directory))] = ("dir", directory)
    files = {}
    paths = setup_files
    for inode, path in enumerate(sorted(paths), 1):
        path = _named_path(path, -1)
        if _parent(path) not in dirs or path in entries:
            raise OpLogError(f"call -1: invalid setup file path {path!r}")
        data = _decode_data(paths[path], -1)
        entries[(_parent(path), _name(path))] = ("file", inode)
        files[inode] = [data, len(data)]
    return dirs, entries, files, len(files)


def _translate(log):
    if not isinstance(log, dict):
        raise OpLogError("call -1: operation log must be an object")
    dirs, entries, files, setup_count = _initial(log)
    used_ids = set(files)
    operations = []
    groups = {}
    forced = set()
    lost = set()
    calls = log.get("calls", [])
    if not isinstance(calls, list):
        raise OpLogError("call -1: calls must be a list")
    forced_history = [set()]
    lost_history = [set()]

    def emit(index, kind, **fields):
        op_id = len(operations)
        group = fields.pop("group", None)
        operation = {"id": op_id, "call": index, "kind": kind,
                     "group": group, **fields}
        operations.append(operation)
        if group is not None:
            groups.setdefault(group, []).append(op_id)
        return operation

    def require(condition, index, message):
        if not condition:
            raise OpLogError(f"call {index}: {message}")

    for index, call in enumerate(calls):
        if not isinstance(call, dict):
            raise OpLogError(f"call {index}: call must be an object")
        kind = call.get("call")
        if kind in ("create", "mkdir", "unlink", "rmdir"):
            path = _named_path(call.get("path"), index)
            parent, name = _parent(path), _name(path)
            require(parent in dirs, index, f"{kind} parent {parent!r} must exist")
            current = entries.get((parent, name))
            if kind in ("create", "mkdir"):
                require(current is None, index, f"{kind} path {path!r} must not exist")
                if kind == "create":
                    inode = call.get("inode")
                    require(isinstance(inode, int) and inode > setup_count and inode not in used_ids,
                            index, "create inode must be a new id greater than setup file count")
                    used_ids.add(inode)
                    files[inode] = [b"", 0]
                    entries[(parent, name)] = ("file", inode)
                    emit(index, "L", directory=parent, name=name,
                         target=("file", inode))
                else:
                    dirs.add(path)
                    entries[(parent, name)] = ("dir", path)
                    emit(index, "L", directory=parent, name=name,
                         target=("dir", path))
            else:
                expected = "file" if kind == "unlink" else "dir"
                require(current is not None and current[0] == expected,
                        index, f"{kind} path {path!r} must name a {expected}")
                if kind == "rmdir":
                    require(not any(d == path for d, _ in entries), index,
                            f"rmdir path {path!r} must be empty")
                    dirs.remove(path)
                del entries[(parent, name)]
                emit(index, "U", directory=parent, name=name)
        elif kind == "rename":
            src = _named_path(call.get("src"), index)
            dst = _named_path(call.get("dst"), index)
            source = entries.get((_parent(src), _name(src)))
            target = entries.get((_parent(dst), _name(dst)))
            require(source is not None and source[0] == "file", index,
                    f"rename source {src!r} must be a regular file")
            require(_parent(dst) in dirs, index,
                    f"rename destination parent {_parent(dst)!r} must exist")
            require(target is None or target[0] == "file", index,
                    f"rename destination {dst!r} must be absent or a regular file")
            group = f"rename-{index}"
            del entries[(_parent(src), _name(src))]
            entries[(_parent(dst), _name(dst))] = source
            emit(index, "U", directory=_parent(src), name=_name(src), group=group)
            emit(index, "L", directory=_parent(dst), name=_name(dst),
                 target=source, group=group)
        elif kind == "write":
            inode = call.get("inode")
            offset = call.get("offset")
            require(inode in files, index, f"write inode {inode!r} must exist")
            require(isinstance(offset, int) and offset >= 0, index,
                    f"write offset {offset!r} must be nonnegative")
            data = _decode_data(call.get("data"), index)
            if data:
                old_size = files[inode][1]
                emit(index, "W", inode=inode, offset=offset, data=data)
                raw = files[inode][0]
                raw += b"\x00" * max(0, offset - len(raw))
                raw = raw[:offset] + data + raw[offset + len(data):]
                files[inode][0] = raw
                if offset + len(data) > old_size:
                    new_size = offset + len(data)
                    emit(index, "S", inode=inode, size=new_size)
                    files[inode][1] = new_size
        elif kind == "truncate":
            inode, size = call.get("inode"), call.get("size")
            require(inode in files, index, f"truncate inode {inode!r} must exist")
            require(isinstance(size, int) and size >= 0, index,
                    f"truncate size {size!r} must be nonnegative")
            emit(index, "S", inode=inode, size=size)
            raw = files[inode][0]
            files[inode][0] = raw[:size]
            files[inode][1] = size
        elif kind in ("fsync", "fdatasync"):
            inode = call.get("inode")
            require(inode in files, index, f"{kind} inode {inode!r} must exist")
            covered = {op["id"] for op in operations
                       if op.get("inode") == inode and op["kind"] in ("W", "S")}
            if call.get("fail") is True:
                newly_lost = covered - forced
                lost.update(newly_lost)
            else:
                forced.update(covered - lost)
                for members in groups.values():
                    if forced.intersection(members):
                        forced.update(set(members) - lost)
        elif kind == "fsyncdir":
            path = _path(call.get("path"), index)
            require(path in dirs, index, f"fsyncdir path {path!r} must be a directory")
            covered = {op["id"] for op in operations
                       if op.get("directory") == path and op["kind"] in ("L", "U")}
            forced.update(covered - lost)
            for members in groups.values():
                if forced.intersection(members):
                    forced.update(set(members) - lost)
        elif kind == "ack":
            require("token" in call, index, "ack requires a token")
        else:
            raise OpLogError(f"call {index}: unsupported call {kind!r}")
        forced_history.append(set(forced))
        lost_history.append(set(lost))
    return operations, groups, forced_history, lost_history, calls


def _segments(op):
    start, stop = op["offset"], op["offset"] + len(op["data"])
    cuts = [start]
    next_cut = (start // 512 + 1) * 512
    while next_cut < stop:
        cuts.append(next_cut)
        next_cut += 512
    cuts.append(stop)
    return list(zip(cuts, cuts[1:]))


def _tear_points(op):
    count = len(_segments(op))
    return sorted({j for j in (1, count // 2, count - 1) if 1 <= j < count})


def _units_at(operations, groups, forced, lost, k):
    active = [op for op in operations if op["call"] < k and op["id"] not in lost]
    units = []
    seen = set()
    for op in active:
        key = op["group"] or op["id"]
        if key in seen:
            continue
        seen.add(key)
        members = [item for item in active
                   if (item["group"] or item["id"]) == key]
        units.append({"members": members,
                      "forced": any(item["id"] in forced for item in members),
                      "tear": (len(members) == 1 and members[0]["kind"] == "W"
                               and members[0]["id"] not in forced)})
    return units


def _enumerate_choices(units, torn, model):
    choices = []
    for unit in units:
        options = [None, "full"]
        if torn and unit["tear"]:
            options.extend(_tear_points(unit["members"][0]))
        choices.append(options)
    count = _choice_count(choices)
    accepted = []
    forced_positions = [i for i, unit in enumerate(units) if unit["forced"]]
    last_forced = max(forced_positions, default=-1)
    for selection in itertools.product(*choices):
        if model == "relaxed":
            if any(value is None for unit, value in zip(units, selection) if unit["forced"]):
                continue
            accepted.append(selection)
            continue
        persisted = [i for i, value in enumerate(selection)
                     if value is not None]
        full_prefix = all(selection[i] == "full" for i in range(len(persisted)))
        if full_prefix and persisted == list(range(len(persisted))) and len(persisted) > last_forced:
            accepted.append(selection)
            continue
        torn_boundary = len(persisted) - 1
        if (persisted == list(range(len(persisted))) and torn_boundary >= 0
                and selection[torn_boundary] != "full"
                and all(selection[i] == "full" for i in range(torn_boundary))
                and torn_boundary < len(units)
                and units[torn_boundary]["tear"] and torn
                and torn_boundary >= last_forced):
            accepted.append(selection)
    return accepted


def _choice_count(choices):
    count = 1
    for options in choices:
        count *= len(options)
    if count > LIMIT:
        raise TooManyWorlds(f"crash point needs {count} candidate sets; limit is {LIMIT}")
    return count


def _apply(base_entries, base_files, units, selection):
    entries = dict(base_entries)
    files = {inode: [data, size] for inode, (data, size) in base_files.items()}
    persisted = []
    for unit, choice in zip(units, selection):
        if choice is not None:
            for op in unit["members"]:
                persisted.append((op, choice))
    for op, choice in sorted(persisted, key=lambda pair: pair[0]["id"]):
        kind = op["kind"]
        if kind == "L":
            entries[(op["directory"], op["name"])] = op["target"]
            if op["target"][0] == "file":
                files.setdefault(op["target"][1], [b"", 0])
        elif kind == "U":
            entries.pop((op["directory"], op["name"]), None)
        elif kind == "W":
            data, size = files.setdefault(op["inode"], [b"", 0])
            if choice == "full":
                start, piece = op["offset"], op["data"]
            else:
                segments = _segments(op)
                end = segments[choice - 1][1]
                start = op["offset"]
                piece = op["data"][:end - start]
            data += b"\x00" * max(0, start - len(data))
            files[op["inode"]][0] = data[:start] + piece + data[start + len(piece):]
        elif kind == "S":
            data, _ = files.setdefault(op["inode"], [b"", 0])
            files[op["inode"]][0] = data[:op["size"]]
            files[op["inode"]][1] = op["size"]
    return entries, files


def _resolve_directory(path, entries):
    if path == "":
        return True
    parts = path.split("/")
    current = ""
    for part in parts:
        target = entries.get((current, part))
        if target is None or target[0] != "dir":
            return False
        current = target[1]
    return True


def _image(entries, files, observes):
    result = []
    for item in observes:
        if isinstance(item, dict) and set(item) == {"list"}:
            directory = item["list"]
            if not _resolve_directory(directory, entries):
                result.append(None)
            else:
                result.append(tuple(sorted(name for (parent, name) in entries
                                           if parent == directory)))
        else:
            path = item
            parts = path.split("/") if path else []
            current = ""
            target = None
            good = True
            for index, part in enumerate(parts):
                target = entries.get((current, part))
                if target is None or target[0] != ("file" if index == len(parts) - 1 else "dir"):
                    good = False
                    break
                if target[0] == "dir":
                    current = target[1]
            if not good or target is None:
                result.append(None)
            else:
                data, size = files.get(target[1], (b"", 0))
                result.append(data[:size] + b"\x00" * max(0, size - len(data)))
    return tuple(result)


def _images_at(log, observes, model, torn, k):
    operations, groups, forced_history, lost_history, _ = _translate(log)
    forced, lost = forced_history[k], lost_history[k]
    units = _units_at(operations, groups, forced, lost, k)
    choices = _enumerate_choices(units, torn, model)
    dirs, base_entries, base_files, _ = _initial(log)
    images = set()
    for selection in choices:
        entries, files = _apply(base_entries, base_files, units, selection)
        images.add(_image(entries, files, observes))
    return images


def reference_images(oplog: dict, observes: list, model: str, torn: bool) -> list:
    """Return the observed-image set at every call boundary."""
    if model not in ("strict", "relaxed"):
        raise ValueError("model must be 'strict' or 'relaxed'")
    if not isinstance(observes, list):
        raise ValueError("observes must be a list")
    for item in observes:
        if isinstance(item, str):
            _named_path(item, -1)
        elif isinstance(item, dict) and set(item) == {"list"}:
            _path(item["list"], -1)
        else:
            raise ValueError("each observation must be a file path or a {'list': directory} item")
    count = len(oplog.get("calls", []))
    return [_images_at(oplog, observes, model, bool(torn), k)
            for k in range(count + 1)]


def reference_world_count(oplog: dict, k: int, model: str, torn: bool) -> int:
    """Count persisted-set choices at crash point k before image deduplication."""
    if model not in ("strict", "relaxed"):
        raise ValueError("model must be 'strict' or 'relaxed'")
    operations, groups, forced_history, lost_history, calls = _translate(oplog)
    if not isinstance(k, int) or not 0 <= k <= len(calls):
        raise ValueError(f"crash point {k!r} is outside 0..{len(calls)}")
    units = _units_at(operations, groups, forced_history[k], lost_history[k], k)
    choices = []
    for unit in units:
        options = [None, "full"]
        if torn and unit["tear"]:
            options.extend(_tear_points(unit["members"][0]))
        choices.append(options)
    _choice_count(choices)
    if model == "relaxed":
        total = 1
        for unit in units:
            if not unit["forced"]:
                total *= 1 + int(bool(torn and unit["tear"])) * len(_tear_points(unit["members"][0])) + 1
        return total
    last_forced = max((i for i, unit in enumerate(units) if unit["forced"]), default=-1)
    total = len(units) - last_forced
    if torn:
        total += sum(len(_tear_points(units[t]["members"][0]))
                     for t in range(last_forced, len(units) - 1)
                     if units[t]["tear"])
    return total


def _parse_records(image, kind):
    if image is None:
        return []
    records, pos = [], 0
    while pos + 4 <= len(image):
        header = image[pos:pos + 4]
        length = int.from_bytes(header, "big")
        if not length:
            break
        end = pos + 4 + length
        record_end = end + (4 if kind == "log7" else 0)
        if record_end > len(image):
            break
        payload = image[pos + 4:end]
        if kind == "log7":
            checksum = int.from_bytes(image[end:record_end], "big")
            if checksum != zlib.crc32(header + payload):
                break
        records.append(payload)
        pos = record_end
    return records


def _check_image(image, checker, acked, observes):
    target = checker["target"]
    target_index = observes.index(target)
    value = image[target_index]
    acknowledged = "new" in acked
    if checker["kind"] == "replace":
        old = bytes.fromhex(checker["old"]["hex"])
        new = bytes.fromhex(checker["new"]["hex"])
        return value is not None and value in (old, new), not acknowledged or value == new
    records = _parse_records(value, checker["kind"])
    expected = [bytes.fromhex(item["hex"]) for item in checker["records"]]
    return records in (expected[:1], expected), not acknowledged or records == expected


def _column(saver, property_name, model, torn):
    oplog, observes, checker = saver["oplog"], saver["observes"], saver["checker"]
    failed = False
    for k, images in enumerate(reference_images(oplog, observes, model, torn)):
        acked = {call["token"] for call in oplog.get("calls", [])[:k]
                 if call["call"] == "ack"}
        for image in images:
            atomic, durable = _check_image(image, checker, acked, observes)
            if property_name == "atomicity" and not atomic:
                failed = True
            if property_name == "durability" and not durable:
                failed = True
    return "UNSAFE" if failed else "SAFE"


def _combined(strict, relaxed):
    if strict == "UNSAFE":
        return "UNSAFE"
    if relaxed == "UNSAFE":
        return "DEPENDS ON FILESYSTEM"
    return "SAFE"


def _golden(path):
    with Path(path).open("r", encoding="utf-8") as stream:
        return json.load(stream)


def _check_golden(golden):
    columns = []
    matches = True
    for saver in golden["savers"]:
        actual = {}
        for property_name in ("atomicity", "durability"):
            values = {
                model + ("_torn" if torn else ""): _column(
                    saver, property_name, model, torn)
                for model in ("strict", "relaxed")
                for torn in (False, True)
            }
            values["verdict"] = _combined(values["strict"], values["relaxed"])
            values["verdict_torn"] = _combined(values["strict_torn"],
                                                values["relaxed_torn"])
            actual[property_name] = values
        columns.append((saver["id"], actual))
        if actual != saver["expected"]:
            matches = False
    return matches, columns


def _evaluate_golden(golden):
    """Return whether every computed golden verdict field matches."""
    matches, _ = _check_golden(golden)
    return matches


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--golden", required=True)
    args = parser.parse_args(argv)
    try:
        golden = _golden(args.golden)
        matches, columns = _check_golden(golden)
    except (OSError, ValueError, KeyError, TypeError, OpLogError, TooManyWorlds) as exc:
        print(f"reference enumerator: {exc}", file=sys.stderr)
        return 2
    headings = ("saver", "A.strict", "A.relaxed", "A.strict_torn",
                "A.relaxed_torn", "A.verdict", "A.verdict_torn",
                "D.strict", "D.relaxed", "D.strict_torn", "D.relaxed_torn",
                "D.verdict", "D.verdict_torn")
    print("\t".join(headings))
    for saver_id, actual in columns:
        a, d = actual["atomicity"], actual["durability"]
        print("\t".join((saver_id,
                         a["strict"], a["relaxed"], a["strict_torn"],
                         a["relaxed_torn"], a["verdict"], a["verdict_torn"],
                         d["strict"], d["relaxed"], d["strict_torn"],
                         d["relaxed_torn"], d["verdict"], d["verdict_torn"])))
    return 0 if matches else 1


if __name__ == "__main__":
    raise SystemExit(main())
