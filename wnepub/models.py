from dataclasses import dataclass, field, asdict
from typing import List, Optional


@dataclass
class ChapterRef:
    index: int          # 1-based position in the site's reading order
    id: str             # stable site chapter id (slug)
    title: str
    url: str
    number: Optional[int] = None   # chapter number parsed from the title/id, if any

    def to_dict(self):
        return asdict(self)


@dataclass
class Book:
    url: str
    slug: str
    title: str
    author: str = "Unknown"
    synopsis: str = ""
    tags: List[str] = field(default_factory=list)
    cover_url: Optional[str] = None
    status: str = ""
    language: str = "en"
    source: str = ""
    chapters: List[ChapterRef] = field(default_factory=list)

    def to_dict(self):
        return asdict(self)

    @classmethod
    def from_dict(cls, d):
        d = dict(d)
        d["chapters"] = [ChapterRef(**c) for c in d.get("chapters", [])]
        return cls(**d)
