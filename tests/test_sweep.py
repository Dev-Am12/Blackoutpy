"""Tests for scoped one-level alias sweeping and restoration (step 3.2b)."""

import importlib
import json
import os
from os import fsync as ALIASED_FSYNC, replace as ALIASED_REPLACE
import sys
import tempfile
from tempfile import NamedTemporaryFile as ALIASED_NTF
import unittest

from blackoutpy import check_saver, run_recorded
from blackoutpy.errors import UnsupportedCallError


def _load_json(path):
    with open(path, "rb") as fh:
        return json.loads(fh.read().decode("utf-8"))


def _save_attr_s4(path, value):
    tmp = path + ".tmp"
    with open(tmp, "wb") as fh:
        fh.write(json.dumps(value).encode("utf-8"))
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


def _save_attr_s5(path, value):
    dirpath = os.path.dirname(path)
    tmp = path + ".tmp"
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


def _save_from_import_s4(path, value):
    tmp = path + ".tmp"
    with open(tmp, "wb") as fh:
        fh.write(json.dumps(value).encode("utf-8"))
        fh.flush()
        ALIASED_FSYNC(fh.fileno())
    ALIASED_REPLACE(tmp, path)


def _save_from_import_ntf_s5(path, value):
    dirpath = os.path.dirname(path)
    with ALIASED_NTF(mode="wb", dir=dirpath, delete=False) as fh:
        tmp = fh.name
        fh.write(json.dumps(value).encode("utf-8"))
        fh.flush()
        ALIASED_FSYNC(fh.fileno())
    ALIASED_REPLACE(tmp, path)
    dfd = os.open(dirpath, os.O_RDONLY)
    try:
        ALIASED_FSYNC(dfd)
    finally:
        os.close(dfd)


def _save_default_arg_s4(path, value, _fsync=os.fsync, _replace=os.replace):
    tmp = path + ".tmp"
    with open(tmp, "wb") as fh:
        fh.write(json.dumps(value).encode("utf-8"))
        fh.flush()
        _fsync(fh.fileno())
    _replace(tmp, path)


def _make_closure_saver():
    cap_fsync = os.fsync
    cap_replace = os.replace

    def _save(path, value):
        tmp = path + ".tmp"
        with open(tmp, "wb") as fh:
            fh.write(json.dumps(value).encode("utf-8"))
            fh.flush()
            cap_fsync(fh.fileno())
        cap_replace(tmp, path)

    return _save


class _Holder:
    replace_fn = staticmethod(os.replace)
    fsync_fn = os.fsync

    @classmethod
    def save(cls, path, value):
        tmp = path + ".tmp"
        with open(tmp, "wb") as fh:
            fh.write(json.dumps(value).encode("utf-8"))
            fh.flush()
            cls.fsync_fn(fh.fileno())
        cls.replace_fn(tmp, path)


_HIDDEN_OPS = {"replace": os.replace}


class SweepTests(unittest.TestCase):
    """Acceptance A and B for blackoutpy.sweep."""

    def test_A_aliased_savers_match_attribute_twins(self):
        """from-import, tempfile alias, default arg, closure, and class attr match twins."""
        old_val, new_val = {"k": 1}, {"k": 2}
        ref_s4 = check_saver(_save_attr_s4, _load_json, old_val, new_val)
        ref_s5 = check_saver(_save_attr_s5, _load_json, old_val, new_val)

        for label, saver, ref in (
            ("from_import_s4", _save_from_import_s4, ref_s4),
            ("from_import_ntf_s5", _save_from_import_ntf_s5, ref_s5),
            ("default_arg_s4", _save_default_arg_s4, ref_s4),
            ("closure_s4", _make_closure_saver(), ref_s4),
            ("class_attr_s4", _Holder.save, ref_s4),
        ):
            with self.subTest(saver=label):
                rep = check_saver(saver, _load_json, old_val, new_val)
                self.assertEqual(rep.verdicts["ATOMICITY"].text, ref.verdicts["ATOMICITY"].text)
                self.assertEqual(rep.verdicts["DURABILITY"].text, ref.verdicts["DURABILITY"].text)

    def test_A_control_hidden_dict_alias_not_rebound_triggers_tripwire(self):
        """Deeper alias in a dict is not swept; tripwire catches the escaped os.rename."""
        with tempfile.TemporaryDirectory() as tmp:
            a = os.path.join(tmp, "a")
            b = os.path.join(tmp, "b")
            with open(a, "wb") as fh:
                fh.write(b"x")

            def sneaky(_root):
                _HIDDEN_OPS["replace"](a, b)

            with self.assertRaises(UnsupportedCallError) as ctx:
                run_recorded(sneaky)
            self.assertIn("os.rename", str(ctx.exception))
            self.assertTrue(os.path.exists(a))
            self.assertFalse(os.path.exists(b))

    def test_B_restoration_after_success_and_failure(self):
        """Globals, defaults, closure cells, and class attrs restore identically."""
        closure_saver = _make_closure_saver()
        orig_global = ALIASED_FSYNC
        orig_ntf = ALIASED_NTF
        orig_defaults = _save_default_arg_s4.__defaults__
        orig_cells = [c.cell_contents for c in closure_saver.__closure__]
        orig_cls_fsync = _Holder.__dict__["fsync_fn"]

        check_saver(_save_from_import_ntf_s5, _load_json, {"k": 1}, {"k": 2})
        check_saver(_save_default_arg_s4, _load_json, {"k": 1}, {"k": 2})
        check_saver(closure_saver, _load_json, {"k": 1}, {"k": 2})
        check_saver(_Holder.save, _load_json, {"k": 1}, {"k": 2})

        self.assertIs(ALIASED_FSYNC, orig_global)
        self.assertIs(ALIASED_NTF, orig_ntf)
        self.assertEqual(_save_default_arg_s4.__defaults__, orig_defaults)
        self.assertEqual([c.cell_contents for c in closure_saver.__closure__], orig_cells)
        self.assertIs(_Holder.__dict__["fsync_fn"], orig_cls_fsync)

        def fail_with_alias(root):
            ALIASED_REPLACE(os.path.join(root, "a"), os.path.join(root, "b"))
            raise RuntimeError("boom")

        with self.assertRaises(Exception):
            run_recorded(fail_with_alias)
        self.assertIs(ALIASED_REPLACE, os.replace)

    def test_E_lazy_stdlib_import_inside_save_writes_no_pyc(self):
        """Lazy import inside save() works without tripping the audit hook or writing .pyc."""
        target_mod = "colorsys"
        saved_mod = sys.modules.pop(target_mod, None)
        self.assertNotIn(target_mod, sys.modules)
        try:
            def save_lazy(path, value):
                import colorsys
                _ = colorsys.rgb_to_hsv(1.0, 0.0, 0.0)
                with open(path, "wb") as fh:
                    fh.write(json.dumps(value).encode("utf-8"))

            prev_dwb = sys.dont_write_bytecode
            rep = check_saver(save_lazy, _load_json, {"k": 1}, {"k": 2})
            self.assertEqual(sys.dont_write_bytecode, prev_dwb)
            self.assertEqual(rep.verdicts["ATOMICITY"].text, "UNSAFE")
        finally:
            if saved_mod is not None:
                sys.modules[target_mod] = saved_mod
            else:
                importlib.import_module(target_mod)


if __name__ == "__main__":
    unittest.main()
