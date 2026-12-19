"""Tests for the volatile virtual filesystem and oplog recorder (blackoutpy.vfs)."""

import errno
import json
from pathlib import Path
import random
import unittest

from blackoutpy import model
from blackoutpy.vfs import Vfs, VfsUnsupportedError
from blackoutpy import worlds


GOLDEN_PATH = Path(__file__).resolve().parent / "golden_verdicts.json"


def _replay_golden(saver, *, skip_one_fsync=False):
    """Replay a golden saver oplog dict through the public Vfs methods."""
    setup = saver["oplog"]["setup"]
    files = {p: bytes.fromhex(v["hex"]) for p, v in setup["files"].items()}
    vfs = Vfs(dirs=setup["dirs"], files=files)
    skipped = False

    for call in saver["oplog"]["calls"]:
        kind = call["call"]
        if kind == "create":
            inode = vfs.create(call["path"])
            if inode != call["inode"]:
                raise AssertionError(
                    f"{saver['id']}: create({call['path']!r}) returned {inode}, expected {call['inode']}"
                )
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
            if skip_one_fsync and not skipped:
                skipped = True
                continue
            vfs.fsync(call["inode"], fail=call.get("fail", False))
        elif kind == "fdatasync":
            vfs.fdatasync(call["inode"], fail=call.get("fail", False))
        elif kind == "fsyncdir":
            vfs.fsyncdir(call["path"])
        elif kind == "ack":
            vfs.ack(call["token"])
        else:
            raise AssertionError(f"unexpected call kind {kind!r}")
    return vfs.oplog()


def _join(parent, name):
    return name if parent == "" else f"{parent}/{name}"


def _run_random_program(rng, vfs_cls):
    """Execute one random program mixing valid and illegal calls, returning (vfs, files, dirs)."""
    dirs = ["d1", "d2"]
    setup_files = {"d1/a": b"hello", "b": b"world"}
    vfs = vfs_cls(dirs=dirs, files=setup_files)
    seen_files = set(setup_files.keys())
    seen_dirs = {"", *dirs}
    live_dirs = {"", *dirs}
    live_files = set(setup_files.keys())
    inodes = [1, 2]

    for step in range(rng.randint(8, 18)):
        action = rng.choice((
            "create",
            "mkdir",
            "unlink",
            "rmdir",
            "rename",
            "write",
            "truncate",
            "fsync",
            "fdatasync",
            "fsyncdir",
            "ack",
            "illegal",
        ))
        try:
            if action == "create":
                parent = rng.choice(sorted(live_dirs))
                path = _join(parent, f"f{step}")
                ino = vfs.create(path)
                inodes.append(ino)
                live_files.add(path)
                seen_files.add(path)
            elif action == "mkdir":
                parent = rng.choice(sorted(live_dirs))
                path = _join(parent, f"m{step}")
                vfs.mkdir(path)
                live_dirs.add(path)
                seen_dirs.add(path)
            elif action == "unlink" and live_files:
                path = rng.choice(sorted(live_files))
                vfs.unlink(path)
                live_files.remove(path)
            elif action == "rmdir":
                non_root = sorted(d for d in live_dirs if d != "")
                if non_root:
                    path = rng.choice(non_root)
                    vfs.rmdir(path)
                    live_dirs.remove(path)
            elif action == "rename" and live_files:
                src = rng.choice(sorted(live_files))
                if rng.random() < 0.15:
                    dst = src
                elif len(live_files) > 1 and rng.random() < 0.5:
                    dst = rng.choice(sorted(live_files - {src}))
                else:
                    dst = _join(rng.choice(sorted(live_dirs)), f"r{step}")
                vfs.rename(src, dst)
                live_files.discard(src)
                live_files.add(dst)
                seen_files.add(dst)
            elif action == "write":
                ino = rng.choice(inodes)
                offset = rng.choice((0, 2, 10))
                length = rng.choice((0, 1, 4, 12))
                data = bytes(rng.randrange(256) for _ in range(length))
                vfs.write(ino, offset, data)
            elif action == "truncate":
                vfs.truncate(rng.choice(inodes), rng.choice((0, 1, 3, 8, 20)))
            elif action == "fsync":
                vfs.fsync(rng.choice(inodes), fail=(rng.random() < 0.25))
            elif action == "fdatasync":
                vfs.fdatasync(rng.choice(inodes), fail=(rng.random() < 0.25))
            elif action == "fsyncdir":
                vfs.fsyncdir(rng.choice(sorted(live_dirs)))
            elif action == "ack":
                vfs.ack(rng.choice(("new", f"t{step}")))
            elif action == "illegal":
                illegal_kind = rng.choice(("bad_inode", "missing_unlink", "eexist_create", "dir_rename"))
                if illegal_kind == "bad_inode":
                    vfs.write(9999, 0, b"x")
                elif illegal_kind == "missing_unlink":
                    vfs.unlink("no_such_file")
                elif illegal_kind == "eexist_create" and live_files:
                    vfs.create(rng.choice(sorted(live_files)))
                elif illegal_kind == "dir_rename":
                    non_root = sorted(d for d in live_dirs if d != "")
                    if non_root:
                        vfs.rename(non_root[0], "moved_dir")
        except (OSError, VfsUnsupportedError):
            continue

    return vfs, sorted(seen_files), sorted(seen_dirs)


