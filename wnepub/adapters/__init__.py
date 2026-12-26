"""Site adapter registry.

Add a site plugin: create adapters/<site>.py with a subclass of BaseAdapter that sets
name and domains, then register it in ADAPTERS below. Anything not matched falls
through to the GenericAdapter (heuristics + trafilatura) or, with --engine lncrawl,
to lightnovel-crawler.
"""
from urllib.parse import urlparse

from .base import BaseAdapter
from .novelping import NovelPingAdapter
from .freewebnovel import FreeWebNovelAdapter
from .generic import GenericAdapter

ADAPTERS = [NovelPingAdapter, FreeWebNovelAdapter]


def pick_adapter(url: str, fetcher, force: str = None) -> BaseAdapter:
    host = urlparse(url).netloc.lower()
    if force == "generic":
        return GenericAdapter(fetcher)
    for cls in ADAPTERS:
        if any(host == d or host.endswith("." + d) for d in cls.domains):
            return cls(fetcher)
    return GenericAdapter(fetcher)


def has_dedicated(url: str) -> bool:
    host = urlparse(url).netloc.lower()
    return any(host == d or host.endswith("." + d) for cls in ADAPTERS for d in cls.domains)
