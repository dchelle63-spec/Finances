"""Logos de sociétés : favicon multi-sources avec cache disque local.

Sources essayées dans l'ordre (Google favicon, DuckDuckGo, Clearbit) ;
le résultat est mis en cache dans data/logos/ pour ne pas re-télécharger
à chaque session. Un fichier `.miss` évite de retenter en boucle les
valeurs sans site connu.
"""

import urllib.request
from pathlib import Path

LOGO_DIR = Path(__file__).resolve().parent.parent / "data" / "logos"

SOURCES = [
    "https://www.google.com/s2/favicons?domain={domain}&sz=128",
    "https://icons.duckduckgo.com/ip3/{domain}.ico",
    "https://logo.clearbit.com/{domain}",
]


def domain_of(website: str | None) -> str | None:
    if not website:
        return None
    try:
        host = website.split("//", 1)[1].split("/", 1)[0]
    except IndexError:
        return None
    return host.removeprefix("www.")


def fetch_logo_bytes(ticker: str, website: str | None) -> bytes | None:
    stem = ticker.replace(".", "_")
    LOGO_DIR.mkdir(parents=True, exist_ok=True)
    cache = LOGO_DIR / f"{stem}.png"
    if cache.exists():
        return cache.read_bytes()
    miss = LOGO_DIR / f"{stem}.miss"
    if miss.exists():
        return None
    domain = domain_of(website)
    if not domain:
        miss.write_text("")
        return None
    for pattern in SOURCES:
        try:
            data = urllib.request.urlopen(pattern.format(domain=domain), timeout=8).read()
        except Exception:  # noqa: BLE001
            continue
        if data and len(data) > 120:
            cache.write_bytes(data)
            return data
    miss.write_text("")
    return None
