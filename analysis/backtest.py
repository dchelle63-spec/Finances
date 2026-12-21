"""Backtest point-in-time des décotes du canal de régression.

À chaque date d'évaluation (un pas mensuel), le canal est recalculé en
fenêtre expanding : la régression ne voit que les prix antérieurs à la
date, comme si l'on était ce jour-là. Un signal est une évaluation dont
le z-score passe sous un seuil (≤ −1σ : décote, ≤ −2σ : extrême). La
performance mesurée est le cours futur à N mois vs le cours du signal.

Limite honnête : seuls les prix sont historisés chez Yahoo. Les
fondamentaux (qualité, piège, révisions) ne le sont pas — le backtest
valide donc le signal « canal », pas le score Opportunité complet.
"""

import numpy as np
import pandas as pd

HORIZONS = (126, 252, 504)
HORIZON_LABELS = {126: "6 mois", 252: "12 mois", 504: "24 mois"}
THRESHOLDS = (-1.0, -2.0)
STEP = 21
MIN_POINTS = 250


def _fit_channel(dates: pd.Series, closes: np.ndarray) -> tuple[float, float]:
    """(z-score, tendance annualisée %) du canal log sur la série fournie."""
    x = (dates - dates.iloc[0]).dt.days.to_numpy(dtype=float)
    y = np.log(closes)
    slope, intercept = np.polyfit(x, y, 1)
    residuals = y - (intercept + slope * x)
    sigma = residuals.std(ddof=1)
    zscore = float(residuals[-1] / sigma) if sigma > 0 else 0.0
    trend = float(np.expm1(slope * 365.25) * 100)
    return zscore, trend


def collect_signals(dfs: dict[str, pd.DataFrame], step: int = STEP,
                    min_points: int = MIN_POINTS,
                    horizons: tuple = HORIZONS) -> list[dict]:
    """Évaluations mensuelles de tous les tickers : {ticker, date, zscore,
    trend, r126, r252, r504} — r = rendement futur (None si inconnu)."""
    records = []
    for ticker, df in dfs.items():
        d = df[["date", "close"]].dropna().sort_values("date")
        d = d.reset_index(drop=True)
        if len(d) <= min_points:
            continue
        dates = d["date"]
        closes = d["close"].to_numpy(dtype=float)
        for idx in range(min_points, len(d), step):
            zscore, trend = _fit_channel(dates.iloc[:idx + 1], closes[:idx + 1])
            rec = {"ticker": ticker, "date": dates.iloc[idx],
                   "zscore": zscore, "trend": trend}
            for h in horizons:
                j = idx + h
                rec[f"r{h}"] = (float(closes[j] / closes[idx] - 1)
                                if j < len(closes) and closes[idx] > 0 else None)
            records.append(rec)
    return records


def aggregate(records: list[dict], thresholds: tuple = THRESHOLDS,
              horizons: tuple = HORIZONS) -> list[dict]:
    """Stats par seuil et horizon : nb signaux, taux de réussite, médianes
    signal vs marché, écart en points, tendance médiane au signal."""
    df = pd.DataFrame(records)
    rows = []
    if df.empty:
        return rows
    for th in thresholds:
        sig = df[df["zscore"] <= th]
        for h in horizons:
            r = sig[f"r{h}"].dropna()
            if r.empty:
                continue
            mkt = df[f"r{h}"].dropna()
            rows.append({
                "seuil": f"z ≤ {th:g}σ", "horizon": HORIZON_LABELS[h],
                "signaux": len(sig),
                "evaluables": len(r),
                "valeurs": sig["ticker"].nunique(),
                "reussite": float((r > 0).mean()),
                "median_signal": float(r.median()),
                "mean_signal": float(r.mean()),
                "median_marche": float(mkt.median()) if len(mkt) else None,
                "median_tendance": float(sig["trend"].median()),
            })
    return rows
