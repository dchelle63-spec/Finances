#!/usr/bin/env python3
"""Trace le canal de régression log ±1σ/±2σ pour une ou plusieurs valeurs.

Usage :
    python3 scripts/channels.py                    # tout l'univers -> data/charts/
    python3 scripts/channels.py --tickers AI.PA,GET.PA
"""

import argparse
import sys
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import pandas as pd  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from analysis.regression import channel_summary, regression_channel  # noqa: E402


def main() -> int:
    args = parse_args()
    prices_dir = Path(args.data) / "prices"
    out_dir = Path(args.data) / "charts"
    out_dir.mkdir(parents=True, exist_ok=True)

    if args.tickers:
        files = [prices_dir / f"{t.replace('.', '_')}.csv" for t in args.tickers.split(",")]
    else:
        files = sorted(prices_dir.glob("*.csv"))
    files = [f for f in files if f.exists()]

    for path in files:
        prices = pd.read_csv(path, parse_dates=["date"])
        if len(prices) < 250:
            continue
        df = regression_channel(prices)
        summary = channel_summary(df)
        plot(df, path.stem, summary, out_dir / f"{path.stem}.png")
        print(f"{path.stem}: z={summary['zscore']}  tendance={summary['annual_trend_pct']}%/an"
              f"  position={summary['position_pct']}% -> {out_dir / (path.stem + '.png')}")
    return 0


def plot(df: pd.DataFrame, ticker: str, summary: dict, out_path: Path) -> None:
    fig, ax = plt.subplots(figsize=(12, 6))
    ax.plot(df["date"], df["close"], lw=0.9, color="#1a1a2e", label="Cours")
    ax.plot(df["date"], df["trend"], lw=1.2, ls="--", color="#e94560", label="Régression")
    ax.plot(df["date"], df["band_1u"], lw=0.8, color="#7aa5d8", label="+1σ / -1σ")
    ax.plot(df["date"], df["band_1d"], lw=0.8, color="#7aa5d8")
    ax.plot(df["date"], df["band_2u"], lw=0.8, ls=":", color="#2d4059", label="+2σ / -2σ")
    ax.plot(df["date"], df["band_2d"], lw=0.8, ls=":", color="#2d4059")
    ax.fill_between(df["date"], df["band_1d"], df["band_1u"], alpha=0.08, color="#7aa5d8")

    ax.set_yscale("log")
    ax.set_yticks([10, 20, 50, 100, 200, 500])
    ax.get_yaxis().set_major_formatter(matplotlib.ticker.ScalarFormatter())
    ax.set_title(
        f"{ticker} — canal de régression log 10 ans   "
        f"z-score: {summary['zscore']}   tendance: {summary['annual_trend_pct']}%/an"
    )
    ax.legend(loc="upper left", fontsize=8)
    ax.grid(alpha=0.25, which="both")
    fig.tight_layout()
    fig.savefig(out_path, dpi=120)
    plt.close(fig)


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Canaux de régression log")
    p.add_argument("--tickers", help="tickers séparés par des virgules (défaut: tout)")
    p.add_argument("--data", default="data", help="dossier data (défaut: data)")
    return p.parse_args()


if __name__ == "__main__":
    raise SystemExit(main())
