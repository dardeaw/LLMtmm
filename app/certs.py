"""Certification formatting like TMM (CertificationStyle). Table generated from TMM's MediaCertification enum.
LARGE (the user's TMM setting): 「US:PG-13 / US:Rated PG-13」, 「DE:FSK 18 / DE:FSK-18 / DE:FSK18 / DE:18 …」,
TV ratings with one notation stay short: 「US:TV-14」. Not rated -> 「NR」."""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

STYLES = {"SHORT": "短：PG-13", "MEDIUM": "中：US: PG-13", "LARGE": "大：US:PG-13 / US:Rated PG-13（TMM 預設，Kodi 皮膚最好讀）"}
NR = {"nr", "not rated", "unrated", "not_rated", "nr-unrated"}


@lru_cache(maxsize=1)
def _table() -> dict[str, list]:
    try:
        return json.loads((Path(__file__).with_name("certs.json")).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def find(country: str, name: str) -> tuple[str, str, list[str]] | None:
    """(country, official name, notations) of the certification `name` in `country`, or None."""
    n = (name or "").strip().lower()
    if not n:
        return None
    for official, notes in _table().get(country.upper(), []):
        if official.lower() == n or n in (x.lower() for x in notes):
            return country.upper(), official, notes
    return None


def format_cert(country: str, name: str, style: str = "LARGE") -> str:
    """The text written to <mpaa> / <certification>."""
    name = (name or "").strip()
    if not name:
        return ""
    if name.lower() in NR:
        return "NR"
    hit = find(country, name)
    if not hit:
        return name  # unknown to TMM's table: keep what TMDB says
    cc, official, notes = hit
    cc = "UK" if cc == "GB" else cc
    if style == "SHORT":
        return official
    if style == "MEDIUM":
        return f"{cc}: {official}"
    return " / ".join(f"{cc}:{n}" for n in notes)
