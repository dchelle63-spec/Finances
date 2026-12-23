#!/usr/bin/env python3
"""Construit l'univers élargi de candidats PEA : actions d'Euronext Paris
avec une capitalisation ≥ 50 M€ (paramétrable), via le screener Yahoo
(aucun abonnement requis).

Sortie : data/universe_extra.json
    {
      "fetched_at": "ISO-8601",
      "min_cap": 50000000,
      "tickers": {"TICKER.PA": {"name": "Nom", "cap": 123456789}}
    }

L'interface lit ce fichier quand l'option « Inclure les candidats PEA »
est activée (Réglages → Sources de données).

Usage :
    python3 scripts/fetch_pea_universe.py
    python3 scripts/fetch_pea_universe.py --min-cap 100e6
"""

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import yfinance as yf

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
OUT_FILE = DATA_DIR / "universe_extra.json"


def fetch(min_cap: float) -> dict[str, dict]:
    """Toutes les actions Euronext Paris (EPA) ≥ min_cap, paginées."""
    query = yf.EquityQuery("and", [
        yf.EquityQuery("eq", ["exchange", "PAR"]),
        yf.EquityQuery("gte", ["intradaymarketcap", min_cap]),
    ])
    tickers: dict[str, dict] = {}
    offset, size = 0, 250
    while True:
        res = yf.screen(query, size=size, offset=offset)
        quotes = res.get("quotes", [])
        for q in quotes:
            symbol = q.get("symbol")
            if not symbol or not symbol.endswith(".PA"):
                continue
            tickers[symbol] = {
                "name": q.get("shortName") or q.get("longName") or symbol,
                "cap": q.get("marketCap"),
            }
        offset += len(quotes)
        total = res.get("total", 0)
        if not quotes or offset >= total:
            break
    return tickers


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--min-cap", type=float, default=50e6,
                        help="Capitalisation minimale en euros (défaut : 50 M€).")
    args = parser.parse_args()

    print(f"Screener Yahoo : Euronext Paris, capitalisation ≥ {args.min_cap:,.0f} €")
    tickers = fetch(args.min_cap)
    payload = {
        "fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "min_cap": int(args.min_cap),
        "tickers": tickers,
    }
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    OUT_FILE.write_text(json.dumps(payload, ensure_ascii=False, indent=1))
    print(f"{len(tickers)} candidats écrits dans {OUT_FILE}")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:  # noqa: BLE001
        print(f"Échec : {exc}", file=sys.stderr)
        sys.exit(1)
