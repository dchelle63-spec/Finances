"""Stockage des données importées au format CSV/JSON sous data/."""

import json
from pathlib import Path

import pandas as pd


class DataStore:
    def __init__(self, root: Path):
        self.root = Path(root)
        self.prices_dir = self.root / "prices"
        self.fundamentals_dir = self.root / "fundamentals"
        self.prices_dir.mkdir(parents=True, exist_ok=True)
        self.fundamentals_dir.mkdir(parents=True, exist_ok=True)

    def save_prices(self, ticker: str, df: pd.DataFrame) -> Path:
        path = self.prices_dir / f"{_safe(ticker)}.csv"
        df.to_csv(path, index=False)
        return path

    def save_fundamentals(self, ticker: str, info: dict, statements: dict) -> Path:
        path = self.fundamentals_dir / f"{_safe(ticker)}.json"
        payload = {
            "ticker": ticker,
            "info": info,
            "balance_sheet": _statements_to_dict(statements.get("balance_sheet")),
            "income_statement": _statements_to_dict(statements.get("income_statement")),
            "cashflow": _statements_to_dict(statements.get("cashflow")),
        }
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str))
        return path

    def save_snapshot(self, rows: list[dict]) -> Path:
        path = self.root / "snapshot.csv"
        pd.DataFrame(rows).to_csv(path, index=False)
        return path


def _statements_to_dict(df: pd.DataFrame) -> dict | None:
    if df is None or df.empty:
        return None
    out: dict[str, dict[str, object]] = {}
    for row in df.index:
        out[row] = {str(col.year): _num(df.loc[row, col]) for col in df.columns}
    return out


def _num(value):
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return str(value)


def _safe(ticker: str) -> str:
    return ticker.replace(".", "_").replace("^", "IDX_")
