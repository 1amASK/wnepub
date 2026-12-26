"""Command-line entry point for the webnovel-epub toolkit."""
import argparse
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import urlparse

from lxml import etree

from .adapters import has_dedicated, pick_adapter
from .adapters.base import slugify
from .cleaner import ImageStore, normalize_image, text_length
from .epub import EpubBook, cover_page_body, title_page_body
from .fetcher import Fetcher, log
from .models import Book

def cache_root() -> Path:
    """Directory for downloaded pages, chapters and images.

    Override with the WNEPUB_CACHE_DIR environment variable. Default: ./cache
    """
    env = os.environ.get("WNEPUB_CACHE_DIR")
    return Path(env).expanduser() if env else Path.cwd() / "cache"


def out_root() -> Path:
    """Directory for generated EPUB files.

    Override with the WNEPUB_OUT_DIR environment variable. Default: ./epubs
    """
    env = os.environ.get("WNEPUB_OUT_DIR")
    return Path(env).expanduser() if env else Path.cwd() / "epubs"
XML_PARSER = etree.XMLParser(resolve_entities=False)
IMG_REF_RE = re.compile(r'<img[^>]+src="\.\./(images/[^"]+)"')


def parse_args(argv=None):
    p = argparse.ArgumentParser(
        prog="wnepub",
        description="Build an EPUB 3 (cover + inline art + chapters) from a web novel page.")
    p.add_argument("url", nargs="?", help="Book page URL (a chapter URL also works for supported sites)")
    p.add_argument("--start", type=int, help="First chapter position to include (1-based, site order)")
    p.add_argument("--end", type=int, help="Last chapter position to include (inclusive)")
    p.add_argument("--max-chapters", type=int, help="Include at most this many chapters from --start")
    p.add_argument("--output", "-o", help="Output .epub path (default: $WNEPUB_OUT_DIR or ./epubs/<slug>[-range].epub)")
    p.add_argument("--delay", type=float, default=1.5, help="Seconds between network requests (default 1.5)")
    p.add_argument("--no-cache", action="store_true", help="Ignore cached pages/images and refetch")
    p.add_argument("--update", action="store_true",
                   help="Refresh the book page + chapter list, fetch only chapters not yet cached, rebuild")
    p.add_argument("--refresh-chapters", action="store_true", help="Re-download chapter pages even if cached")
    p.add_argument("--no-images", action="store_true", help="Skip inline illustrations")
    p.add_argument("--engine", choices=["auto", "native", "lncrawl"], default="auto",
                   help="auto: dedicated adapter, else lightnovel-crawler if it supports the site, else generic")
    p.add_argument("--adapter", choices=["generic"], help="Force the generic adapter")
    p.add_argument("--list-only", action="store_true", help="Print metadata + chapter list and exit (native engines)")
    p.add_argument("--verify-only", metavar="EPUB", help="Verify an existing EPUB and exit (no download)")
    return p.parse_args(argv)


def select_range(chapters, start, end, max_chapters):
    n = len(chapters)
    s = max(1, start or 1)
    e = min(n, end or n)
    if max_chapters:
        e = min(e, s + max_chapters - 1)
    return [c for c in chapters if s <= c.index <= e]


def load_json(p, default):
    try:
        return json.loads(Path(p).read_text(encoding="utf-8"))
    except Exception:
        return default


def _esc(s):
    from html import escape
    return escape(s or "")


