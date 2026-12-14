"""Canal de régression logarithmique : droite + bandes ±1σ et ±2σ.

Le prix est régressé en échelle logarithmique sur le temps (régression
linéaire simple sur ln(prix)). Les bandes sont construites sur l'écart-type
des résidus, ce qui correspond au canal usuel d'analyse technique.

Métrique clé : le z-score = (ln(prix) - droite) / σ_résidus.
z < -1 : sous la bande -1σ (zone de décote vs tendance) ;
z < -2 : extrême.
"""

import numpy as np
import pandas as pd


def regression_channel(df: pd.DataFrame, column: str = "close") -> pd.DataFrame:
    """Ajoute trend, bandes ±1σ/±2σ et z-score au DataFrame de prix.

    `df` doit contenir les colonnes `date` et `column`, triées par date.
    """
    out = df.copy()
    out.columns = [str(c).lower() for c in out.columns]
    keep = np.isfinite(out[column].to_numpy(dtype=float)) \
        & (out[column].to_numpy(dtype=float) > 0)
    out = out.loc[keep].reset_index(drop=True)
    if len(out) < 2:
        return out.assign(**{k: np.nan for k in
                             ("log_price", "trend", "band_1u", "band_1d",
                              "band_2u", "band_2d", "zscore",
                              "annual_trend_pct")})
    x = (out["date"] - out["date"].iloc[0]).dt.days.to_numpy(dtype=float)
    y = np.log(out[column].to_numpy(dtype=float))

    slope, intercept = np.polyfit(x, y, 1)
    trend = intercept + slope * x
    residuals = y - trend
    sigma = residuals.std(ddof=1)

    out["log_price"] = y
    out["trend"] = np.exp(trend)
    out["band_1u"] = np.exp(trend + sigma)
    out["band_1d"] = np.exp(trend - sigma)
    out["band_2u"] = np.exp(trend + 2 * sigma)
    out["band_2d"] = np.exp(trend - 2 * sigma)
    out["zscore"] = residuals / sigma
    out["annual_trend_pct"] = float(np.expm1(slope * 365.25) * 100)
    return out


def channel_summary(df: pd.DataFrame) -> dict:
    """Synthèse du canal sur la dernière ligne : position, décote, tendance."""
    last = df.iloc[-1]
    return {
        "zscore": round(float(last["zscore"]), 2),
        "annual_trend_pct": round(float(last["annual_trend_pct"]), 1),
        "position_pct": round(float((last["close"] - last["band_2d"])
                            / (last["band_2u"] - last["band_2d"]) * 100), 1),
    }
