"""NovelPing adapter (novelping.com). Server-rendered HTML; full chapter list from /ajax/chapter-archive."""
import html as htmlmod
import re
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup

from ..cleaner import ImageStore, clean_fragment
from ..models import Book, ChapterRef
from .base import BaseAdapter, chapter_number, slugify


class NovelPingAdapter(BaseAdapter):
    name = "novelping"
    domains = ["novelping.com"]

    def book_url(self, url):
        p = urlparse(url)
        parts = [x for x in p.path.split("/") if x]
        if len(parts) >= 2 and parts[0] == "book":
            return f"{p.scheme}://{p.netloc}/book/{parts[1]}"
        return url

    def get_book(self, url, refresh=False):
        burl = self.book_url(url)
        slug = burl.rstrip("/").rsplit("/", 1)[-1]
        page = self.fetcher.get_text(burl, kind="pages", refresh=refresh)
        soup = BeautifulSoup(page, "lxml")

        def meta(prop):
            t = soup.find("meta", attrs={"property": prop})
            return htmlmod.unescape(t["content"]).strip() if t and t.get("content") else ""

        h = soup.select_one("h3.title[itemprop=name]") or soup.select_one("h3.title") or soup.find("h1")
        title = h.get_text(" ", strip=True) if h else meta("og:novel:novel_name")
        title = re.sub(r"\s*\|\s*NovelPing\s*$", "", title).strip()
        author = meta("og:novel:author")
        if not author:
            a = soup.select_one('.info-meta a[href*="/author/"]')
            author = a.get_text(strip=True) if a else "Unknown"
        desc = soup.select_one("#novel-description-content")
        if desc:
            synopsis = "\n\n".join(p.get_text(" ", strip=True) for p in desc.find_all("p")) or desc.get_text(" ", strip=True)
        else:
            synopsis = meta("og:description")
        tags = []
        for a in soup.select('.info-meta a.meta-chip, .info-meta a[href*="/tag/"], .info-meta a[href*="-genres/"]'):
            t = a.get_text(strip=True)
            if t and t not in tags and "see more" not in t.lower():
                tags.append(t)
        cover = None
        img = soup.select_one(".book img")
        if img and (img.get("src") or img.get("data-src")):
            cover = urljoin(burl, img.get("src") or img.get("data-src"))
        cover = cover or meta("og:image") or None

        nid_el = soup.select_one("#rating[data-novel-id]")
        nid = nid_el["data-novel-id"] if nid_el else slug
        pu = urlparse(burl)
        origin = f"{pu.scheme}://{pu.netloc}"
        archive = self.fetcher.get_text(f"{origin}/ajax/chapter-archive?novelId={nid}", kind="pages",
                                        refresh=refresh, referer=burl)
        asoup = BeautifulSoup(archive, "lxml")
        chapters, seen = [], set()
        for li in asoup.select("[data-chapter-item]"):
            a = li.find("a", href=True)
            if not a:
                continue
            href = urljoin(origin, a["href"])
            if href in seen:
                continue
            seen.add(href)
            cid = li.get("data-chapter-id") or href.rstrip("/").rsplit("/", 1)[-1]
            t = a.get("title") or a.get_text(" ", strip=True)
            chapters.append(ChapterRef(index=len(chapters) + 1, id=cid, title=" ".join(t.split()), url=href,
                                       number=chapter_number(cid, t)))
        if not chapters:  # fallback: chapter-option dropdown
            opt = self.fetcher.get_text(f"{origin}/ajax/chapter-option?novelId={nid}", kind="pages", referer=burl)
            for o in BeautifulSoup(opt, "lxml").select("option[value]"):
                v = o["value"]
                if not v or "chapter" not in v:
                    continue
                href = v if v.startswith("http") else f"{origin}/book/{nid}/{v.lstrip('/')}"
                if href in seen:
                    continue
                seen.add(href)
                cid = href.rstrip("/").rsplit("/", 1)[-1]
                t = o.get_text(" ", strip=True)
                chapters.append(ChapterRef(index=len(chapters) + 1, id=cid, title=t, url=href,
                                           number=chapter_number(cid, t)))
        return Book(url=burl, slug=slugify(slug), title=title, author=author or "Unknown",
                    synopsis=synopsis.strip(), tags=tags, cover_url=cover,
                    status=meta("og:novel:status"), source=pu.netloc, chapters=chapters)

    def get_chapter(self, book, ref, refresh=False, images: ImageStore = None):
        page = self.fetcher.get_text(ref.url, kind="chapters", refresh=refresh, referer=book.url)
        soup = BeautifulSoup(page, "lxml")
        body = soup.select_one("#chr-content") or soup.select_one("#chapter-content")
        if body is None:
            raise RuntimeError(f"chapter body not found: {ref.url}")
        h = soup.select_one("a.chr-title") or soup.find("h2")
        title = " ".join(h.get_text(" ", strip=True).split()) if h else ref.title
        if images is None:
            images = ImageStore(self.fetcher, referer=ref.url)
        xhtml = clean_fragment(body, ref.url, images=images, drop_title=title)
        return title or ref.title, xhtml
