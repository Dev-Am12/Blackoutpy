"""Regression tests for exit code 3, replay token bounds, file reads, seed, emit, CLI, and abbrev."""

import base64
import contextlib
import errno
import io
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from blackoutpy import cli, emit, explore, json_input
from blackoutpy.replay import MAX_REPLAY_TOKEN_LENGTH, decode_replay_token
from blackoutpy.enumerate import PropertyVerdict
from blackoutpy.errors import UsageError
from blackoutpy.json_input import MAX_JSON_NESTING
from blackoutpy.vfs import MAX_FILE_SIZE


REPO_ROOT = Path(__file__).resolve().parent.parent
GALLERY = str(Path("examples") / "gallery.py")


def _encode_raw_token(raw_bytes):
    return "bp1." + base64.urlsafe_b64encode(raw_bytes).rstrip(b"=").decode("ascii")


class FinalHardeningTests(unittest.TestCase):
    """Verify inconclusive exit code 3 and CLI/input hardening edge cases."""

    def test_p0_sampled_no_failure_returns_exit_code_3(self):
        """Sampled search with no failure returns exit code 3 via explore, CLI, and --json."""
        from blackoutpy import verdicts

        p_strict_ok = PropertyVerdict("PASS-exhaustive", "SAFE under strict", "strict", False, True, 2, 2, ())
        p_relaxed_sampled = PropertyVerdict(
            "PASS-sampled", "NO FAILURE FOUND in 4 sampled worlds (not a proof)",
            "relaxed", False, False, 4, 20000, ((1, 4, 20000),),
        )
        p_strict_fail = PropertyVerdict("FAIL", "UNSAFE under strict", "strict", False, True, 2, 4, ())
        p_relaxed_fail = PropertyVerdict("FAIL", "UNSAFE under relaxed", "relaxed", False, True, 2, 4, ())

        rec_safe = verdicts.combine(p_strict_ok, PropertyVerdict("PASS-exhaustive", "SAFE under relaxed", "relaxed", False, True, 2, 2, ()))
        rec_sampled = verdicts.combine(p_strict_ok, p_relaxed_sampled)
        rec_unsafe = verdicts.combine(p_strict_fail, p_relaxed_fail)
        rec_depends = verdicts.combine(p_strict_ok, p_relaxed_fail)
        rec_sampled_fail = verdicts.combine(
            PropertyVerdict("PASS-sampled", "NO FAILURE FOUND in 4 sampled worlds (not a proof)", "strict", False, False, 4, 20000, ((1, 4, 20000),)),
            p_relaxed_fail,
        )

        self.assertEqual(verdicts.exit_code_for_verdicts({"A": rec_safe}), 0)
        self.assertEqual(verdicts.exit_code_for_verdicts({"A": rec_sampled}), 3)
        self.assertEqual(verdicts.exit_code_for_verdicts({"A": rec_unsafe}), 1)
        self.assertEqual(verdicts.exit_code_for_verdicts({"A": rec_depends}), 1)
        self.assertEqual(verdicts.exit_code_for_verdicts({"A": rec_sampled_fail}), 1)
        self.assertEqual(verdicts.exit_code_for_verdicts({"A": rec_sampled, "D": rec_unsafe}), 1)

        def many_writes(root):
            path = os.path.join(root, "big")
            with open(path, "r+b", buffering=0) as fh:
                for _ in range(16):
                    fh.seek(0)
                    fh.write(b"X")

        res = explore(
            many_writes,
            lambda _root, _acked: True,
            setup={"dirs": [], "files": {"big": b"0" * 16}},
            model="relaxed",
            max_states=64,
        )
        self.assertEqual(res.exit_code, 3)

    def test_p0_cli_json_reports_exit_code_3_for_sampled_non_failure(self):
        """CLI check --json emits exit_code 3 when a check is sampled with no failure."""
        from blackoutpy import saver, verdicts
        from blackoutpy.explore import ExploreResult
        from blackoutpy.session import RecordedRun
        from blackoutpy.vfs import Vfs

        sampled_rec = verdicts.VerdictRecord(
            text="NO FAILURE FOUND in 10 sampled worlds (not a proof)",
            status="NO FAILURE FOUND",
            exhaustive=False,
            sampled_crash_points=(("relaxed", 1, 10, 50000),),
            total_worlds_checked=10,
            total_world_count=50000,
        )
        fake_run = RecordedRun(oplog={"setup": {"dirs": [], "files": {}}, "calls": []}, root="Z:\\__blackoutpy__\\root", vfs=Vfs(), calls=[])
        from blackoutpy.model import load_oplog
        fake_result = ExploreResult(
            recorded=fake_run, log=load_oplog(fake_run.oplog), observes=(), model="both",
            torn=False, seed=0, max_states=10,
            verdicts={"ATOMICITY": sampled_rec, "DURABILITY": sampled_rec},
            violation_messages={}, sampled_info=sampled_rec.sampled_crash_points,
            exit_code=3, expanded_observes=(),
        )
        out_buf = io.StringIO()
        with mock.patch.object(saver, "explore_properties", return_value=fake_result):
            with contextlib.redirect_stdout(out_buf):
                rc = cli.main(["check", f"{GALLERY}:s5_save", "load", "--old", "1", "--new", "2", "--json"])
        self.assertEqual(rc, 3)
        payload = json.loads(out_buf.getvalue())
        self.assertEqual(payload["exit_code"], 3)

    def test_p1_replay_token_bounds_and_json_hardening(self):
        """decode_replay_token rejects oversized, deep, malformed-UTF8, bad-base64, and huge-int tokens."""
        oversized = "bp1." + ("A" * (MAX_REPLAY_TOKEN_LENGTH + 1))
        with mock.patch.object(json, "loads", side_effect=AssertionError("must not decode")):
            with self.assertRaises(UsageError) as ctx:
                decode_replay_token(oversized)
        self.assertIn("replay token is damaged", str(ctx.exception))

        deep_raw = ("[" * (MAX_JSON_NESTING + 1) + "]" * (MAX_JSON_NESTING + 1)).encode("utf-8")
        deep_tok = _encode_raw_token(deep_raw)
        with mock.patch.object(json, "loads", side_effect=AssertionError("must not decode")):
            with self.assertRaises(UsageError) as ctx_deep:
                decode_replay_token(deep_tok)
        self.assertIn("replay token is damaged", str(ctx_deep.exception))

        bad_utf8_tok = _encode_raw_token(b"\xff\xfe")
        with self.assertRaises(UsageError) as ctx_utf8:
            decode_replay_token(bad_utf8_tok)
        self.assertIn("replay token is damaged", str(ctx_utf8.exception))

        huge_int_tok = _encode_raw_token(('{"v":1,"k":' + "9" * 5000 + '}').encode("utf-8"))
        with self.assertRaises(UsageError) as ctx_int:
            decode_replay_token(huge_int_tok)
        self.assertIn("replay token is damaged", str(ctx_int.exception))

        with self.assertRaises(UsageError) as ctx_b64:
            decode_replay_token("bp1.%%%")
        self.assertIn("replay token is damaged", str(ctx_b64.exception))

        valid_payload = json.dumps({
            "v": 1, "k": 1, "log": "0" * 16, "model": "strict",
            "seed": 0, "torn": False, "world": [0],
        }, separators=(",", ":"), sort_keys=True).encode("utf-8")
        decoded = decode_replay_token(_encode_raw_token(valid_payload))
        self.assertEqual(decoded["model"], "strict")

    def test_p1_bounded_old_new_file_reads(self):
        """--old-file and --new-file enforce regular file, MAX_FILE_SIZE, bounded read, and UTF-8."""
        with tempfile.TemporaryDirectory() as tmp:
            good = Path(tmp) / "good.json"
            good.write_text('{"a": 1}', encoding="utf-8")
            bad_utf8 = Path(tmp) / "bad.json"
            bad_utf8.write_bytes(b"\xff\xfe")
            subdir = Path(tmp) / "dir"
            subdir.mkdir()

            self.assertEqual(cli._load_json_value(None, str(good), "--old", "--old-file"), {"a": 1})  # noqa: SLF001

            with self.assertRaises(UsageError) as ctx_dir:
                cli._load_json_value(None, str(subdir), "--old", "--old-file")  # noqa: SLF001
            self.assertIn("not a regular file", str(ctx_dir.exception))

            with self.assertRaises(UsageError) as ctx_utf8:
                cli._load_json_value(None, str(bad_utf8), "--new", "--new-file")  # noqa: SLF001
            self.assertIn("could not decode --new-file", str(ctx_utf8.exception))

            with mock.patch.object(json_input, "MAX_FILE_SIZE", 5):
                with self.assertRaises(UsageError) as ctx_size:
                    cli._load_json_value(None, str(good), "--old", "--old-file")  # noqa: SLF001
                self.assertIn("exceeds maximum file size", str(ctx_size.exception))

            fake_stat = os.stat_result((stat.S_IFREG | 0o644, 0, 0, 1, 0, 0, 2, 0, 0, 0))
            with mock.patch.object(json_input, "MAX_FILE_SIZE", 5), mock.patch.object(os, "stat", return_value=fake_stat), mock.patch.object(os, "fstat", return_value=fake_stat):
                with self.assertRaises(UsageError) as ctx_grow:
                    cli._load_json_value(None, str(good), "--old", "--old-file")  # noqa: SLF001
                self.assertIn("exceeds maximum file size", str(ctx_grow.exception))

    def test_p1_seed_validation_and_bounds(self):
        """--seed accepts 0..2**64-1 and rejects negative, non-numeric, and oversized strings."""
        parser = cli.build_parser()
        max_u64 = (1 << 64) - 1
        self.assertEqual(
            parser.parse_args(["check", f"{GALLERY}:s5_save", "load", "--old", "1", "--new", "2", "--seed", "0"]).seed,
            0,
        )
        self.assertEqual(
            parser.parse_args(["check", f"{GALLERY}:s5_save", "load", "--old", "1", "--new", "2", "--seed", str(max_u64)]).seed,
            max_u64,
        )
        for bad in ("-1", str(max_u64 + 1), "9" * 5000, "abc", "\u00b2"):
            with self.subTest(seed=bad[:16]):
                err = io.StringIO()
                with contextlib.redirect_stderr(err):
                    rc = cli.main(["check", f"{GALLERY}:s5_save", "load", "--old", "1", "--new", "2", "--seed", bad])
                self.assertEqual(rc, 2)
                self.assertIn("--seed", err.getvalue())
                self.assertNotIn("internal error", err.getvalue())

    def test_p1_emit_test_exclusive_creation(self):
        """write_emitted_test opens with 'x' and refuses to overwrite even without prior lexists."""
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "existing_test.py"
            target.write_text("# sentinel\n", encoding="utf-8", newline="\n")
            with self.assertRaises(UsageError) as ctx:
                emit.write_emitted_test(str(target), "# overwrite\n")
            self.assertIn("already exists", str(ctx.exception))
            self.assertEqual(target.read_text(encoding="utf-8"), "# sentinel\n")

            # Simulate TOCTOU race where file appears after validate_emit_path passes.
            with mock.patch.object(os.path, "lexists", return_value=False):
                with self.assertRaises(UsageError) as ctx_race:
                    emit.write_emitted_test(str(target), "# overwrite\n")
            self.assertIn("already exists", str(ctx_race.exception))
            self.assertEqual(target.read_text(encoding="utf-8"), "# sentinel\n")

    def test_p2_json_stdout_errors_and_emit_notice_on_stderr(self):
        """BrokenPipe/ENOSPC on JSON output fail cleanly; --emit-test --json notifies on stderr."""
        with tempfile.TemporaryDirectory(dir=str(Path(GALLERY).resolve().parents[1])) as tmp:
            emit_path = Path(tmp) / "unused_test.py"
            out_buf = io.StringIO()
            err_buf = io.StringIO()
            with contextlib.redirect_stdout(out_buf), contextlib.redirect_stderr(err_buf):
                rc = cli.main([
                    "check", f"{GALLERY}:s5_save", "load",
                    "--old", '{"a": 1}', "--new", '{"a": 2}',
                    "--emit-test", str(emit_path), "--json",
                ])
            self.assertEqual(rc, 0, msg=err_buf.getvalue())
            payload = json.loads(out_buf.getvalue())
            self.assertEqual(payload["exit_code"], 0)
            self.assertIn(emit.NOTHING_TO_WRITE_MSG, err_buf.getvalue())

        # BrokenPipeError while writing error JSON does not leak a traceback.
        err_buf = io.StringIO()
        with mock.patch.object(cli, "_write_json_stdout", side_effect=BrokenPipeError("closed")):
            with contextlib.redirect_stderr(err_buf):
                rc = cli.main(["check", f"{GALLERY}:s5_save", "load", "--old", "1", "--new", "1", "--json"])
        self.assertEqual(rc, 2)
        self.assertNotIn("internal error", err_buf.getvalue())

        # Non-pipe OSError (ENOSPC) on report stdout produces a clean error (exit 2), not traceback.
        err_buf = io.StringIO()
        with mock.patch.object(cli, "_write_json_stdout", side_effect=OSError(errno.ENOSPC, "No space left")):
            with contextlib.redirect_stderr(err_buf):
                rc = cli.main(["check", f"{GALLERY}:s5_save", "load", "--old", "1", "--new", "2", "--json"])
        self.assertEqual(rc, 2)
        self.assertIn("could not write output", err_buf.getvalue())
        self.assertNotIn("internal error", err_buf.getvalue())

    def test_p0_final_stdout_flush_enospc_and_broken_pipe(self):
        """Final stdout flush ENOSPC exits 2 once with no internal error; BrokenPipe exits 0 quietly."""
        class _FailFlushStdout(io.StringIO):
            def __init__(self, exc):
                super().__init__()
                self._exc = exc

            def flush(self):
                raise self._exc

        enospc_err = io.StringIO()
        out_enospc = _FailFlushStdout(OSError(errno.ENOSPC, "No space left on device"))
        with contextlib.redirect_stdout(out_enospc), contextlib.redirect_stderr(enospc_err):
            rc = cli.main(["demo"])
        self.assertEqual(rc, 2, msg=enospc_err.getvalue())
        self.assertEqual(enospc_err.getvalue().count("could not write output"), 1, msg=enospc_err.getvalue())
        self.assertNotIn("internal error", enospc_err.getvalue())

        pipe_err = io.StringIO()
        out_pipe = _FailFlushStdout(BrokenPipeError("broken pipe"))
        with contextlib.redirect_stdout(out_pipe), contextlib.redirect_stderr(pipe_err):
            rc = cli.main(["demo"])
        self.assertEqual(rc, 0, msg=pipe_err.getvalue())
        self.assertEqual(pipe_err.getvalue(), "")

        # Ensure report stdout ENOSPC does not emit a duplicate error on a second flush.
        dup_err = io.StringIO()
        out_dup = _FailFlushStdout(OSError(errno.ENOSPC, "No space left on device"))
        with contextlib.redirect_stdout(out_dup), contextlib.redirect_stderr(dup_err):
            rc = cli.main(["check", f"{GALLERY}:s5_save", "load", "--old", "1", "--new", "2"])
        self.assertEqual(rc, 2, msg=dup_err.getvalue())
        self.assertEqual(dup_err.getvalue().count("could not write output"), 1, msg=dup_err.getvalue())
        self.assertNotIn("internal error", dup_err.getvalue())

        # Non-stdout OSError inside demo/corpus must not be mislabelled as an output error.
        def _failing_demo():
            raise OSError("simulated gallery/read failure")

        non_out_err = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(non_out_err):
            rc = cli.main(["demo"], _demo_runner=_failing_demo)
        self.assertEqual(rc, 2, msg=non_out_err.getvalue())
        self.assertNotIn("could not write output", non_out_err.getvalue())
        self.assertIn("internal error: OSError: simulated gallery/read failure", non_out_err.getvalue())

        corpus_err = io.StringIO()
        with mock.patch.object(Path, "read_text", side_effect=OSError("simulated golden read failure")):
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(corpus_err):
                rc = cli.main(["corpus"])
        self.assertEqual(rc, 2, msg=corpus_err.getvalue())
        self.assertNotIn("could not write output", corpus_err.getvalue())
        self.assertIn("internal error: OSError: simulated golden read failure", corpus_err.getvalue())

        # Actual stdout.write ENOSPC and BrokenPipeError during demo still behave cleanly.
        class _FailWriteStdout(io.StringIO):
            def __init__(self, exc):
                super().__init__()
                self._exc = exc

            def write(self, _text):
                raise self._exc

        w_enospc_err = io.StringIO()
        with contextlib.redirect_stdout(_FailWriteStdout(OSError(errno.ENOSPC, "No space left on device"))), \
                contextlib.redirect_stderr(w_enospc_err):
            rc = cli.main(["demo"])
        self.assertEqual(rc, 2, msg=w_enospc_err.getvalue())
        self.assertEqual(w_enospc_err.getvalue().count("could not write output"), 1, msg=w_enospc_err.getvalue())
        self.assertNotIn("internal error", w_enospc_err.getvalue())

        w_pipe_err = io.StringIO()
        with contextlib.redirect_stdout(_FailWriteStdout(BrokenPipeError("broken pipe"))), \
                contextlib.redirect_stderr(w_pipe_err):
            rc = cli.main(["demo"])
        self.assertEqual(rc, 0, msg=w_pipe_err.getvalue())
        self.assertEqual(w_pipe_err.getvalue(), "")

    def test_p0_posix_dev_full_stdout(self):
        """POSIX /dev/full in text and JSON mode exits 2 once with no internal error or exit 120."""
        if not os.path.exists("/dev/full"):
            self.skipTest("POSIX-only: /dev/full is not available on this host")
        for args in (
            ["demo"],
            ["check", f"{GALLERY}:s5_save", "load", "--old", "1", "--new", "2", "--json"],
        ):
            with self.subTest(args=args), open("/dev/full", "wb") as dev_full:
                proc = subprocess.run(
                    [sys.executable, "-m", "blackoutpy", *args],
                    cwd=str(REPO_ROOT),
                    stdout=dev_full,
                    stderr=subprocess.PIPE,
                    text=True,
                    check=False,
                )
            self.assertEqual(proc.returncode, 2, msg=proc.stderr)
            self.assertEqual(proc.stderr.count("could not write output"), 1, msg=proc.stderr)
            self.assertNotIn("internal error", proc.stderr)
            self.assertNotIn("Exception ignored", proc.stderr)

    def test_p0_cross_drive_emit_test_still_refused(self):
        """Genuinely unrelatable cross-drive saver/--emit-test paths remain refused with exit 2."""
        err_buf = io.StringIO()
        with mock.patch.object(os.path, "relpath", side_effect=ValueError("Paths don't have the same drive")):
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err_buf):
                rc = cli.main([
                    "check", f"{GALLERY}:s5_save", "load",
                    "--old", '{"a": 1}', "--new", '{"a": 2}',
                    "--emit-test", "unused_test.py",
                ])
        self.assertEqual(rc, 2)
        self.assertIn("cannot compute relative path", err_buf.getvalue())

    def test_p1_replay_token_strict_base64url(self):
        """decode_replay_token rejects trailing/embedded non-Base64URL chars and bad padding."""
        payload = json.dumps({
            "v": 1, "k": 1, "log": "0" * 16, "model": "strict",
            "seed": 0, "torn": False, "world": [0],
        }, separators=(",", ":"), sort_keys=True).encode("utf-8")
        padded_b64 = base64.urlsafe_b64encode(payload).decode("ascii")
        unpadded_b64 = padded_b64.rstrip("=")

        # Unpadded (current encoder) and properly padded legacy tokens both decode.
        self.assertEqual(decode_replay_token("bp1." + unpadded_b64)["model"], "strict")
        self.assertEqual(decode_replay_token("bp1." + padded_b64)["model"], "strict")

        bad_tokens = (
            ("trailing_junk", "bp1." + unpadded_b64 + "!!!"),
            ("embedded_bang", "bp1." + unpadded_b64[:4] + "!" + unpadded_b64[4:]),
            ("embedded_space", "bp1." + unpadded_b64[:4] + " " + unpadded_b64[4:]),
            ("extra_padding", "bp1." + unpadded_b64 + "==="),
            ("mid_padding", "bp1." + unpadded_b64[:4] + "=" + unpadded_b64[4:]),
        )
        if padded_b64.endswith("=="):
            bad_tokens += (("short_padding", "bp1." + unpadded_b64 + "="),)
        for name, bad in bad_tokens:
            with self.subTest(case=name):
                with self.assertRaises(UsageError) as ctx:
                    decode_replay_token(bad)
                self.assertIn("invalid base64", str(ctx.exception))

    def test_p2_allow_abbrev_disabled(self):
        """Abbreviated CLI flags are rejected with exit 2 while full options still work."""
        for argv in (
            ["check", f"{GALLERY}:s5_save", "load", "--old", "1", "--new", "2", "--mod", "strict"],
            ["check", f"{GALLERY}:s5_save", "load", "--old", "1", "--new", "2", "--time", "5"],
            ["replay", "bp1.x", f"{GALLERY}:s5_save", "load", "--old", "1", "--new", "2", "--ord", "path,value"],
        ):
            with self.subTest(argv=argv):
                err = io.StringIO()
                with contextlib.redirect_stderr(err):
                    rc = cli.main(argv)
                self.assertEqual(rc, 2)
                self.assertIn("unrecognized arguments", err.getvalue())

        parser = cli.build_parser()
        ns = parser.parse_args(["check", f"{GALLERY}:s5_save", "load", "--old", "1", "--new", "2", "--model", "strict"])
        self.assertEqual(ns.model, "strict")


if __name__ == "__main__":
    unittest.main()