def build_native(args):
    pre_adapter = pick_adapter(args.url, None, force=args.adapter)
    burl = pre_adapter.book_url(args.url)
    slug = slugify(urlparse(burl).path.rstrip("/").rsplit("/", 1)[-1] or urlparse(burl).netloc)
    cache = cache_root() / slug
    cache.mkdir(parents=True, exist_ok=True)
    fetcher = Fetcher(cache, delay=args.delay, use_cache=not args.no_cache)
    adapter = pick_adapter(burl, fetcher, force=args.adapter)
    log(f"* adapter: {adapter.name}  cache: {cache}")

    book_json = cache / "book.json"
    refresh_meta = args.update or args.no_cache
    if book_json.exists() and not refresh_meta and not args.list_only:
        book = Book.from_dict(load_json(book_json, {}))
    else:
        # --list-only always refreshes the list so newly released chapters show up
        book = adapter.get_book(burl, refresh=refresh_meta or args.list_only)
        book_json.write_text(json.dumps(book.to_dict(), ensure_ascii=False, indent=1), encoding="utf-8")
    log(f"* {book.title} — {book.author}: {len(book.chapters)} chapters listed")
    if not book.chapters:
        raise SystemExit("No chapters found on the page.")

    if args.list_only:
        print(json.dumps({k: v for k, v in book.to_dict().items() if k != "chapters"}, ensure_ascii=False, indent=1))
        for c in book.chapters:
            print(f"{c.index}\t{c.title}\t{c.url}")
        return None

    chosen = select_range(book.chapters, args.start, args.end, args.max_chapters)
    if not chosen:
        raise SystemExit("Selected chapter range is empty.")
    log(f"* building positions {chosen[0].index}–{chosen[-1].index} ({len(chosen)} chapters)")

    ch_dir = cache / "chapter-data"
    ch_dir.mkdir(exist_ok=True)
    images = ImageStore(fetcher, enabled=not args.no_images)
    results, failed = [], []
    t0 = time.time()
    for i, ref in enumerate(chosen, 1):
        cj = ch_dir / f"{ref.index:05d}-{slugify(ref.id)[:80]}.json"
        data = None
        if cj.exists() and not args.no_cache and not args.refresh_chapters:
            data = load_json(cj, None)
        if data is None:
            try:
                title, xhtml = adapter.get_chapter(book, ref, refresh=args.refresh_chapters or args.no_cache,
                                                   images=images)
            except Exception as e:
                log(f"  ! [{ref.index}] {ref.title}: {e}")
                failed.append((ref.index, ref.title, str(e)))
                continue
            data = {"index": ref.index, "id": ref.id, "url": ref.url, "title": title, "xhtml": xhtml,
                    "fetched_at": time.time()}
            cj.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            if text_length(xhtml) < 20 and "<img" not in xhtml:
                log(f"  ! [{ref.index}] {ref.title}: chapter text is empty (locked?)")
                failed.append((ref.index, ref.title, "empty"))
        results.append(data)
        if i % 10 == 0 or i == len(chosen):
            log(f"  - {i}/{len(chosen)} chapters ready ({time.time() - t0:.0f}s, {fetcher.network_requests} requests)")

    if not results:
        raise SystemExit("No chapters could be fetched.")

    # image index: epub image path -> source URL, so cached chapters keep their art on rebuilds
    idx_path = cache / "image-index.json"
    idx = load_json(idx_path, {})
    for u, name in images.by_url.items():
        if name:
            idx[name] = u
    idx_path.write_text(json.dumps(idx, indent=1), encoding="utf-8")
    missing = set()
    for d in results:
        for src in IMG_REF_RE.findall(d["xhtml"]):
            if src in images.items:
                continue
            u = idx.get(src)
            ok = False
            if u:
                try:
                    data, ext, mt, w, h = normalize_image(fetcher.get_bytes(u))
                    images.items[src] = (data, mt)
                    ok = True
                except Exception:
                    ok = False
            if not ok:
                missing.add(src)
    if missing:
        log(f"  ! {len(missing)} inline images missing; removing references")
        for d in results:
            for src in missing:
                d["xhtml"] = re.sub(r'<img[^>]+src="\.\./' + re.escape(src) + r'"[^>]*/?>', "", d["xhtml"])

    cover = None
    if book.cover_url:
        try:
            cover = normalize_image(fetcher.get_bytes(book.cover_url, referer=book.url))
        except Exception as e:
            log(f"  ! cover download failed: {e}")

    ep = EpubBook(book.title, book.author, language=book.language or "en",
                  identifier=f"urn:webnovel-epub:{book.source}:{book.slug}",
                  description=book.synopsis, subjects=book.tags, source=book.url)
    if cover:
        data, ext, mt, w, h = cover
        ep.set_cover(data, ext, mt)
        ep.add_doc("text/cover.xhtml", "Cover", cover_page_body(ep.cover[0]), body_attrs=' class="cover-page"',
                   in_toc=False)
    ep.add_doc("text/title.xhtml", "Title Page",
               title_page_body(book, len(results), chosen[0].index, chosen[-1].index))
    for name, val in images.items.items():
        ep.add_image(name, val[0], val[1])
    for d in results:
        body = f'<h1 class="chapter-title">{_esc(d["title"])}</h1>\n{d["xhtml"]}'
        ep.add_doc(f"text/chapter-{d['index']:05d}.xhtml", d["title"], body)

    full = chosen[0].index == 1 and chosen[-1].index == len(book.chapters)
    suffix = "" if full else f"-ch{chosen[0].index}-{chosen[-1].index}"
    out = Path(args.output) if args.output else out_root() / f"{book.slug}{suffix}.epub"
    ep.write(out)
    summary = {
        "output": str(out), "engine": f"native:{adapter.name}", "title": book.title, "author": book.author,
        "chapters_listed": len(book.chapters), "chapters_in_epub": len(results),
        "range": [chosen[0].index, chosen[-1].index], "failed": failed,
        "cover": bool(cover), "cover_size": [cover[3], cover[4]] if cover else None,
        "inline_images": len(ep.images), "images_skipped": images.skipped,
        "bytes": out.stat().st_size, "seconds": round(time.time() - t0, 1),
        "network_requests": fetcher.network_requests,
    }
    (cache / "last-build.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    return summary


def lncrawl_exe():
    """Locate the optional lightnovel-crawler executable on PATH."""
    return shutil.which("lncrawl")


def lncrawl_supports(url):
    exe = lncrawl_exe()
    if not exe:
        return False
    host = urlparse(url).netloc.lower()
    host = host[4:] if host.startswith("www.") else host
    r = subprocess.run([str(exe), "sources", "view", host], capture_output=True, text=True)
    return "No source found" not in (r.stdout + r.stderr) and r.returncode == 0


def build_lncrawl(args):
    exe = lncrawl_exe()
    if not exe:
        raise SystemExit("lightnovel-crawler is not installed. Install the optional extra: pip install 'wnepub[lncrawl]'")
    slug = slugify(urlparse(args.url).path.rstrip("/").rsplit("/", 1)[-1] or urlparse(args.url).netloc)
    data_dir = cache_root() / slug / "lncrawl"
    data_dir.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ, LNCRAWL_DATA_PATH=str(data_dir))
    cmd = [str(exe), "crawl", args.url, "--noin", "-f", "epub"]
    if (args.start or 1) == 1 and (args.max_chapters or args.end):
        cmd += ["--first", str(args.max_chapters or args.end)]
    else:
        cmd += ["--all"]
    if args.update:
        cmd += ["--resume"]
    log("* engine: lightnovel-crawler → " + " ".join(cmd))
    before = time.time()
    subprocess.run(cmd, env=env, check=False)
    eps = [p for p in glob.glob(str(data_dir / "**" / "*.epub"), recursive=True) if os.path.getmtime(p) >= before - 1]
    if not eps:
        raise SystemExit("lightnovel-crawler produced no EPUB.")
    src = max(eps, key=os.path.getmtime)
    out = Path(args.output) if args.output else out_root() / f"{slug}.epub"
    out.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src, out)
    return {"output": str(out), "engine": "lncrawl", "bytes": out.stat().st_size}


