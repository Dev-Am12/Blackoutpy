"""Tests for replay token decoding, API, CLI, seed replay, corrupt tokens, and cp1252."""

import base64
import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
import uuid

import blackoutpy
from blackoutpy import check_saver, cli, explore, replay, run_recorded
from blackoutpy.errors import UsageError
from blackoutpy.replay import decode_replay_token, replay_recorded
from examples import gallery


REPO_ROOT = Path(__file__).resolve().parent.parent


def _encode_raw_token(payload, prefix="bp1."):
    raw = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    return prefix + base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _extract_tokens(report_text):
    return [
        line.split("replay token: ", 1)[1]
        for line in report_text.splitlines()
        if line.startswith("replay token: ")
    ]


def _extract_block(report_text, prop_name):
    marker = f"{prop_name} failure: smallest failing timeline"
    lines = report_text.splitlines()
    start = next(i for i, ln in enumerate(lines) if ln.startswith(marker))
    end = start
    while end < len(lines) and not lines[end].startswith("replay token: "):
        end += 1
    return "\n" + "\n".join(lines[start : end + 1]) + "\n"


def _save_s5_uuid_buggy(path, value):
    dirpath = os.path.dirname(path)
    tmp = os.path.join(dirpath, f"{uuid.uuid4().hex}.tmp")
    with open(tmp, "wb") as fh:
        fh.write(json.dumps(value).encode("utf-8"))
    os.replace(tmp, path)


def _save_s5_uuid_changed(path, value):
    dirpath = os.path.dirname(path)
    tmp = os.path.join(dirpath, f"{uuid.uuid4().hex}.tmp")
    with open(tmp, "wb") as fh:
        fh.write(json.dumps(value).encode("utf-8"))
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


