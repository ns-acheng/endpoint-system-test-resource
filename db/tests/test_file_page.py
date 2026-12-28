"""Pin the /file page: the URL a reader copies into build_url, and which files are listed. No server, no DB."""

import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "system_test_db")))

import file_page  # noqa: E402


def _touch(root, rel, size, mtime):
    path = os.path.join(root, *rel.split("/"))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(b"x" * size)
    os.utime(path, (mtime, mtime))


class TestFilePage(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = self._tmp.name
        self.addCleanup(self._tmp.cleanup)

    def test_url_is_host_port_and_relative_path(self):
        _touch(self.root, "feature/dev-64-1/STAgent64.msi", 10, 1_700_000_000)
        page = file_page.file_page_html(self.root, "10.136.218.74")
        self.assertIn('href="http://10.136.218.74:8090/feature/dev-64-1/STAgent64.msi"', page)

    def test_size_in_bytes_and_date_shown(self):
        _touch(self.root, "feature/a/STAgent.msi", 2048, 1_700_000_000)
        page = file_page.file_page_html(self.root, "h")
        self.assertIn("2,048 (2.0 KB)", page)
        self.assertRegex(page, r"20\d\d-\d\d-\d\d \d\d:\d\d")

    def test_newest_first_and_hidden_files_skipped(self):
        _touch(self.root, "feature/old/STAgent.msi", 1, 1_600_000_000)
        _touch(self.root, "feature/new/STAgent.msi", 1, 1_700_000_000)
        _touch(self.root, "feature/new/.hidden", 1, 1_800_000_000)
        _touch(self.root, ".git/config", 1, 1_800_000_000)
        self.assertEqual([r[0] for r in file_page.list_files(self.root)], ["feature/new/STAgent.msi", "feature/old/STAgent.msi"])

    def test_space_in_path_is_quoted_not_truncated(self):
        self.assertEqual(file_page.file_url("h", 8090, "f/a b/STAgent.msi"), "http://h:8090/f/a%20b/STAgent.msi")

    def test_missing_root_and_empty_root_do_not_fail(self):
        self.assertEqual(file_page.list_files(os.path.join(self.root, "nope")), [])
        self.assertIn("No files on the server.", file_page.file_page_html(self.root, "h"))

    def test_name_is_html_escaped(self):
        _touch(self.root, "feature/x/a&b.msi", 1, 1_700_000_000)
        page = file_page.file_page_html(self.root, "h")
        self.assertNotIn("a&b.msi<", page)
        self.assertIn("a&amp;b.msi", page)


if __name__ == "__main__":
    unittest.main()