def verify(path):
    """Check zip layout, parse every XML file, report chapter/image counts and sample text."""
    import io
    import zipfile
    rep = {"path": str(path), "errors": []}
    with zipfile.ZipFile(path) as z:
        infos = z.infolist()
        rep["first_entry"] = infos[0].filename
        rep["mimetype_stored"] = infos[0].filename == "mimetype" and infos[0].compress_type == zipfile.ZIP_STORED
        if z.read("mimetype") != b"application/epub+zip":
            rep["errors"].append("bad mimetype")
        bad = z.testzip()
        if bad:
            rep["errors"].append(f"corrupt zip entry {bad}")
        names = z.namelist()
        cont = etree.fromstring(z.read("META-INF/container.xml"), XML_PARSER)
        opf_path = cont.find(".//{urn:oasis:names:tc:opendocument:xmlns:container}rootfile").get("full-path")
        opf_dir = os.path.dirname(opf_path)
        rep["opf"] = opf_path
        xmls = [n for n in names if n.endswith((".xhtml", ".opf", ".ncx", ".xml"))]
        for n in xmls:
            try:
                etree.fromstring(z.read(n), XML_PARSER)
            except etree.XMLSyntaxError as e:
                rep["errors"].append(f"XML error in {n}: {e}")
        rep["xml_files_parsed"] = len(xmls)
        chapters = sorted((n for n in names if "/text/chapter-" in n or re.search(r"(^|/)chapter_\d+\.xhtml$", n)),
                          key=lambda n: int(re.search(r"(\d+)\.xhtml$", n).group(1)))
        rep["chapters"] = len(chapters)
        imgs = [n for n in names if re.search(r"\.(jpe?g|png|gif|webp|svg)$", n, re.I)]
        rep["images_total"] = len(imgs)
        rep["inline_images"] = len([n for n in imgs if not n.rsplit("/", 1)[-1].startswith("cover.")])
        cov = [n for n in imgs if n.rsplit("/", 1)[-1].startswith("cover.")]
        if cov:
            from PIL import Image
            im = Image.open(io.BytesIO(z.read(cov[0])))
            rep["cover"] = {"file": cov[0], "format": im.format, "size": list(im.size), "bytes": len(z.read(cov[0]))}
            opf_txt = z.read(opf_path).decode()
            rep["cover_declared"] = 'properties="cover-image"' in opf_txt and 'name="cover"' in opf_txt
        else:
            rep["cover"] = None
        from lxml import html as LH

        def txt(n):
            return " ".join(LH.fromstring(z.read(n)).text_content().split())
        if chapters:
            rep["first_chapter"] = txt(chapters[0])[:220]
            rep["last_chapter"] = txt(chapters[-1])[:220]
            rep["empty_chapters"] = [n for n in chapters if len(txt(n)) < 50]
        opf = etree.fromstring(z.read(opf_path), XML_PARSER)
        ns = {"o": "http://www.idpf.org/2007/opf"}
        for it in opf.findall(".//o:manifest/o:item", ns):
            if os.path.normpath(os.path.join(opf_dir, it.get("href"))) not in names:
                rep["errors"].append(f"manifest item missing from zip: {it.get('href')}")
        ids = {it.get("id") for it in opf.findall(".//o:manifest/o:item", ns)}
        for ir in opf.findall(".//o:spine/o:itemref", ns):
            if ir.get("idref") not in ids:
                rep["errors"].append(f"spine idref not in manifest: {ir.get('idref')}")
        nav_name = next((n for n in names if n.endswith("nav.xhtml")), None)
        nav = etree.fromstring(z.read(nav_name), XML_PARSER) if nav_name else None
        rep["nav_entries"] = len(nav.findall(".//{http://www.w3.org/1999/xhtml}a")) if nav is not None else 0
        # every img src in chapters resolves
        broken = []
        for n in chapters:
            for src in re.findall(rb'<img[^>]+src="([^"]+)"', z.read(n)):
                tgt = os.path.normpath(os.path.join(os.path.dirname(n), src.decode()))
                if tgt not in names:
                    broken.append((n, src.decode()))
        if broken:
            rep["errors"].append(f"broken image refs: {broken[:5]}")
        rep["bytes"] = os.path.getsize(path)
    rep["ok"] = not rep["errors"] and rep["mimetype_stored"] and not rep.get("empty_chapters")
    return rep


def main(argv=None):
    args = parse_args(argv)
    if args.verify_only:
        report = verify(args.verify_only)
        print(json.dumps(report, ensure_ascii=False, indent=1))
        return 0 if report["ok"] else 2
    if not args.url:
        parse_args(["--help"])
        return 2
    engine = args.engine
    if engine == "auto" and not args.adapter and not has_dedicated(args.url) and lncrawl_supports(args.url):
        engine = "lncrawl"
    summary = build_lncrawl(args) if engine == "lncrawl" else build_native(args)
    if summary is None:
        return 0
    summary["verify"] = verify(summary["output"])
    print(json.dumps(summary, ensure_ascii=False, indent=1))
    return 0 if summary["verify"]["ok"] else 2


if __name__ == "__main__":
    sys.exit(main())
