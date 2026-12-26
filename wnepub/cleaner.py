"""Clean chapter HTML into EPUB-safe XHTML fragments and collect inline illustrations."""
import hashlib
import io
import re
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup, Comment, NavigableString
from lxml import etree
from PIL import Image

ALLOWED = {
    "p", "br", "hr", "h1", "h2", "h3", "h4", "h5", "h6", "em", "i", "strong", "b", "u", "s",
    "blockquote", "ul", "ol", "li", "img", "sup", "sub", "span", "div", "figure", "figcaption",
    "table", "thead", "tbody", "tr", "td", "th", "pre", "code", "small", "ruby", "rt", "rp",
}
DROP_TREES = {"script", "style", "noscript", "iframe", "ins", "form", "button", "svg", "video",
              "audio", "object", "embed", "select", "textarea", "input", "nav", "aside", "footer",
              "header", "canvas", "template"}
JUNK_ATTR_RE = re.compile(
    r"(^|[\s_-])(ad|ads|advert\w*|banner|share|sharing|social|comment\w*|nav|navigation|breadcrumb|"
    r"recommend\w*|related|promo\w*|popup|modal|cookie\w*|newsletter|subscribe|footer|header|"
    r"sidebar|emoji|sticker|avatar|reaction\w*|report|bookmark|tts|listen)([\s_-]|$)", re.I)
IMG_JUNK_RE = re.compile(
    r"(logo|icon|favicon|avatar|emoji|sticker|banner|advert|/ads?[/_-]|adservice|pixel|tracking|"
    r"spacer|blank\.|loading|spinner|button|badge|reaction|gravatar|wp-includes|doubleclick)", re.I)
SPAM_TEXT_RE = re.compile(
    r"(novel\W{0,3}ping|read (the|this) (latest|full) chapter|support (the )?(site|translator)|"
    r"please read (this|it) (at|on)|visit .{0,30} for (the )?(latest|full)|translator[:' ]|"
    r"stolen (from|novel)|this chapter (was|is) (taken|copied|stolen))", re.I)
HIDDEN_STYLE_RE = re.compile(r"(display\s*:\s*none|visibility\s*:\s*hidden|font-size\s*:\s*0(px)?\b|"
                             r"opacity\s*:\s*0\b|height\s*:\s*0(px)?\b)", re.I)

XML_PARSER = etree.XMLParser(resolve_entities=False, recover=False)


def _hidden(tag):
    if tag.has_attr("hidden"):
        return True
    style = tag.get("style") or ""
    if HIDDEN_STYLE_RE.search(style):
        return True
    if (tag.get("aria-hidden") == "true") and not tag.get_text(strip=True) and tag.name != "img":
        return True
    return False


def _attr_text(tag):
    vals = []
    for k in ("class", "id"):
        v = tag.get(k)
        if isinstance(v, list):
            vals.extend(v)
        elif v:
            vals.append(v)
    return " ".join(vals)


def normalize_image(data: bytes):
    """Return (bytes, ext, media_type, width, height) as JPEG/PNG/GIF that EPUB readers accept."""
    im = Image.open(io.BytesIO(data))
    fmt = (im.format or "").upper()
    w, h = im.size
    if fmt == "JPEG":
        return data, "jpg", "image/jpeg", w, h
    if fmt == "PNG":
        return data, "png", "image/png", w, h
    if fmt == "GIF" and getattr(im, "n_frames", 1) == 1:
        return data, "gif", "image/gif", w, h
    # webp/avif/bmp/animated gif etc. -> convert
    out = io.BytesIO()
    if im.mode in ("RGBA", "LA", "P"):
        im = im.convert("RGBA")
        im.save(out, "PNG", optimize=True)
        return out.getvalue(), "png", "image/png", w, h
    im.convert("RGB").save(out, "JPEG", quality=90)
    return out.getvalue(), "jpg", "image/jpeg", w, h


class ImageStore:
    """Downloads inline images once and remembers their EPUB paths."""

    def __init__(self, fetcher, referer=None, enabled=True):
        self.fetcher = fetcher
        self.referer = referer
        self.enabled = enabled
        self.items = {}   # epub href -> (bytes, media_type)
        self.by_url = {}
        self.skipped = []

    def add(self, url):
        if url in self.by_url:
            return self.by_url[url]
        try:
            data = self.fetcher.get_bytes(url, referer=self.referer)
            data, ext, mt, w, h = normalize_image(data)
        except Exception as e:  # noqa
            self.skipped.append((url, f"download/decode failed: {e.__class__.__name__}"))
            self.by_url[url] = None
            return None
        if w < 80 or h < 80 or len(data) < 1500:
            self.skipped.append((url, f"too small ({w}x{h}, {len(data)} bytes)"))
            self.by_url[url] = None
            return None
        name = f"images/img-{hashlib.sha1(url.encode()).hexdigest()[:12]}.{ext}"
        self.items[name] = (data, mt)
        self.by_url[url] = name
        return name


def _img_src(img, base_url):
    for k in ("data-src", "data-lazy-src", "data-original", "data-url", "src"):
        v = img.get(k)
        if v and not v.startswith("data:"):
            return urljoin(base_url, v.strip())
    ss = img.get("srcset") or img.get("data-srcset")
    if ss:
        first = ss.split(",")[0].strip().split(" ")[0]
        if first and not first.startswith("data:"):
            return urljoin(base_url, first)
    return None


