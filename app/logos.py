"""Logo officiel des sociétés via Clearbit (domaine du site officiel).

Contrairement aux favicons (Google/DuckDuckGo), Clearbit renvoie le vrai
logo de la société. Résultat mis en cache dans data/logos/ ; un fichier
`.miss` évite de retenter en boucle les sociétés sans site connu ou sans
logo référencé — dans ce cas rien n'est affiché.

Les anciens caches de favicons ({ticker}.png) sont ignorés : le nom de
cache inclut le suffixe _logo.
"""

import urllib.request
from pathlib import Path

LOGO_DIR = Path(__file__).resolve().parent.parent / "data" / "logos"

SOURCE = "https://logo.clearbit.com/{domain}?size=128"
REQUEST_TIMEOUT = 8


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
    cache = LOGO_DIR / f"{stem}_logo.png"
    if cache.exists():
        return cache.read_bytes()
    miss = LOGO_DIR / f"{stem}_logo.miss"
    if miss.exists():
        return None
    domain = domain_of(website)
    if not domain:
        miss.write_text("")
        return None
    try:
        data = urllib.request.urlopen(SOURCE.format(domain=domain),
                                      timeout=REQUEST_TIMEOUT).read()
    except Exception:  # noqa: BLE001
        miss.write_text("")
        return None
    if data and len(data) > 120:
        cache.write_bytes(data)
        return data
    miss.write_text("")
    return None
