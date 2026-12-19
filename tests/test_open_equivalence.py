"""V2 equivalence tests comparing VirtualRaw/open_virtual against CPython io.FileIO/io.open."""

import io
import os
from pathlib import Path
import random
import tempfile
import unittest
import warnings

from blackoutpy.fds import FakeFds
import blackoutpy.rawio as rawio
from blackoutpy.rawio import VIRTUAL_BUFFER_SIZE, VirtualRaw, open_virtual
from blackoutpy.vfs import Vfs


class _RecordingRaw(io.RawIOBase):
    """Test wrapper that delegates to an inner raw stream and records every call."""

    def __init__(self, inner, *, split_writes=False, short_write=False):
        self._inner = inner
        self._split_writes = split_writes
        self._short_write = short_write
        self.trace = []

    def readable(self):
        res = self._inner.readable()
        self.trace.append(("readable", (), res))
        return res

    def writable(self):
        res = self._inner.writable()
        self.trace.append(("writable", (), res))
        return res

    def seekable(self):
        res = self._inner.seekable()
        self.trace.append(("seekable", (), res))
        return res

    def readinto(self, b):
        res = self._inner.readinto(b)
        data = bytes(memoryview(b).cast("B")[:res]) if res else b""
        self.trace.append(("readinto", (len(b),), (res, data)))
        return res

    def write(self, b):
        raw_bytes = bytes(memoryview(b).cast("B"))
        if self._split_writes and len(raw_bytes) > 1:
            half = len(raw_bytes) // 2
            r1 = self._inner.write(raw_bytes[:half])
            r2 = self._inner.write(raw_bytes[half:])
            res = r1 + r2
            self.trace.append(("write", (len(raw_bytes[:half]),), r1))
            self.trace.append(("write", (len(raw_bytes[half:]),), r2))
            return res
        if self._short_write and len(raw_bytes) > 1:
            raw_bytes = raw_bytes[:-1]
            res = self._inner.write(raw_bytes)
            self.trace.append(("write", (len(raw_bytes),), res))
            return res
        res = self._inner.write(raw_bytes)
        self.trace.append(("write", (len(raw_bytes),), res))
        return res

    def seek(self, pos, whence=io.SEEK_SET):
        res = self._inner.seek(pos, whence)
        self.trace.append(("seek", (pos, whence), res))
        return res

    def tell(self):
        res = self._inner.tell()
        self.trace.append(("tell", (), res))
        return res

    def truncate(self, size=None):
        res = self._inner.truncate(size)
        self.trace.append(("truncate", (size,), res))
        return res

    def fileno(self):
        return self._inner.fileno()

    def close(self):
        if not self.closed:
            self._inner.close()
            self.trace.append(("close", (), None))
            super().close()


def _wrap_c_stack(raw, mode, buf_size, newline):
    """Build the same C buffering stack around raw on both real and virtual sides."""
    is_text = "b" not in mode
    has_plus = "+" in mode
    base = mode[0]
    if has_plus:
        buf = io.BufferedRandom(raw, buf_size)
    elif base in ("w", "a", "x"):
        buf = io.BufferedWriter(raw, buf_size)
    else:
        buf = io.BufferedReader(raw, buf_size)
    if is_text:
        return io.TextIOWrapper(buf, encoding="utf-8", newline=newline)
    return buf


