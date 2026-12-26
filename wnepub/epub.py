"""Minimal, dependency-light EPUB 3 writer (zipfile) with EPUB 2 compatibility bits."""
import datetime
import uuid
import zipfile
from html import escape
from pathlib import Path

XHTML_HEAD = """<?xml version="1.0" encoding="utf-8"?>
<!DOCTYPE html>
<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" xml:lang="{lang}" lang="{lang}">
<head>
<meta charset="utf-8"/>
<title>{title}</title>
<link rel="stylesheet" type="text/css" href="{css}"/>
</head>
<body{body_attrs}>
{body}
</body>
</html>
"""

CSS = """/* webnovel-epub stylesheet: calm, serif, mobile-first */
html { -webkit-text-size-adjust: 100%; }
body { font-family: "Iowan Old Style", "Palatino", "Palatino Linotype", Georgia, "Times New Roman", serif;
       line-height: 1.6; margin: 0 5%; padding: 0; widows: 2; orphans: 2; }
p { margin: 0 0 0.6em 0; text-indent: 0; text-align: left; hyphens: auto; -webkit-hyphens: auto; }
h1.chapter-title { font-size: 1.45em; line-height: 1.3; text-align: center; margin: 1.6em 0 1.4em 0;
                   font-weight: 600; page-break-before: always; }
h1, h2, h3, h4 { line-height: 1.3; margin: 1.2em 0 0.6em 0; font-weight: 600; }
hr { border: 0; text-align: center; margin: 1.4em 0; height: 1em; }
hr:after { content: "\\2042"; }
blockquote { margin: 0.8em 1.2em; font-style: italic; }
img.illustration { display: block; max-width: 100%; height: auto; margin: 1em auto; }
figure { margin: 1em 0; text-align: center; }
figcaption { font-size: 0.85em; font-style: italic; }
div.cover { text-align: center; margin: 0; padding: 0; }
div.cover img { max-width: 100%; max-height: 100%; height: auto; }
body.cover-page { margin: 0; padding: 0; text-align: center; }
div.title-page { text-align: center; margin-top: 18%; }
div.title-page h1 { font-size: 1.9em; margin-bottom: 0.4em; }
div.title-page p.author { font-size: 1.15em; font-style: italic; margin-bottom: 2em; }
div.title-page h2 { font-size: 1.1em; margin-top: 2em; }
div.title-page p.synopsis { text-align: left; margin: 0 4% 0.6em 4%; }
div.title-page p.meta { font-size: 0.85em; margin-top: 2em; }
table { border-collapse: collapse; margin: 1em auto; max-width: 100%; }
td, th { padding: 0.2em 0.5em; }
"""

CONTAINER = """<?xml version="1.0" encoding="utf-8"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
  <rootfiles>
    <rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>
  </rootfiles>
</container>
"""


