"""Offline checks. These tests do not contact any website."""
import io
import json
import os
import tempfile
import unittest
from pathlib import Path

from PIL import Image

from wnepub.adapters import ADAPTERS, has_dedicated, pick_adapter
from wnepub.adapters.base import slugify
from wnepub.adapters.freewebnovel import FreeWebNovelAdapter
from wnepub.adapters.generic import GenericAdapter
from wnepub.adapters.novelping import NovelPingAdapter
from wnepub.cli import cache_root, main, out_root, select_range, verify
from wnepub.epub import EpubBook, title_page_body
from wnepub.models import Book, ChapterRef


class RangeTests(unittest.TestCase):
    def setUp(self):
        self.chapters = [
            ChapterRef(index=i, id=f"c{i}", title=f"Chapter {i}", url=f"https://example.test/{i}")
            for i in range(1, 11)
        ]

    def test_full_range(self):
        chosen = select_range(self.chapters, None, None, None)
        self.assertEqual([c.index for c in chosen], list(range(1, 11)))

    def test_end_and_max(self):
        chosen = select_range(self.chapters, 3, None, 2)
        self.assertEqual([c.index for c in chosen], [3, 4])

    def test_inclusive_end(self):
        chosen = select_range(self.chapters, 2, 4, None)
        self.assertEqual([c.index for c in chosen], [2, 3, 4])


class AdapterTests(unittest.TestCase):
    def test_registry_has_remaining_adapters_only(self):
        names = [cls.name for cls in ADAPTERS]
        self.assertEqual(names, ["novelping", "freewebnovel"])
        self.assertIsInstance(pick_adapter("https://novelping.com/book/example", None), NovelPingAdapter)
        self.assertIsInstance(pick_adapter("https://freewebnovel.com/novel/example", None), FreeWebNovelAdapter)
        self.assertIsInstance(pick_adapter("https://example.test/book/example", None), GenericAdapter)
        self.assertTrue(has_dedicated("https://www.novelping.com/book/example"))
        self.assertFalse(has_dedicated("https://example.test/book/example"))

    def test_slugify(self):
        self.assertEqual(slugify("Hello, World!"), "hello-world")


class PathDefaultTests(unittest.TestCase):
    def test_env_overrides(self):
        old_out = os.environ.get("WNEPUB_OUT_DIR")
        old_cache = os.environ.get("WNEPUB_CACHE_DIR")
        try:
            os.environ["WNEPUB_OUT_DIR"] = "~/custom-epubs"
            os.environ["WNEPUB_CACHE_DIR"] = "~/custom-cache"
            self.assertEqual(out_root(), Path("~/custom-epubs").expanduser())
            self.assertEqual(cache_root(), Path("~/custom-cache").expanduser())
            del os.environ["WNEPUB_OUT_DIR"]
            del os.environ["WNEPUB_CACHE_DIR"]
            self.assertEqual(out_root(), Path.cwd() / "epubs")
            self.assertEqual(cache_root(), Path.cwd() / "cache")
        finally:
            if old_out is None:
                os.environ.pop("WNEPUB_OUT_DIR", None)
            else:
                os.environ["WNEPUB_OUT_DIR"] = old_out
            if old_cache is None:
                os.environ.pop("WNEPUB_CACHE_DIR", None)
            else:
                os.environ["WNEPUB_CACHE_DIR"] = old_cache


class EpubTests(unittest.TestCase):
    def test_build_and_verify(self):
        book = Book(
            url="https://example.test/book/sample",
            slug="sample",
            title="Sample Book",
            author="Example Author",
            synopsis="A short synopsis.",
            tags=["Fantasy"],
            chapters=[ChapterRef(index=1, id="c1", title="Chapter 1", url="https://example.test/c1")],
            source="example.test",
        )
        ep = EpubBook(book.title, book.author, description=book.synopsis, subjects=book.tags, source=book.url)
        buf = io.BytesIO()
        Image.new("RGB", (120, 160), (30, 60, 90)).save(buf, "JPEG")
        ep.set_cover(buf.getvalue(), "jpg", "image/jpeg")
        ep.add_doc("text/title.xhtml", "Title Page", title_page_body(book, 1, 1, 1))
        ep.add_doc("text/chapter-00001.xhtml", "Chapter 1", "<h1 class=\"chapter-title\">Chapter 1</h1>\n<p>Once upon a time, a traveler walked a long road and wrote down what they saw along the way.</p>")
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "sample.epub"
            ep.write(out)
            report = verify(out)
            self.assertTrue(report["ok"], report)
            self.assertEqual(report["chapters"], 1)
            code = main(["--verify-only", str(out)])
            self.assertEqual(code, 0)


if __name__ == "__main__":
    unittest.main()
