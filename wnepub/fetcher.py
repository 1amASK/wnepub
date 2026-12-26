"""Polite HTTP fetching with retries, rate-limit backoff and an on-disk cache."""
import hashlib
import random
import sys
import time
from pathlib import Path

import requests

UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")

RATE_LIMIT_MARKERS = ("You are opening pages too fast", "Slow down")


def log(msg):
    print(msg, file=sys.stderr, flush=True)


class Fetcher:
    def __init__(self, cache_dir: Path, delay: float = 1.5, use_cache: bool = True,
                 max_retries: int = 5):
        self.cache_dir = Path(cache_dir)
        self.delay = max(0.0, delay)
        self.use_cache = use_cache
        self.max_retries = max_retries
        self.session = requests.Session()
        self.session.headers.update({
            "User-Agent": UA,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9",
        })
        self._last = 0.0
        self.network_requests = 0

    def _path(self, kind, key, ext):
        h = hashlib.sha1(key.encode("utf-8")).hexdigest()[:16]
        safe = "".join(ch if ch.isalnum() or ch in "-_." else "_" for ch in key.rsplit("/", 1)[-1])[:60]
        d = self.cache_dir / kind
        d.mkdir(parents=True, exist_ok=True)
        return d / f"{safe}-{h}.{ext}"

    def _throttle(self):
        wait = self.delay - (time.time() - self._last)
        if wait > 0:
            time.sleep(wait + random.uniform(0, 0.3))
        self._last = time.time()

    def _get(self, url, referer=None, binary=False, method="GET", json_body=None, extra_headers=None):
        headers = {"Referer": referer} if referer else {}
        if extra_headers:
            headers.update(extra_headers)
        backoff = 20
        for attempt in range(1, self.max_retries + 1):
            self._throttle()
            self.network_requests += 1
            try:
                if method == "POST":
                    r = self.session.post(url, headers=headers, json=json_body, timeout=45)
                else:
                    r = self.session.get(url, headers=headers, timeout=45)
            except requests.RequestException as e:
                log(f"  ! network error ({e.__class__.__name__}) on {url}; retry {attempt}")
                time.sleep(min(backoff, 60)); backoff *= 2
                continue
            if r.status_code in (429, 503) or (not binary and any(m in r.text[:5000] for m in RATE_LIMIT_MARKERS)):
                ra = r.headers.get("Retry-After")
                pause = int(ra) if ra and ra.isdigit() else 65
                log(f"  ! rate limited ({r.status_code}) on {url}; waiting {pause}s (attempt {attempt})")
                time.sleep(pause)
                continue
            if r.status_code >= 500:
                log(f"  ! server error {r.status_code} on {url}; retry {attempt}")
                time.sleep(backoff); backoff *= 2
                continue
            r.raise_for_status()
            return r
        raise RuntimeError(f"Failed to fetch after {self.max_retries} attempts: {url}")

    def get_text(self, url, kind="pages", refresh=False, referer=None) -> str:
        p = self._path(kind, url, "html")
        if self.use_cache and not refresh and p.exists() and p.stat().st_size > 0:
            txt = p.read_text(encoding="utf-8", errors="replace")
            if not any(m in txt[:5000] for m in RATE_LIMIT_MARKERS):
                return txt
        r = self._get(url, referer=referer)
        if not r.encoding or r.encoding.lower() == "iso-8859-1":
            r.encoding = r.apparent_encoding or "utf-8"
        txt = r.text
        if self.use_cache:
            p.write_text(txt, encoding="utf-8")
        return txt

    def request_text(self, url, method="GET", json_body=None, kind="pages", refresh=False,
                     referer=None, extra_headers=None, cache_key=None) -> str:
        """GET/POST returning text, cached like get_text (cache key may include the body)."""
        key = cache_key or (url if method == "GET" else f"{url}|POST|{json_body}")
        p = self._path(kind, key, "html")
        if self.use_cache and not refresh and p.exists() and p.stat().st_size > 0:
            txt = p.read_text(encoding="utf-8", errors="replace")
            if not any(m in txt[:5000] for m in RATE_LIMIT_MARKERS):
                return txt
        r = self._get(url, referer=referer, method=method, json_body=json_body, extra_headers=extra_headers)
        if not r.encoding or r.encoding.lower() == "iso-8859-1":
            r.encoding = r.apparent_encoding or "utf-8"
        txt = r.text
        if self.use_cache:
            p.write_text(txt, encoding="utf-8")
        return txt

    def get_bytes(self, url, referer=None):
        p = self._path("images", url, "bin")
        if self.use_cache and p.exists() and p.stat().st_size > 0:
            return p.read_bytes()
        r = self._get(url, referer=referer, binary=True)
        data = r.content
        if self.use_cache:
            p.write_bytes(data)
        return data