class EpubBook:
    def __init__(self, title, author, language="en", identifier=None, description="", subjects=None, source=""):
        self.title = title
        self.author = author or "Unknown"
        self.language = language or "en"
        self.identifier = identifier or f"urn:uuid:{uuid.uuid4()}"
        self.description = description or ""
        self.subjects = subjects or []
        self.source = source
        self.cover = None          # (href, bytes, media_type)
        self.images = {}           # href -> (bytes, media_type)
        self.docs = []             # (id, href, title, xhtml, in_toc)

    def set_cover(self, data, ext, media_type):
        self.cover = (f"images/cover.{ext}", data, media_type)

    def add_image(self, href, data, media_type):
        self.images[href] = (data, media_type)

    def add_doc(self, href, title, body, css="../style/style.css", body_attrs="", in_toc=True, doc_id=None):
        doc_id = doc_id or f"doc{len(self.docs) + 1}"
        xhtml = XHTML_HEAD.format(lang=escape(self.language), title=escape(title), css=css,
                                  body=body, body_attrs=body_attrs)
        self.docs.append((doc_id, href, title, xhtml, in_toc))

    # ---------- package files ----------
    def _opf(self):
        now = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        m = []
        m.append('<?xml version="1.0" encoding="utf-8"?>')
        m.append('<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="bookid" '
                 'prefix="rendition: http://www.idpf.org/vocab/rendition/#">')
        m.append('<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">')
        m.append(f'<dc:identifier id="bookid">{escape(self.identifier)}</dc:identifier>')
        m.append(f'<dc:title>{escape(self.title)}</dc:title>')
        m.append(f'<dc:creator id="creator">{escape(self.author)}</dc:creator>')
        m.append(f'<dc:language>{escape(self.language)}</dc:language>')
        if self.description:
            m.append(f'<dc:description>{escape(self.description)}</dc:description>')
        for s in self.subjects:
            m.append(f'<dc:subject>{escape(s)}</dc:subject>')
        if self.source:
            m.append(f'<dc:source>{escape(self.source)}</dc:source>')
        m.append('<dc:publisher>webnovel-epub</dc:publisher>')
        m.append(f'<meta property="dcterms:modified">{now}</meta>')
        if self.cover:
            m.append('<meta name="cover" content="cover-image"/>')
        m.append('</metadata>')
        m.append('<manifest>')
        m.append('<item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>')
        m.append('<item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>')
        m.append('<item id="css" href="style/style.css" media-type="text/css"/>')
        if self.cover:
            href, _, mt = self.cover
            m.append(f'<item id="cover-image" href="{href}" media-type="{mt}" properties="cover-image"/>')
        for i, (href, (_, mt)) in enumerate(sorted(self.images.items()), 1):
            m.append(f'<item id="img{i}" href="{escape(href)}" media-type="{mt}"/>')
        for doc_id, href, _, _, _ in self.docs:
            m.append(f'<item id="{doc_id}" href="{escape(href)}" media-type="application/xhtml+xml"/>')
        m.append('</manifest>')
        m.append('<spine toc="ncx">')
        for doc_id, _, _, _, _ in self.docs:
            m.append(f'<itemref idref="{doc_id}"/>')
        m.append('</spine>')
        m.append('</package>')
        return "\n".join(m)

    def _nav(self):
        items = "\n".join(f'      <li><a href="{escape(href)}">{escape(title)}</a></li>'
                          for _, href, title, _, in_toc in self.docs if in_toc)
        body = ('<nav epub:type="toc" id="toc">\n    <h1>Contents</h1>\n    <ol>\n' + items +
                '\n    </ol>\n  </nav>')
        if self.cover:
            body += ('\n  <nav epub:type="landmarks" hidden="hidden">\n    <ol>'
                     '<li><a epub:type="cover" href="text/cover.xhtml">Cover</a></li></ol>\n  </nav>')
        return XHTML_HEAD.format(lang=escape(self.language), title="Contents", css="style/style.css",
                                 body=body, body_attrs="")

    def _ncx(self):
        pts = []
        n = 0
        for doc_id, href, title, _, in_toc in self.docs:
            if not in_toc:
                continue
            n += 1
            pts.append(f'    <navPoint id="np{n}" playOrder="{n}"><navLabel><text>{escape(title)}</text></navLabel>'
                       f'<content src="{escape(href)}"/></navPoint>')
        return ('<?xml version="1.0" encoding="utf-8"?>\n'
                '<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1">\n'
                f'  <head><meta name="dtb:uid" content="{escape(self.identifier)}"/>'
                '<meta name="dtb:depth" content="1"/><meta name="dtb:totalPageCount" content="0"/>'
                '<meta name="dtb:maxPageNumber" content="0"/></head>\n'
                f'  <docTitle><text>{escape(self.title)}</text></docTitle>\n'
                f'  <docAuthor><text>{escape(self.author)}</text></docAuthor>\n'
                '  <navMap>\n' + "\n".join(pts) + '\n  </navMap>\n</ncx>\n')

    def write(self, path):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".part")
        with zipfile.ZipFile(tmp, "w") as z:
            z.writestr(zipfile.ZipInfo("mimetype"), "application/epub+zip", compress_type=zipfile.ZIP_STORED)
            z.writestr("META-INF/container.xml", CONTAINER, compress_type=zipfile.ZIP_DEFLATED)
            z.writestr("OEBPS/content.opf", self._opf(), compress_type=zipfile.ZIP_DEFLATED)
            z.writestr("OEBPS/nav.xhtml", self._nav(), compress_type=zipfile.ZIP_DEFLATED)
            z.writestr("OEBPS/toc.ncx", self._ncx(), compress_type=zipfile.ZIP_DEFLATED)
            z.writestr("OEBPS/style/style.css", CSS, compress_type=zipfile.ZIP_DEFLATED)
            if self.cover:
                href, data, _ = self.cover
                z.writestr("OEBPS/" + href, data, compress_type=zipfile.ZIP_STORED)
            for href, (data, _) in self.images.items():
                z.writestr("OEBPS/" + href, data, compress_type=zipfile.ZIP_STORED)
            for _, href, _, xhtml, _ in self.docs:
                z.writestr("OEBPS/" + href, xhtml, compress_type=zipfile.ZIP_DEFLATED)
        tmp.replace(path)
        return path


def cover_page_body(cover_href):
    return (f'<div class="cover"><img src="../{escape(cover_href)}" alt="Cover"/></div>')


def title_page_body(book, chapter_count, first_idx, last_idx):
    from html import escape as e
    parts = ['<div class="title-page">', f'<h1>{e(book.title)}</h1>', f'<p class="author">{e(book.author)}</p>']
    if book.synopsis:
        parts.append('<h2>Synopsis</h2>')
        for para in [p.strip() for p in book.synopsis.split("\n") if p.strip()]:
            parts.append(f'<p class="synopsis">{e(para)}</p>')
    if book.tags:
        parts.append(f'<p class="meta">{e(" · ".join(book.tags))}</p>')
    rng = f"Chapters {first_idx}–{last_idx} of {len(book.chapters)} listed" if chapter_count else ""
    parts.append(f'<p class="meta">{e(rng)}<br/>Source: <a href="{e(book.url)}">{e(book.url)}</a></p>')
    parts.append('</div>')
    return "\n".join(parts)