def _compare_volatile_to_durable_final(vfs, file_paths, dir_paths):
    """Return True if Vfs volatile state matches the fully persisted strict world."""
    raw = vfs.oplog()
    model.load_oplog(raw)
    # Strip fail flags only for the volatile-vs-persisted-all check because M6.2 keeps
    # failed-fsync writes visible in volatile state while excluding them from disk.
    no_fail_calls = [{k: v for k, v in call.items() if k != "fail"} for call in raw["calls"]]
    loaded = model.load_oplog({"setup": raw["setup"], "calls": no_fail_calls})
    final_world = worlds.list_worlds(loaded, len(loaded.calls), "strict", torn=False)[-1]
    observes = list(file_paths) + [{"list": d} for d in dir_paths]
    durable_image = worlds.observe(loaded, final_world, observes)

    volatile_image = []
    for path in file_paths:
        entry = vfs.lookup(path)
        if entry is None or entry[0] != "file":
            volatile_image.append(model.ABSENT)
        else:
            ino = entry[1]
            volatile_image.append(vfs.read(ino, 0, vfs.size(ino)))
    for dpath in dir_paths:
        entry = vfs.lookup(dpath)
        if entry is None or entry[0] != "dir":
            volatile_image.append(model.ABSENT)
        else:
            volatile_image.append(tuple(vfs.listdir(dpath)))
    return durable_image == tuple(volatile_image)


class _BrokenTruncateVfs(Vfs):
    """Test mutant whose truncate records the call without shrinking volatile reads."""

    def __init__(self, dirs=(), files=None):
        super().__init__(dirs=dirs, files=files)
        self._stale = {}

    def truncate(self, inode, size):
        old = super().read(inode, 0, super().size(inode))
        super().truncate(inode, size)
        if size < len(old):
            self._stale[inode] = old

    def write(self, inode, offset, data):
        self._stale.pop(inode, None)
        return super().write(inode, offset, data)

    def read(self, inode, offset, n):
        if inode in self._stale:
            return self._stale[inode][offset : offset + n]
        return super().read(inode, offset, n)

    def size(self, inode):
        if inode in self._stale:
            return len(self._stale[inode])
        return super().size(inode)


