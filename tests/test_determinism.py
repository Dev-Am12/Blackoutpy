"""Tests for determinism shims (time, random, uuid, secrets, os.urandom, os.getpid)."""

import json
import ntpath
import os
import random
import secrets
import subprocess
import sys
import time
import unittest
import uuid

from blackoutpy import check_saver, run_recorded
from blackoutpy.errors import NondeterminismError, UnsupportedCallError
from blackoutpy.limits import TimeLimitError
from blackoutpy.patch import map_path
from blackoutpy.session import VIRTUAL_ROOT


def _save_s5_with_tmp_name(path, value, tmp_name):
    dirpath = os.path.dirname(path)
    tmp = os.path.join(dirpath, tmp_name)
    with open(tmp, "wb") as fh:
        fh.write(json.dumps(value).encode("utf-8"))
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)
    dfd = os.open(dirpath, os.O_RDONLY)
    try:
        os.fsync(dfd)
    finally:
        os.close(dfd)


def _load_json(path):
    with open(path, "rb") as fh:
        return json.loads(fh.read().decode("utf-8"))


def _subprocess_oplog(code, seed):
    script = (
        "import json, os, random, secrets, time, uuid\n"
        "from blackoutpy.session import run_recorded\n"
        f"{code}\n"
        f"run = run_recorded(work, dirs=('d',), seed={seed!r})\n"
        "print(json.dumps(run.oplog, sort_keys=True))\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        timeout=15.0,
        check=False,
    )
    if proc.returncode != 0:
        raise AssertionError(f"child failed (rc={proc.returncode}):\n{proc.stderr}\n{proc.stdout}")
    return json.loads(proc.stdout)


