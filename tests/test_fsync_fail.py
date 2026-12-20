"""Tests for fsync_fail injection, S9 golden parity, replay ff key, and CLI validation."""

import base64
import contextlib
import errno
import io
import json
import os
from pathlib import Path
import unittest
from unittest import mock

from blackoutpy import check_saver, cli, explore, replay, run_recorded
from blackoutpy.errors import UsageError
from blackoutpy.replay import decode_replay_token
from examples import gallery


REPO_ROOT = Path(__file__).resolve().parent.parent
GOLDEN_PATH = REPO_ROOT / "tests" / "golden_verdicts.json"


def _load_json(path):
    with open(path, "rb") as fh:
        return json.loads(fh.read().decode("utf-8"))


def _save_s5_two_fsyncs(path, value):
    dirpath = os.path.dirname(path)
    log_path = os.path.join(dirpath, "log.txt")
    with open(log_path, "wb") as lf:
        lf.write(b"entry")
        lf.flush()
        os.fsync(lf.fileno())
    tmp = os.path.join(dirpath, "state.json.tmp")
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


def _save_swallows_eio_and_continues(path, value):
    dirpath = os.path.dirname(path)
    tmp = os.path.join(dirpath, "state.json.tmp")
    with open(tmp, "wb") as fh:
        fh.write(json.dumps(value).encode("utf-8"))
        fh.flush()
        try:
            os.fsync(fh.fileno())
        except OSError:
            pass
    os.replace(tmp, path)
    dfd = os.open(dirpath, os.O_RDONLY)
    try:
        os.fsync(dfd)
    finally:
        os.close(dfd)


def _save_s9_settings(path, value):
    dirpath = os.path.dirname(path)
    tmp = os.path.join(dirpath, "state.json.tmp")
    with open(tmp, "wb") as fh:
        fh.write(json.dumps(value).encode("utf-8"))
        fh.flush()
        try:
            os.fsync(fh.fileno())
        except OSError:
            os.fsync(fh.fileno())
    os.replace(tmp, path)
    dfd = os.open(dirpath, os.O_RDONLY)
    try:
        os.fsync(dfd)
    finally:
        os.close(dfd)


def _encode_raw_token(payload):
    raw = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    return "bp1." + base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _extract_token(report_text, prop_name):
    lines = report_text.splitlines()
    in_block = False
    for line in lines:
        if line.startswith(f"{prop_name} failure:"):
            in_block = True
        elif in_block and line.startswith("replay token: "):
            return line.split("replay token: ", 1)[1]
    raise AssertionError(f"no replay token found for {prop_name} in:\n{report_text}")


