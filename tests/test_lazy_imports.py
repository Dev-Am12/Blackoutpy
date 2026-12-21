"""Subprocess tests ensuring lazily imported unmodelled modules are refused (step 6.0)."""

import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


REPO_ROOT = Path(__file__).resolve().parent.parent

_LOAD_FN = (
    "import json\n"
    "def load(path):\n"
    "    with open(path, 'rb') as f:\n"
    "        return json.loads(f.read().decode('utf-8'))\n"
)


def _run_check_subprocess(saver_code, tmp_dir):
    saver_path = Path(tmp_dir) / "saver_case.py"
    saver_path.write_text(saver_code + "\n" + _LOAD_FN, encoding="utf-8", newline="\n")
    env = dict(os.environ)
    env["PYTHONPATH"] = str(REPO_ROOT)
    return subprocess.run(
        [
            sys.executable, "-m", "blackoutpy", "check",
            f"{saver_path}:save", "load",
            "--old", '{"a": 1}', "--new", '{"a": 2}',
        ],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        timeout=30,
        check=False,
    )


class LazyImportRefusalTests(unittest.TestCase):
    """Acceptance A–E and allowed twin, each in a fresh Python subprocess."""

    def test_A_lazy_import_sqlite3_refused_without_creating_db(self):
        """Lazy 'import sqlite3' exits 2, names sqlite3.connect, and leaves no db."""
        with tempfile.TemporaryDirectory() as tmp:
            db = os.path.join(tmp, "a.db")
            code = (
                "def save(path, value):\n"
                "    import sqlite3\n"
                f"    con = sqlite3.connect({db!r})\n"
                "    con.execute('create table t (x)')\n"
                "    con.commit()\n"
                "    con.close()\n"
            )
            proc = _run_check_subprocess(code, tmp)
            self.assertFalse(os.path.exists(db), msg=f"real db created at {db}")
            self.assertEqual(proc.returncode, 2, msg=proc.stdout + proc.stderr)
            self.assertIn("sqlite3.connect", proc.stderr)

    def test_B_lazy_from_sqlite3_import_connect_refused_without_creating_db(self):
        """Lazy 'from sqlite3 import connect' exits 2, names sqlite3.connect, leaves no db."""
        with tempfile.TemporaryDirectory() as tmp:
            db = os.path.join(tmp, "b.db")
            code = (
                "def save(path, value):\n"
                "    from sqlite3 import connect\n"
                f"    con = connect({db!r})\n"
                "    con.execute('create table t (x)')\n"
                "    con.commit()\n"
                "    con.close()\n"
            )
            proc = _run_check_subprocess(code, tmp)
            self.assertFalse(os.path.exists(db), msg=f"real db created at {db}")
            self.assertEqual(proc.returncode, 2, msg=proc.stdout + proc.stderr)
            self.assertIn("sqlite3.connect", proc.stderr)

    def test_C_lazy_import_underscore_sqlite3_stopped_by_tripwire(self):
        """Lazy 'import _sqlite3' bypasses stubs and is stopped by the audit tripwire."""
        with tempfile.TemporaryDirectory() as tmp:
            db = os.path.join(tmp, "c.db")
            code = (
                "def save(path, value):\n"
                "    import _sqlite3\n"
                f"    con = _sqlite3.connect({db!r})\n"
                "    con.execute('create table t (x)')\n"
                "    con.commit()\n"
                "    con.close()\n"
            )
            proc = _run_check_subprocess(code, tmp)
            self.assertFalse(os.path.exists(db), msg=f"real db created at {db}")
            self.assertEqual(proc.returncode, 2, msg=proc.stdout + proc.stderr)
            self.assertIn("sqlite3.connect", proc.stderr)

    def test_D_lazy_subprocess_run_names_subprocess_popen(self):
        """Lazy subprocess.run exits 2 and stderr names subprocess.Popen."""
        with tempfile.TemporaryDirectory() as tmp:
            code = (
                "import sys\n"
                "def save(path, value):\n"
                "    import subprocess\n"
                "    subprocess.run([sys.executable, '-c', 'pass'])\n"
            )
            proc = _run_check_subprocess(code, tmp)
            self.assertEqual(proc.returncode, 2, msg=proc.stdout + proc.stderr)
            self.assertIn("subprocess.Popen", proc.stderr)

    def test_E_lazy_asyncio_run_names_asyncio_run(self):
        """Lazy asyncio.run exits 2 and stderr names asyncio.run."""
        with tempfile.TemporaryDirectory() as tmp:
            code = (
                "def save(path, value):\n"
                "    import asyncio\n"
                "    async def _noop():\n"
                "        return None\n"
                "    asyncio.run(_noop())\n"
            )
            proc = _run_check_subprocess(code, tmp)
            self.assertEqual(proc.returncode, 2, msg=proc.stdout + proc.stderr)
            self.assertIn("asyncio.run", proc.stderr)

    def test_twin_lazy_import_json_passes(self):
        """Allowed twin: lazy 'import json' in a safe save passes with SAFE/SAFE."""
        with tempfile.TemporaryDirectory() as tmp:
            code = (
                "import os\n"
                "def save(path, value):\n"
                "    import json as _json\n"
                "    parent = os.path.dirname(path)\n"
                "    tmp_path = os.path.join(parent, 'state.json.tmp')\n"
                "    with open(tmp_path, 'wb') as f:\n"
                "        f.write(_json.dumps(value).encode('utf-8'))\n"
                "        f.flush()\n"
                "        os.fsync(f.fileno())\n"
                "    os.replace(tmp_path, path)\n"
                "    dfd = os.open(parent, os.O_RDONLY)\n"
                "    try:\n"
                "        os.fsync(dfd)\n"
                "    finally:\n"
                "        os.close(dfd)\n"
            )
            proc = _run_check_subprocess(code, tmp)
            self.assertEqual(proc.returncode, 0, msg=proc.stdout + proc.stderr)
            self.assertIn("ATOMICITY   SAFE", proc.stdout)
            self.assertIn("DURABILITY  SAFE", proc.stdout)


if __name__ == "__main__":
    unittest.main()
