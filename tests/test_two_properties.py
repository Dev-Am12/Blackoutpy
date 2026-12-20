"""V8 two-property checks: all-persisted == volatile, none-persisted == durable base."""

import os
import random
import unittest

from blackoutpy.model import ABSENT, dir_exists, load_oplog, split_path
from blackoutpy.vfs import Vfs
from blackoutpy.worlds import World, classify_barriers, observe
from tools import diff_reference


def _replay_to_vfs(raw_log, *, drop_call_index=None):
    """Replay a raw operation log into a Vfs to obtain its volatile view."""
    setup = raw_log["setup"]
    files = {p: bytes.fromhex(v["hex"]) for p, v in setup["files"].items()}
    vfs = Vfs(dirs=setup["dirs"], files=files)
    for idx, call in enumerate(raw_log["calls"]):
        if idx == drop_call_index:
            continue
        kind = call["call"]
        if kind == "create":
            vfs.create(call["path"])
        elif kind == "mkdir":
            vfs.mkdir(call["path"])
        elif kind == "unlink":
            vfs.unlink(call["path"])
        elif kind == "rmdir":
            vfs.rmdir(call["path"])
        elif kind == "rename":
            vfs.rename(call["src"], call["dst"])
        elif kind == "write":
            vfs.write(call["inode"], call["offset"], bytes.fromhex(call["data"]["hex"]))
        elif kind == "truncate":
            vfs.truncate(call["inode"], call["size"])
        elif kind == "fsync":
            vfs.fsync(call["inode"], fail=call.get("fail", False))
        elif kind == "fdatasync":
            vfs.fdatasync(call["inode"], fail=call.get("fail", False))
        elif kind == "fsyncdir":
            vfs.fsyncdir(call["path"])
        elif kind == "ack":
            vfs.ack(call["token"])
    return vfs


def _observe_vfs(vfs, observes):
    """Observe a Vfs state using the exact same tuple format as worlds.observe."""
    out = []
    for item in observes:
        if isinstance(item, str):
            entry = vfs.lookup(item)
            if entry is None or entry[0] != "file":
                out.append(ABSENT)
            else:
                ino = entry[1]
                out.append(vfs.read(ino, 0, vfs.size(ino)))
        else:
            dpath = item["list"]
            entry = vfs.lookup(dpath)
            if entry is None or entry[0] != "dir":
                out.append(ABSENT)
            else:
                out.append(tuple(vfs.listdir(dpath)))
    return tuple(out)


def _durable_base_image(log, forced_ids, observes):
    """Independently apply setup + forced micro-ops in emission order and observe."""
    entries = dict(log.base_entries)
    inodes = {ino: [bytearray(data), size] for ino, (data, size) in log.base_inodes}
    for op in log.micro_ops:
        if op.op_id not in forced_ids:
            continue
        if op.kind == "L":
            entries[(op.dir_path, op.name)] = op.target
            if isinstance(op.target, int) and op.target not in inodes:
                inodes[op.target] = [bytearray(), 0]
        elif op.kind == "U":
            entries.pop((op.dir_path, op.name), None)
        elif op.kind == "W":
            buf, size = inodes.get(op.inode, [bytearray(), 0])
            if len(buf) < op.offset:
                buf.extend(b"\x00" * (op.offset - len(buf)))
            end = op.offset + len(op.data)
            if len(buf) < end:
                buf.extend(b"\x00" * (end - len(buf)))
            buf[op.offset:end] = op.data
            inodes[op.inode] = [buf, size]
        elif op.kind == "S":
            buf, _ = inodes.get(op.inode, [bytearray(), 0])
            if len(buf) > op.size:
                del buf[op.size:]
            inodes[op.inode] = [buf, op.size]

    out = []
    for item in observes:
        if isinstance(item, str):
            parent, name = split_path(item)
            if not dir_exists(entries, parent):
                out.append(ABSENT)
            else:
                target = entries.get((parent, name))
                if not isinstance(target, int):
                    out.append(ABSENT)
                else:
                    buf, size = inodes.get(target, [b"", 0])
                    if len(buf) >= size:
                        out.append(bytes(buf[:size]))
                    else:
                        out.append(bytes(buf) + b"\x00" * (size - len(buf)))
        else:
            dpath = item["list"]
            if not dir_exists(entries, dpath):
                out.append(ABSENT)
            else:
                out.append(tuple(sorted(n for d, n in entries if d == dpath)))
    return tuple(out)


class TwoPropertiesTests(unittest.TestCase):
    """V8: verify all-persisted == volatile and none-persisted == durable base."""

    def test_v8_all_and_none_persisted_on_seeded_logs(self):
        """Verify both V8 identities across 300 logs (1,000 when BLACKOUTPY_FULL=1)."""
        count = 1000 if os.environ.get("BLACKOUTPY_FULL") == "1" else 300
        rng = random.Random(20261221)
        for idx in range(count):
            profile = "namespace" if (idx % 2 == 1) else "mixed"
            raw, observes = diff_reference.generate_oplog(rng, profile=profile)
            log = load_oplog(raw)
            k = len(log.calls)

            vfs = _replay_to_vfs(raw)
            volatile_img = _observe_vfs(vfs, observes)
            all_world = World(
                crash_point=k,
                choices=tuple((op, None) for op in log.micro_ops if op.call_index < k),
            )
            all_img = observe(log, all_world, observes)

            forced, _ = classify_barriers(log, k)
            none_world = World(
                crash_point=k,
                choices=tuple(
                    (op, None) for op in log.micro_ops if op.call_index < k and op.op_id in forced
                ),
            )
            none_img = observe(log, none_world, observes)
            base_img = _durable_base_image(log, forced, observes)

            with self.subTest(log_index=idx, profile=profile):
                self.assertEqual(all_img, volatile_img)
                self.assertEqual(none_img, base_img)

    def test_v8_control_dropped_write_fails_comparison(self):
        """A volatile Vfs with one write dropped must disagree with the all-persisted world."""
        raw = {
            "setup": {"dirs": ["d"], "files": {"d/f": {"hex": b"AAAA".hex()}}},
            "calls": [
                {"call": "write", "inode": 1, "offset": 0, "data": {"hex": b"BBBB".hex()}},
            ],
        }
        observes = ["d/f"]
        log = load_oplog(raw)
        all_world = World(
            crash_point=1,
            choices=tuple((op, None) for op in log.micro_ops),
        )
        all_img = observe(log, all_world, observes)
        wrong_vfs = _replay_to_vfs(raw, drop_call_index=0)
        wrong_img = _observe_vfs(wrong_vfs, observes)
        self.assertNotEqual(all_img, wrong_img)


if __name__ == "__main__":
    unittest.main()
