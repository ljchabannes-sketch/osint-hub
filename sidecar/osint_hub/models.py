from __future__ import annotations

import hashlib
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Literal

Reliability = Literal["official", "community", "unverified"]
EntityType = Literal["organization", "domain", "contract", "event", "document", "sanction", "topic", "archive",
                     "vulnerability", "person", "account"]


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass
class Item:
    source: str
    source_id: str
    title: str
    url: str
    entity_type: EntityType
    snippet: str = ""
    date: str | None = None  # date du document
    country: str | None = None
    reliability: Reliability = "official"
    collected_at: str = field(default_factory=now_iso)
    score: float = 0.0
    first_seen: str | None = None  # première fois que l'entité est entrée dans l'index local
    seen_before: bool = False  # déjà présente dans l'index avant cette recherche

    @property
    def uid(self) -> str:
        return f"{self.source}:{self.source_id}"

    @property
    def dedup_key(self) -> str:
        norm = " ".join(self.title.lower().split())
        return hashlib.sha1(f"{self.entity_type}|{norm}|{self.url}".encode()).hexdigest()

    def to_dict(self) -> dict:
        d = asdict(self)
        d["uid"] = self.uid
        return d


@dataclass
class ConnectorMeta:
    name: str
    label: str
    homepage: str
    license: str
    reliability: Reliability
    purpose: str
    entity_types: tuple[str, ...]
    rate_limit_per_sec: float = 1.0
    quota: str = "sans clé, usage raisonnable"
    requires_key: bool = False
