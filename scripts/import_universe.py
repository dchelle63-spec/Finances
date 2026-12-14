#!/usr/bin/env python3
"""Point d'entrée : importe prix + fondamentaux pour tout l'univers.

Usage :
    python3 scripts/import_universe.py                     # univers complet, 10 ans
    python3 scripts/import_universe.py --tickers AI.PA,TE.PA
    python3 scripts/import_universe.py --period 5y --out data
"""

import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from config.universe import REFERENCE_INDEX, UNIVERSE  # noqa: E402
from importer import fundamentals, prices  # noqa: E402
from importer.store import DataStore  # noqa: E402


def main() -> int:
    args = parse_args()
    store = DataStore(Path(args.out))
    tickers = args.tickers.split(",") if args.tickers else list(UNIVERSE)

    snapshot_rows: list[dict] = []
    failures: list[tuple[str, str]] = []

    for i, ticker in enumerate(tickers, 1):
        label = UNIVERSE.get(ticker, {}).get("name", "")
        print(f"[{i}/{len(tickers)}] {ticker} {label}", flush=True)
        try:
            df = prices.fetch_prices(ticker, args.period)
            store.save_prices(ticker, df)
        except Exception as e:  # noqa: BLE001
            failures.append((ticker, f"prix: {e}"))
            print(f"    ECHEC prix: {e}", flush=True)
            continue
        try:
            info = fundamentals.fetch_info(ticker)
            statements = fundamentals.fetch_annual_statements(ticker)
            store.save_fundamentals(ticker, info, statements)
            snapshot_rows.append(_snapshot_row(ticker, label, info, len(df)))
        except Exception as e:  # noqa: BLE001
            failures.append((ticker, f"fondamentaux: {e}"))
            print(f"    ECHEC fondamentaux: {e}", flush=True)
        time.sleep(args.pause)

    if not args.no_index:
        try:
            idx = prices.fetch_index_prices(REFERENCE_INDEX, args.period)
            store.save_prices(REFERENCE_INDEX, idx)
            print(f"Indice de référence {REFERENCE_INDEX}: {len(idx)} lignes", flush=True)
        except Exception as e:  # noqa: BLE001
            failures.append((REFERENCE_INDEX, str(e)))

    if snapshot_rows:
        path = store.save_snapshot(snapshot_rows)
        print(f"Snapshot: {path}", flush=True)

    print(f"\nTermine: {len(snapshot_rows)}/{len(tickers)} valeurs OK", flush=True)
    if failures:
        print("Echecs:")
        for ticker, reason in failures:
            print(f"  - {ticker}: {reason}")
    return 0 if snapshot_rows else 1


def _snapshot_row(ticker: str, label: str, info: dict, n_prices: int) -> dict:
    return {
        "ticker": ticker,
        "name": info.get("shortName") or label,
        "sector": info.get("sector"),
        "beta": info.get("beta"),
        "trailingPE": info.get("trailingPE"),
        "dividendYield": info.get("dividendYield"),
        "debtToEquity": info.get("debtToEquity"),
        "operatingMargins": info.get("operatingMargins"),
        "returnOnEquity": info.get("returnOnEquity"),
        "marketCap": info.get("marketCap"),
        "n_price_rows": n_prices,
    }


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Import Yahoo Finance (prix + fondamentaux)")
    p.add_argument("--tickers", help="tickers séparés par des virgules (défaut: univers)")
    p.add_argument("--period", default="max", help="période de prix (défaut: max, depuis l introduction en bourse)")
    p.add_argument("--out", default="data", help="dossier de sortie (défaut: data)")
    p.add_argument("--pause", type=float, default=1.0, help="pause entre tickers en s")
    p.add_argument("--no-index", action="store_true", help="ne pas importer le CAC 40")
    return p.parse_args()


if __name__ == "__main__":
    raise SystemExit(main())
