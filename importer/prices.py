"""Historiques de prix quotidiens via Yahoo Finance."""

import time

import pandas as pd
import yfinance as yf

PRICE_COLUMNS = ["Open", "High", "Low", "Close", "Volume"]


def fetch_prices(ticker: str, period: str = "10y") -> pd.DataFrame:
    """Prix quotidiens ajustés. Colonnes : date, open, high, low, close, volume."""
    hist = yf.Ticker(ticker).history(period=period, auto_adjust=True)
    if hist.empty:
        raise ValueError(f"Aucun historique de prix pour {ticker}")
    df = hist[PRICE_COLUMNS].copy()
    df.columns = [str(c).lower() for c in df.columns]
    df.index.name = "date"
    df = df.reset_index()
    df["date"] = pd.to_datetime(df["date"], utc=True).dt.tz_localize(None).dt.normalize()
    return df


def fetch_index_prices(index_ticker: str, period: str = "10y") -> pd.DataFrame:
    time.sleep(0.5)
    return fetch_prices(index_ticker, period)