class VfsTests(unittest.TestCase):
    """Verify Vfs numbering, recording, errno fidelity, golden replay, and agreement."""

    def test_A_setup_numbering_code_point_order(self):
        """Ensure setup files get 1, 2, 3 in ascending code-point order and create gets 4."""
        vfs = Vfs(
            dirs=["d"],
            files={"d/b": b"2", "d/a": b"1", "z": b"3"},
        )
        self.assertEqual(vfs.lookup("d/a"), ("file", 1))
        self.assertEqual(vfs.lookup("d/b"), ("file", 2))
        self.assertEqual(vfs.lookup("z"), ("file", 3))
        self.assertEqual(vfs.create("d/c"), 4)

    def test_A_control_case_sensitive_code_point_order(self):
        """Ensure 'B' sorts before 'a' (code-point order, not case-insensitive or length)."""
        vfs = Vfs(files={"a": b"lower", "B": b"upper", "aa": b"longer"})
        self.assertEqual(vfs.lookup("B"), ("file", 1))
        self.assertEqual(vfs.lookup("a"), ("file", 2))
        self.assertEqual(vfs.lookup("aa"), ("file", 3))
        self.assertNotEqual(vfs.lookup("a"), ("file", 1))

    def test_B_every_call_kind_records_exact_dict_and_loads(self):
        """Ensure every call kind records the exact MODEL.md 3.2 dict and passes load_oplog."""
        vfs = Vfs(dirs=["d"], files={"d/old": b"AB"})
        ino = vfs.create("d/new")
        self.assertEqual(ino, 2)
        vfs.mkdir("d/sub")
        self.assertEqual(vfs.write(ino, 0, b""), 0)
        self.assertEqual(vfs.write(ino, 2, b"\x0A\xff"), 2)
        self.assertEqual(vfs.read(ino, 0, 10), b"\x00\x00\x0a\xff")
        self.assertEqual(vfs.size(ino), 4)
        vfs.truncate(ino, 4)
        vfs.truncate(ino, 6)
        self.assertEqual(vfs.read(ino, 0, 10), b"\x00\x00\x0a\xff\x00\x00")
        vfs.fsync(ino)
        vfs.fsync(ino, fail=True)
        vfs.fdatasync(ino)
        vfs.fdatasync(ino, fail=True)
        vfs.fsyncdir("d")
        vfs.fsyncdir("")
        vfs.rename("d/new", "d/new")
        vfs.rename("d/new", "d/old")
        vfs.unlink("d/old")
        vfs.write(ino, 0, b"Z")
        vfs.truncate(ino, 3)
        vfs.rmdir("d/sub")
        vfs.ack("done")

        log = vfs.oplog()
        expected_calls = [
            {"call": "create", "path": "d/new", "inode": 2},
            {"call": "mkdir", "path": "d/sub"},
            {"call": "write", "inode": 2, "offset": 2, "data": {"hex": "0aff"}},
            {"call": "truncate", "inode": 2, "size": 4},
            {"call": "truncate", "inode": 2, "size": 6},
            {"call": "fsync", "inode": 2},
            {"call": "fsync", "inode": 2, "fail": True},
            {"call": "fdatasync", "inode": 2},
            {"call": "fdatasync", "inode": 2, "fail": True},
            {"call": "fsyncdir", "path": "d"},
            {"call": "fsyncdir", "path": ""},
            {"call": "rename", "src": "d/new", "dst": "d/new"},
            {"call": "rename", "src": "d/new", "dst": "d/old"},
            {"call": "unlink", "path": "d/old"},
            {"call": "write", "inode": 2, "offset": 0, "data": {"hex": "5a"}},
            {"call": "truncate", "inode": 2, "size": 3},
            {"call": "rmdir", "path": "d/sub"},
            {"call": "ack", "token": "done"},
        ]
        self.assertEqual(log["calls"], expected_calls)
        model.load_oplog(log)

    def test_C_errors_errno_and_allowed_twins_record_nothing_on_failure(self):
        """Ensure every error raises the right errno/subclass, records nothing, and has a twin."""
        def fresh():
            return Vfs(dirs=["d", "empty"], files={"d/f": b"hi", "f": b"x"})

        cases = [
            ("create_eexist", lambda v: v.create("f"), errno.EEXIST, lambda v: v.create("g")),
            ("mkdir_eexist", lambda v: v.mkdir("d"), errno.EEXIST, lambda v: v.mkdir("d2")),
            ("create_enoent_parent", lambda v: v.create("no/a"), errno.ENOENT, lambda v: v.create("d/a")),
            ("mkdir_enoent_parent", lambda v: v.mkdir("no/a"), errno.ENOENT, lambda v: v.mkdir("d/a")),
            ("create_enotdir_parent", lambda v: v.create("f/a"), errno.ENOTDIR, lambda v: v.create("d/a")),
            ("mkdir_enotdir_parent", lambda v: v.mkdir("f/a"), errno.ENOTDIR, lambda v: v.mkdir("d/a")),
            ("unlink_eisdir", lambda v: v.unlink("d"), errno.EISDIR, lambda v: v.unlink("d/f")),
            ("rmdir_enotdir", lambda v: v.rmdir("f"), errno.ENOTDIR, lambda v: v.rmdir("empty")),
            ("rmdir_enotempty", lambda v: v.rmdir("d"), errno.ENOTEMPTY, lambda v: v.rmdir("empty")),
            ("unlink_enoent", lambda v: v.unlink("missing"), errno.ENOENT, lambda v: v.unlink("f")),
            ("rmdir_enoent", lambda v: v.rmdir("missing"), errno.ENOENT, lambda v: v.rmdir("empty")),
            ("rename_enoent", lambda v: v.rename("missing", "x"), errno.ENOENT, lambda v: v.rename("f", "x")),
            ("rename_over_dir_eisdir", lambda v: v.rename("f", "d"), errno.EISDIR, lambda v: v.rename("f", "d/f")),
            ("write_ebadf", lambda v: v.write(99, 0, b"a"), errno.EBADF, lambda v: v.write(1, 0, b"a")),
            ("truncate_ebadf", lambda v: v.truncate(99, 0), errno.EBADF, lambda v: v.truncate(1, 0)),
            ("read_ebadf", lambda v: v.read(99, 0, 1), errno.EBADF, lambda v: v.read(1, 0, 1)),
            ("size_ebadf", lambda v: v.size(99), errno.EBADF, lambda v: v.size(1)),
            ("fsync_ebadf", lambda v: v.fsync(99), errno.EBADF, lambda v: v.fsync(1)),
            ("fdatasync_ebadf", lambda v: v.fdatasync(99), errno.EBADF, lambda v: v.fdatasync(1)),
        ]
        for label, bad_op, expected_errno, good_op in cases:
            with self.subTest(case=label):
                v = fresh()
                before = v.oplog()["calls"]
                with self.assertRaises(OSError) as ctx:
                    bad_op(v)
                self.assertEqual(ctx.exception.errno, expected_errno)
                self.assertEqual(v.oplog()["calls"], before)
                good_op(v)

        v = fresh()
        before = v.oplog()["calls"]
        with self.assertRaises(VfsUnsupportedError) as ctx:
            v.rename("empty", "moved")
        self.assertIn("rename of a directory", str(ctx.exception))
        self.assertEqual(v.oplog()["calls"], before)
        v.rename("f", "moved")

    def test_D_golden_replay_matches_canonical_json_and_control(self):
        """Ensure replaying S1..S9 reproduces canonical golden oplogs and skipping fsync fails."""
        data = json.loads(GOLDEN_PATH.read_text(encoding="utf-8"))
        for saver in data["savers"]:
            with self.subTest(saver=saver["id"]):
                replayed = _replay_golden(saver)
                self.assertEqual(
                    json.dumps(replayed, sort_keys=True),
                    json.dumps(saver["oplog"], sort_keys=True),
                )

        s5 = next(s for s in data["savers"] if s["id"] == "S5")
        broken = _replay_golden(s5, skip_one_fsync=True)
        self.assertNotEqual(
            json.dumps(broken, sort_keys=True),
            json.dumps(s5["oplog"], sort_keys=True),
        )

    def test_E_volatile_equals_fully_persisted_on_400_random_programs(self):
        """Ensure Vfs volatile state matches the fully persisted strict world on 400 programs."""
        rng = random.Random(20261219)
        for idx in range(400):
            with self.subTest(program=idx):
                vfs, file_paths, dir_paths = _run_random_program(rng, Vfs)
                self.assertTrue(_compare_volatile_to_durable_final(vfs, file_paths, dir_paths))

    def test_E_control_broken_truncate_subclass_is_caught_in_50_programs(self):
        """Ensure a Vfs subclass that skips shrinking on truncate is caught in 50 programs."""
        rng = random.Random(20261219)
        caught = False
        for _ in range(50):
            vfs, file_paths, dir_paths = _run_random_program(rng, _BrokenTruncateVfs)
            if not _compare_volatile_to_durable_final(vfs, file_paths, dir_paths):
                caught = True
                break
        self.assertTrue(caught)

    def test_F_oplog_returns_independent_copies(self):
        """Ensure mutating one oplog() result does not affect the Vfs or later calls."""
        vfs = Vfs(dirs=["d"], files={"d/a": b"123"})
        vfs.write(1, 0, b"456")
        first = vfs.oplog()
        first["setup"]["dirs"].append("mutated")
        first["setup"]["files"]["d/a"]["hex"] = "00"
        first["calls"][0]["data"]["hex"] = "ff"
        first["calls"].append({"call": "ack", "token": "bad"})
        second = vfs.oplog()
        self.assertEqual(second["setup"]["dirs"], ["d"])
        self.assertEqual(second["setup"]["files"]["d/a"], {"hex": "313233"})
        self.assertEqual(len(second["calls"]), 1)
        self.assertEqual(second["calls"][0]["data"], {"hex": "343536"})
        self.assertEqual(vfs.oplog(), second)

    def test_F9_size_payload_and_call_caps(self):
        """Huge offset/payload writes fail loudly; 10 MiB and 10k 1-byte writes succeed."""
        vfs_huge = Vfs(files={"f": b""})
        with self.assertRaises(VfsUnsupportedError) as ctx1:
            vfs_huge.write(1, 2 ** 40, b"x")
        self.assertIn("64 MiB", str(ctx1.exception))

        with self.assertRaises(VfsUnsupportedError) as ctx2:
            vfs_huge.truncate(1, 2 ** 40)
        self.assertIn("64 MiB", str(ctx2.exception))

        vfs_big = Vfs(files={"f": b""})
        with self.assertRaises(VfsUnsupportedError) as ctx3:
            vfs_big.write(1, 0, b"x" * (20 * 1024 * 1024))
        self.assertIn("16 MiB", str(ctx3.exception))

        vfs_ok = Vfs(files={"f": b""})
        self.assertEqual(vfs_ok.write(1, 0, b"x" * (10 * 1024 * 1024)), 10 * 1024 * 1024)

        vfs_many = Vfs(files={"f": b""})
        for _ in range(10_000):
            vfs_many.write(1, 0, b"a")
        self.assertEqual(len(vfs_many.oplog()["calls"]), 10_000)


if __name__ == "__main__":
    unittest.main()
