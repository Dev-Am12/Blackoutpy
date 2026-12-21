"""Tests for wall-clock watchdog TimeLimitError (step 3.3b) with hard subprocess guards."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


REPO_ROOT = Path(__file__).resolve().parent.parent


def _run_guarded_python(code, outer_timeout=5.0):
    """Run Python snippet in a subprocess with a hard outer timeout so tests never hang."""
    return subprocess.run(
        [sys.executable, "-c", code],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        timeout=outer_timeout,
        check=False,
    )


class WallClockLimitsTests(unittest.TestCase):
    """Verify watchdog interrupts loops, catches swallowed timeouts, and passes slow twins."""

    def test_A_endless_loop_in_save_raises_time_limit_error(self):
        """An endless pure-Python loop in save() is stopped with TimeLimitError (exit 2)."""
        code = (
            "from blackoutpy.limits import TimeLimitError\n"
            "from blackoutpy.saver import check_saver\n"
            "def save(path, value):\n"
            "    while True:\n"
            "        pass\n"
            "def load(path):\n"
            "    return None\n"
            "try:\n"
            "    check_saver(save, load, 1, 2, timeout=0.1)\n"
            "except TimeLimitError as exc:\n"
            "    assert exc.exit_code == 2\n"
            "    msg = str(exc)\n"
            "    assert 'ran longer than' in msg, msg\n"
            "    assert '--timeout' in msg, msg\n"
            "    print('OK_TIME_LIMIT')\n"
        )
        proc = _run_guarded_python(code, outer_timeout=5.0)
        self.assertEqual(proc.returncode, 0, msg=proc.stderr + proc.stdout)
        self.assertIn("OK_TIME_LIMIT", proc.stdout)

    def test_B_swallowed_time_limit_in_save_and_load_still_fails(self):
        """Catching Exception around an endless loop cannot hide a fired TimeLimitError."""
        code_save = (
            "from blackoutpy.limits import TimeLimitError\n"
            "from blackoutpy.session import run_recorded\n"
            "def work(_root):\n"
            "    try:\n"
            "        while True:\n"
            "            pass\n"
            "    except Exception:\n"
            "        pass\n"
            "try:\n"
            "    run_recorded(work, timeout=0.1)\n"
            "except TimeLimitError as exc:\n"
            "    msg = str(exc)\n"
            "    assert 'caught this error and carried on' in msg, msg\n"
            "    assert exc.exit_code == 2\n"
            "    print('OK_SWALLOWED_SAVE')\n"
        )
        proc_s = _run_guarded_python(code_save, outer_timeout=5.0)
        self.assertEqual(proc_s.returncode, 0, msg=proc_s.stderr + proc_s.stdout)
        self.assertIn("OK_SWALLOWED_SAVE", proc_s.stdout)

        code_load = (
            "import json\n"
            "from blackoutpy.limits import TimeLimitError\n"
            "from blackoutpy.saver import check_saver\n"
            "calls = [0]\n"
            "def save(path, value):\n"
            "    with open(path, 'wb') as f:\n"
            "        f.write(json.dumps(value).encode('utf-8'))\n"
            "def load(path):\n"
            "    calls[0] += 1\n"
            "    if calls[0] >= 3:\n"
            "        try:\n"
            "            while True:\n"
            "                pass\n"
            "        except Exception:\n"
            "            return 1\n"
            "    with open(path, 'rb') as f:\n"
            "        return json.loads(f.read().decode('utf-8'))\n"
            "try:\n"
            "    check_saver(save, load, 1, 2, timeout=0.1)\n"
            "except TimeLimitError as exc:\n"
            "    msg = str(exc)\n"
            "    assert 'caught this error and carried on' in msg, msg\n"
            "    assert exc.exit_code == 2\n"
            "    print('OK_SWALLOWED_LOAD')\n"
        )
        proc_l = _run_guarded_python(code_load, outer_timeout=5.0)
        self.assertEqual(proc_l.returncode, 0, msg=proc_l.stderr + proc_l.stdout)
        self.assertIn("OK_SWALLOWED_LOAD", proc_l.stdout)

    def test_C_endless_loop_in_load_and_slow_load_and_finishing_twin(self):
        """Endless load fails with exit 2; slow load over limit fails; under-limit twin passes."""
        code_endless_load = (
            "import json\n"
            "from blackoutpy.limits import TimeLimitError\n"
            "from blackoutpy.saver import check_saver\n"
            "def save(path, value):\n"
            "    with open(path, 'wb') as f:\n"
            "        f.write(json.dumps(value).encode('utf-8'))\n"
            "def load(path):\n"
            "    while True:\n"
            "        pass\n"
            "try:\n"
            "    check_saver(save, load, 1, 2, timeout=0.05)\n"
            "except TimeLimitError as exc:\n"
            "    assert exc.exit_code == 2\n"
            "    print('OK_ENDLESS_LOAD')\n"
        )
        proc_e = _run_guarded_python(code_endless_load, outer_timeout=5.0)
        self.assertEqual(proc_e.returncode, 0, msg=proc_e.stderr + proc_e.stdout)
        self.assertIn("OK_ENDLESS_LOAD", proc_e.stdout)

        # Twin: slow-but-finishing load under the limit completes and gives its verdict.
        from blackoutpy import check_saver
        import time

        def save_s5(path, value):
            d = os.path.dirname(path)
            tmp = os.path.join(d, "state.json.tmp")
            with open(tmp, "wb") as f:
                f.write(json.dumps(value).encode("utf-8"))
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, path)
            dfd = os.open(d, os.O_RDONLY)
            try:
                os.fsync(dfd)
            finally:
                os.close(dfd)

        slept = []

        def slow_ok_load(path):
            if not slept:
                slept.append(True)
                time.sleep(0.03)
            with open(path, "rb") as f:
                return json.loads(f.read().decode("utf-8"))

        rep = check_saver(save_s5, slow_ok_load, {"a": 1}, {"a": 2}, timeout=0.5)
        self.assertEqual(rep.exit_code, 0)
        self.assertEqual(rep.verdicts["ATOMICITY"].text, "SAFE")
        self.assertEqual(rep.verdicts["DURABILITY"].text, "SAFE")

    def test_D_cli_timeout_option_and_validation(self):
        """CLI --timeout interrupts slow loops and rejects non-positive values with exit 2."""
        with tempfile.TemporaryDirectory() as tmp:
            mod = Path(tmp) / "loop_save.py"
            mod.write_text(
                "def save(path, value):\n"
                "    while True:\n"
                "        pass\n"
                "def load(path):\n"
                "    return None\n",
                encoding="utf-8",
                newline="\n",
            )
            proc = subprocess.run(
                [
                    sys.executable, "-m", "blackoutpy", "check",
                    f"{mod}:save", "load", "--old", "1", "--new", "2", "--timeout", "0.1",
                ],
                cwd=str(REPO_ROOT),
                capture_output=True,
                text=True,
                timeout=5.0,
                check=False,
            )
            self.assertEqual(proc.returncode, 2, msg=proc.stderr + proc.stdout)
            self.assertIn("ran longer than", proc.stderr)
            self.assertNotIn("Traceback", proc.stderr)

            bad = subprocess.run(
                [
                    sys.executable, "-m", "blackoutpy", "check",
                    f"{mod}:save", "load", "--old", "1", "--new", "2", "--timeout", "0",
                ],
                cwd=str(REPO_ROOT),
                capture_output=True,
                text=True,
                timeout=5.0,
                check=False,
            )
            self.assertEqual(bad.returncode, 2, msg=bad.stderr + bad.stdout)
            self.assertIn("blackoutpy: error:", bad.stderr)
            self.assertIn("--timeout", bad.stderr)

    def test_E_bare_except_loop_ends_via_cli_hard_exit(self):
        """A: CLI check with --timeout 1 ends a bare-except infinite loop within 20s (exit 2)."""
        with tempfile.TemporaryDirectory() as tmp:
            mod = Path(tmp) / "bare_loop.py"
            mod.write_text(
                "def save(path, value):\n"
                "    while True:\n"
                "        try:\n"
                "            while True:\n"
                "                pass\n"
                "        except:\n"
                "            pass\n"
                "def load(path):\n"
                "    return None\n",
                encoding="utf-8",
                newline="\n",
            )
            proc = subprocess.run(
                [
                    sys.executable, "-m", "blackoutpy", "check",
                    f"{mod}:save", "load", "--old", "1", "--new", "2", "--timeout", "1",
                ],
                cwd=str(REPO_ROOT),
                capture_output=True,
                text=True,
                timeout=20.0,
                check=False,
            )
            self.assertEqual(proc.returncode, 2, msg=proc.stderr + proc.stdout)
            self.assertIn("blackoutpy: error:", proc.stderr)
            self.assertIn("the code caught the timeout, so the process was ended", proc.stderr)

    def test_F_finite_swallow_once_still_raises_swallowed_timeout(self):
        """B: swallowing TimeLimitError once then returning raises swallowed TimeLimitError."""
        code = (
            "from blackoutpy.limits import TimeLimitError\n"
            "from blackoutpy.session import run_recorded\n"
            "def work(_root):\n"
            "    try:\n"
            "        while True:\n"
            "            pass\n"
            "    except BaseException:\n"
            "        pass\n"
            "try:\n"
            "    run_recorded(work, timeout=0.05)\n"
            "except TimeLimitError as exc:\n"
            "    msg = str(exc)\n"
            "    assert 'caught this error and carried on' in msg, msg\n"
            "    assert exc.exit_code == 2\n"
            "    print('OK_SWALLOWED_ONCE')\n"
        )
        proc = _run_guarded_python(code, outer_timeout=5.0)
        self.assertEqual(proc.returncode, 0, msg=proc.stderr + proc.stdout)
        self.assertIn("OK_SWALLOWED_ONCE", proc.stdout)

    def test_G_200_quick_blocks_no_late_async_exception(self):
        """C: 200 quick time_limit blocks (some expiring) leak no late TimeLimitError."""
        from blackoutpy.limits import TimeLimitError, time_limit

        for i in range(200):
            if i % 10 == 0:
                try:
                    with time_limit(0.01):
                        while True:
                            pass
                except TimeLimitError:
                    pass
            else:
                with time_limit(0.5):
                    total = sum(range(200))
                    self.assertEqual(total, 19900)
        # Busy work immediately after all blocks must never catch a stray TimeLimitError.
        self.assertEqual(sum(range(5000)), 12497500)

    def test_H_library_mode_does_not_call_hard_exit(self):
        """D: with hard exit off (library default), captured os._exit is never called."""
        import time
        from unittest import mock
        from blackoutpy import limits

        self.assertFalse(limits.is_hard_exit_enabled())
        with (
            mock.patch.object(limits, "HARD_EXIT_GRACE", 0.01),
            mock.patch.object(limits, "_REAL_OS_EXIT") as fake_exit,
        ):
            with self.assertRaises(limits.TimeLimitError):
                with limits.time_limit(0.03):
                    try:
                        while True:
                            pass
                    except BaseException:
                        pass
                    time.sleep(0.1)
        fake_exit.assert_not_called()

    def test_I_hard_exit_fires_once_when_the_block_keeps_running(self):
        """With hard exit on, a block that outlives the grace period ends the process with 2."""
        import time
        from unittest import mock
        from blackoutpy import limits

        with (
            mock.patch.object(limits, "HARD_EXIT_GRACE", 0.01),
            mock.patch.object(limits, "_HARD_EXIT_ENABLED", True),
            mock.patch.object(limits, "_REAL_OS_EXIT") as fake_exit,
            mock.patch.object(limits, "_write_stderr_raw"),
        ):
            with self.assertRaises(limits.TimeLimitError):
                with limits.time_limit(0.03):
                    try:
                        while True:
                            pass
                    except BaseException:
                        pass
                    time.sleep(0.2)
        fake_exit.assert_called_once_with(2)


if __name__ == "__main__":
    unittest.main()
