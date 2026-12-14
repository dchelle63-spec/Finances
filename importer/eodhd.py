"""EODHD (optionnel) : historique de BNA longue durée, au-delà des 4 exercices Yahoo.

Nécessite une clé API (compte EODHD), saisie dans Réglages → Sources de données
et stockée localement dans data/settings.json (jamais versionnée).

Symboles : Yahoo « AI.PA » devient « AI.FR » chez EODHD (Euronext Paris).
Les données sont importées sur disque (data/eodhd/) soit par
scripts/import_eodhd.py, soit via le bouton de Réglages ; l'interface ne
lit que le cache disque, jamais l'API en direct.
"""

import json
import time
import urllib.parse
import urllib.request
from pathlib import Path

EODHD_DIR = Path(__file__).resolve().parent.parent / "data" / "eodhd"
BASE_URL = "https://api.eodhd.com/api/fundamentals/{symbol}"
REQUEST_TIMEOUT = 30


def eodhd_symbol(ticker: str) -> str:
    """Conversion Yahoo -> EODHD ; Paris (.PA) devient .FR, autres inchangés."""
    stem, _, suffix = ticker.partition(".")
    if suffix.upper() == "PA":
        return f"{stem}.FR"
    return ticker


def api_key() -> str:
    from app.settings import load_settings

    return (load_settings().get("eodhd_api_key") or "").strip()


def fetch_eps_history(ticker: str, key: str | None = None) -> dict[str, float]:
    """EPS dilués annuels {date de fin d'exercice ISO: valeur}, exercices complets."""
    key = (key or api_key()).strip()
    if not key:
        raise RuntimeError("Clé API EODHD absente (Réglages → Sources de données).")
    symbol = eodhd_symbol(ticker)
    url = (f"{BASE_URL.format(symbol=urllib.parse.quote(symbol))}"
           f"?api_token={urllib.parse.quote(key)}&fmt=json&filter=Earnings")
    with urllib.request.urlopen(url, timeout=REQUEST_TIMEOUT) as response:
        payload = json.loads(response.read().decode("utf-8"))
    if not isinstance(payload, dict) or not payload.get("History"):
        raise RuntimeError(f"EODHD : aucune donnée de résultats pour {symbol}.")
    eps: dict[str, float] = {}
    for entry in payload["History"].values():
        if not isinstance(entry, dict):
            continue
        quarter = entry.get("fiscalQuarter", entry.get("quarter"))
        if quarter not in (4, "4"):
            continue
        value = (entry.get("epsDiluted") or entry.get("epsActual")
                 or entry.get("eps"))
        date = entry.get("date") or entry.get("fiscalDateEnding")
        try:
            if date and value is not None and float(value) != 0:
                eps[str(date)[:10]] = float(value)
        except (TypeError, ValueError):
            continue
    if len(eps) < 2:
        raise RuntimeError(f"EODHD : EPS annuels insuffisants pour {symbol}.")
    return dict(sorted(eps.items()))


def save_eps_history(ticker: str, eps: dict[str, float]) -> Path:
    EODHD_DIR.mkdir(parents=True, exist_ok=True)
    path = EODHD_DIR / f"{ticker.replace('.', '_')}.json"
    path.write_text(json.dumps({"ticker": ticker, "source": "eodhd", "eps": eps},
                               ensure_ascii=False, indent=2))
    return path


def load_eps_history(ticker: str) -> dict[str, float] | None:
    path = EODHD_DIR / f"{ticker.replace('.', '_')}.json"
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text())
        return data.get("eps") or None
    except (json.JSONDecodeError, OSError):
        return None


def import_universe(tickers: list[str], pause: float = 0.6) -> list[tuple[str, str]]:
    """Importe l'EPS historique pour chaque ticker ; retourne [(ticker, statut)]."""
    results: list[tuple[str, str]] = []
    for ticker in tickers:
        try:
            eps = fetch_eps_history(ticker)
            save_eps_history(ticker, eps)
            results.append((ticker, f"OK ({len(eps)} exercices)"))
        except Exception as exc:  # noqa: BLE001
            results.append((ticker, f"échec : {exc}"))
        time.sleep(pause)
    return results
