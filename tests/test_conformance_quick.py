"""Quick acceptance and control tests for tools/conformance.py."""

import json
import random
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from blackoutpy import fds as fds_mod
from blackoutpy import rawio as rawio_mod
from blackoutpy import vfs as vfs_mod
from tools import conformance
from tools import conformance_programs as cp


REPO_ROOT = Path(__file__).resolve().parent.parent


class ConformanceQuickTests(unittest.TestCase):
    """Acceptance checks A to C for the differential conformance harness."""

    def test_A_quick_40_programs_no_unexpected_divergences(self):
        """Run 40 seeded programs and require zero unexpected divergences on this host."""
        summary = conformance.run_conformance(programs=40, seed=20261219)
        self.assertEqual(summary["programs"], 40)
        self.assertGreater(summary["steps"], 0)
        self.assertGreater(summary["outcomes_compared"], 0)
        self.assertEqual(
            summary["unexpected_divergences"],
            [],
            msg=json.dumps(summary["unexpected_divergences"], indent=2),
        )
        self.assertIn("platform", summary)
        self.assertIn("excluded_steps", summary)

    @unittest.skipUnless(os.name == "posix", "directory descriptors cannot be opened on Windows")
    def test_F_directory_descriptor_io_matches_real_posix(self):
        """Read and write on a read-only directory descriptor give the same errors as the OS."""
        for root in ("d", ""):
            opened = {"op": "os_open", "fd": 0, "path": root, "flags": ["O_RDONLY"]}
            for tail in (
                {"op": "os_write", "fd": 0, "data": {"hex": "6162"}},
                {"op": "os_write", "fd": 0, "data": {"hex": ""}},
                {"op": "os_read", "fd": 0, "n": 4},
                {"op": "os_fsync", "fd": 0},
            ):
                with self.subTest(root=root, step=tail["op"]):
                    _, divergence = cp.compare_program([opened, tail])
                    self.assertIsNone(divergence)

    def test_G_generator_never_seeks_a_directory_descriptor(self):
        """Seeking a directory is filesystem-dependent, so no program may contain it."""

        def seeks_a_directory(steps):
            dir_fds = set()
            for step in steps:
                if step["op"] == "os_open" and step["path"] in cp.DIR_NAMES:
                    dir_fds.add(step["fd"])
                if step["op"] == "os_lseek" and step["fd"] in dir_fds:
                    return True
            return False

        control = [
            {"op": "os_open", "fd": 0, "path": "d", "flags": ["O_RDONLY"]},
            {"op": "os_lseek", "fd": 0, "pos": 0, "whence": 0},
        ]
        self.assertTrue(seeks_a_directory(control))
        rng = random.Random(20261219)
        for _ in range(400):
            steps, _ = cp.generate_program(rng, is_windows=os.name == "nt")
            self.assertFalse(seeks_a_directory(steps), msg=steps)

    def test_H_empty_append_write_preserves_cursor(self):
        """Empty os.write on O_APPEND leaves SEEK_CUR position unchanged on every platform."""
        steps = [
            {"op": "os_open", "fd": 0, "path": "a", "flags": ["O_RDWR", "O_CREAT", "O_APPEND"]},
            {"op": "open", "slot": 0, "path": "a", "mode": "wb", "buffering": -1},
            {"op": "write", "slot": 0, "data": {"hex": "41424344454647"}},
            {"op": "close", "slot": 0},
            {"op": "os_write", "fd": 0, "data": {"hex": ""}},
            {"op": "os_lseek", "fd": 0, "pos": 0, "whence": os.SEEK_CUR},
        ]
        _, divergence = cp.compare_program(steps)
        self.assertIsNone(divergence, msg=divergence)

    def test_B_control_open_w_no_truncate_caught(self):
        """Control: dropping O_TRUNC for 'w' must diverge within 150 programs and shrink <=8."""
        orig_flags = rawio_mod._flags_for_mode

        def bad_flags(creating, reading, writing, appending, updating=False):
            flags = orig_flags(creating, reading, writing, appending, updating)
            if writing and not reading and not appending and not creating:
                flags &= ~os.O_TRUNC
            return flags

        with mock.patch.object(rawio_mod, "_flags_for_mode", bad_flags):
            summary = conformance.run_conformance(
                programs=150, seed=20261219, stop_on_unexpected=True
            )
        self.assertTrue(summary["unexpected_divergences"], msg="missed no-trunc open('w') bug")
        shrunk = summary["unexpected_divergences"][0]["shrunk_program"]
        self.assertLessEqual(len(shrunk), 8, msg=f"shrunk program too long: {shrunk}")

    def test_B_control_replace_keeps_source_caught(self):
        """Control: os.replace keeping src must diverge within 400 programs and shrink <=8."""
        # 400 programs: adding scandir shifted the generator's random stream (as in D-34).
        orig_rename = vfs_mod.Vfs.rename

        def bad_rename(self, src, dst):
            saved = dict(self._entries)
            orig_rename(self, src, dst)
            src_parent, src_name = src.rsplit("/", 1) if "/" in src else ("", src)
            if (src_parent, src_name) in saved:
                self._entries[(src_parent, src_name)] = saved[(src_parent, src_name)]

        with mock.patch.object(vfs_mod.Vfs, "rename", bad_rename):
            summary = conformance.run_conformance(
                programs=400, seed=7, stop_on_unexpected=True
            )
        self.assertTrue(summary["unexpected_divergences"], msg="missed replace-keeps-src bug")
        shrunk = summary["unexpected_divergences"][0]["shrunk_program"]
        self.assertLessEqual(len(shrunk), 8, msg=f"shrunk program too long: {shrunk}")

    def test_B_control_append_writes_at_position_caught(self):
        """Control: append writing at cursor instead of EOF must diverge and shrink <=8."""
        orig_write = fds_mod.FakeFds.write

        def bad_write(self, fd, data):
            entry = self._get(fd)
            saved_append = entry.append
            entry.append = False
            try:
                return orig_write(self, fd, data)
            finally:
                entry.append = saved_append

        with mock.patch.object(fds_mod.FakeFds, "write", bad_write):
            summary = conformance.run_conformance(
                programs=150, seed=20261219, stop_on_unexpected=True
            )
        self.assertTrue(summary["unexpected_divergences"], msg="missed append-at-cursor bug")
        shrunk = summary["unexpected_divergences"][0]["shrunk_program"]
        self.assertLessEqual(len(shrunk), 8, msg=f"shrunk program too long: {shrunk}")

    def test_B_control_write_past_eof_no_zero_fill_caught(self):
        """Control: write past EOF without zero-filling must diverge and shrink <=8."""
        # 400 programs: the generator's random stream shifts whenever a step kind changes,
        # and this mutant needs a seek past the end followed by a write.
        orig_write = vfs_mod.Vfs.write

        def bad_write(self, inode, offset, data):
            buf = self._require_inode(inode)
            if offset > len(buf):
                offset = len(buf)
            return orig_write(self, inode, offset, data)

        with mock.patch.object(vfs_mod.Vfs, "write", bad_write):
            summary = conformance.run_conformance(
                programs=400, seed=20261219, stop_on_unexpected=True
            )
        self.assertTrue(summary["unexpected_divergences"], msg="missed no-zero-fill gap bug")
        shrunk = summary["unexpected_divergences"][0]["shrunk_program"]
        self.assertLessEqual(len(shrunk), 8, msg=f"shrunk program too long: {shrunk}")

    def test_B_control_exists_always_true_caught(self):
        """Control: os.path.exists always returning True must diverge within 400 programs."""
        from blackoutpy import patch as patch_mod

        orig_build = patch_mod.build_read_replacements

        def bad_build(vfs, fds, root, orig, map_path):
            repl = orig_build(vfs, fds, root, orig, map_path)
            repl["os.path.exists"] = lambda _path: True
            return repl

        with mock.patch.object(patch_mod, "build_read_replacements", bad_build):
            summary = conformance.run_conformance(
                programs=400, seed=20261219, stop_on_unexpected=True
            )
        self.assertTrue(summary["unexpected_divergences"], msg="missed exists-always-True bug")
        shrunk = summary["unexpected_divergences"][0]["shrunk_program"]
        self.assertLessEqual(len(shrunk), 8, msg=f"shrunk program too long: {shrunk}")

    def test_B_control_ftruncate_ignores_length_caught(self):
        """Control: FakeFds.truncate ignoring length must diverge within 400 programs."""
        with mock.patch.object(fds_mod.FakeFds, "truncate", lambda self, fd, length: None):
            summary = conformance.run_conformance(
                programs=400, seed=20261219, stop_on_unexpected=True
            )
        self.assertTrue(summary["unexpected_divergences"], msg="missed noop ftruncate bug")
        shrunk = summary["unexpected_divergences"][0]["shrunk_program"]
        self.assertLessEqual(len(shrunk), 8, msg=f"shrunk program too long: {shrunk}")

    def test_B_control_scandir_drops_entry_caught(self):
        """Control: os.scandir dropping an entry must diverge within 400 programs."""
        from blackoutpy import patch as patch_mod

        orig_build = patch_mod.build_read_replacements

        def bad_build(vfs, fds, root, orig, map_path):
            repl = orig_build(vfs, fds, root, orig, map_path)
            orig_scandir = repl["os.scandir"]

            def dropping_scandir(path="."):
                with orig_scandir(path) as it:
                    items = list(it)
                if items:
                    items = items[:-1]
                return _DummyScandir(items)

            repl["os.scandir"] = dropping_scandir
            return repl

        class _DummyScandir:
            def __init__(self, items):
                self._it = iter(items)

            def __iter__(self):
                return self

            def __next__(self):
                return next(self._it)

            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def close(self):
                self._it = iter(())

        with mock.patch.object(patch_mod, "build_read_replacements", bad_build):
            summary = conformance.run_conformance(
                programs=400, seed=20261219, stop_on_unexpected=True
            )
        self.assertTrue(summary["unexpected_divergences"], msg="missed scandir-drops-entry bug")
        shrunk = summary["unexpected_divergences"][0]["shrunk_program"]
        self.assertLessEqual(len(shrunk), 8, msg=f"shrunk program too long: {shrunk}")

    def test_C_determinism_out_files_byte_identical(self):
        """Two CLI runs with the same seed must write byte-identical UTF-8 LF JSON files."""
        with tempfile.TemporaryDirectory() as tmp:
            out1 = Path(tmp) / "run1.json"
            out2 = Path(tmp) / "run2.json"
            cmd1 = [
                sys.executable, str(REPO_ROOT / "tools" / "conformance.py"),
                "--programs", "5", "--seed", "12345", "--out", str(out1),
            ]
            cmd2 = [
                sys.executable, str(REPO_ROOT / "tools" / "conformance.py"),
                "--programs", "5", "--seed", "12345", "--out", str(out2),
            ]
            p1 = subprocess.run(cmd1, cwd=str(REPO_ROOT), capture_output=True, check=False)
            p2 = subprocess.run(cmd2, cwd=str(REPO_ROOT), capture_output=True, check=False)
            self.assertEqual(p1.returncode, 0, msg=p1.stdout.decode("utf-8", "replace") + p1.stderr.decode("utf-8", "replace"))
            self.assertEqual(p2.returncode, 0, msg=p2.stdout.decode("utf-8", "replace") + p2.stderr.decode("utf-8", "replace"))
            raw1 = out1.read_bytes()
            raw2 = out2.read_bytes()
            self.assertEqual(raw1, raw2)
            self.assertNotIn(b"\r", raw1)
            data = json.loads(raw1.decode("utf-8"))
            self.assertEqual(data["seed"], 12345)
            self.assertEqual(data["programs"], 5)
            self.assertIn("python_version", data)
            self.assertIsInstance(data["known_divergences"], dict)
            text = raw1.decode("utf-8")
            self.assertNotIn(str(REPO_ROOT), text)
            self.assertNotIn(tmp, text)
            self.assertNotIn("timestamp", text.lower())
            user = os.environ.get("USERNAME") or os.environ.get("USER") or ""
            if len(user) >= 4:
                self.assertNotIn(user, text)

    def test_B_control_rmdir_nonempty_caught(self):
        """Control: Vfs.rmdir ignoring non-empty dir must diverge within 400 programs and shrink <=8."""
        orig_rmdir = vfs_mod.Vfs.rmdir

        def bad_rmdir(self, path):
            parent, name = self._walk_parent(path)
            entry = self._entries.get((parent, name))
            if entry is not None and entry[0] == "dir" and any(d == path for d, _ in self._entries):
                del self._entries[(parent, name)]
                self._calls.append({"call": "rmdir", "path": path})
                return
            return orig_rmdir(self, path)

        with mock.patch.object(vfs_mod.Vfs, "rmdir", bad_rmdir):
            summary = conformance.run_conformance(
                programs=400, seed=20261219, stop_on_unexpected=True
            )
        self.assertTrue(summary["unexpected_divergences"], msg="missed rmdir-nonempty bug")
        shrunk = summary["unexpected_divergences"][0]["shrunk_program"]
        self.assertLessEqual(len(shrunk), 8, msg=f"shrunk program too long: {shrunk}")

    def test_B_control_rename_onto_dir_caught(self):
        """Control: Vfs.rename allowing overwrite of a dir must diverge within 1500 programs and shrink <=8.

        Windows excludes more steps while generating, so the first rename of an existing file onto
        a directory comes later there (program 409 at this seed) than on POSIX.
        """
        orig_rename = vfs_mod.Vfs.rename

        def bad_rename(self, src, dst):
            src_parent, src_name = self._walk_parent(src)
            src_entry = self._entries.get((src_parent, src_name))
            dst_parent, dst_name = self._walk_parent(dst)
            dst_entry = self._entries.get((dst_parent, dst_name))
            if (
                src_entry is not None
                and src_entry[0] == "file"
                and dst_entry is not None
                and dst_entry[0] == "dir"
            ):
                del self._entries[(src_parent, src_name)]
                self._entries[(dst_parent, dst_name)] = src_entry
                self._calls.append({"call": "rename", "src": src, "dst": dst})
                return
            return orig_rename(self, src, dst)

        with mock.patch.object(vfs_mod.Vfs, "rename", bad_rename):
            summary = conformance.run_conformance(
                programs=1500, seed=20261219, stop_on_unexpected=True
            )
        self.assertTrue(summary["unexpected_divergences"], msg="missed rename-onto-dir bug")
        shrunk = summary["unexpected_divergences"][0]["shrunk_program"]
        self.assertLessEqual(len(shrunk), 8, msg=f"shrunk program too long: {shrunk}")

    def test_I_nested_directory_kinds_appear_in_quick_run(self):
        """Nested-directory kinds (walk, isdir, isfile) appear with nonzero counts in 40 programs."""
        summary = conformance.run_conformance(programs=40, seed=20261219)
        self.assertEqual(summary["unexpected_divergences"], [])
        counts = summary["step_counts"]
        for kind in ("walk", "isdir", "isfile"):
            self.assertGreater(counts.get(kind, 0), 0, msg=f"missing {kind} in {counts}")
        self.assertTrue(any("/" in name for name in cp.DIR_NAMES))

    def test_D_known_divergences_still_exist_on_this_platform(self):
        """Verify each listed Windows-only known divergence matches the current host."""
        cases = [
            (
                "win_os_read_zero_on_wronly",
                [
                    {"op": "os_open", "fd": 0, "path": "a", "flags": ["O_WRONLY", "O_CREAT"]},
                    {"op": "os_read", "fd": 0, "n": 0},
                ],
            ),
            (
                "win_os_write_empty_on_rdonly",
                [
                    {"op": "os_open", "fd": 0, "path": "a", "flags": ["O_WRONLY", "O_CREAT"]},
                    {"op": "os_open", "fd": 1, "path": "a", "flags": ["O_RDONLY"]},
                    {"op": "os_write", "fd": 1, "data": {"hex": ""}},
                ],
            ),
            (
                "win_os_fsync_on_rdonly",
                [
                    {"op": "os_open", "fd": 0, "path": "a", "flags": ["O_WRONLY", "O_CREAT"]},
                    {"op": "os_open", "fd": 1, "path": "a", "flags": ["O_RDONLY"]},
                    {"op": "os_fsync", "fd": 1},
                ],
            ),
            (
                "win_os_ftruncate_same_size_on_rdonly",
                [
                    {"op": "os_open", "fd": 0, "path": "a", "flags": ["O_WRONLY", "O_CREAT"]},
                    {"op": "os_open", "fd": 1, "path": "a", "flags": ["O_RDONLY"]},
                    {"op": "os_ftruncate", "fd": 1, "length": 0},
                ],
            ),
            (
                "win_scandir_cached_stat_size",
                [
                    {"op": "open", "slot": 0, "path": "b", "mode": "xb", "buffering": 0},
                    {"op": "truncate", "slot": 0, "size": 128},
                    {"op": "scandir", "path": ""},
                ],
            ),
            (
                "win_rename_file_onto_dir",
                [
                    {"op": "open", "slot": 0, "path": "a", "mode": "xb", "buffering": 0},
                    {"op": "close", "slot": 0},
                    {"op": "rename", "src": "a", "dst": "d"},
                ],
            ),
            (
                "win_replace_file_onto_dir",
                [
                    {"op": "open", "slot": 0, "path": "a", "mode": "xb", "buffering": 0},
                    {"op": "close", "slot": 0},
                    {"op": "replace", "src": "a", "dst": "d"},
                ],
            ),
        ]
        for expected_name, steps in cases:
            _, div = cp.compare_program(steps)
            if os.name == "nt":
                self.assertIsNotNone(div, msg=f"{expected_name} no longer reproduces on Windows")
                self.assertEqual(
                    conformance._match_known(div, steps, os.name),
                    expected_name,
                    msg=f"divergence did not match {expected_name}: {div}",
                )
            else:
                self.assertIsNone(div, msg=f"unexpected POSIX divergence for {expected_name}: {div}")

    def test_E_unbuffered_raw_mode_errors_match_fileio(self):
        """Ensure unbuffered VirtualRaw raises UnsupportedOperation like io.FileIO."""
        programs = [
            [
                {"op": "open", "slot": 0, "path": "a", "mode": "wb", "buffering": 0},
                {"op": "read", "slot": 0, "n": 4},
            ],
            [
                {"op": "open", "slot": 0, "path": "a", "mode": "ab", "buffering": 0},
                {"op": "readline", "slot": 0},
            ],
            [
                {"op": "open", "slot": 0, "path": "a", "mode": "wb", "buffering": 0},
                {"op": "close", "slot": 0},
                {"op": "open", "slot": 1, "path": "a", "mode": "rb", "buffering": 0},
                {"op": "write", "slot": 1, "data": {"hex": "41"}},
            ],
            [
                {"op": "open", "slot": 0, "path": "a", "mode": "wb", "buffering": 0},
                {"op": "close", "slot": 0},
                {"op": "open", "slot": 1, "path": "a", "mode": "rb", "buffering": 0},
                {"op": "truncate", "slot": 1, "size": 0},
            ],
        ]
        for steps in programs:
            _, div = cp.compare_program(steps)
            self.assertIsNone(div, msg=f"unbuffered mode mismatch: {div}")

    def test_J_all_platform_step_kinds_appear_and_removal_control(self):
        """Every step kind conformance can emit on this platform appears; dropping one fails."""
        common_kinds = {
            "close", "exists", "flush", "isdir", "isfile", "listdir", "makedirs", "mkdir",
            "open", "os_close", "os_fsync", "os_ftruncate", "os_lseek", "os_open", "os_read",
            "os_truncate", "os_write", "read", "readline", "rename", "replace", "rmdir",
            "scandir", "seek", "stat_size", "tell", "truncate", "unlink", "walk", "write",
        }
        expected = common_kinds | ({"fsyncdir", "os_pread", "os_pwrite"} if os.name == "posix" else set())

        def _missing(summary):
            present = {kind for kind, count in summary["step_counts"].items() if count > 0}
            return sorted(expected - present)

        summary = conformance.run_conformance(programs=40, seed=20261219)
        self.assertEqual(summary["unexpected_divergences"], [])
        self.assertEqual(_missing(summary), [], msg=f"missing step kinds: {_missing(summary)}")

        # Known-bad control: dropping 'walk' from generated programs is caught naming 'walk'.
        orig_gen = cp.generate_program

        def _no_walk(rng, is_windows=False):
            steps, excluded = orig_gen(rng, is_windows=is_windows)
            return [s for s in steps if s["op"] != "walk"], excluded

        with mock.patch.object(cp, "generate_program", side_effect=_no_walk):
            ctrl = conformance.run_conformance(programs=40, seed=20261219)
        self.assertIn("walk", _missing(ctrl))


if __name__ == "__main__":
    unittest.main()