class FsyncFailTests(unittest.TestCase):
    """Acceptance tests A to G for fsync_fail injection and S9."""

    def test_A_s9_matches_golden_oplog_and_verdicts_with_safe_twin(self):
        """S9 real code with fsync_fail=1 matches golden oplog and all 6 UNSAFE columns; None is SAFE."""
        golden = json.loads(GOLDEN_PATH.read_text(encoding="utf-8"))
        entry = next(s for s in golden["savers"] if s["id"] == "S9")
        spec = gallery.LOG_GALLERY["S9"]
        setup = entry["oplog"]["setup"]
        files = {p: bytes.fromhex(v["hex"]) for p, v in setup["files"].items()}

        run_fail = run_recorded(spec["save"], dirs=setup["dirs"], files=files, fsync_fail=1)
        self.assertEqual(
            json.dumps(run_fail.oplog, sort_keys=True),
            json.dumps(entry["oplog"], sort_keys=True),
        )
        for torn in (False, True):
            for model in ("strict", "relaxed"):
                res_f = explore(
                    spec["save"], spec["checks"], setup=spec["setup"], model=model, torn=torn, fsync_fail=1
                )
                self.assertEqual(res_f.verdicts["ATOMICITY"].status, "UNSAFE")
                self.assertEqual(res_f.verdicts["DURABILITY"].status, "UNSAFE")
            res_ok = explore(
                spec["save"], spec["checks"], setup=spec["setup"], model="both", torn=torn, fsync_fail=None
            )
            self.assertEqual(res_ok.verdicts["ATOMICITY"].status, "SAFE")
            self.assertEqual(res_ok.verdicts["DURABILITY"].status, "SAFE")

    def test_B_swallow_eio_unsafe_and_escape_safe_with_note(self):
        """Swallowing EIO fails durability; letting EIO escape S5 gives SAFE with escaped note."""
        rep_sw = check_saver(_save_swallows_eio_and_continues, _load_json, {"k": 1}, {"k": 2}, fsync_fail=1)
        self.assertEqual(rep_sw.verdicts["DURABILITY"].text, "UNSAFE")
        self.assertIn("fsync-fail:  call 1 of 1 raised EIO", rep_sw.text)
        self.assertNotIn("did not catch it", rep_sw.text)

        rep_esc = check_saver(gallery.s5_save, _load_json, {"k": 1}, {"k": 2}, fsync_fail=1)
        self.assertEqual(rep_esc.exit_code, 0)
        self.assertEqual(rep_esc.verdicts["ATOMICITY"].text, "SAFE")
        self.assertEqual(rep_esc.verdicts["DURABILITY"].text, "SAFE")
        self.assertIn("fsync-fail:  call 1 of 1 raised EIO and save() did not catch it", rep_esc.text)

    def test_C_each_ignores_dir_fsync_and_combines_worst(self):
        """each lists 1 call for S5 (ignoring dir fsync) and 2 lines for a two-fsync saver."""
        rep_s5 = check_saver(gallery.s5_save, _load_json, {"k": 1}, {"k": 2}, fsync_fail="each")
        self.assertIn("fsync-fail:  each of 1 file fsync calls fails once, in turn", rep_s5.text)
        self.assertIn("  call 1 (data/state.json.tmp): ATOMICITY SAFE, DURABILITY SAFE", rep_s5.text)
        self.assertNotIn("  call 2 ", rep_s5.text)

        rep_two = check_saver(_save_s5_two_fsyncs, _load_json, {"k": 1}, {"k": 2}, fsync_fail="each")
        self.assertIn("fsync-fail:  each of 2 file fsync calls fails once, in turn", rep_two.text)
        self.assertIn("  call 1 (data/log.txt):", rep_two.text)
        self.assertIn("  call 2 (data/state.json.tmp):", rep_two.text)

        def _save_first_swallows_second_retries(path, value):
            dirpath = os.path.dirname(path)
            log_path = os.path.join(dirpath, "log.txt")
            with open(log_path, "wb") as lf:
                lf.write(b"entry")
                lf.flush()
                try:
                    os.fsync(lf.fileno())
                except OSError:
                    os.fsync(lf.fileno())
            tmp = os.path.join(dirpath, "state.json.tmp")
            with open(tmp, "wb") as fh:
                fh.write(json.dumps(value).encode("utf-8"))
                fh.flush()
                try:
                    os.fsync(fh.fileno())
                except OSError:
                    os.fsync(fh.fileno())
            os.replace(tmp, path)
            dfd = os.open(dirpath, os.O_RDONLY)
            try:
                os.fsync(dfd)
            finally:
                os.close(dfd)

        rep_mix = check_saver(
            _save_first_swallows_second_retries, _load_json, {"k": 1}, {"k": 2}, fsync_fail="each"
        )
        self.assertEqual(rep_mix.verdicts["ATOMICITY"].text, "UNSAFE")
        self.assertEqual(rep_mix.verdicts["DURABILITY"].text, "UNSAFE")
        self.assertIn("  call 1 (data/log.txt): ATOMICITY SAFE, DURABILITY SAFE", rep_mix.text)
        self.assertIn("  call 2 (data/state.json.tmp): ATOMICITY UNSAFE, DURABILITY UNSAFE", rep_mix.text)
        tok = _extract_token(rep_mix.text, "ATOMICITY")
        self.assertEqual(decode_replay_token(tok).get("ff"), 2)

    def test_D_replay_ff_key_roundtrip_and_corrupt_controls(self):
        """Token with ff replays identically; tokens without ff omit it and still replay."""
        rep_s9 = check_saver(_save_s9_settings, _load_json, {"k": 1}, {"k": 2}, fsync_fail=1)
        self.assertEqual(rep_s9.exit_code, 1)
        tok_s9 = _extract_token(rep_s9.text, "ATOMICITY")
        self.assertEqual(decode_replay_token(tok_s9).get("ff"), 1)
        rep_replay = replay(tok_s9, _save_s9_settings, _load_json, {"k": 1}, {"k": 2})
        self.assertEqual(rep_replay.exit_code, 1)
        self.assertTrue(rep_replay.text.startswith(f"replay:     reproduced token {tok_s9[:20]}...\n"))

        # Existing failure block from S1 has no ff key and still replays.
        rep_s1 = check_saver(gallery.s1_save, _load_json, {"k": 1}, {"k": 2})
        tok_s1 = _extract_token(rep_s1.text, "ATOMICITY")
        self.assertNotIn("ff", decode_replay_token(tok_s1))
        self.assertEqual(replay(tok_s1, gallery.s1_save, _load_json, {"k": 1}, {"k": 2}).exit_code, 1)

        # Corrupt ff values produce exact UsageError message.
        base = {"v": 1, "k": 1, "log": "0" * 16, "model": "strict", "seed": 0, "torn": False, "world": []}
        for bad_ff in (0, -1, True, "1", 1.5, None):
            with self.subTest(ff=bad_ff):
                bad_tok = _encode_raw_token({**base, "ff": bad_ff})
                with self.assertRaises(UsageError) as ctx:
                    decode_replay_token(bad_tok)
                self.assertEqual(
                    str(ctx.exception),
                    "replay token is damaged: key 'ff' must be a positive integer",
                )

    def test_E_cli_fsync_fail_valid_and_invalid_values(self):
        """CLI --fsync-fail accepts 1/each and rejects 0, x, and out-of-range N."""
        gal = str(Path("examples") / "gallery.py")

        def _call(argv):
            out_buf = io.StringIO()
            err_buf = io.StringIO()
            with contextlib.redirect_stdout(out_buf), contextlib.redirect_stderr(err_buf):
                rc = cli.main(argv)
            return rc, out_buf.getvalue(), err_buf.getvalue()

        rc1, out1, err1 = _call([
            "check", f"{gal}:s5_save", "load", "--old", '{"a": 1}', "--new", '{"a": 2}', "--fsync-fail", "1"
        ])
        self.assertEqual(rc1, 0, msg=err1)
        self.assertIn("fsync-fail:  call 1 of 1 raised EIO and save() did not catch it", out1)

        rce, oute, erre = _call([
            "check", f"{gal}:s5_save", "load", "--old", '{"a": 1}', "--new", '{"a": 2}', "--fsync-fail", "each"
        ])
        self.assertEqual(rce, 0, msg=erre)
        self.assertIn("fsync-fail:  each of 1 file fsync calls fails once, in turn", oute)

        for bad in ("0", "x"):
            with self.subTest(bad=bad):
                rc, _out, err = _call([
                    "check", f"{gal}:s5_save", "load", "--old", '{"a": 1}', "--new", '{"a": 2}',
                    "--fsync-fail", bad,
                ])
                self.assertEqual(rc, 2)
                self.assertIn(
                    f"invalid value for --fsync-fail: '{bad}' (expected a positive integer or 'each')",
                    err,
                )

        # N=3 on a 2-file-fsync saver fails with exact message.
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "two_fsync.py"
            p.write_text(
                "import json, os\n"
                "def save(path, value):\n"
                "    d = os.path.dirname(path)\n"
                "    with open(os.path.join(d, 'log.txt'), 'wb') as lf:\n"
                "        lf.write(b'e'); lf.flush(); os.fsync(lf.fileno())\n"
                "    t = os.path.join(d, 'state.json.tmp')\n"
                "    with open(t, 'wb') as fh:\n"
                "        fh.write(json.dumps(value).encode('utf-8')); fh.flush(); os.fsync(fh.fileno())\n"
                "    os.replace(t, path)\n"
                "def load(path):\n"
                "    with open(path, 'rb') as fh: return json.loads(fh.read().decode('utf-8'))\n",
                encoding="utf-8",
                newline="\n",
            )
            rc3, _out3, err3 = _call([
                "check", f"{p}:save", "load", "--old", '{"a": 1}', "--new", '{"a": 2}', "--fsync-fail", "3"
            ])
            self.assertEqual(rc3, 2)
            self.assertIn("the run has only 2 file fsync calls; --fsync-fail 3 never fires", err3)

    def test_F_control_recording_fail_false_flips_s9_to_safe(self):
        """Known-bad control: recording the failed fsync with fail=False flips S9 to SAFE."""
        from blackoutpy import vfs as vfs_mod

        orig_fsync = vfs_mod.Vfs.fsync

        def _drop_fail_flag(self, inode, fail=False):
            del fail
            return orig_fsync(self, inode, fail=False)

        spec = gallery.LOG_GALLERY["S9"]
        with mock.patch.object(vfs_mod.Vfs, "fsync", _drop_fail_flag):
            res = explore(spec["save"], spec["checks"], setup=spec["setup"], model="both", fsync_fail=1)
        self.assertEqual(res.verdicts["ATOMICITY"].status, "SAFE")
        self.assertEqual(res.verdicts["DURABILITY"].status, "SAFE")

    def test_G_eio_measured_live_and_dir_fsync_not_counted(self):
        """Injected error matches live errno.EIO / os.strerror; dir fsync is never counted."""
        captured = []

        def _capture_eio(root):
            dirpath = os.path.join(root, "d")
            p = os.path.join(dirpath, "f")
            with open(p, "wb") as fh:
                fh.write(b"abc")
                fh.flush()
                try:
                    os.fsync(fh.fileno())
                except OSError as exc:
                    captured.append((exc.errno, exc.strerror))
            dfd = os.open(dirpath, os.O_RDONLY)
            try:
                os.fsync(dfd)
            finally:
                os.close(dfd)

        run = run_recorded(_capture_eio, dirs=("d",), fsync_fail=1)
        self.assertEqual(captured, [(errno.EIO, os.strerror(errno.EIO)), (errno.EIO, os.strerror(errno.EIO))])
        self.assertEqual(len(run.fsync_calls), 1)


if __name__ == "__main__":
    unittest.main()
