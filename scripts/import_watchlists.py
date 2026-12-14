#!/usr/bin/env python3
"""Importe des watchlists exportées en CSV (colonnes « Nom » et « Symbole »).

Chaque fichier CSV du dossier devient une liste ; le nom de la liste est le
nom du fichier avant « _Watchlist » (ex: PEA_Watchlist_14122026.csv -> PEA).
Les tickers déjà suffixés Yahoo (.PA, .AS...) sont utilisés tels quels ;
les préfixes de place (EPA, AS...) sont convertis si nécessaire.

Usage :
    python3 scripts/import_watchlists.py --dir mes_csv --validate
    python3 scripts/import_watchlists.py --dir mes_csv --min-cap 3e8

Sortie : data/watchlists.json, chargé automatiquement par l'interface.
"""

import argparse
import json
import sys
import time
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

PLACE_SUFFIXES = {"EPA": "PA", "EURONEXT PARIS": "PA", "AS": "AS", "AMS": "AS",
                  "EPA-NMS": "PA"}

# Tickers courtiers différents des tickers Yahoo, vérifiés manuellement.
ALIASES = {
    "HRMS.PA": "RMS.PA",    # Hermès International
    "AIRP.PA": "AI.PA",     # Air Liquide
    "DAST.PA": "DSY.PA",    # Dassault Systèmes
    "ESLX.PA": "EL.PA",     # EssilorLuxottica
    "BIOX.PA": "BIM.PA",    # bioMérieux
    "NEXS.PA": "NEX.PA",    # Nexans
    "EQSE.PA": "EQS.PA",    # Equasens
    "VLLP.PA": "VK.PA",     # Vallourec
    "STDM.PA": "DIM.PA",    # Sartorius Stedim Biotech
    "CBLP.PA": "MRN.PA",    # Mersen
}


def to_yahoo_ticker(symbol: str) -> str | None:
    """« IDLA.PA » -> IDLA.PA ; « EPA:IDLA » -> IDLA.PA ; sinon None."""
    s = str(symbol).strip()
    if not s or s.lower() == "nan":
        return None
    if ":" in s:
        place, code = s.split(":", 1)
        suffix = PLACE_SUFFIXES.get(place.strip().upper())
        return f"{code.strip()}.{suffix}" if suffix else None
    if "." in s:
        return s
    return None


def import_file(path: Path) -> list[dict]:
    df = pd.read_csv(path, encoding="utf-8-sig")
    cols = {c.strip().lower(): c for c in df.columns}
    name_col, sym_col = cols.get("nom"), cols.get("symbole")
    if not name_col or not sym_col:
        print(f"  IGNORÉ {path.name}: colonnes « Nom »/« Symbole » absentes")
        return []
    entries = []
    for _, row in df.iterrows():
        ticker = to_yahoo_ticker(row[sym_col])
        if ticker:
            entries.append({"ticker": ticker, "name": str(row[name_col]).strip()})
    return entries


def _norm(s: str) -> str:
    import unicodedata
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()
    words = {w.strip(".,-&'").lower() for w in s.split()}
    return " ".join(words)


def _name_match(csv_name: str, yahoo_name: str) -> bool:
    """Correspondance souple : au moins 2 mots significatifs en commun,
    les abréviations étant rapprochées par préfixe (intl ~ international)."""
    a = {w for w in _norm(csv_name).split() if len(w) > 2 and w not in {"sa", "se", "sca", "nv"}}
    b = {w for w in _norm(yahoo_name).split() if len(w) > 2}
    if not a or not b:
        return False
    matches = sum(1 for w1 in a if any(_word_eq(w1, w2) for w2 in b))
    return matches >= min(2, len(a))


def _word_eq(w1: str, w2: str) -> bool:
    if w1 == w2:
        return True
    return len(w1) >= 4 and len(w2) >= 4 and (w1.startswith(w2) or w2.startswith(w1))


def resolve_by_name(name: str) -> str | None:
    """Retrouve le ticker Yahoo d'une société via une recherche par nom."""
    import yfinance as yf

    try:
        quotes = yf.Search(name, max_results=10).quotes or []
    except Exception:  # noqa: BLE001
        return None
    for q in quotes:
        sym = q.get("symbol", "")
        short = q.get("shortname", "") or ""
        if sym.endswith((".PA", ".AS")) and _name_match(name, short):
            return sym
    return None


def validate(entries: list[dict], min_cap: float) -> list[dict]:
    import yfinance as yf

    kept, cache = [], {}
    for e in entries:
        t = e["ticker"]
        if t in ALIASES:
            e = {**e, "ticker": ALIASES[t], "orig_ticker": t}
            t = e["ticker"]
        if t in cache:
            continue
        try:
            info = yf.Ticker(t).info or {}
        except Exception:  # noqa: BLE001
            info = {}
        cap = info.get("marketCap")
        if not info.get("shortName") or (min_cap and (cap or 0) < min_cap):
            found = resolve_by_name(e["name"])
            if not found or found in cache or found in {k["ticker"] for k in kept}:
                print(f"  ÉCARTÉ {t} ({e['name']}): ticker Yahoo introuvable")
                cache[t] = None
                continue
            print(f"  RÉSOLU {t} -> {found} ({e['name']})")
            e = {**e, "ticker": found, "orig_ticker": t}
            t = found
            info = yf.Ticker(t).info or {}
            cap = info.get("marketCap")
            if min_cap and (cap or 0) < min_cap:
                print(f"  ÉCARTÉ {t}: capitalisation {cap} < {min_cap:.0f}")
                cache[t] = None
                continue
        kept.append(e)
        cache[t] = info
        time.sleep(0.2)
    return kept


def main() -> int:
    p = argparse.ArgumentParser(description="Import de watchlists CSV")
    p.add_argument("--dir", required=True, help="dossier contenant les CSV")
    p.add_argument("--out", default="data/watchlists.json", help="fichier de sortie")
    p.add_argument("--validate", action="store_true",
                   help="vérifier chaque ticker sur Yahoo Finance")
    p.add_argument("--min-cap", type=float, default=0.0,
                   help="capitalisation minimale en € (avec --validate)")
    args = p.parse_args()

    out_path = Path(args.out)
    watchlists: dict[str, list[dict]] = {}
    if out_path.exists():
        watchlists = json.loads(out_path.read_text())

    for path in sorted(Path(args.dir).glob("*.csv")):
        list_name = path.stem.split("_Watchlist")[0].strip()
        entries = import_file(path)
        if not entries:
            continue
        print(f"{list_name}: {len(entries)} lignes")
        if args.validate:
            entries = validate(entries, args.min_cap)
            print(f"  validées: {len(entries)}")
        watchlists[list_name] = entries

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(watchlists, ensure_ascii=False, indent=2))
    total = sum(len(v) for v in watchlists.values())
    print(f"\n{out_path} : {len(watchlists)} listes, {total} entrées")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
