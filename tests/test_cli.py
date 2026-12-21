"""Subprocess and direct CLI tests for `python -m blackoutpy` (check, demo, corpus)."""

import contextlib
import copy
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest


REPO_ROOT = Path(__file__).resolve().parent.parent
GOLDEN_PATH = REPO_ROOT / "tests" / "golden_verdicts.json"


def _run_cli(*args, env_extra=None):
    """Run `python -m blackoutpy ...` from the repository root and return CompletedProcess."""
    env = dict(os.environ)
    if env_extra:
        env.update(env_extra)
    return subprocess.run(
        [sys.executable, "-m", "blackoutpy", *args],
        cwd=str(REPO_ROOT),
        capture_output=True,
        env=env,
        check=False,
    )


def _decode(data):
    return data.decode("utf-8", errors="replace").replace("\r\n", "\n")


class CliTests(unittest.TestCase):
    """Verify demo, corpus, check, error handling, help text, and cp1252 safety."""

    def test_A_demo_output_and_speed(self):
        """Ensure demo exits 0, shows all 5 golden rows, S1 timeline, hint line, under 20s."""
        start = time.monotonic()
        proc = _run_cli("demo")
        elapsed = time.monotonic() - start
        stdout = _decode(proc.stdout)
        stderr = _decode(proc.stderr)
        self.assertEqual(proc.returncode, 0, msg=stderr)
        self.assertLess(elapsed, 20.0, msg=f"demo took {elapsed:.2f}s")
        self.assertIn(
            "Blackoutpy demo: five ways to save a settings file, power cut at every moment",
            stdout,
        )
        data = json.loads(GOLDEN_PATH.read_text(encoding="utf-8"))
        for sid in ("S1", "S2", "S3", "S4", "S5"):
            entry = next(s for s in data["savers"] if s["id"] == sid)
            a_v = entry["expected"]["atomicity"]["verdict"]
            d_v = entry["expected"]["durability"]["verdict"]
            row = next((ln for ln in stdout.splitlines() if ln.strip().startswith(f"{sid} ")), "")
            self.assertIn(a_v, row, msg=f"missing {a_v} in {row!r}")
            self.assertIn(d_v, row, msg=f"missing {d_v} in {row!r}")
        self.assertIn("POWER CUT HERE", stdout)
        self.assertIn(
            "Run it on your own save function: python -m blackoutpy check "
            "yourfile.py:save yourfile.py:load --old <json> --new <json>",
            stdout,
        )

    def test_B_corpus_matches_golden_and_mismatch_control(self):
        """Ensure corpus exits 0 on golden file and exits 1 with MISMATCH on altered copy."""
        proc = _run_cli("corpus")
        stdout = _decode(proc.stdout)
        self.assertEqual(proc.returncode, 0, msg=_decode(proc.stderr))
        self.assertIn("corpus: 9 of 9 match the golden verdicts", stdout)

        from blackoutpy import cli

        altered = copy.deepcopy(json.loads(GOLDEN_PATH.read_text(encoding="utf-8")))
        s3 = next(s for s in altered["savers"] if s["id"] == "S3")
        s3["expected"]["atomicity"]["verdict"] = "SAFE"
        with tempfile.TemporaryDirectory() as tmp:
            bad_golden = Path(tmp) / "golden.json"
            bad_golden.write_text(json.dumps(altered), encoding="utf-8", newline="\n")
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = cli.main(["corpus"], golden_path=bad_golden)
            self.assertEqual(rc, 1)
            self.assertIn("MISMATCH", buf.getvalue())

            missing_golden = Path(tmp) / "missing.json"
            err_buf = io.StringIO()
            with contextlib.redirect_stderr(err_buf):
                rc_miss = cli.main(["corpus"], golden_path=missing_golden)
            self.assertEqual(rc_miss, 2)
            self.assertTrue(err_buf.getvalue().startswith("blackoutpy: error: "))

    def test_C_check_subcommand_models_torn_order_and_out(self):
        """Ensure check handles S1/S5, --model, --torn, --order, and --out (UTF-8, LF)."""
        gallery_path = str(Path("examples") / "gallery.py")
        old_j = '{"k": 1}'
        new_j = '{"k": 2}'

        p_s1 = _run_cli("check", f"{gallery_path}:s1_save", "load", "--old", old_j, "--new", new_j)
        s1_out = _decode(p_s1.stdout)
        self.assertEqual(p_s1.returncode, 1, msg=_decode(p_s1.stderr))
        self.assertIn("ATOMICITY   UNSAFE", s1_out)
        self.assertIn("DURABILITY  UNSAFE", s1_out)

        p_s5 = _run_cli("check", f"{gallery_path}:s5_save", "load", "--old", old_j, "--new", new_j)
        s5_out = _decode(p_s5.stdout)
        self.assertEqual(p_s5.returncode, 0, msg=_decode(p_s5.stderr))
        self.assertIn("ATOMICITY   SAFE", s5_out)
        self.assertIn("DURABILITY  SAFE", s5_out)

        p_strict = _run_cli(
            "check", f"{gallery_path}:s3_save", "load",
            "--old", old_j, "--new", new_j, "--model", "strict",
        )
        strict_out = _decode(p_strict.stdout)
        # Per tests/golden_verdicts.json, S3 strict is ATOMICITY SAFE but DURABILITY UNSAFE,
        # so the CLI must exit 1 because a failing durability world was found.
        self.assertEqual(p_strict.returncode, 1, msg=_decode(p_strict.stderr))
        self.assertIn("ATOMICITY   SAFE under strict", strict_out)
        self.assertIn("DURABILITY  UNSAFE under strict", strict_out)

        p_relaxed = _run_cli(
            "check", f"{gallery_path}:s3_save", "load",
            "--old", old_j, "--new", new_j, "--model", "relaxed",
        )
        self.assertEqual(p_relaxed.returncode, 1)

        with tempfile.TemporaryDirectory() as tmp:
            swapped = Path(tmp) / "swapped.py"
            swapped.write_text(
                "import json\n"
                "def save_it(a, b):\n"
                "    with open(b, 'wb') as f:\n"
                "        f.write(json.dumps(a).encode('utf-8'))\n"
                "def load_it(p):\n"
                "    with open(p, 'rb') as f:\n"
                "        return json.loads(f.read().decode('utf-8'))\n",
                encoding="utf-8",
                newline="\n",
            )
            out_file = Path(tmp) / "report.txt"
            p_sw = _run_cli(
                "check", f"{swapped}:save_it", "load_it",
                "--old", old_j, "--new", new_j,
                "--order", "value,path", "--torn", "--out", str(out_file),
            )
            self.assertEqual(p_sw.returncode, 1, msg=_decode(p_sw.stderr))
            out_bytes = out_file.read_bytes()
            self.assertNotIn(b"\r", out_bytes)
            out_text = out_bytes.decode("utf-8")
            self.assertIn("torn writes: on", out_text)
            self.assertEqual(out_text, _decode(p_sw.stdout))

    def test_D_errors_exit_2_without_tracebacks_and_debug_reraises(self):
        """Ensure every CLI error exits 2 cleanly and BLACKOUTPY_DEBUG=1 re-raises internal errors."""
        with tempfile.TemporaryDirectory() as tmp:
            # File not found.
            p_nf = _run_cli(
                "check", str(Path(tmp) / "nope.py") + ":save", "load",
                "--old", "1", "--new", "2",
            )
            self.assertEqual(p_nf.returncode, 2)
            err_nf = _decode(p_nf.stderr)
            self.assertTrue(err_nf.startswith("blackoutpy: error: "))
            self.assertNotIn("Traceback", err_nf)

            # Function not found (lists public functions).
            sample = Path(tmp) / "sample.py"
            sample.write_text(
                "def alpha(p, v): pass\n"
                "def beta(p): pass\n"
                "def _private(): pass\n",
                encoding="utf-8",
                newline="\n",
            )
            p_fn = _run_cli("check", f"{sample}:missing", "beta", "--old", "1", "--new", "2")
            self.assertEqual(p_fn.returncode, 2)
            err_fn = _decode(p_fn.stderr)
            self.assertTrue(err_fn.startswith("blackoutpy: error: "))
            self.assertIn("alpha", err_fn)
            self.assertNotIn("_private", err_fn)
            self.assertNotIn("Traceback", err_fn)

            # Wrong arity.
            bad_sig = Path(tmp) / "badsig.py"
            bad_sig.write_text(
                "def save_one(p): pass\ndef load_ok(p): pass\n",
                encoding="utf-8",
                newline="\n",
            )
            p_ar = _run_cli("check", f"{bad_sig}:save_one", "load_ok", "--old", "1", "--new", "2")
            self.assertEqual(p_ar.returncode, 2)
            err_ar = _decode(p_ar.stderr)
            self.assertTrue(err_ar.startswith("blackoutpy: error: "))
            self.assertIn("--order", err_ar)
            self.assertNotIn("Traceback", err_ar)

            # Invalid JSON.
            p_json = _run_cli("check", f"{sample}:alpha", "beta", "--old", "{bad", "--new", "2")
            self.assertEqual(p_json.returncode, 2)
            err_json = _decode(p_json.stderr)
            self.assertTrue(err_json.startswith("blackoutpy: error: "))
            self.assertIn("{bad", err_json)
            self.assertNotIn("Traceback", err_json)

            # Import raises.
            broken = Path(tmp) / "broken.py"
            broken.write_text("raise RuntimeError('explode')\n", encoding="utf-8", newline="\n")
            p_imp = _run_cli("check", f"{broken}:save", "load", "--old", "1", "--new", "2")
            self.assertEqual(p_imp.returncode, 2)
            err_imp = _decode(p_imp.stderr)
            self.assertTrue(err_imp.startswith("blackoutpy: error: "))
            self.assertIn("RuntimeError", err_imp)
            self.assertIn("explode", err_imp)
            self.assertNotIn("Traceback", err_imp)

        # Internal error handling and BLACKOUTPY_DEBUG=1.
        from blackoutpy import cli

        def boom():
            raise ZeroDivisionError("oops")

        err_buf = io.StringIO()
        with contextlib.redirect_stderr(err_buf):
            rc = cli.main(["demo"], _demo_runner=boom)
        self.assertEqual(rc, 2)
        self.assertIn("blackoutpy: internal error: ZeroDivisionError: oops", err_buf.getvalue())

        old_debug = os.environ.get("BLACKOUTPY_DEBUG")
        os.environ["BLACKOUTPY_DEBUG"] = "1"
        try:
            with self.assertRaises(ZeroDivisionError):
                cli.main(["demo"], _demo_runner=boom)
        finally:
            if old_debug is None:
                os.environ.pop("BLACKOUTPY_DEBUG", None)
            else:
                os.environ["BLACKOUTPY_DEBUG"] = old_debug

    def test_E_no_args_and_help_text(self):
        """Ensure no arguments exits 2 with usage on stderr and --help works everywhere."""
        p_none = _run_cli()
        self.assertEqual(p_none.returncode, 2)
        self.assertIn("usage:", _decode(p_none.stderr).lower())

        p_top = _run_cli("--help")
        self.assertEqual(p_top.returncode, 0)
        self.assertIn("Example:", _decode(p_top.stdout))

        from blackoutpy import cli

        for args in (("check", "--help"), ("replay", "--help"), ("demo", "--help"), ("corpus", "--help")):
            with self.subTest(args=args):
                out_buf = io.StringIO()
                with contextlib.redirect_stdout(out_buf), self.assertRaises(SystemExit) as ctx:
                    cli.main(list(args))
                self.assertEqual(ctx.exception.code, 0)
                text = out_buf.getvalue()
                self.assertIn("Example:", text)
                if args == ("check", "--help"):
                    self.assertIn("--order ORDER", text)
                    self.assertIn("path,value or value,path", text)

    def test_F_cp1252_console_exits_0(self):
        """Ensure demo succeeds with PYTHONIOENCODING=cp1252."""
        proc = _run_cli("demo", env_extra={"PYTHONIOENCODING": "cp1252"})
        self.assertEqual(proc.returncode, 0, msg=_decode(proc.stderr))

    def test_G_old_new_file_and_powershell_hint_and_cli_misuse(self):
        """Verify --old-file/--new-file, PowerShell split-JSON hint, and one-line CLI errors."""
        from blackoutpy import cli

        def _call(argv):
            out_buf = io.StringIO()
            err_buf = io.StringIO()
            with contextlib.redirect_stdout(out_buf), contextlib.redirect_stderr(err_buf):
                rc = cli.main(argv)
            return rc, out_buf.getvalue(), err_buf.getvalue()

        gallery = str(Path("examples") / "gallery.py")
        with tempfile.TemporaryDirectory() as tmp:
            old_p = Path(tmp) / "old.json"
            new_p = Path(tmp) / "new.json"
            bad_p = Path(tmp) / "bad.json"
            old_p.write_text('{"a": 1}', encoding="utf-8", newline="\n")
            new_p.write_text('{"a": 2}', encoding="utf-8", newline="\n")
            bad_p.write_text("{oops", encoding="utf-8", newline="\n")

            # Valid --old-file / --new-file twin.
            rc, out, err = _call([
                "check", f"{gallery}:s5_save", "load",
                "--old-file", str(old_p), "--new-file", str(new_p),
            ])
            self.assertEqual(rc, 0, msg=err)
            self.assertIn("ATOMICITY   SAFE", out)

            # Valid LOAD naming a separate file.
            other_loader = Path(tmp) / "loader.py"
            other_loader.write_text(
                "import json\n"
                "def alt_load(p):\n"
                "    with open(p, 'rb') as f:\n"
                "        return json.loads(f.read().decode('utf-8'))\n",
                encoding="utf-8",
                newline="\n",
            )
            rc, out, err = _call([
                "check", f"{gallery}:s5_save", f"{other_loader}:alt_load",
                "--old-file", str(old_p), "--new-file", str(new_p),
            ])
            self.assertEqual(rc, 0, msg=err)
            self.assertIn("alt_load(path)", out)

            # Error cases: each must exit 2, one line starting with 'blackoutpy: error:', no traceback.
            sample = Path(tmp) / "sample.py"
            sample.write_text(
                "def save_ok(path, value): pass\n"
                "def save_bad(only): pass\n"
                "def load_ok(path): pass\n",
                encoding="utf-8",
                newline="\n",
            )
            misuse_cases = [
                (["check", f"{gallery}:s5_save", "load", "--old", "{bad", "--new", "2"], "--old"),
                (["check", f"{gallery}:s5_save", "load", "--old", "1", "--new", "{bad"], "--new"),
                (["check", str(sample), "load_ok", "--old", "1", "--new", "2"], "SAVE specification"),
                (["check", f"{sample}:save_bad", "load_ok", "--old", "1", "--new", "2"], "--order"),
                (["check", "no_such_blackoutpy_mod_xyz:save", "load", "--old", "1", "--new", "2"], "importing"),
                (["check", f"{sample}:missing", "load_ok", "--old", "1", "--new", "2"], "save_ok"),
                (["check", f"{gallery}:s5_save", "load", "--old", "1", "--new", "2", "--model", "bogus"], "--model"),
                (["check", f"{gallery}:s5_save", "load", "--old", "1", "--new", "2", "--seed", "abc"], "--seed"),
                (
                    ["check", f"{gallery}:s5_save", "load", "--old-file", str(old_p), "--new-file", str(new_p),
                     "--out", str(Path(tmp) / "no_dir" / "rep.txt")],
                    "--out",
                ),
                (
                    ["check", f"{gallery}:s5_save", "load", "--old", "1", "--old-file", str(old_p), "--new", "2"],
                    "--old-file",
                ),
                (
                    ["check", f"{gallery}:s5_save", "load", "--new", "2"],
                    "--old",
                ),
                (
                    ["check", f"{gallery}:s5_save", "load", "--old-file", str(Path(tmp) / "missing.json"), "--new", "2"],
                    "--old-file",
                ),
                (
                    ["check", f"{gallery}:s5_save", "load", "--old-file", str(bad_p), "--new", "2"],
                    "--old-file",
                ),
                (
                    ["check", f"{gallery}:s5_save", "load", "--old", "{a\\:", "1}", "--new", "2"],
                    "the shell may have split your JSON; on PowerShell use single quotes around it "
                    "(see JUDGES.md) or use --old-file and --new-file",
                ),
            ]
            for argv, expected_sub in misuse_cases:
                with self.subTest(argv=argv):
                    rc, _out, err = _call(argv)
                    self.assertEqual(rc, 2, msg=f"stderr={err!r}")
                    self.assertTrue(err.startswith("blackoutpy: error: "), msg=f"stderr={err!r}")
                    self.assertEqual(len(err.splitlines()), 1, msg=f"expected one line: {err!r}")
                    self.assertIn(expected_sub, err)
                    self.assertNotIn("Traceback", err)

    def test_H_check_equal_old_and_new_exits_2(self):
        """CLI check refuses equal --old and --new with exit 2, one line, and no traceback."""
        from blackoutpy import cli

        gallery = str(Path("examples") / "gallery.py")
        expected = (
            "old and new are equal: nothing changes, so a lost save cannot be told "
            "from a completed one; pass two different values"
        )
        out_buf = io.StringIO()
        err_buf = io.StringIO()
        with contextlib.redirect_stdout(out_buf), contextlib.redirect_stderr(err_buf):
            rc = cli.main([
                "check", f"{gallery}:s5_save", "load",
                "--old", '{"a": 1}', "--new", '{"a": 1}',
            ])
        err = err_buf.getvalue()
        self.assertEqual(rc, 2, msg=f"stderr={err!r}")
        self.assertTrue(err.startswith("blackoutpy: error: "), msg=f"stderr={err!r}")
        self.assertEqual(len(err.splitlines()), 1, msg=f"expected one line: {err!r}")
        self.assertIn(expected, err)
        self.assertNotIn("Traceback", err)

    def test_I_broken_pipe_exits_quietly_on_closed_stdout(self):
        """C: real BrokenPipeError after closing stdout leaves stderr empty and exits 0."""
        script = (
            "import sys\n"
            "from blackoutpy import cli\n"
            "def _big_demo():\n"
            "    sys.stdout.write('line1\\n')\n"
            "    sys.stdout.flush()\n"
            "    sys.stdin.read(1)\n"
            "    sys.stdout.write('x' * 65536 + '\\n')\n"
            "    sys.stdout.flush()\n"
            "    return 0\n"
            "raise SystemExit(cli.main(['demo'], _demo_runner=_big_demo))\n"
        )
        proc = subprocess.Popen(
            [sys.executable, "-c", script],
            cwd=str(REPO_ROOT),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        first = proc.stdout.readline()
        self.assertEqual(first.strip(), b"line1")
        proc.stdout.close()
        proc.stdin.close()
        stderr = proc.stderr.read()
        proc.stderr.close()
        rc = proc.wait(timeout=20)
        self.assertEqual(stderr, b"", msg=_decode(stderr))
        self.assertEqual(rc, 0)

    def test_J_keyboard_interrupt_returns_130_with_message(self):
        """D: KeyboardInterrupt prints 'blackoutpy: interrupted' and returns 130."""
        from blackoutpy import cli

        def _interrupt():
            raise KeyboardInterrupt()

        err_buf = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err_buf):
            rc = cli.main(["demo"], _demo_runner=_interrupt)
        self.assertEqual(rc, 130)
        self.assertEqual(err_buf.getvalue(), "blackoutpy: interrupted\n")

    def test_K_corpus_help_has_no_five(self):
        """E: corpus --help does not contain 'five' (demo --help still does)."""
        p_corpus = _run_cli("corpus", "--help")
        self.assertEqual(p_corpus.returncode, 0)
        self.assertNotIn("five", _decode(p_corpus.stdout).lower())
        p_main = _run_cli("--help")
        self.assertEqual(p_main.returncode, 0)
        corpus_line = next(ln for ln in _decode(p_main.stdout).splitlines() if ln.strip().startswith("corpus"))
        self.assertNotIn("five", corpus_line.lower())
        demo_line = next(ln for ln in _decode(p_main.stdout).splitlines() if ln.strip().startswith("demo"))
        self.assertIn("five", demo_line.lower())


if __name__ == "__main__":
    unittest.main()
