#!/usr/bin/env python3
"""Import EODHD (optionnel) : historique de BNA longue durée.

Préremplit data/eodhd/ avec les EPS dilués annuels (~15 exercices) des
valeurs suivies (univers + watchlists). L'interface « Historique du P/E »
lit ce cache avant de retomber sur Yahoo (4 exercices seulement).

Prérequis : clé API EODHD dans data/settings.json (champ « eodhd_api_key »,
également saisissable dans Réglages → Sources de données).

Usage :
    python3 scripts/import_eodhd.py
    python3 scripts/import_eodhd.py --tickers AI.PA,TE.PA
"""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.settings import load_settings  # noqa: E402
from importer import eodhd  # noqa: E402


def followed_tickers() -> list[str]:
    import json

    root = Path(__file__).resolve().parent.parent
    from config.universe import UNIVERSE

    tickers = set(UNIVERSE)
    for path in (root / "data" / "watchlists.json",):
        if path.exists():
            for entries in json.loads(path.read_text()).values():
                tickers.update(e["ticker"] for e in entries)
    return sorted(tickers)


def main() -> int:
    p = argparse.ArgumentParser(description="Import EODHD : EPS annuels longue durée")
    p.add_argument("--tickers", default="",
                   help="tickers séparés par des virgules (défaut : univers + watchlists)")
    args = p.parse_args()

    key = eodhd.api_key()
    if not key:
        print("Clé API EODHD absente : renseignez « eodhd_api_key » dans "
              "data/settings.json (ou via Réglages → Sources de données).")
        return 1

    tickers = ([t.strip() for t in args.tickers.split(",") if t.strip()]
               if args.tickers else followed_tickers())
    print(f"Import EODHD pour {len(tickers)} valeur(s)...")
    results = eodhd.import_universe(tickers)
    ok = 0
    for ticker, status in results:
        print(f"  {ticker}: {status}")
        ok += status.startswith("OK")
    print(f"\nTerminé : {ok}/{len(tickers)} valeurs importées dans data/eodhd/.")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
