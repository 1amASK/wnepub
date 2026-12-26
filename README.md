# wnepub

Build verified EPUB 3 files from web novel pages, including cover art, inline illustrations, and incremental chapter updates.

![wnepub EPUB output and CLI preview](assets/preview.png)

`wnepub` downloads a book's metadata and chapters, cleans the chapter HTML, embeds images, and writes a mobile-friendly EPUB 3. Every build is checked automatically. A compatibility wrapper, `make-epub`, calls the same command.

## Install

Python 3.10 or newer is required.

```bash
pip install .
# or
uv pip install .
```

From a clone of this repository:

```bash
git clone https://github.com/1amASK/wnepub.git
cd wnepub
pip install .
```

Optional engine for sites that [lightnovel-crawler](https://github.com/lncrawl/lightnovel-crawler) already supports:

```bash
pip install '.[lncrawl]'
```

After installation, `wnepub` is on your PATH. You can also run `python -m wnepub`.

## Usage

```bash
wnepub <book-url>                              # whole book
wnepub <book-url> --end 25                     # chapter positions 1-25
wnepub <book-url> --start 26 --max-chapters 25 # 25 chapters starting at position 26
wnepub <book-url> --update                     # refresh the list, fetch only new chapters, rebuild
wnepub <book-url> --list-only                  # print metadata and the chapter list
wnepub <book-url> -o ./epubs/custom.epub
wnepub --verify-only ./epubs/<file>.epub
```

The older wrapper accepts the same arguments:

```bash
./make-epub <book-url> --update
```

`--start` and `--end` are 1-based positions in the site's chapter list. They usually match chapter numbers, but some sites skip numbers.

Other options:

| Option | Meaning |
| --- | --- |
| `--delay SEC` | Seconds between network requests (default 1.5) |
| `--no-cache` | Ignore cached pages and images and refetch |
| `--refresh-chapters` | Re-download chapter pages even if cached |
| `--no-images` | Skip inline illustrations |
| `--engine auto\|native\|lncrawl` | `auto` uses a dedicated adapter, otherwise lightnovel-crawler when it supports the site, otherwise the generic adapter |
| `--adapter generic` | Force the generic adapter |
| `--list-only` | Print metadata and the chapter list, then exit |
| `--verify-only EPUB` | Check an existing EPUB and exit |

### Output and cache

By default, EPUB files are written to `./epubs/<slug>.epub`, or `./epubs/<slug>-ch<start>-<end>.epub` for a partial range. Downloaded pages, chapters, and images are cached in `./cache/<book-slug>/`.

Override those locations with environment variables:

```bash
export WNEPUB_OUT_DIR="$HOME/epubs"
export WNEPUB_CACHE_DIR="$HOME/.cache/wnepub"
```

`--update` refreshes the book page and chapter list, downloads only chapters that are not already cached, and rebuilds the EPUB.

## Site support

| Site | Engine | Notes |
| --- | --- | --- |
| novelping.com | dedicated adapter | Full chapter list from the site's chapter archive. Hidden anti-copy watermark spans are removed. The site rate-limits fast readers, so keep `--delay` at 1.5 or higher. |
| freewebnovel.com | dedicated adapter | Chapter list from the site's paginated chapter JSON. Empty `<sub>` junk is removed. |
| other sites lightnovel-crawler supports | lightnovel-crawler (auto) | Used when no dedicated adapter matches and `lncrawl` is installed and lists the domain. Install with `pip install '.[lncrawl]'`. |
| anything else | generic adapter | Open Graph metadata, chapter-link heuristics, common content selectors, then trafilatura. |

To add a site, create `wnepub/adapters/<site>.py` with a `BaseAdapter` subclass (`name`, `domains`, `book_url`, `get_book`, `get_chapter`) and register it in `wnepub/adapters/ADAPTERS`.

## EPUB output and verification

Each native build writes an EPUB 3 with:

- an uncompressed `mimetype` file first
- `META-INF/container.xml`, `content.opf` (cover-image property plus the EPUB 2 cover meta), `nav.xhtml`, and `toc.ncx`
- a cover page and a title page with synopsis, tags, and source
- one XHTML file per chapter and a serif, mobile-friendly stylesheet
- a cover converted to JPEG or PNG
- inline illustrations that are filtered (icons, ads, avatars, and tiny images dropped), downloaded, embedded, and rewritten to local paths

Every build is verified automatically: zip layout, XML well-formedness, manifest and spine consistency, image references, and non-empty chapters. The command prints a JSON summary and exits with status 2 if verification fails. Use `--verify-only` to check a file later.

## Personal use

This tool is intended for personal offline reading. Respect each site's terms of use, robots rules, and copyright. Do not redistribute downloaded books. Fetch politely and keep the default delay unless you have a reason to change it.

## License

MIT. See [LICENSE](LICENSE).