def clean_fragment(node_html_or_tag, base_url, images: ImageStore = None, drop_title: str = None):
    """Clean a chapter body. Returns XHTML string (fragment)."""
    if isinstance(node_html_or_tag, str):
        soup = BeautifulSoup(node_html_or_tag, "lxml")
        root = soup.body or soup
    else:
        soup = BeautifulSoup(str(node_html_or_tag), "lxml")
        root = soup.body or soup

    for c in root.find_all(string=lambda s: isinstance(s, Comment)):
        c.extract()
    for t in root.find_all(list(DROP_TREES)):
        t.decompose()
    for t in list(root.find_all(True)):
        if t.decomposed if hasattr(t, "decomposed") else False:
            continue
        if t.parent is None:
            continue
        if _hidden(t) and t.name != "img":
            t.decompose()
            continue
        at = _attr_text(t)
        if at and JUNK_ATTR_RE.search(at) and t.name not in ("img",):
            # keep if it's clearly a paragraph of story text? junk class names are site chrome
            t.decompose()
            continue

    # watermark / spam paragraphs
    for t in list(root.find_all(["p", "div", "span", "center"])):
        if t.parent is None or t.find("img"):
            continue
        txt = t.get_text(" ", strip=True)
        if txt and len(txt) < 160 and SPAM_TEXT_RE.search(txt):
            t.decompose()

    # images
    for img in list(root.find_all("img")):
        src = _img_src(img, base_url)
        alt = (img.get("alt") or "").strip()
        if not src or images is None or not images.enabled or IMG_JUNK_RE.search(src) or IMG_JUNK_RE.search(img.get("class") and " ".join(img.get("class")) or ""):
            img.decompose()
            continue
        local = images.add(src)
        if not local:
            img.decompose()
            continue
        img.attrs = {"src": "../" + local, "alt": alt}
        img["class"] = "illustration"

    # <sub>/<sup> abused as anti-copy junk: drop if empty or just punctuation, else unwrap
    for t in list(root.find_all("sub")):
        txt = t.get_text(strip=True)
        if not txt or re.fullmatch(r"[\W_]+", txt):
            t.decompose()
        else:
            t.unwrap()

    # unwrap/strip attributes
    for t in list(root.find_all(True)):
        if t.parent is None:
            continue
        if t.name in ("img",):
            continue
        if t.name not in ALLOWED:
            t.unwrap()
            continue
        keep = {}
        if t.name in ("td", "th"):
            for k in ("colspan", "rowspan"):
                if t.get(k):
                    keep[k] = t[k]
        style = (t.get("style") or "").lower()
        if "italic" in style and t.name not in ("em", "i"):
            t.name = "em"
        elif re.search(r"font-weight\s*:\s*(bold|[6-9]00)", style) and t.name not in ("strong", "b"):
            t.name = "strong"
        if t.name in ("span", "div") and not t.find(["img", "p", "div", "hr"]) and t.name == "span":
            pass
        t.attrs = keep
    for t in list(root.find_all("span")):
        t.unwrap()

    # drop a duplicated leading title
    if drop_title:
        norm = lambda s: re.sub(r"\W+", "", s or "").lower()
        for child in root.find_all(["h1", "h2", "h3", "h4", "p"], limit=3):
            if norm(child.get_text()) == norm(drop_title):
                child.decompose()
                break

    # serialize; unwrap redundant single wrapper <div>s (e.g. <div id="chr-content">)
    kids = [c for c in root.children if getattr(c, "name", None) or str(c).strip()]
    while len(kids) == 1 and getattr(kids[0], "name", None) == "div" and not kids[0].get("class"):
        inner = kids[0]
        kids = [c for c in inner.children if getattr(c, "name", None) or str(c).strip()]
        root = inner
    parts = [str(c) for c in root.children]
    html = "".join(parts)
    # plain text with newlines but no block tags -> paragraphs
    if not re.search(r"<(p|div|h\d|blockquote|ul|ol|hr|img|table|figure|pre)\b", html):
        html = _text_to_paragraphs(root)
    html = _to_xhtml(html)
    return html


def _text_to_paragraphs(root):
    text = root.get_text("\n")
    from html import escape
    paras = [p.strip() for p in re.split(r"\n\s*\n|\n", text) if p.strip()]
    return "".join(f"<p>{escape(p)}</p>" for p in paras)


VOID = {"br", "hr", "img"}


def _to_xhtml(html):
    """Parse cleaned HTML with lxml.html and serialize as well-formed XHTML."""
    from lxml import html as LH
    wrapper = LH.fragment_fromstring(html or "<p></p>", create_parent="div")
    # convert bare text / <br>-separated lines inside divs is fine; ensure blocks exist
    out = []
    for child in wrapper:
        out.append(_serialize(child))
    if wrapper.text and wrapper.text.strip():
        from html import escape
        out.insert(0, f"<p>{escape(wrapper.text.strip())}</p>")
    xhtml = "\n".join(out)
    # validate; if invalid, fall back to text paragraphs
    try:
        etree.fromstring(f"<div>{xhtml}</div>".encode(), XML_PARSER)
    except etree.XMLSyntaxError:
        from html import escape
        xhtml = "".join(f"<p>{escape(t.strip())}</p>" for t in wrapper.text_content().split("\n") if t.strip())
    return xhtml


def _serialize(el):
    s = etree.tostring(el, method="xml", encoding="unicode")
    # lxml adds no namespaces here; strip html namespace if present
    s = s.replace(' xmlns="http://www.w3.org/1999/xhtml"', "")
    return s


def text_length(xhtml):
    from lxml import html as LH
    try:
        return len(LH.fragment_fromstring(xhtml or "", create_parent="div").text_content().strip())
    except Exception:
        return len(re.sub(r"<[^>]+>", "", xhtml or "").strip())
