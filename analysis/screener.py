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
    score, max_score, failed = quality_score(info, zscore, thresholds)
    return score, failed


def quality_score(info: dict, zscore: float | None,
                  thresholds: dict | None = None,
                  dividend_events: list | None = None,
                  statements: dict | None = None) -> tuple[int, int, list[str]]:
    """Score de qualité : seuls les critères évaluables comptent.

    Retourne (score, nombre de critères évaluables, critères non respectés).
    Contrairement au snapshot Yahoo d'une seule année, la marge et le ROE
    sont appréciés en médiane sur les exercices disponibles (états
    financiers), et le dividende est confronté au FCF et à son historique.
    """
    t = {**DEFAULT_THRESHOLDS, **(thresholds or {})}
    checks: list[tuple[str, bool | None]] = []

    beta = info.get("beta")
    checks.append((f"bêta ≤ {t['beta_max']}",
                   None if beta is None else beta <= t["beta_max"]))
    dte = info.get("debtToEquity")
    checks.append((f"dette/FP ≤ {t['debt_to_equity_max']:.0f} %",
                   None if dte is None else dte <= t["debt_to_equity_max"]))

    margin = _row_median(statements, "income_statement", "Operating Margin")
    if margin is None:
        margin = info.get("operatingMargins")
    checks.append((f"marge op. ≥ {t['op_margin_min'] * 100:.0f} % (médiane exercices)",
                   None if margin is None else margin >= t["op_margin_min"]))

    roe = _roe_median(statements)
    if roe is None:
        roe = info.get("returnOnEquity")
    checks.append((f"ROE ≥ {t['roe_min'] * 100:.0f} % (médiane exercices)",
                   None if roe is None else roe >= t["roe_min"]))

    div_yield = _norm_yield(info.get("dividendYield"))
    checks.append((f"rendement ≥ {t['dividend_yield_min'] * 100:.0f} %",
                   None if div_yield is None
                   else div_yield >= t["dividend_yield_min"]))

    avg_yield = dividend_yield_5y_fraction(info)
    checks.append(("rendement ≥ moyenne 5 ans",
                   None if (div_yield is None or avg_yield is None)
                   else div_yield >= avg_yield))

    rate, shares, fcf = (info.get("dividendRate"), info.get("sharesOutstanding"),
                         info.get("freeCashflow"))
    fcf_covered = None
    if rate and shares and fcf and fcf > 0:
        fcf_covered = rate * shares <= fcf
    checks.append(("dividende couvert par le FCF", fcf_covered))

    checks.append(("dividende stable ou croissant (5 ans)",
                   _dividend_stability(dividend_events)))

    checks.append(("décote vs tendance (z ≤ 0)",
                   None if zscore is None else zscore <= t["zscore_max"]))

    evaluable = [(label, ok) for label, ok in checks if ok is not None]
    score = sum(1 for _, ok in evaluable if ok)
    return score, len(evaluable), [label for label, ok in evaluable if not ok]


def _norm_yield(value) -> float | None:
    """Rendement en fraction, gérant les deux unités de Yahoo.

    Yahoo a livré historiquement une fraction (0.03 = 3 %) puis un
    pourcentage (3.0 = 3 %). Un rendement > 25 % est irréaliste : au-delà
    de ce seuil la valeur est un pourcentage, en dessous une fraction.
    """
    if value is None:
        return None
    return value if value <= 0.25 else value / 100.0


def dividend_yield_fraction(info: dict) -> float | None:
    """Rendement du dividende en fraction (0.03 = 3 %)."""
    return _norm_yield(info.get("dividendYield"))


def dividend_yield_5y_fraction(info: dict) -> float | None:
    """Rendement moyen sur 5 ans en fraction (0.03 = 3 %).

    Yahoo renvoie 0 ou des valeurs dérisoires pour certaines valeurs :
    en dessous de 0.1 % (plancher réaliste, même Hermès est ~0.8 %), la
    donnée est considérée comme non exploitable.
    """
    value = _norm_yield(info.get("fiveYearAvgDividendYield"))
    return value if value is not None and value >= 0.001 else None


def _row_median(statements: dict | None, section: str, row: str) -> float | None:
    df = (statements or {}).get(section)
    if df is None or df.empty or row not in df.index:
        return None
    values = pd.to_numeric(df.loc[row], errors="coerce").dropna()
    return float(values.median()) if len(values) else None


def _roe_median(statements: dict | None) -> float | None:
    income = (statements or {}).get("income_statement")
    balance = (statements or {}).get("balance_sheet")
    if (income is None or income.empty or "Net Income" not in income.index
            or balance is None or balance.empty
            or "Stockholders Equity" not in balance.index):
        return None
    ni = pd.to_numeric(income.loc["Net Income"], errors="coerce")
    eq = pd.to_numeric(balance.loc["Stockholders Equity"], errors="coerce")
    shared = ni.index.intersection(eq.index)
    ratios = [ni[y] / eq[y] for y in shared
              if pd.notna(ni[y]) and pd.notna(eq[y]) and eq[y] > 0]
    return float(pd.Series(ratios).median()) if ratios else None


def _dividend_stability(events: list | None) -> bool | None:
    """Trailing 12 mois ≥ 95 % des 12 mois précédents (None si pas de donnée)."""
    if not events:
        return None
    df = pd.DataFrame([(pd.Timestamp(d), float(a)) for d, a in events],
                      columns=["date", "amount"])
    last = df["date"].max()
    cur = df[df["date"] > last - pd.Timedelta(days=365)]["amount"].sum()
    prev = df[(df["date"] > last - pd.Timedelta(days=730))
              & (df["date"] <= last - pd.Timedelta(days=365))]["amount"].sum()
    if prev <= 0:
        return None
    return bool(cur >= prev * 0.95)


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


def earnings_growth_median(statements: dict | None) -> float | None:
    """Croissance annuelle médiane du bénéfice par action (≤ 3 transitions).

    Transitions retenues uniquement lorsque l'EPS de départ est strictement
    positif (une remontée de perte n'a pas de sens en pourcentage).
    """
    df = (statements or {}).get("income_statement")
    if df is None or df.empty:
        return None
    row = next((r for r in ("Diluted EPS", "Basic EPS", "Net Income")
                if r in df.index), None)
    if row is None:
        return None
    eps = pd.to_numeric(df.loc[row], errors="coerce").dropna()
    if len(eps) < 2:
        return None
    eps = eps.sort_index()
    growths = [cur / prev - 1 for prev, cur in zip(eps, eps[1:])
               if prev > 0 and pd.notna(cur)]
    return float(pd.Series(growths).median()) if growths else None
