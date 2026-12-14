"""Screener : combine fondamentaux (snapshot) et canal de régression.

Critères dérivés de la stratégie visée :
- bêta faible (marché = 1)
- endettement maîtrisé (dette/fonds propres)
- rentabilité (marge opérationnelle, ROE)
- rendement du dividende
- décote vs tendance longue (z-score du canal de régression log)

Chaque seuil est un paramètre : la note (0-5) compte les critères respectés.
Le screener est une aide au tri, pas un conseil d'investissement.
"""

import json
from pathlib import Path

import pandas as pd

from analysis.regression import channel_summary, regression_channel


DEFAULT_THRESHOLDS = {
    "beta_max": 0.9,
    "debt_to_equity_max": 120.0,
    "op_margin_min": 0.08,
    "roe_min": 0.08,
    "dividend_yield_min": 0.03,
    "zscore_max": 0.0,
}


def screen(data_dir: Path, thresholds: dict | None = None) -> pd.DataFrame:
    t = {**DEFAULT_THRESHOLDS, **(thresholds or {})}
    data_dir = Path(data_dir)
    rows = []

    for path in sorted((data_dir / "fundamentals").glob("*.json")):
        data = json.loads(path.read_text())
        info = data["info"]
        ticker = data["ticker"]
        prices_path = data_dir / "prices" / f"{path.stem}.csv"
        if not prices_path.exists():
            continue
        prices = pd.read_csv(prices_path, parse_dates=["date"])
        channel = channel_summary(regression_channel(prices))

        debt = _first(data.get("balance_sheet"), "Total Debt")
        equity = _first(data.get("balance_sheet"), "Stockholders Equity")
        dte = info.get("debtToEquity") or _debt_ratio(debt, equity)

        rows.append({
            "ticker": ticker,
            "name": info.get("shortName"),
            "sector": info.get("sector"),
            "beta": info.get("beta"),
            "pe": info.get("trailingPE"),
            "div_yield": info.get("dividendYield"),
            "debt_to_equity": dte,
            "op_margin": info.get("operatingMargins"),
            "roe": info.get("returnOnEquity"),
            "trend_pct_yr": channel["annual_trend_pct"],
            "zscore": channel["zscore"],
            "position_pct": channel["position_pct"],
        })

    df = pd.DataFrame(rows)
    if df.empty:
        return df
    df["score"] = (
        (df["beta"] <= t["beta_max"]).astype(int)
        + (df["debt_to_equity"].fillna(1e9) <= t["debt_to_equity_max"]).astype(int)
        + (df["op_margin"].fillna(-1) >= t["op_margin_min"]).astype(int)
        + (df["roe"].fillna(-1) >= t["roe_min"]).astype(int)
        + (df["div_yield"].fillna(0) >= t["dividend_yield_min"]).astype(int)
        + (df["zscore"] <= t["zscore_max"]).astype(int)
    )
    return df.sort_values("score", ascending=False).reset_index(drop=True)


def quick_score(info: dict, zscore: float | None,
                thresholds: dict | None = None) -> tuple[int, list[str]]:
    """Score 0-6 à partir du snapshot Yahoo (sans fichiers importés).

    Retourne (score, liste des critères non respectés).
    """
    t = {**DEFAULT_THRESHOLDS, **(thresholds or {})}
    div_yield = info.get("dividendYield")
    if div_yield is not None and div_yield > 1:
        div_yield = div_yield / 100.0
    checks = [
        (f"bêta ≤ {t['beta_max']}",
         info.get("beta") is not None and info["beta"] <= t["beta_max"]),
        (f"dette/FP ≤ {t['debt_to_equity_max']:.0f} %",
         info.get("debtToEquity") is not None
         and info["debtToEquity"] <= t["debt_to_equity_max"]),
        (f"marge op. ≥ {t['op_margin_min'] * 100:.0f} %",
         info.get("operatingMargins") is not None
         and info["operatingMargins"] >= t["op_margin_min"]),
        (f"ROE ≥ {t['roe_min'] * 100:.0f} %",
         info.get("returnOnEquity") is not None
         and info["returnOnEquity"] >= t["roe_min"]),
        (f"rendement ≥ {t['dividend_yield_min'] * 100:.0f} %",
         div_yield is not None and div_yield >= t["dividend_yield_min"]),
        ("décote vs tendance (z ≤ 0)",
         zscore is not None and zscore <= t["zscore_max"]),
    ]
    score = sum(1 for _, ok in checks if ok)
    return score, [name for name, ok in checks if not ok]


def _first(statement: dict | None, key: str):
    if not statement or key not in statement:
        return None
    years = statement[key]
    values = [v for v in years.values() if v is not None]
    return values[0] if values else None


def _debt_ratio(debt, equity):
    if not debt or not equity:
        return None
    return round(debt / equity * 100, 1)
