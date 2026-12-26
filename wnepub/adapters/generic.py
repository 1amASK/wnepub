"""Generic fallback adapter for sites without a dedicated plugin.

Book page: metadata from Open Graph / JSON-LD / <h1>; chapter list from links whose URL or
text looks like a chapter (same host, under the book's path), following "chapter list"
pagination links when present. If the list looks truncated, walk the Next-chapter chain.
Chapter page: common content selectors, then trafilatura, then the largest text block.
"""
import html as htmlmod
import json
import re
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup

from ..cleaner import ImageStore, clean_fragment, text_length
from ..fetcher import log
from ..models import Book, ChapterRef
from .base import BaseAdapter, chapter_number, slugify

CHAPTER_URL_RE = re.compile(r"(chapter|chap[-_/]|/ch[-_/]?\d|chuong|capitulo|episode|/read/)", re.I)
CHAPTER_TEXT_RE = re.compile(r"^\s*(chapter|ch\.?|episode|ep\.?|prologue|epilogue|volume\s+\d+.*chapter)\b", re.I)
CONTENT_SELECTORS = [
    "#chr-content", "#chapter-content", ".chapter-content", "#chapter-container", ".chapter-c",
    ".chapter-inner", "#chapter-body", ".chapter-body", "#content-chapter", ".reading-content",
    ".entry-content", "#content", "article .text", "article", "main",
]
NEXT_TEXT_RE = re.compile(r"^\s*(next|next chapter|next chap|»|›|>)\s*(chapter|chap)?\s*[»›>]?\s*$", re.I)


def _meta(soup, *keys):
    for k in keys:
        t = soup.find("meta", attrs={"property": k}) or soup.find("meta", attrs={"name": k})
        if t and t.get("content"):
            return htmlmod.unescape(t["content"]).strip()
    return ""


def _jsonld(soup):
    out = []
    for s in soup.find_all("script", attrs={"type": "application/ld+json"}):
        try:
            d = json.loads(s.string or "")
        except Exception:
            continue
        out.extend(d if isinstance(d, list) else [d])
    return out


