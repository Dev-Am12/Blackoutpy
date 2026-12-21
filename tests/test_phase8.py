"""Red-first tests for Step 8.1 correctness fixes (items 1 to 5)."""

import contextlib
import errno
import io
import json
import os
from pathlib import Path
import tempfile
import unittest

from blackoutpy import check_saver, cli, explore, replay
from blackoutpy.errors import EQUAL_OLD_NEW_MSG, UsageError
from blackoutpy.model import load_oplog
from blackoutpy.replay import decode_replay_token, replay_recorded
from blackoutpy.report import format_failure_block, make_replay_token
from blackoutpy.saver import _make_atomicity_check
from blackoutpy.session import VIRTUAL_ROOT, ack, activate, run_recorded
from blackoutpy.shrink import shrink_world
from blackoutpy.vfs import Vfs
from blackoutpy.worlds import World, build_units, replay_combo_count
from examples import gallery


def _extract_block(text, prop_name):
    marker = f"{prop_name} failure: smallest failing timeline"
    lines = text.splitlines()
    start = next(i for i, ln in enumerate(lines) if ln.startswith(marker))
    end = start
    while end < len(lines) and not lines[end].startswith("replay token: "):
        end += 1
    return "\n".join(lines[start : end + 1]) + "\n"


class Phase8CorrectnessTests(unittest.TestCase):
    """One test per Step 8.1 correctness fix."""

    def test_1_unwritable_out_with_json_prints_single_json_error(self):
        """When --out is unwritable under --json, stdout is one JSON error object."""
        with tempfile.TemporaryDirectory() as tmp:
            bad_out = Path(tmp).resolve()  # Existing directory cannot be written as a file.
            out_buf = io.StringIO()
            err_buf = io.StringIO()
            with contextlib.redirect_stdout(out_buf), contextlib.redirect_stderr(err_buf):
                rc = cli.main([
                    "check", "examples/gallery.py:s1_save", "load",
                    "--old", '{"a": 1}', "--new", '{"a": 2}',
                    "--json", "--out", str(bad_out),
                ])
            self.assertEqual(rc, 2)
            self.assertIn("could not write --out", err_buf.getvalue())
            parsed = json.loads(out_buf.getvalue())
            self.assertEqual(parsed["schema"], 1)
            self.assertEqual(parsed["exit_code"], 2)
            self.assertIn("could not write --out", parsed["error"])

    def test_2_torn_replay_token_emits_tears_and_replays_identical_block(self):
        """Two unforced multi-sector writes emit 'tears' and replay to the identical block."""
        def save_two(path, value):
            tag = b"N" if value == "new" else b"O"
            fd = os.open(path, os.O_WRONLY | os.O_CREAT)
            try:
                os.write(fd, tag * 1536)
                os.write(fd, tag * 1536)
            finally:
                os.close(fd)

        def load_both_bad(path):
            with open(path, "rb") as fh:
                data = fh.read()
            if data[:1536] in (b"N" * 512 + b"O" * 1024, b"N" * 1024 + b"O" * 512):
                raise ValueError(f"bad first={data[:1536].count(b'N')}")
            return "old" if data == b"O" * 3072 else "new"

        run = run_recorded(
            lambda r: (save_two(os.path.join(r, "data", "state.json"), "new"), ack("new")),
            dirs=("data",),
            files={"data/state.json": b"O" * 3072},
        )
        log = load_oplog(run.oplog)
        units = build_units(log, 2)
        world_j2 = World(crash_point=2, choices=((units[0].ops[0], 2), (units[1].ops[0], 2)))
        combo = replay_combo_count(log, 2, [units[0].ops[0].op_id, units[1].ops[0].op_id], True)
        self.assertGreater(combo, 1)
        self.assertLess(combo, 65536)

        tok = make_replay_token(run.oplog, 2, "relaxed", True, world_j2, 0, log=log)
        decoded = decode_replay_token(tok)
        self.assertEqual(
            decoded.get("tears"),
            [[units[0].ops[0].op_id, 2], [units[1].ops[0].op_id, 2]],
        )
        expected_lines, _ = format_failure_block(
            "ATOMICITY", log, 2, "relaxed", True, world_j2, run.oplog, 0,
            "load() raised ValueError: bad first=1024",
        )
        props = {"ATOMICITY": _make_atomicity_check(load_both_bad, "old", "new")}
        replayed = replay_recorded(tok, run, props)
        self.assertEqual(replayed.exit_code, 1)
        self.assertEqual(
            _extract_block(replayed.text, "ATOMICITY"),
            "\n".join(expected_lines[1:]) + "\n",
        )

        # Also check through check_saver -> replay on a torn failure.
        rep = check_saver(save_two, load_both_bad, "old", "new", model="relaxed", torn=True)
        self.assertEqual(rep.exit_code, 1)
        rep_tok = next(
            ln.split("replay token: ", 1)[1]
            for ln in rep.text.splitlines()
            if ln.startswith("replay token: ")
        )
        self.assertIn("tears", decode_replay_token(rep_tok))
        rep2 = replay(rep_tok, save_two, load_both_bad, "old", "new")
        self.assertEqual(_extract_block(rep2.text, "ATOMICITY"), _extract_block(rep.text, "ATOMICITY"))

    def test_3_shrink_cap_keeps_smallest_and_strict_checks_shorter_untorn(self):
        """Cap returns smallest confirmed failing world; strict tries shorter untorn prefixes."""
        raw = {
            "setup": {"dirs": ["d"], "files": {"d/f": {"hex": "4141"}}},
            "calls": [
                {"call": "write", "inode": 1, "offset": 0, "data": {"hex": "42"}},
                {"call": "write", "inode": 1, "offset": 1, "data": {"hex": "43"}},
                {"call": "write", "inode": 1, "offset": 2, "data": {"hex": "44"}},
                {"call": "write", "inode": 1, "offset": 3, "data": {"hex": "45"}},
            ],
        }
        log = load_oplog(raw)
        units = build_units(log, 4)
        full = World(crash_point=4, choices=tuple((u.ops[0], None) for u in units))
        res_cap = shrink_world(log, 4, full, "relaxed", False, lambda _w: True, max_checks=1)
        self.assertTrue(res_cap.hit_cap)
        self.assertLess(len(res_cap.world.choices), len(full.choices))

        # Strict boundary tear: unit 2 is a 1024-byte write (tear point 1).
        # Predicate fails at untorn prefix 1 OR at (0, 1, 2@torn1), NOT at untorn prefix 2 or 0.
        raw_torn = {
            "setup": {"dirs": ["d"], "files": {"d/f": {"hex": "41" * 1024}}},
            "calls": [
                {"call": "write", "inode": 1, "offset": 0, "data": {"hex": "42"}},
                {"call": "write", "inode": 1, "offset": 1, "data": {"hex": "43"}},
                {"call": "write", "inode": 1, "offset": 0, "data": {"hex": "44" * 1024}},
            ],
        }
        log_t = load_oplog(raw_torn)
        units_t = build_units(log_t, 3)
        torn_world = World(
            crash_point=3,
            choices=((units_t[0].ops[0], None), (units_t[1].ops[0], None), (units_t[2].ops[0], 1)),
        )

        def _pred(w):
            if len(w.choices) == 1 and w.choices[0][1] is None:
                return True
            return len(w.choices) == 3 and w.choices[2][1] == 1

        res_t = shrink_world(log_t, 3, torn_world, "strict", True, _pred)
        self.assertFalse(res_t.hit_cap)
        self.assertEqual(len(res_t.world.choices), 1)
        self.assertIsNone(res_t.world.choices[0][1])

    def test_4_replay_api_refuses_equal_old_and_new(self):
        """blackoutpy.replay() rejects old == new with EQUAL_OLD_NEW_MSG."""
        with self.assertRaises(UsageError) as ctx:
            replay("bp1.dummy", gallery.s1_save, gallery.load, {"a": 1}, {"a": 1})
        self.assertEqual(str(ctx.exception), EQUAL_OLD_NEW_MSG)

    def test_5_os_path_fd_helpers_use_fake_fds(self):
        """os.path.exists/isfile/isdir/getsize answer from FakeFds for virtual fds."""
        with tempfile.TemporaryDirectory() as tmp:
            real_path = Path(tmp).resolve() / "real.bin"
            real_path.write_bytes(b"1234567")
            real_fd = os.open(real_path, os.O_RDONLY)
            try:
                vfs = Vfs(dirs=("data",), files={"data/f": b"hello"})
                with activate(vfs, root=VIRTUAL_ROOT):
                    vfd = os.open(os.path.join(VIRTUAL_ROOT, "data", "f"), os.O_RDONLY)
                    dfd = os.open(os.path.join(VIRTUAL_ROOT, "data"), os.O_RDONLY)
                    try:
                        self.assertTrue(os.path.exists(vfd))
                        self.assertTrue(os.path.isfile(vfd))
                        self.assertFalse(os.path.isdir(vfd))
                        self.assertEqual(os.path.getsize(vfd), 5)

                        self.assertTrue(os.path.exists(dfd))
                        self.assertFalse(os.path.isfile(dfd))
                        self.assertTrue(os.path.isdir(dfd))
                        self.assertEqual(os.path.getsize(dfd), 0)

                        # Real descriptor still passes through.
                        self.assertTrue(os.path.exists(real_fd))
                        self.assertTrue(os.path.isfile(real_fd))
                        self.assertFalse(os.path.isdir(real_fd))
                        self.assertEqual(os.path.getsize(real_fd), 7)
                    finally:
                        os.close(vfd)
                        os.close(dfd)

                    # Closed virtual descriptor behaves like a closed real descriptor.
                    self.assertFalse(os.path.exists(vfd))
                    self.assertFalse(os.path.isfile(vfd))
                    self.assertFalse(os.path.isdir(vfd))
                    with self.assertRaises(OSError) as ctx:
                        os.path.getsize(vfd)
                    self.assertEqual(ctx.exception.errno, errno.EBADF)
            finally:
                os.close(real_fd)


if __name__ == "__main__":
    unittest.main()