class ReplayTests(unittest.TestCase):
    """Acceptance A to G for step 3.6b."""

    def test_A_replay_s1_s3_and_s6_torn_match_original_blocks(self):
        """Replaying S1, S3 durability, and torn S6 tokens reproduces original blocks byte-for-byte."""
        old = {"k": 1}
        new = {"k": 2}
        rep_s1 = check_saver(gallery.s1_save, gallery.load, old, new)
        tok_s1_a, tok_s1_d = _extract_tokens(rep_s1.text)

        r_a = replay(tok_s1_a, gallery.s1_save, gallery.load, old, new)
        self.assertEqual(r_a.exit_code, 1)
        self.assertTrue(r_a.text.startswith(f"replay:     reproduced token {tok_s1_a[:20]}...\n"))
        self.assertTrue(r_a.text.endswith(_extract_block(rep_s1.text, "ATOMICITY")))

        r_d = replay(tok_s1_d, gallery.s1_save, gallery.load, old, new)
        self.assertEqual(r_d.exit_code, 1)
        self.assertTrue(r_d.text.endswith(_extract_block(rep_s1.text, "DURABILITY")))

        rep_s3 = check_saver(gallery.s3_save, gallery.load, old, new, model="relaxed")
        _, tok_s3_d = _extract_tokens(rep_s3.text)
        r_s3 = replay(tok_s3_d, gallery.s3_save, gallery.load, old, new)
        self.assertEqual(r_s3.exit_code, 1)
        self.assertTrue(r_s3.text.endswith(_extract_block(rep_s3.text, "DURABILITY")))

        # S6 with torn=True through explore-level replay_recorded.
        s6 = gallery.LOG_GALLERY["S6"]
        exp_s6 = explore(s6["save"], s6["checks"], setup=s6["setup"], model="both", torn=True)
        from blackoutpy.report import build_saver_report

        rep_s6 = build_saver_report("s6_save", "root", "path,value", "default", "read_log6", b"", exp_s6)
        tok_s6 = _extract_tokens(rep_s6.text)[0]
        recorded_s6 = run_recorded(s6["save"], dirs=s6["setup"]["dirs"], files=s6["setup"]["files"])
        r_s6 = replay_recorded(tok_s6, recorded_s6, s6["checks"])
        self.assertEqual(r_s6.exit_code, 1)
        self.assertTrue(r_s6.text.endswith(_extract_block(rep_s6.text, "ATOMICITY")))

    def test_B_corrupt_tokens_raise_exact_usage_errors(self):
        """Every corrupt token shape exits 2 with its exact named message and no traceback."""
        rep = check_saver(gallery.s1_save, gallery.load, {"k": 1}, {"k": 2})
        good_tok = _extract_tokens(rep.text)[0]
        good_payload = decode_replay_token(good_tok)

        cases = [
            ("bad_prefix", "xx1.abc", "not a replay token: expected text that starts with bp1."),
            ("not_base64", "bp1.!!!not-base64!!!", "replay token is damaged:"),
            ("not_json", "bp1." + base64.urlsafe_b64encode(b"{nope").rstrip(b"=").decode("ascii"), "replay token is damaged:"),
            ("wrong_version", _encode_raw_token({**good_payload, "v": 2}), "replay token has version 2; this Blackoutpy reads version 1"),
            ("missing_key", _encode_raw_token({k: v for k, v in good_payload.items() if k != "model"}), "replay token is damaged:"),
            ("wrong_type_k", _encode_raw_token({**good_payload, "k": "1"}), "replay token is damaged:"),
            ("wrong_type_torn", _encode_raw_token({**good_payload, "torn": "yes"}), "replay token is damaged:"),
            ("k_out_of_range", _encode_raw_token({**good_payload, "k": 99}), "replay token is damaged:"),
            ("world_out_of_range", _encode_raw_token({**good_payload, "world": [999]}), "replay token is damaged:"),
        ]
        for label, tok, expected_sub in cases:
            with self.subTest(case=label):
                out_buf = io.StringIO()
                err_buf = io.StringIO()
                with contextlib.redirect_stdout(out_buf), contextlib.redirect_stderr(err_buf):
                    rc = cli.main([
                        "replay", tok, "examples/gallery.py:s1_save", "load",
                        "--old", '{"k": 1}', "--new", '{"k": 2}',
                    ])
                self.assertEqual(rc, 2, msg=err_buf.getvalue())
                self.assertTrue(err_buf.getvalue().startswith("blackoutpy: error: "), msg=err_buf.getvalue())
                self.assertIn(expected_sub, err_buf.getvalue())
                self.assertNotIn("Traceback", err_buf.getvalue())

    def test_C_stale_token_fingerprint_mismatch_and_no_longer_fails(self):
        """Replaying S1 token on s3_save reports fingerprint mismatch; passing load reports no longer fails."""
        rep = check_saver(gallery.s1_save, gallery.load, {"k": 1}, {"k": 2})
        tok_s1 = _extract_tokens(rep.text)[0]

        with self.assertRaises(UsageError) as ctx:
            replay(tok_s1, gallery.s3_save, lambda p: gallery.load(p), {"k": 1}, {"k": 2})
        self.assertIn("operation fingerprint differs", str(ctx.exception))
        self.assertIn("PYTHONHASHSEED=0", str(ctx.exception))

        # Same fingerprint (same saver) but load no longer fails on the recorded world.
        def _forgiving_load(path):
            try:
                return gallery.load(path)
            except Exception:
                return {"k": 1}

        with self.assertRaises(UsageError) as ctx2:
            replay(tok_s1, gallery.s1_save, _forgiving_load, {"k": 1}, {"k": 2})
        self.assertIn("no longer fails", str(ctx2.exception))

    def test_D_G_subprocess_and_cp1252_match_api_block(self):
        """Subprocess replay under UTF-8 and cp1252 matches exit code 1 and block text."""
        rep = check_saver(gallery.s1_save, gallery.load, {"k": 1}, {"k": 2})
        tok = _extract_tokens(rep.text)[0]
        api_rep = replay(tok, gallery.s1_save, gallery.load, {"k": 1}, {"k": 2})

        outputs = []
        for enc in ("utf-8", "cp1252"):
            env = dict(os.environ)
            env["PYTHONIOENCODING"] = enc
            proc = subprocess.run(
                [
                    sys.executable, "-m", "blackoutpy", "replay", tok,
                    "examples/gallery.py:s1_save", "load",
                    "--old", '{"k": 1}', "--new", '{"k": 2}',
                ],
                cwd=str(REPO_ROOT),
                capture_output=True,
                env=env,
                check=False,
            )
            self.assertEqual(proc.returncode, 1, msg=proc.stderr.decode("utf-8", "replace"))
            text = proc.stdout.decode("utf-8", "replace").replace("\r\n", "\n")
            self.assertEqual(text, api_rep.text)
            outputs.append(text)
        self.assertEqual(outputs[0], outputs[1])

    def test_F_seed_from_token_replays_uuid4_saver_and_detects_change(self):
        """uuid4 saver checked with seed=7 replays identically from token; changed saver mismatches."""
        rep = check_saver(_save_s5_uuid_buggy, gallery.load, {"a": 1}, {"a": 2}, seed=7)
        tok = _extract_tokens(rep.text)[0]
        payload = decode_replay_token(tok)
        self.assertEqual(payload["seed"], 7)

        r_ok = replay(tok, _save_s5_uuid_buggy, gallery.load, {"a": 1}, {"a": 2})
        self.assertEqual(r_ok.exit_code, 1)
        self.assertTrue(r_ok.text.endswith(_extract_block(rep.text, "ATOMICITY")))

        with self.assertRaises(UsageError) as ctx:
            replay(tok, _save_s5_uuid_changed, gallery.load, {"a": 1}, {"a": 2})
        self.assertIn("operation fingerprint differs", str(ctx.exception))

        self.assertIs(blackoutpy.replay, replay)

    def test_G_replay_refuses_too_many_torn_candidates_and_control(self):
        """Token with >65536 torn combinations exits 2 fast without calling is_legal_world."""
        import base64
        import importlib
        import time
        from unittest import mock

        replay_mod = importlib.import_module("blackoutpy.replay")
        from blackoutpy.model import load_oplog
        from blackoutpy.report import oplog_fingerprint
        from blackoutpy.session import ack, run_recorded

        def save_40(path, value):
            with open(path, "wb", buffering=0) as fh:
                for _ in range(39):
                    fh.write(b"X" * 2048)
                fh.write(json.dumps(value).encode("utf-8").ljust(2048))

        def load_40(path):
            with open(path, "rb") as fh:
                return json.loads(fh.read()[-2048:].decode("utf-8"))

        run = run_recorded(
            lambda r: (save_40(os.path.join(r, "data", "state.json"), {"a": 2}), ack("new")),
            dirs=("data",),
            files={"data/state.json": b"X" * (39 * 2048) + b'{"a": 1}'.ljust(2048)},
        )
        log = load_oplog(run.oplog)
        w_ids = [op.op_id for op in log.micro_ops if op.kind == "W"][:30]
        payload = {
            "v": 1,
            "k": len(log.calls),
            "log": oplog_fingerprint(run.oplog),
            "model": "relaxed",
            "seed": 0,
            "torn": True,
            "world": w_ids,
        }
        raw = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
        tok = "bp1." + base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")

        def _boom(*_args, **_kwargs):
            raise AssertionError("is_legal_world must not be called above cap")

        t0 = time.monotonic()
        with mock.patch.object(replay_mod, "is_legal_world", side_effect=_boom):
            with self.assertRaises(UsageError) as ctx:
                replay(tok, save_40, load_40, {"a": 1}, {"a": 2})
        elapsed = time.monotonic() - t0
        self.assertLess(elapsed, 5.0)
        self.assertEqual(
            str(ctx.exception),
            "replay token has too many torn-write combinations to replay (more than 65536); "
            "run check again for a fresh token",
        )

        # Control: raising MAX_REPLAY_CANDIDATES above 4**30 proves the guard stops is_legal_world.
        with (
            mock.patch.object(replay_mod, "MAX_REPLAY_CANDIDATES", 10 ** 20),
            mock.patch.object(replay_mod, "is_legal_world", side_effect=_boom),
        ):
            with self.assertRaises(AssertionError):
                replay(tok, save_40, load_40, {"a": 1}, {"a": 2})


if __name__ == "__main__":
    unittest.main()