class GenericAdapter(BaseAdapter):
    name = "generic"
    domains = []

    def book_url(self, url):
        return url

    # ----- chapter list -----
    def _collect_links(self, soup, page_url, book_path):
        found = []
        host = urlparse(page_url).netloc
        for a in soup.find_all("a", href=True):
            href = urljoin(page_url, a["href"]).split("#")[0]
            pu = urlparse(href)
            if pu.netloc != host or href.rstrip("/") == page_url.rstrip("/"):
                continue
            text = " ".join((a.get("title") or a.get_text(" ", strip=True)).split())
            path = pu.path
            if book_path and not path.startswith(book_path.rstrip("/") + "/"):
                continue
            if CHAPTER_URL_RE.search(path) or CHAPTER_TEXT_RE.search(text):
                if re.search(r"(comment|login|register|#)", href, re.I):
                    continue
                found.append((href, text))
        return found

    def _list_pages(self, soup, page_url):
        pages = []
        for a in soup.find_all("a", href=True):
            href = urljoin(page_url, a["href"])
            if urlparse(href).netloc != urlparse(page_url).netloc:
                continue
            if re.search(r"[?&](page|p|pg)=\d+", href) and re.search(r"chapter", href + a.get_text(), re.I):
                pages.append(href)
        return pages

    def get_book(self, url, refresh=False):
        page = self.fetcher.get_text(url, kind="pages", refresh=refresh)
        soup = BeautifulSoup(page, "lxml")
        pu = urlparse(url)
        ld = _jsonld(soup)
        title = _meta(soup, "og:novel:novel_name", "og:title") or ""
        if not title:
            h = soup.find("h1")
            title = h.get_text(" ", strip=True) if h else (soup.title.get_text(strip=True) if soup.title else "Untitled")
        title = re.split(r"\s+[|\-–]\s+(?=[^|\-–]*(read|online|novel|free))", title, flags=re.I)[0].strip() or title
        author = _meta(soup, "og:novel:author", "author", "book:author")
        if not author:
            for d in ld:
                a = d.get("author") if isinstance(d, dict) else None
                if isinstance(a, dict):
                    author = a.get("name", "")
                elif isinstance(a, list) and a and isinstance(a[0], dict):
                    author = a[0].get("name", "")
                elif isinstance(a, str):
                    author = a
                if author:
                    break
        if not author:
            a = soup.select_one('a[href*="author"]')
            author = a.get_text(strip=True) if a else "Unknown"
        synopsis = ""
        for sel in ["#novel-description-content", ".desc-text", ".summary", ".synopsis", ".description",
                    '[itemprop="description"]', ".novel-description"]:
            el = soup.select_one(sel)
            if el and len(el.get_text(strip=True)) > 40:
                synopsis = "\n\n".join(p.get_text(" ", strip=True) for p in el.find_all("p")) or el.get_text(" ", strip=True)
                break
        synopsis = synopsis or _meta(soup, "og:description", "description")
        tags = []
        g = _meta(soup, "og:novel:genre")
        if g:
            tags = [t.strip().title() for t in g.split(",") if t.strip()]
        for a in soup.select('a[href*="/genre"], a[href*="genres/"], a[href*="/tag"], a[rel="tag"]'):
            t = a.get_text(strip=True)
            if t and t not in tags and len(t) < 40:
                tags.append(t)
        cover = _meta(soup, "og:image")
        if not cover:
            img = soup.select_one(".book img, .cover img, img.cover, .novel-cover img")
            cover = urljoin(url, img.get("src") or img.get("data-src")) if img else None
        elif cover:
            cover = urljoin(url, cover)

        book_path = pu.path
        if re.search(r"/index\.(html?|php)$", book_path):
            book_path = book_path.rsplit("/", 1)[0] + "/"
        links = self._collect_links(soup, url, book_path)
        for lp in dict.fromkeys(self._list_pages(soup, url)):
            try:
                links += self._collect_links(BeautifulSoup(self.fetcher.get_text(lp, kind="pages", referer=url), "lxml"), lp, book_path)
            except Exception as e:
                log(f"  ! chapter list page failed {lp}: {e}")
        # de-dup, keep order
        uniq, seen = [], set()
        for href, text in links:
            if href not in seen:
                seen.add(href)
                uniq.append((href, text))
        # if list is descending (latest first), reverse
        nums = [chapter_number(t, h) for h, t in uniq]
        known = [n for n in nums if n is not None]
        if len(known) >= 3 and known[0] > known[-1]:
            uniq.reverse()
        chapters = [ChapterRef(index=i + 1, id=slugify(urlparse(h).path.rsplit("/", 1)[-1] or str(i)),
                               title=t or f"Chapter {i + 1}", url=h, number=chapter_number(t, h))
                    for i, (h, t) in enumerate(uniq)]
        slug = slugify(book_path.rstrip("/").rsplit("/", 1)[-1] or pu.netloc)
        if slug in ("book", "index-html", "index-htm", "index-php"):
            slug = slugify(title)
        return Book(url=url, slug=slug, title=title, author=author or "Unknown", synopsis=synopsis.strip(),
                    tags=tags[:30], cover_url=cover or None, status=_meta(soup, "og:novel:status"),
                    language=(soup.html.get("lang") or "en").split("-")[0] if soup.html else "en",
                    source=pu.netloc, chapters=chapters)

    # ----- chapters -----
    def _extract_body(self, soup, page_url):
        for sel in CONTENT_SELECTORS:
            el = soup.select_one(sel)
            if el is not None and (len(el.get_text(strip=True)) > 200 or el.find("img") is not None) \
                    and len(el.find_all("p")) >= 1:
                return el
        # largest block with many <p>
        best, best_len = None, 0
        for el in soup.find_all(["div", "section", "article"]):
            ps = el.find_all("p", recursive=False)
            if len(ps) >= 5:
                L = sum(len(p.get_text()) for p in ps)
                if L > best_len:
                    best, best_len = el, L
        if best is not None:
            return best
        try:
            import trafilatura
            txt = trafilatura.extract(str(soup), output_format="html", include_images=True, include_formatting=True)
            if txt:
                return BeautifulSoup(txt, "lxml")
        except Exception:
            pass
        return None

    def _next_url(self, soup, page_url):
        for sel in ['a[rel="next"]', "#next_chap", "a.next_chap", "a.next", ".next a"]:
            a = soup.select_one(sel)
            if a and a.get("href") and not a["href"].startswith("javascript"):
                return urljoin(page_url, a["href"])
        for a in soup.find_all("a", href=True):
            if NEXT_TEXT_RE.match(a.get_text(" ", strip=True)) and not a["href"].startswith(("javascript", "#")):
                return urljoin(page_url, a["href"])
        return None

    def get_chapter(self, book, ref, refresh=False, images: ImageStore = None):
        page = self.fetcher.get_text(ref.url, kind="chapters", refresh=refresh, referer=book.url)
        soup = BeautifulSoup(page, "lxml")
        body = self._extract_body(soup, ref.url)
        if body is None:
            raise RuntimeError(f"chapter body not found: {ref.url}")
        title = ref.title
        for sel in ["a.chr-title", ".chapter-title", "h1.chapter", "h2"]:
            h = soup.select_one(sel)
            if h and h.get_text(strip=True) and len(h.get_text(strip=True)) < 200:
                title = " ".join(h.get_text(" ", strip=True).split())
                break
        if images is None:
            images = ImageStore(self.fetcher, referer=ref.url)
        xhtml = clean_fragment(body, ref.url, images=images, drop_title=title)
        return title, xhtml

    def walk_next_chain(self, book, start_url, limit=5000):
        """Discover chapters by following Next links (used when the list page hides chapters)."""
        refs, seen, url = [], set(), start_url
        while url and url not in seen and len(refs) < limit:
            seen.add(url)
            page = self.fetcher.get_text(url, kind="chapters", referer=book.url)
            soup = BeautifulSoup(page, "lxml")
            h = soup.select_one("a.chr-title, .chapter-title, h1, h2")
            t = " ".join(h.get_text(" ", strip=True).split()) if h else f"Chapter {len(refs) + 1}"
            refs.append(ChapterRef(index=len(refs) + 1, id=slugify(urlparse(url).path.rsplit("/", 1)[-1]),
                                   title=t, url=url, number=chapter_number(t, url)))
            nxt = self._next_url(soup, url)
            if nxt and (urlparse(nxt).netloc != urlparse(url).netloc or nxt.rstrip("/") == book.url.rstrip("/")):
                break
            url = nxt
        return refs