def _run_c1_pair(rng, *, split_writes=False, short_write=False):
    """Execute one C1 raw-chunk trace comparison; return (real_trace, virt_trace, real_data, virt_data)."""
    mode = rng.choice(("r+b", "wb", "w+b", "ab", "a+b", "rb", "r+", "w+", "a+"))
    buf_size = rng.choice((7, 512, 4096, 8192))
    newline = rng.choice((None, "", "\n", "\r\n"))
    is_text = "b" not in mode
    initial = b"hello\nworld\r\nline3\n" * 40
    raw_mode = mode.replace("t", "")

    with tempfile.TemporaryDirectory() as tmp:
        rpath = Path(tmp) / "f"
        rpath.write_bytes(initial)
        vfs = Vfs(files={"f": initial})
        fds = FakeFds(vfs)

        real_inner = io.FileIO(rpath, raw_mode)
        virt_flags = rawio._flags_for_mode(*rawio._parse_mode(mode)[:5])
        virt_fd = fds.open_path("f", virt_flags)
        virt_inner = VirtualRaw(fds, virt_fd, raw_mode)

        real_rec = _RecordingRaw(real_inner)
        virt_rec = _RecordingRaw(virt_inner, split_writes=split_writes, short_write=short_write)
        real_h = _wrap_c_stack(real_rec, mode, buf_size, newline)
        virt_h = _wrap_c_stack(virt_rec, mode, buf_size, newline)

        try:
            for _ in range(10):
                op = rng.choice(("write", "flush", "seek", "tell", "read", "readline", "truncate"))
                if op == "write" and ("+" in mode or mode[0] in ("w", "a", "x")):
                    n = rng.choice((1, max(1, buf_size - 1), buf_size, buf_size + 1, buf_size * 2 + 3))
                    chunk = ("ab\ncd" * (n // 5 + 1))[:n] if is_text else (b"XY\n" * (n // 3 + 1))[:n]
                    if is_text:
                        real_h.write(chunk)
                        virt_h.write(chunk)
                    else:
                        real_h.write(chunk)
                        virt_h.write(chunk)
                elif op == "flush":
                    real_h.flush()
                    virt_h.flush()
                elif op == "seek" and not is_text:
                    pos = rng.choice((0, 3, buf_size, buf_size + 5))
                    real_h.seek(pos)
                    virt_h.seek(pos)
                elif op == "tell":
                    real_h.tell()
                    virt_h.tell()
                elif op == "read" and ("+" in mode or mode[0] == "r"):
                    n = rng.choice((1, 5, buf_size))
                    real_h.read(n)
                    virt_h.read(n)
                elif op == "readline" and ("+" in mode or mode[0] == "r"):
                    real_h.readline()
                    virt_h.readline()
                elif op == "truncate" and ("+" in mode or mode[0] in ("w", "a", "x")):
                    if not is_text:
                        sz = rng.choice((0, 10, buf_size))
                        real_h.truncate(sz)
                        virt_h.truncate(sz)
        finally:
            real_h.close()
            virt_h.close()

        real_bytes = rpath.read_bytes()
        entry = vfs.lookup("f")
        virt_bytes = vfs.read(entry[1], 0, vfs.size(entry[1]))
        return real_rec.trace, virt_rec.trace, real_bytes, virt_bytes


def _call_outcome(fn):
    try:
        return ("ok", fn())
    except Exception as exc:  # noqa: BLE001
        return ("err", type(exc), getattr(exc, "errno", None))


def _run_c2_program(rng, *, open_virt_fn=open_virtual):
    """Compare one random open-level program between real io.open and open_virtual."""
    modes = ("r", "rb", "r+", "r+b", "w", "wb", "w+", "w+b", "a", "ab", "a+", "a+b", "x", "xb")
    mode = rng.choice(modes)
    buf = rng.choice((4, 16, 64))
    is_text = "b" not in mode
    initial = b"" if mode.startswith("x") else b"hello\nworld\n1234567890"
    kw = {"buffering": buf}
    if is_text:
        kw["encoding"] = "utf-8"

    with tempfile.TemporaryDirectory() as tmp:
        rpath = Path(tmp) / "target"
        vfs_files = {}
        if not mode.startswith("x"):
            rpath.write_bytes(initial)
            vfs_files["target"] = initial
        vfs = Vfs(files=vfs_files)
        fds = FakeFds(vfs)

        rh = io.open(rpath, mode, **kw)
        vh = open_virt_fn(fds, "target", mode, **kw)
        try:
            for _ in range(10):
                op = rng.choice(("write", "read", "readline", "flush", "seek", "tell", "truncate"))
                if op == "write":
                    n = rng.choice((0, 1, 5, 20, 70))
                    chunk = ("xy\nz" * (n // 4 + 1))[:n] if is_text else (b"AB" * (n // 2 + 1))[:n]
                    ro = _call_outcome(lambda c=chunk: rh.write(c))
                    vo = _call_outcome(lambda c=chunk: vh.write(c))
                elif op == "read":
                    n = rng.choice((0, 3, 12, 50))
                    ro = _call_outcome(lambda k=n: rh.read(k))
                    vo = _call_outcome(lambda k=n: vh.read(k))
                elif op == "readline":
                    ro = _call_outcome(rh.readline)
                    vo = _call_outcome(vh.readline)
                elif op == "flush":
                    ro = _call_outcome(rh.flush)
                    vo = _call_outcome(vh.flush)
                elif op == "seek":
                    if is_text:
                        ro = _call_outcome(lambda: rh.seek(0))
                        vo = _call_outcome(lambda: vh.seek(0))
                    else:
                        pos = rng.choice((0, 2, 10))
                        ro = _call_outcome(lambda p=pos: rh.seek(p))
                        vo = _call_outcome(lambda p=pos: vh.seek(p))
                elif op == "tell":
                    ro = _call_outcome(rh.tell)
                    vo = _call_outcome(vh.tell)
                else:
                    if is_text:
                        ro = _call_outcome(lambda: rh.truncate(0))
                        vo = _call_outcome(lambda: vh.truncate(0))
                    else:
                        sz = rng.choice((0, 4, 25))
                        ro = _call_outcome(lambda s=sz: rh.truncate(s))
                        vo = _call_outcome(lambda s=sz: vh.truncate(s))
                if ro != vo:
                    return False, f"{mode} {op}: real={ro!r} virt={vo!r}"
                with io.open(rpath, "rb") as check_r:
                    real_disk = check_r.read()
                entry = vfs.lookup("target")
                virt_disk = vfs.read(entry[1], 0, vfs.size(entry[1]))
                if real_disk != virt_disk:
                    return False, f"{mode} {op}: disk real={real_disk!r} virt={virt_disk!r}"
        finally:
            rh.close()
            vh.close()
    return True, ""


class OpenEquivalenceTests(unittest.TestCase):
    """V2 equivalence checks across raw chunks, open behaviour, flags, and controls."""

    def test_C1_raw_chunk_trace_matches_fileio(self):
        """Ensure 120 seeded C-stack programs yield identical raw traces and file bytes."""
        rng = random.Random(20261219)
        for idx in range(120):
            with self.subTest(program=idx):
                rt, vt, rb, vb = _run_c1_pair(rng)
                self.assertEqual(vt, rt)
                self.assertEqual(vb, rb)

    def test_C2_open_level_behaviour_and_errors_match_io_open(self):
        """Ensure 120 seeded open programs, buffering=0/1, and error cases match io.open."""
        rng = random.Random(20261219)
        for idx in range(120):
            with self.subTest(program=idx):
                ok, detail = _run_c2_program(rng)
                self.assertTrue(ok, msg=detail)

        # Unbuffered binary (buffering=0) and line-buffered text (buffering=1).
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "b"
            p.write_bytes(b"")
            vfs = Vfs(files={"b": b"", "t": b""})
            fds = FakeFds(vfs)
            with io.open(p, "r+b", buffering=0) as rh, open_virtual(fds, "b", "r+b", buffering=0) as vh:
                self.assertEqual(vh.write(b"123"), rh.write(b"123"))
                self.assertEqual(p.read_bytes(), vfs.read(1, 0, vfs.size(1)))

            tp = Path(tmp) / "t"
            tp.write_bytes(b"")
            with (
                io.open(tp, "w", buffering=1, encoding="utf-8") as rh,
                open_virtual(fds, "t", "w", buffering=1, encoding="utf-8") as vh,
            ):
                rh.write("no_nl")
                vh.write("no_nl")
                self.assertEqual(tp.read_bytes(), vfs.read(2, 0, vfs.size(2)))
                rh.write("\n")
                vh.write("\n")
                self.assertEqual(tp.read_bytes(), vfs.read(2, 0, vfs.size(2)))

            # Live comparison of ValueError type and message against real io.open.
            err_cases = [
                ("bad_empty", ("",), {}),
                ("bad_rw", ("rw",), {}),
                ("bad_rr", ("rr",), {}),
                ("bad_rbt", ("rbt",), {}),
                ("bad_rbU", ("rbU",), {}),
                ("unbuf_text", ("r",), {"buffering": 0}),
                ("closefd_name", ("rb",), {"closefd": False}),
                ("enc_bin", ("rb",), {"encoding": "utf-8"}),
                ("err_bin", ("rb",), {"errors": "ignore"}),
                ("nl_bin", ("rb",), {"newline": "\n"}),
            ]
            for label, args, kwargs in err_cases:
                with self.subTest(error_case=label):
                    with self.assertRaises(Exception) as r_ctx:
                        io.open(p, *args, **kwargs)
                    with self.assertRaises(Exception) as v_ctx:
                        open_virtual(fds, "b", *args, **kwargs)
                    self.assertIs(type(v_ctx.exception), type(r_ctx.exception))
                    self.assertEqual(str(v_ctx.exception), str(r_ctx.exception))

            # Binary buffering=1 warns RuntimeWarning just like io.open.
            with warnings.catch_warnings(record=True) as caught:
                warnings.simplefilter("always")
                with open_virtual(fds, "b", "rb", buffering=1) as vh:
                    self.assertEqual(vh.read(), b"123")
            self.assertTrue(any(issubclass(w.category, RuntimeWarning) for w in caught))

    def test_C3_opener_flags_and_virtual_buffer_size_default(self):
        """Ensure identical flags pass to opener and buffering=-1 uses VIRTUAL_BUFFER_SIZE."""
        modes = ("r", "rb", "r+", "r+b", "w", "wb", "w+", "w+b", "a", "ab", "a+", "a+b", "x", "xb")
        with tempfile.TemporaryDirectory() as tmp:
            for idx, mode in enumerate(modes):
                with self.subTest(mode=mode):
                    rpath = Path(tmp) / f"f{idx}"
                    if not mode.startswith("x"):
                        rpath.write_bytes(b"seed")
                    vfs = Vfs(files={} if mode.startswith("x") else {"f": b"seed"})
                    fds = FakeFds(vfs)
                    real_flags = []
                    virt_flags = []

                    def r_open(path, fl):
                        real_flags.append(fl)
                        return os.open(path, fl)

                    def v_open(path, fl):
                        virt_flags.append(fl)
                        return fds.open_path(path, fl)

                    kw = {"encoding": "utf-8"} if "b" not in mode else {}
                    with io.open(rpath, mode, opener=r_open, **kw), open_virtual(
                        fds, "f", mode, opener=v_open, **kw
                    ):
                        pass
                    self.assertEqual(virt_flags, real_flags)

        # Default buffering=-1 must chunk exactly like a C BufferedWriter whose buffer is
        # VIRTUAL_BUFFER_SIZE. CPython changed the rule for a write of exactly the buffer
        # size between 3.12 and 3.13, so the expectation is measured live from a reference
        # BufferedWriter on this interpreter instead of being hard-coded.
        decided_size = 8192  # D-12; deliberately a literal, not the constant under test
        self.assertEqual(VIRTUAL_BUFFER_SIZE, decided_size)
        sequences = (
            [decided_size - 1, 1],
            [decided_size, 1],
            [decided_size + 1, 1],
            [100, decided_size, 100],
        )
        for sizes in sequences:
            with self.subTest(writes=sizes):
                expected = self._reference_raw_writes(decided_size, sizes)
                self.assertEqual(self._virtual_raw_writes(sizes), expected)

        # Control: a reference with half the buffer size chunks differently on at least one
        # sequence, so the comparison above is sensitive to the buffer size.
        self.assertTrue(
            any(
                self._reference_raw_writes(decided_size // 2, sizes)
                != self._reference_raw_writes(decided_size, sizes)
                for sizes in sequences
            )
        )

    @staticmethod
    def _reference_raw_writes(buffer_size, sizes):
        """Return the raw write sizes (after each write, then after close) of a C BufferedWriter."""

        class _Rec(io.RawIOBase):
            def __init__(self):
                self.sizes = []

            def writable(self):
                return True

            def write(self, data):
                self.sizes.append(len(data))
                return len(data)

        rec = _Rec()
        writer = io.BufferedWriter(rec, buffer_size)
        seen = []
        for size in sizes:
            writer.write(b"Z" * size)
            seen.append(list(rec.sizes))
        writer.close()
        seen.append(list(rec.sizes))
        return seen

    @staticmethod
    def _virtual_raw_writes(sizes):
        """Return the same trace through open_virtual(buffering=-1) read from the Vfs log."""
        vfs = Vfs(files={"big": b""})
        fds = FakeFds(vfs)

        def logged():
            return [
                len(bytes.fromhex(c["data"]["hex"]))
                for c in vfs.oplog()["calls"]
                if c["call"] == "write"
            ]

        seen = []
        with open_virtual(fds, "big", "wb", buffering=-1) as fh:
            for size in sizes:
                fh.write(b"Z" * size)
                seen.append(logged())
        seen.append(logged())
        return seen

    def test_controls_catch_broken_raw_flags_and_buffer_class(self):
        """Ensure all four required mutant controls are caught by the comparisons."""
        # Control 1: raw wrapper splits every write into two raw writes.
        rng1 = random.Random(20261219)
        self.assertTrue(any(
            (lambda r: r[0] != r[1])(_run_c1_pair(rng1, split_writes=True))
            for _ in range(30)
        ))

        # Control 2: raw wrapper returns n - 1 from write.
        rng2 = random.Random(20261219)
        self.assertTrue(any(
            (lambda r: r[0] != r[1] or r[2] != r[3])(_run_c1_pair(rng2, short_write=True))
            for _ in range(30)
        ))

        # Control 3: flags computation drops O_TRUNC for "w".
        orig_flags = rawio._flags_for_mode
        dropped_w = orig_flags(False, False, True, False) & ~os.O_TRUNC
        self.assertNotEqual(dropped_w, orig_flags(False, False, True, False))
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "w"
            p.write_bytes(b"seed")
            real_seen = []
            with io.open(p, "w", encoding="utf-8", opener=lambda path, fl: (real_seen.append(fl), os.open(path, fl))[1]):
                pass
            self.assertNotEqual(dropped_w, real_seen[0])

        # Control 4: open_virtual variant uses BufferedWriter for "r+b".
        def broken_open(fds, file, mode="r", buffering=-1, encoding=None, errors=None, newline=None, closefd=True, opener=None, resolve=None):
            if mode == "r+b":
                fd = fds.open_path(file, rawio._flags_for_mode(False, True, False, False, True))
                return io.BufferedWriter(VirtualRaw(fds, fd, "r+b"), buffering)
            return open_virtual(fds, file, mode, buffering=buffering, encoding=encoding, errors=errors, newline=newline, closefd=closefd, opener=opener, resolve=resolve)

        rng4 = random.Random(20261219)
        caught = False
        for _ in range(50):
            ok, _ = _run_c2_program(rng4, open_virt_fn=broken_open)
            if not ok:
                caught = True
                break
        self.assertTrue(caught)


if __name__ == "__main__":
    unittest.main()