class DeterminismShimsTests(unittest.TestCase):
    """Determinism shim acceptance checks A to I."""

    def test_A_B_uuid4_time_ns_random_getpid_temp_names_are_safe(self):
        """S5 savers naming temp files with uuid4, time_ns, random, or getpid are SAFE/SAFE."""
        cases = (
            ("uuid4", lambda p, v: _save_s5_with_tmp_name(p, v, f"{os.path.basename(p)}.{uuid.uuid4().hex}.tmp")),
            ("time_ns", lambda p, v: _save_s5_with_tmp_name(p, v, f"{os.path.basename(p)}.{time.time_ns()}.tmp")),
            ("random", lambda p, v: _save_s5_with_tmp_name(p, v, f"{os.path.basename(p)}.{random.random():.8f}.tmp")),
            ("getpid", lambda p, v: _save_s5_with_tmp_name(p, v, f"{os.path.basename(p)}.{os.getpid()}.tmp")),
        )
        for label, saver in cases:
            with self.subTest(source=label):
                rep = check_saver(saver, _load_json, {"a": 1}, {"a": 2})
                self.assertEqual(rep.verdicts["ATOMICITY"].text, "SAFE")
                self.assertEqual(rep.verdicts["DURABILITY"].text, "SAFE")

    def test_C_seed_reproducible_across_subprocesses_and_differs_by_seed(self):
        """Same seed yields identical oplogs in separate processes; different seed changes names."""
        code = (
            "def work(root):\n"
            "    p = os.path.join(root, 'd', f'{uuid.uuid4().hex}_{time.time_ns()}_{random.randint(0, 99999)}')\n"
            "    with open(p, 'wb') as f:\n"
            "        f.write(b'ok')\n"
        )
        log_a = _subprocess_oplog(code, seed=42)
        log_b = _subprocess_oplog(code, seed=42)
        log_c = _subprocess_oplog(code, seed=99)
        self.assertEqual(log_a, log_b)
        self.assertNotEqual(log_a, log_c)

    def test_D_restore_originals_and_random_state(self):
        """random.getstate(), time.time, os.urandom, os.getpid, random._urandom restore identically."""
        orig_time = time.time
        orig_urandom = os.urandom
        orig_getpid = os.getpid
        orig_rand_urandom = random._urandom  # noqa: SLF001
        orig_state = random.getstate()

        def work(root):
            _ = time.time()
            _ = random.random()
            _ = os.urandom(8)
            _ = os.getpid()
            with open(os.path.join(root, "d", "f"), "wb") as fh:
                fh.write(b"ok")

        run_recorded(work, dirs=("d",), seed=7)
        self.assertIs(time.time, orig_time)
        self.assertIs(os.urandom, orig_urandom)
        self.assertIs(os.getpid, orig_getpid)
        self.assertIs(random._urandom, orig_rand_urandom)  # noqa: SLF001
        self.assertEqual(random.getstate(), orig_state)

        # Also restored when workload raises.
        def boom(_root):
            _ = random.random()
            raise RuntimeError("boom")

        with self.assertRaises(Exception):
            run_recorded(boom, dirs=("d",), seed=7)
        self.assertIs(time.time, orig_time)
        self.assertIs(os.urandom, orig_urandom)
        self.assertIs(os.getpid, orig_getpid)
        self.assertIs(random._urandom, orig_rand_urandom)  # noqa: SLF001
        self.assertEqual(random.getstate(), orig_state)

    def test_E_datetime_nondeterminism_hint_and_time_twin(self):
        """datetime.now() fails with NondeterminismError and hint; time.time() twin succeeds."""
        import datetime

        def dt_work(root):
            time.sleep(0.05)  # longer than the 15.6 ms Windows clock tick, so two runs differ
            with open(os.path.join(root, "d", "f"), "wb") as fh:
                fh.write(datetime.datetime.now().isoformat().encode("utf-8"))

        with self.assertRaises(NondeterminismError) as ctx:
            run_recorded(dt_work, dirs=("d",))
        msg = str(ctx.exception)
        self.assertIn("datetime", msg)
        self.assertIn("pass the value in as an argument", msg)
        self.assertIn("module-level", msg)

        def time_twin(root):
            with open(os.path.join(root, "d", str(time.time())), "wb") as fh:
                fh.write(b"ok")

        run_recorded(time_twin, dirs=("d",))

    def test_F_uuid1_and_getnode_refused_even_on_lazy_import(self):
        """uuid.uuid1 and uuid.getnode refuse by name even when imported lazily inside save()."""
        code_u1 = (
            "from blackoutpy.errors import UnsupportedCallError\n"
            "from blackoutpy.session import run_recorded\n"
            "def work(root):\n"
            "    import uuid\n"
            "    _ = uuid.uuid1()\n"
            "    with open(root + '/x', 'wb') as f: f.write(b'1')\n"
            "try:\n"
            "    run_recorded(work)\n"
            "except UnsupportedCallError as exc:\n"
            "    assert 'uuid.uuid1' in str(exc), str(exc)\n"
            "    assert 'uuid.uuid4 or uuid.uuid5' in str(exc), str(exc)\n"
            "    print('OK_U1')\n"
        )
        proc = subprocess.run(
            [sys.executable, "-c", code_u1],
            capture_output=True, text=True, timeout=10.0, check=False,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr + proc.stdout)
        self.assertIn("OK_U1", proc.stdout)

        def call_getnode(root):
            _ = uuid.getnode()
            with open(os.path.join(root, "x"), "wb") as fh:
                fh.write(b"1")

        with self.assertRaises(UnsupportedCallError) as ctx:
            run_recorded(call_getnode)
        self.assertIn("uuid.getnode", str(ctx.exception))
        self.assertIn("uuid.uuid4 or uuid.uuid5", str(ctx.exception))

    def test_G_secrets_and_systemrandom_deterministic_by_seed(self):
        """secrets.token_hex and SystemRandom().random() are deterministic and seed-sensitive."""
        code = (
            "def work(root):\n"
            "    sr = random.SystemRandom()\n"
            "    name = f'{secrets.token_hex(8)}_{sr.getrandbits(16)}_{sr.random():.6f}'\n"
            "    with open(os.path.join(root, 'd', name), 'wb') as f:\n"
            "        f.write(b'ok')\n"
        )
        log_1 = _subprocess_oplog(code, seed=11)
        log_2 = _subprocess_oplog(code, seed=11)
        log_3 = _subprocess_oplog(code, seed=22)
        self.assertEqual(log_1, log_2)
        self.assertNotEqual(log_1, log_3)

    def test_H_watchdog_real_clocks_and_sleep_advances_shimmed_clocks(self):
        """Watchdog still triggers under shimmed clocks; sleep loop ends via clock advance."""
        def loop_on_time(_root):
            while True:
                _ = time.time()
                _ = time.monotonic()

        with self.assertRaises(TimeLimitError):
            run_recorded(loop_on_time, timeout=0.2)

        def sleep_deadline(root):
            start = time.time()
            while time.time() < start + 0.15:
                time.sleep(0.05)
            with open(os.path.join(root, "d", "done"), "wb") as fh:
                fh.write(b"ok")

        run_recorded(sleep_deadline, dirs=("d",), timeout=10.0)

    def test_I_platform_only_clock_gettime_and_getrandom_simulated(self):
        """Simulate POSIX time.clock_gettime and os.getrandom on every host (Rule 12)."""
        had_cgt = hasattr(time, "clock_gettime")
        orig_cgt = getattr(time, "clock_gettime", None)
        had_gr = hasattr(os, "getrandom")
        orig_gr = getattr(os, "getrandom", None)

        time.clock_gettime = lambda _clk: 999.0  # noqa: E731
        os.getrandom = lambda n, flags=0: b"\x00" * n  # noqa: E731
        try:
            def use_cgt(root):
                a = time.clock_gettime(0)
                b = time.clock_gettime(0)
                self.assertGreater(b, a)
                with open(os.path.join(root, "d", f"{a:.3f}_{b:.3f}"), "wb") as fh:
                    fh.write(b"ok")

            r1 = run_recorded(use_cgt, dirs=("d",), seed=5)
            r2 = run_recorded(use_cgt, dirs=("d",), seed=5)
            self.assertEqual(r1.oplog, r2.oplog)

            def use_getrandom(root):
                _ = os.getrandom(4)
                with open(os.path.join(root, "d", "f"), "wb") as fh:
                    fh.write(b"ok")

            with self.assertRaises(UnsupportedCallError) as ctx:
                run_recorded(use_getrandom, dirs=("d",))
            self.assertIn("os.getrandom", str(ctx.exception))
        finally:
            if had_cgt:
                time.clock_gettime = orig_cgt
            else:
                delattr(time, "clock_gettime")
            if had_gr:
                os.getrandom = orig_gr
            else:
                delattr(os, "getrandom")

        # Rule 12: verify ntpath.isabs 3.13 rule (drive + root required).
        orig_isabs = ntpath.isabs
        ntpath.isabs = lambda p: len(p) >= 3 and p[1] == ":" and p[2] in ("\\", "/")
        try:
            self.assertEqual(
                map_path(os.path.join(VIRTUAL_ROOT, "d", "a"), VIRTUAL_ROOT, path_mod=ntpath)
                if os.name == "nt"
                else map_path(r"Z:\__blackoutpy__\root\d\a", r"Z:\__blackoutpy__\root", path_mod=ntpath),
                "d/a",
            )
        finally:
            ntpath.isabs = orig_isabs

    def test_sweep_interplay_from_import_vs_attribute(self):
        """from time import time is not swept; from uuid import uuid4 works via os.urandom."""
        from time import time as imported_time
        from uuid import uuid4 as imported_uuid4

        def direct_time(root):
            time.sleep(0.005)
            with open(os.path.join(root, "d", str(imported_time())), "wb") as fh:
                fh.write(b"ok")

        def direct_uuid(root):
            with open(os.path.join(root, "d", imported_uuid4().hex), "wb") as fh:
                fh.write(b"ok")

        with self.assertRaises(NondeterminismError):
            run_recorded(direct_time, dirs=("d",))
        # uuid.uuid4 looks up os.urandom at call time, so from-imported uuid4 is deterministic.
        r1 = run_recorded(direct_uuid, dirs=("d",), seed=3)
        r2 = run_recorded(direct_uuid, dirs=("d",), seed=3)
        self.assertEqual(r1.oplog, r2.oplog)

        # Allowed twin: attribute lookup through time.time() and uuid.uuid4().
        def attr_twin(root):
            with open(os.path.join(root, "d", f"{time.time()}_{uuid.uuid4().hex}"), "wb") as fh:
                fh.write(b"ok")

        run_recorded(attr_twin, dirs=("d",))


if __name__ == "__main__":
    unittest.main()
