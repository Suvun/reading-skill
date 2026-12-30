"""Exercise the shelf command inside temporary directories only."""
import json
from pathlib import Path
from subprocess import run
import sys
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "reading" / "scripts" / "shelf.py"
STATES = ("01-正在阅读", "02-待读", "03-已读", "04-暂缓", "05-按需查阅")


class ShelfTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.root = self.base / "书架"
        self.downloads = self.base / "下载"
        self.downloads.mkdir()
        for state in STATES:
            (self.root / state).mkdir(parents=True)
        self.index = self.root / "00-阅读书单.md"
        self.index.write_text("# 自拟书单\n", encoding="utf-8")

    def shelf(self, *args, status=0):
        # Always pass both locations so the defaults in the home directory are never used.
        result = run([sys.executable, "-B", str(SCRIPT), "--root", str(self.root),
                      "--downloads", str(self.downloads), *args],
                     cwd=self.base, encoding="utf-8", capture_output=True)
        self.assertEqual(result.returncode, status, result.stderr + result.stdout)
        return json.loads(result.stdout) if status == 0 else result.stderr

    def add_book(self, state, title, content="正文"):
        folder = self.root / state / title
        folder.mkdir()
        (folder / f"{title}.txt").write_text(content, encoding="utf-8")
        return folder

    def download(self, filename, content="新书正文"):
        path = self.downloads / filename
        path.write_text(content, encoding="utf-8")
        return path

    def snapshot(self):
        return {str(p.relative_to(self.base)): p.read_bytes() if p.is_file() else None
                for p in self.base.rglob("*")}

    def test_list(self):
        river = self.add_book("02-待读", "河岸")
        (river / "阅读笔记.md").write_text("笔记", encoding="utf-8")
        self.add_book("03-已读", "山路")
        before = self.snapshot()
        self.assertEqual({b["title"] for b in self.shelf("list")}, {"河岸", "山路"})
        self.assertEqual(self.shelf("list", "河"), [
            {"state": "02-待读", "title": "河岸", "files": ["河岸.txt"], "note": True}])
        self.assertEqual(self.snapshot(), before)

    def test_missing_index(self):
        self.index.unlink()
        self.assertIn("书单", self.shelf("list", status=1))

    def test_import_preview_then_apply(self):
        source = self.download("河岸.txt")
        target = self.root / "02-待读" / "河岸" / "河岸.txt"
        before = self.snapshot()
        self.assertIn("preview", self.shelf("import", "河岸", "02-待读", "河岸.txt"))
        self.assertEqual(self.snapshot(), before)
        self.assertIn("moved", self.shelf("import", "河岸", "02-待读", "河岸.txt", "--apply"))
        self.assertFalse(source.exists())
        self.assertEqual(target.read_text(encoding="utf-8"), "新书正文")
        self.assertEqual(self.index.read_text(encoding="utf-8"), "# 自拟书单\n")

    def test_move_preview_then_apply(self):
        source = self.add_book("02-待读", "河岸")
        before = self.snapshot()
        self.assertIn("preview", self.shelf("move", "河岸", "01-正在阅读"))
        self.assertEqual(self.snapshot(), before)
        self.assertIn("moved", self.shelf("move", "河岸", "01-正在阅读", "--apply"))
        self.assertFalse(source.exists())
        self.assertTrue((self.root / "01-正在阅读" / "河岸" / "河岸.txt").is_file())
        self.assertEqual(self.index.read_text(encoding="utf-8"), "# 自拟书单\n")

    def test_second_current_book_is_refused(self):
        self.add_book("01-正在阅读", "山路")
        self.add_book("02-待读", "河岸")
        before = self.snapshot()
        self.shelf("move", "河岸", "01-正在阅读", "--apply", status=1)
        self.assertEqual(self.snapshot(), before)

    def test_paths_outside_shelf_are_refused(self):
        outside = self.base / "外部"
        outside.mkdir()
        (outside / "书.txt").write_text("外部正文", encoding="utf-8")
        self.download("河岸.txt")
        self.add_book("02-待读", "山路")
        before = self.snapshot()
        for title in ("../外部", "../../外部", "..", str(outside), "山路/../../外部"):
            with self.subTest(title=title):
                self.shelf("move", title, "03-已读", "--apply", status=1)
                self.shelf("import", title, "02-待读", "河岸.txt", "--apply", status=1)
        for filename in ("../外部/书.txt", str(outside / "书.txt")):
            with self.subTest(filename=filename):
                self.shelf("import", "新书", "02-待读", filename, "--apply", status=1)
        # The target state is a fixed choice, so argparse rejects anything else.
        self.shelf("move", "山路", "../外部", "--apply", status=2)
        self.assertEqual(self.snapshot(), before)

    def test_symlinked_book_folder_is_refused(self):
        outside = self.base / "外部"
        outside.mkdir()
        try:
            (self.root / "02-待读" / "链接").symlink_to(outside, target_is_directory=True)
        except OSError:
            self.skipTest("symbolic links are not available")
        self.shelf("move", "链接", "03-已读", "--apply", status=1)
        self.assertTrue(outside.is_dir())

    def test_existing_files_are_not_overwritten(self):
        self.add_book("02-待读", "河岸", "旧正文")
        self.download("河岸.txt", "不同的新正文")
        # A same-named folder in the target state blocks the move.
        (self.root / "05-按需查阅" / "河岸").mkdir()
        before = self.snapshot()
        self.shelf("move", "河岸", "05-按需查阅", "--apply", status=1)
        self.assertEqual(self.snapshot(), before)
        (self.root / "05-按需查阅" / "河岸").rmdir()
        before = self.snapshot()
        error = self.shelf("import", "河岸", "02-待读", "河岸.txt", "--apply", status=1)
        self.assertIn("未覆盖", error)
        self.assertEqual(self.snapshot(), before)

    def test_duplicate_keeps_source(self):
        self.add_book("03-已读", "山路", "相同正文")
        source = self.download("另一个名字.txt", "相同正文")
        result = self.shelf("import", "新书", "02-待读", "另一个名字.txt", "--apply")
        self.assertTrue(result["source_kept"])
        self.assertTrue(source.is_file())
        self.assertFalse((self.root / "02-待读" / "新书").exists())


if __name__ == "__main__":
    unittest.main()
