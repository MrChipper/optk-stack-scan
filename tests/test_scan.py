import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from optk_stack_scan.capabilities import scan_project


class ScanTests(unittest.TestCase):
    def test_detects_mixed_project_through_cli(self):
        fixture = Path(__file__).resolve().parents[1] / "examples" / "fixture"
        result = subprocess.run(
            [sys.executable, "-m", "optk_stack_scan", str(fixture), "--json"],
            capture_output=True, text=True, check=True,
        )
        self.assertNotIn(str(fixture), result.stdout)
        self.assertTrue({"python", "javascript"} <=
                        {item["id"] for item in json.loads(result.stdout)["languages"]})

    def test_ignores_dependencies_and_file_contents(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            (root / "node_modules").mkdir()
            (root / "node_modules" / "index.js").touch()
            (root / "test.py").write_text("SYNTHETIC_SECRET_MARKER")
            data = scan_project(root)
            self.assertEqual(data["scanned_files"], 1)
            self.assertEqual(data["skipped_directories"], 1)
            self.assertNotIn("SYNTHETIC_SECRET_MARKER", json.dumps(data))

    def test_bounds_and_skips_symlinks(self):
        with tempfile.TemporaryDirectory() as name:
            base = Path(name)
            root = base / "root"
            root.mkdir()
            outside = base / "outside"
            outside.mkdir()
            (outside / "third.py").touch()
            try:
                (root / "link").symlink_to(outside, target_is_directory=True)
            except (OSError, NotImplementedError):
                self.skipTest("symlinks unavailable")
            (root / "first.py").touch()
            (root / "second.py").touch()
            data = scan_project(root, max_files=1)
            self.assertEqual(data["scanned_files"], 1)
            self.assertTrue(data["truncated"])
            self.assertEqual(data["skipped_symlinks"], 1)

