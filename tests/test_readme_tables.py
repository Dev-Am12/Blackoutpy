"""Verify generated hostile-case table in README.md matches hostile/ (step 3.3b)."""

from pathlib import Path
import tempfile
import unittest

from tools import gen_readme_tables


REPO_ROOT = Path(__file__).resolve().parent.parent
README_PATH = REPO_ROOT / "README.md"
HOSTILE_DIR = REPO_ROOT / "hostile"


class ReadmeTablesTests(unittest.TestCase):
    """Ensure README hostile table matches generator output and drift control fails."""

    def test_readme_hostile_table_matches_generator(self):
        """README.md region between hostile-table markers matches tools/gen_readme_tables.py."""
        rc, message = gen_readme_tables.check_readme(README_PATH, HOSTILE_DIR)
        self.assertEqual(rc, 0, msg=message)

    def test_readme_hostile_table_drift_control_fails(self):
        """Editing the marker region in a temporary copy must fail check_readme."""
        original = README_PATH.read_text(encoding="utf-8")
        marker = gen_readme_tables.BEGIN_MARKER
        self.assertIn(marker, original)
        tampered = original.replace(marker + "\n", marker + "\n| fake | drift | 0 | none |\n", 1)
        with tempfile.TemporaryDirectory() as tmp:
            copy_path = Path(tmp) / "README.md"
            copy_path.write_text(tampered, encoding="utf-8", newline="\n")
            rc, _message = gen_readme_tables.check_readme(copy_path, HOSTILE_DIR)
            self.assertEqual(rc, 1)

    def test_readme_conformance_table_matches_generator(self):
        """README.md region between conformance-table markers matches evidence JSON files."""
        rc, message = gen_readme_tables.check_conformance_readme(README_PATH)
        self.assertEqual(rc, 0, msg=message)

    def test_readme_conformance_table_drift_control_fails(self):
        """Tampering with the conformance-table marker region must fail check_conformance_readme."""
        original = README_PATH.read_text(encoding="utf-8")
        marker = gen_readme_tables.CONF_BEGIN_MARKER
        self.assertIn(marker, original)
        tampered = original.replace(marker + "\n", marker + "\n| fake | 1 | 1 | 0 | 0 |\n", 1)
        with tempfile.TemporaryDirectory() as tmp:
            copy_path = Path(tmp) / "README.md"
            copy_path.write_text(tampered, encoding="utf-8", newline="\n")
            rc, _message = gen_readme_tables.check_conformance_readme(copy_path)
            self.assertEqual(rc, 1)

    def test_readme_stats_block_matches_repository_and_drift_control(self):
        """README stats block equals the generator; an edited number fails."""
        rc, message = gen_readme_tables.check_stats_readme(README_PATH)
        self.assertEqual(rc, 0, msg=message)
        original = README_PATH.read_text(encoding="utf-8")
        tampered = original.replace("| Test methods | ", "| Test methods | 1", 1)
        self.assertNotEqual(tampered, original)
        with tempfile.TemporaryDirectory() as tmp:
            copy_path = Path(tmp) / "README.md"
            copy_path.write_text(tampered, encoding="utf-8", newline="\n")
            rc, _message = gen_readme_tables.check_stats_readme(copy_path)
            self.assertEqual(rc, 1)

    def test_readme_contrast_table_matches_generator(self):
        """README.md contrast-table region matches tests/golden_verdicts.json."""
        rc, message = gen_readme_tables.check_contrast_readme(README_PATH)
        self.assertEqual(rc, 0, msg=message)

    def test_readme_contrast_table_drift_control_fails(self):
        """Tampering with the contrast-table region fails check_contrast_readme."""
        original = README_PATH.read_text(encoding="utf-8")
        marker = gen_readme_tables.CONTRAST_BEGIN_MARKER
        self.assertIn(marker, original)
        tampered = original.replace(marker + "\n", marker + "\n| S1 | FAKE | FAKE |\n", 1)
        with tempfile.TemporaryDirectory() as tmp:
            copy_path = Path(tmp) / "README.md"
            copy_path.write_text(tampered, encoding="utf-8", newline="\n")
            rc, _message = gen_readme_tables.check_contrast_readme(copy_path)
            self.assertEqual(rc, 1)

    def test_readme_gallery_table_matches_generator(self):
        """README.md gallery-table region matches tests/golden_verdicts.json (S1..S9)."""
        rc, message = gen_readme_tables.check_gallery_readme(README_PATH)
        self.assertEqual(rc, 0, msg=message)

    def test_readme_gallery_table_drift_control_fails(self):
        """Tampering with the gallery-table region fails check_gallery_readme."""
        original = README_PATH.read_text(encoding="utf-8")
        marker = gen_readme_tables.GALLERY_BEGIN_MARKER
        self.assertIn(marker, original)
        tampered = original.replace(marker + "\n", marker + "\n| S9 | fake | SAFE | SAFE | SAFE | SAFE |\n", 1)
        with tempfile.TemporaryDirectory() as tmp:
            copy_path = Path(tmp) / "README.md"
            copy_path.write_text(tampered, encoding="utf-8", newline="\n")
            rc, _message = gen_readme_tables.check_gallery_readme(copy_path)
            self.assertEqual(rc, 1)


if __name__ == "__main__":
    unittest.main()
