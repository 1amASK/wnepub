"""FreeWebNovel adapter (freewebnovel.com).

Book page: metadata in Open Graph tags. The chapter list is paginated (40 per page) and served as
JSON by GET /novel/<slug>?ajax=chapters&page=N&pageSize=200. Chapter text lives in div#article.
"""
import html as htmlmod
import json
import re
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup

from ..cleaner import ImageStore, clean_fragment
from ..fetcher import log
from ..models import Book, ChapterRef
from .base import BaseAdapter, chapter_number, slugify


class FreeWebNovelAdapter(BaseAdapter):
    name = "freewebnovel"
    domains = ["freewebnovel.com"]

    def book_url(self, url):
        p = urlparse(url)
        parts = [x for x in p.path.split("/") if x]
        if len(parts) >= 2 and parts[0] == "novel":
            return f"{p.scheme}://{p.netloc}/novel/{parts[1]}"
        return url

    def get_book(self, url, refresh=False):
        burl = self.book_url(url)
        pu = urlparse(burl)
        origin = f"{pu.scheme}://{pu.netloc}"
        slug = burl.rstrip("/").rsplit("/", 1)[-1]
        soup = BeautifulSoup(self.fetcher.get_text(burl, kind="pages", refresh=refresh), "lxml")

        def meta(prop):
            t = soup.find("meta", attrs={"property": prop}) or soup.find("meta", attrs={"name": prop})
            return htmlmod.unescape(t["content"]).strip() if t and t.get("content") else ""

        title = meta("og:novel:novel_name") or meta("og:title") or (soup.find("h1").get_text(strip=True) if soup.find("h1") else slug)
        author = meta("og:novel:author") or "Unknown"
        syn = soup.select_one(".inner")
        synopsis = syn.get_text("\n", strip=True) if syn else meta("og:description")
        synopsis = re.sub(r"^Read .+? online for free\.\s*", "", synopsis)
        tags = [t.strip() for t in meta("og:novel:genre").split(",") if t.strip()]
        cover = None
        img = soup.select_one(".pic img") or soup.select_one('img[src*="/files/article/image/"]')
        if img and img.get("src"):
            cover = urljoin(origin, img.get("src"))
        cover = cover or meta("og:image") or None

        chapters, seen = [], set()
        page, total_pages = 1, 1
        while page <= total_pages and page < 2000:
            txt = self.fetcher.get_text(f"{burl}?ajax=chapters&page={page}&pageSize=200", kind="pages",
                                        refresh=refresh, referer=burl)
            try:
                data = json.loads(txt)
            except json.JSONDecodeError:
                log(f"  ! chapter list page {page} was not JSON")
                break
            total_pages = int(data.get("totalPage") or 1)
            for a in BeautifulSoup(data.get("html", ""), "lxml").select("a[href]"):
                href = urljoin(origin, a["href"])
                if href in seen:
                    continue
                seen.add(href)
                cid = href.rstrip("/").rsplit("/", 1)[-1]
                t = " ".join((a.get("title") or a.get_text(" ", strip=True)).split())
                chapters.append(ChapterRef(index=len(chapters) + 1, id=cid, title=t, url=href,
                                           number=chapter_number(cid, t)))
            page += 1
        return Book(url=burl, slug=slugify(slug), title=title, author=author, synopsis=synopsis.strip(),
                    tags=tags, cover_url=cover, status=meta("og:novel:status"), source=pu.netloc,
                    chapters=chapters)

    def get_chapter(self, book, ref, refresh=False, images: ImageStore = None):
        soup = BeautifulSoup(self.fetcher.get_text(ref.url, kind="chapters", refresh=refresh, referer=book.url), "lxml")
        body = soup.select_one("#article") or soup.select_one("div.txt")
        if body is None:
            raise RuntimeError(f"chapter body not found: {ref.url}")
        h = soup.select_one("span.chapter")
        title = " ".join(h.get_text(" ", strip=True).split()) if h else ref.title
        if images is None:
            images = ImageStore(self.fetcher, referer=ref.url)
        return title or ref.title, clean_fragment(body, ref.url, images=images, drop_title=title)
