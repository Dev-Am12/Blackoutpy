"""Tests for replay, shrink, CLI output order, and descriptor os.path fixes."""

import contextlib
import errno
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

from blackoutpy import barriers, check_saver, cli, determinism, emit, explore, replay, saver, sweep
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
    """Verify each correctness fix."""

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

    def test_8_2_1_emit_test_wording(self):
        """Help, docstrings, and README describe emit-test as standalone using blackoutpy."""
        phrase = "standalone unittest file that uses blackoutpy"
        self.assertIn(phrase, emit.__doc__ or "")
        self.assertNotIn("self-contained", (emit.__doc__ or "").lower())
        help_buf = io.StringIO()
        with contextlib.redirect_stdout(help_buf):
            with self.assertRaises(SystemExit):
                cli.main(["check", "--help"])
        self.assertIn(phrase, " ".join(help_buf.getvalue().split()))
        self.assertNotIn("self-contained", help_buf.getvalue().lower())
        readme = " ".join((Path(__file__).resolve().parent.parent / "README.md").read_text(encoding="utf-8").split())
        self.assertIn("standalone `unittest` file that uses blackoutpy", readme)

    def test_8_2_2_sweep_drops_unused_shutil_rmtree(self):
        """sweep.py has no unused shutil import or dead shutil.rmtree entry."""
        self.assertNotIn("shutil.rmtree", [row[0] for row in sweep._TEMPDIR_REGISTRY_ATTRS])  # noqa: SLF001
        self.assertNotIn("shutil", vars(sweep))

    def test_8_2_3_emitted_loader_cleans_sys_modules_on_error(self):
        """Emitted _load_file_module removes its sys.modules entry when exec_module raises."""
        import importlib.util
        import sys
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "bad_mod.py"
            bad.write_text("raise RuntimeError('import boom')\n", encoding="utf-8", newline="\n")
            out_file = Path(tmp) / "test_emitted.py"
            src = emit.render_emitted_test(
                f"{bad}:save", "load", str(out_file),
                old_val=1, new_val=2, order=None, model="both",
                torn=False, fsync_fail=None, seed=0,
            )
            out_file.write_text(src, encoding="utf-8", newline="\n")
            spec = importlib.util.spec_from_file_location("_bp_emit_check", out_file)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            mod_name = "_blackoutpy_test_cleanup_target"
            sys.modules.pop(mod_name, None)
            with self.assertRaises(RuntimeError):
                mod._load_file_module(mod_name, ("bad_mod.py",))  # noqa: SLF001
            self.assertNotIn(mod_name, sys.modules)

    def test_8_2_4_materialize_and_emit_test_same_path_refused(self):
        """--materialize and --emit-test pointing to the same path exit 2 before running check."""
        with tempfile.TemporaryDirectory() as tmp:
            same = Path(tmp) / "same_target"
            err = io.StringIO()
            with mock.patch.object(cli, "check_saver", side_effect=AssertionError("must not run")):
                with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
                    rc = cli.main([
                        "check", "examples/gallery.py:s5_save", "load",
                        "--old", '{"a": 1}', "--new", '{"a": 2}',
                        "--materialize", str(same), "--emit-test", str(same),
                    ])
            self.assertEqual(rc, 2)
            self.assertIn("same path", err.getvalue())

    def test_8_2_5_emit_nothing_to_write_reaches_out(self):
        """When nothing fails, the emit-test notice appears in both stdout and --out."""
        with tempfile.TemporaryDirectory() as tmp:
            out_report = Path(tmp) / "report.txt"
            emit_path = Path(tmp) / "unused_test.py"
            # A relative path to the saver cannot cross Windows drives, so keep both in tmp.
            saver_file = shutil.copy("examples/gallery.py", Path(tmp) / "gallery.py")
            out_buf = io.StringIO()
            with contextlib.redirect_stdout(out_buf):
                rc = cli.main([
                    "check", f"{saver_file}:s5_save", "load",
                    "--old", '{"a": 1}', "--new", '{"a": 2}',
                    "--emit-test", str(emit_path), "--out", str(out_report),
                ])
            self.assertEqual(rc, 0)
            self.assertFalse(emit_path.exists())
            self.assertIn(emit.NOTHING_TO_WRITE_MSG, out_buf.getvalue())
            self.assertIn(emit.NOTHING_TO_WRITE_MSG, out_report.read_text(encoding="utf-8"))

    def test_exit_calls_in_checked_code_never_look_like_a_pass(self):
        """sys.exit and os._exit in a saver, a loader or at import exit 2 with one message."""
        save = "def save(p, v):\n    open(p, 'w').write(str(v))\n"
        load = "def load(p):\n    return int(open(p).read())\n"
        cases = (
            "import sys\nsys.exit(0)\n",
            "import sys\ndef save(p, v):\n    sys.exit(0)\n" + load,
            "import os\ndef save(p, v):\n    os._exit(0)\n" + load,
            "import sys\n" + save + "def load(p):\n    sys.exit(0)\n",
            "import sys\n" + save + "def load(p):\n    text = open(p).read()\n"
            "    if not text:\n        sys.exit(0)\n    return int(text)\n",
        )
        for source in cases:
            with self.subTest(source=source), tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "exits.py"
                path.write_text(source, encoding="utf-8")
                # A subprocess, because an unrefused os._exit would end this test run.
                done = subprocess.run(
                    [sys.executable, "-m", "blackoutpy", "check", f"{path}:save", "load",
                     "--old", "1", "--new", "2"],
                    capture_output=True, text=True, timeout=60, check=False,
                )
                self.assertEqual(done.returncode, 2, done.stdout + done.stderr)
                self.assertIn("blackoutpy: error:", done.stderr)

    def test_oversized_json_input_is_a_usage_error(self):
        """Too-deep or too-long JSON is reported as bad input, not as an internal error."""
        for raw in ("[" * 100000 + "]" * 100000, "9" * 5000):
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                rc = cli.main(["check", "examples/gallery.py:s1_save", "load",
                               "--old", raw, "--new", "2"])
            self.assertEqual(rc, 2)
            self.assertIn("invalid JSON for --old", err.getvalue())
            self.assertNotIn("internal error", err.getvalue())
            self.assertNotIn("workload raised", err.getvalue())

    def test_deep_json_rejected_before_decoder_even_if_parser_accepts_it(self):
        """Simulate a parser that accepts deep JSON and confirm rejection before json.loads."""
        deep_obj = 0
        for _ in range(1000):
            deep_obj = [deep_obj]
        raw = "[" * 1000 + "]" * 1000
        err = io.StringIO()
        real_loads = json.loads

        def accepting_loads(text, *args, **kwargs):
            if text == raw:
                return deep_obj
            return real_loads(text, *args, **kwargs)

        with mock.patch.object(json, "loads", side_effect=accepting_loads) as mock_loads:
            with mock.patch.object(cli, "check_saver", side_effect=AssertionError("must not run")) as mock_check:
                with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
                    rc = cli.main([
                        "check", "examples/gallery.py:s1_save", "load",
                        "--old", raw, "--new", "2",
                    ])
        self.assertEqual(rc, 2)
        self.assertNotIn(mock.call(raw), mock_loads.call_args_list)
        mock_check.assert_not_called()
        self.assertIn("invalid JSON for --old", err.getvalue())
        self.assertNotIn("internal error", err.getvalue())
        self.assertNotIn("workload raised", err.getvalue())

    def test_json_nesting_boundaries_and_string_escapes(self):
        """Accept nesting at MAX_JSON_NESTING, reject above it, and ignore string braces/escapes."""
        from blackoutpy.json_input import MAX_JSON_NESTING, check_json_nesting, parse_json_text

        at_limit_arr = "[" * MAX_JSON_NESTING + "1" + "]" * MAX_JSON_NESTING
        over_limit_arr = "[" * (MAX_JSON_NESTING + 1) + "1" + "]" * (MAX_JSON_NESTING + 1)
        check_json_nesting(at_limit_arr)
        with self.assertRaises(ValueError):
            check_json_nesting(over_limit_arr)

        pairs = MAX_JSON_NESTING // 2
        mixed_ok = '{"a":[' * pairs + "0" + "]}" * pairs
        if MAX_JSON_NESTING % 2:
            mixed_ok = "[" + mixed_ok + "]"
        check_json_nesting(mixed_ok)
        with self.assertRaises(ValueError):
            check_json_nesting("[" + mixed_ok + "]")

        string_braces = '{"k": "' + "{[" * 200 + "]}" * 200 + '"}'
        self.assertEqual(len(parse_json_text(string_braces, error_prefix="invalid JSON")["k"]), 800)

        escaped_quote_ok = '{"k": "a\\\\\\"b' + "{" * 200 + "}" * 200 + '"}'
        self.assertIn("a", parse_json_text(escaped_quote_ok, error_prefix="invalid JSON")["k"])

        escaped_backslash_ok = '["\\\\\\\\"' + "," + "[" * (MAX_JSON_NESTING - 1) + "]" * (MAX_JSON_NESTING - 1) + "]"
        check_json_nesting(escaped_backslash_ok)
        escaped_backslash_over = '["\\\\\\\\"' + "," + "[" * MAX_JSON_NESTING + "]" * MAX_JSON_NESTING + "]"
        with self.assertRaises(ValueError):
            check_json_nesting(escaped_backslash_over)

        shallow_long = json.dumps({"payload": "x" * 2000})
        self.assertEqual(len(parse_json_text(shallow_long, error_prefix="invalid JSON")["payload"]), 2000)

    def test_json_nesting_checked_for_all_cli_flags(self):
        """--old, --new, --old-file, and --new-file all reject deep JSON before json.loads."""
        raw = "[" * 129 + "]" * 129
        deep_obj = 0
        for _ in range(129):
            deep_obj = [deep_obj]
        real_loads = json.loads

        def accepting_loads(text, *args, **kwargs):
            if text == raw:
                return deep_obj
            return real_loads(text, *args, **kwargs)

        with tempfile.TemporaryDirectory() as tmp:
            deep_file = Path(tmp) / "deep.json"
            deep_file.write_text(raw, encoding="utf-8")
            cases = (
                (["--old", raw, "--new", "2"], "invalid JSON for --old"),
                (["--old", "1", "--new", raw], "invalid JSON for --new"),
                (["--old-file", str(deep_file), "--new", "2"], "invalid JSON in --old-file"),
                (["--old", "1", "--new-file", str(deep_file)], "invalid JSON in --new-file"),
            )
            for flags, expected_prefix in cases:
                with self.subTest(expected=expected_prefix):
                    err = io.StringIO()
                    with mock.patch.object(json, "loads", side_effect=accepting_loads) as mock_loads:
                        with mock.patch.object(
                            cli, "check_saver", side_effect=AssertionError("must not run")
                        ) as mock_check:
                            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
                                rc = cli.main(["check", "examples/gallery.py:s1_save", "load", *flags])
                    self.assertEqual(rc, 2)
                    self.assertNotIn(mock.call(raw), mock_loads.call_args_list)
                    mock_check.assert_not_called()
                    self.assertIn(expected_prefix, err.getvalue())
                    self.assertNotIn("internal error", err.getvalue())
                    self.assertNotIn("workload raised", err.getvalue())

    def test_8_2_6_barrier_report_early_and_normal_keys_match(self):
        """barrier_report returns identical dict keys on early UNSAFE return and normal return."""
        run_s1 = run_recorded(
            lambda r: (gallery.s1_save(os.path.join(r, "data", "state.json"), {"a": 2}), ack("new")),
            dirs=("data",), files={"data/state.json": b'{"a": 1}'},
        )
        run_s5 = run_recorded(
            lambda r: (gallery.s5_save(os.path.join(r, "data", "state.json"), {"a": 2}), ack("new")),
            dirs=("data",), files={"data/state.json": b'{"a": 1}'},
        )
        props = {
            "ATOMICITY": saver._make_atomicity_check(gallery.load, {"a": 1}, {"a": 2}),  # noqa: SLF001
            "DURABILITY": saver._make_durability_check(gallery.load, {"a": 2}),  # noqa: SLF001
        }
        early = barriers.barrier_report(run_s1, props)
        normal = barriers.barrier_report(run_s5, props)
        self.assertEqual(set(early.keys()), set(normal.keys()))

    def test_8_2_7_determinism_sleep_nan_raises_value_error(self):
        """determinism's patched time.sleep(nan) matches live time.sleep(nan) ValueError."""
        with self.assertRaises(ValueError) as live_ctx:
            time.sleep(float("nan"))
        det = determinism.install(seed=0)
        try:
            with self.assertRaises(ValueError) as shimmed_ctx:
                time.sleep(float("nan"))
        finally:
            determinism.restore(det)
        self.assertEqual(str(shimmed_ctx.exception), str(live_ctx.exception))

    def test_8_2_8_setup_file_regular_only_and_api_size_caps(self):
        """--setup-file rejects directories; Python API setup_files enforces Vfs size caps."""
        with tempfile.TemporaryDirectory() as tmp:
            err = io.StringIO()
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
                rc = cli.main([
                    "check", "examples/gallery.py:s1_save", "load",
                    "--old", '{"a": 1}', "--new", '{"a": 2}',
                    "--setup-file", f"dir.json={tmp}",
                ])
            self.assertEqual(rc, 2)
            self.assertIn("not a regular file", err.getvalue())

        with mock.patch.object(saver, "MAX_FILE_SIZE", 5):
            with self.assertRaises(UsageError) as ctx:
                saver.normalize_setup_files({"big.bin": b"123456"})
            self.assertIn("maximum file size", str(ctx.exception))

        with mock.patch.object(saver, "MAX_FILE_SIZE", 100), mock.patch.object(
            saver, "MAX_TOTAL_WRITTEN", 8
        ):
            with self.assertRaises(UsageError) as ctx2:
                saver.normalize_setup_files({"a.bin": b"12345", "b.bin": b"12345"})
            self.assertIn("total size", str(ctx2.exception))


if __name__ == "__main__":
    unittest.main()
