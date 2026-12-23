"""Logo des sociétés : favicon haute résolution du site officiel.

Clearbit étant fermé, on essaie plusieurs sources dans l'ordre. Résultat
mis en cache dans data/logos/ (suffixe _logo2) ; un fichier .miss évite
de retenter en boucle.
"""

import base64
import io
import urllib.request
from pathlib import Path

LOGO_DIR = Path(__file__).resolve().parent.parent / "data" / "logos"

SOURCES = [
    # Google faviconV2 : renvoie 404 s'il n'a pas d'icône (pas de globe par défaut)
    "https://img.logo.dev/{domain}?token=pk_R0TmxFd8RkKBVR6HO32Vsw&size=128&format=png",
    #,"https://t3.gstatic.com/faviconV2?client=SOCIAL&type=FAVICON&fallback_opts=TYPE,SIZE,URL&url=https://{domain}&size=128"
    #,"https://icons.duckduckgo.com/ip3/{domain}.ico",
]
REQUEST_TIMEOUT = 8
LOGO_PX = 64


def domain_of(website: str | None) -> str | None:
    if not website:
        return None
    try:
        host = website.split("//", 1)[1].split("/", 1)[0]
    except IndexError:
        return None
    return host.removeprefix("www.")


def _to_png(data: bytes) -> bytes | None:
    """Normalise en PNG carré LOGO_PX (gère .ico) ; None si illisible."""
    try:
        from PIL import Image
        img = Image.open(io.BytesIO(data)).convert("RGBA")
        img.thumbnail((LOGO_PX, LOGO_PX))
        out = io.BytesIO()
        img.save(out, format="PNG")
        return out.getvalue()
    except Exception:  # noqa: BLE001
        return None


def fetch_logo_bytes(ticker: str, website: str | None) -> bytes | None:
    stem = ticker.replace(".", "_")
    LOGO_DIR.mkdir(parents=True, exist_ok=True)
    cache = LOGO_DIR / f"{stem}_logo2.png"
    if cache.exists():
        return cache.read_bytes()
    miss = LOGO_DIR / f"{stem}_logo2.miss"
    if miss.exists():
        return None
    domain = domain_of(website)
    if not domain:
        miss.write_text("")
        return None
    for source in SOURCES:
        try:
            req = urllib.request.Request(
                source.format(domain=domain),
                headers={"User-Agent": "Mozilla/5.0"})
            data = urllib.request.urlopen(req, timeout=REQUEST_TIMEOUT).read()
        except Exception:  # noqa: BLE001
            continue
        png = _to_png(data) if data and len(data) > 120 else None
        if png:
            cache.write_bytes(png)
            return png
    miss.write_text("")
    return None


def logo_data_uri(ticker: str, website: str | None) -> str | None:
    """Logo encodé en data-URI, pour st.column_config.ImageColumn."""
    data = fetch_logo_bytes(ticker, website)
    if not data:
        return None
    return "data:image/png;base64," + base64.b64encode(data).decode()