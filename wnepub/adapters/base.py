import re
from urllib.parse import urlparse


def slugify(text: str) -> str:
    s = re.sub(r"[^a-zA-Z0-9]+", "-", text or "").strip("-").lower()
    return s or "book"


def chapter_number(*texts):
    for t in texts:
        if not t:
            continue
        m = re.search(r"chapter[\s\-_]*(\d+)", t, re.I) or re.search(r"\b(?:ch|c)[\s\-_.]*(\d+)", t, re.I)
        if m:
            return int(m.group(1))
    return None


class BaseAdapter:
    name = "base"
    domains = []

    def __init__(self, fetcher):
        self.fetcher = fetcher

    def book_url(self, url: str) -> str:
        """Normalize a chapter URL to its book page, if the adapter can tell."""
        return url

    def get_book(self, url: str, refresh: bool = False):
        raise NotImplementedError

    def get_chapter(self, book, ref, refresh: bool = False, images=None):
        """Return (title, cleaned_xhtml)."""
        raise NotImplementedError
