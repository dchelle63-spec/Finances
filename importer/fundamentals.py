"""Fondamentaux via Yahoo Finance : snapshot courant + états financiers annuels."""

import time

import pandas as pd
import yfinance as yf

INFO_KEYS = [
    "shortName", "longName", "sector", "industry", "currency",
    "marketCap", "beta", "trailingPE", "forwardPE", "trailingEps",
    "dividendYield", "payoutRatio", "dividendRate",
    "debtToEquity", "totalDebt", "totalCash", "currentRatio",
    "grossMargins", "operatingMargins", "profitMargins", "returnOnEquity",
    "returnOnAssets", "revenueGrowth", "earningsGrowth",
    "fiftyTwoWeekLow", "fiftyTwoWeekHigh", "fiftyTwoWeekChange",
]

BALANCE_KEYS = [
    "Total Debt", "Total Assets", "Stockholders Equity", "Cash And Cash Equivalents",
    "Net Debt", "Working Capital", "Total Capitalization",
]

INCOME_KEYS = [
    "Total Revenue", "Operating Income", "Net Income", "Gross Profit",
    "EBITDA", "Diluted EPS", "Operating Margin", "Net Profit Margin",
]

CASHFLOW_KEYS = [
    "Free Cash Flow", "Operating Cash Flow", "Capital Expenditure",
    "Cash Dividends Paid", "Repurchase Of Capital Stock",
]


def fetch_info(ticker: str) -> dict:
    time.sleep(0.3)
    info = yf.Ticker(ticker).info or {}
    return {k: info.get(k) for k in INFO_KEYS}


def fetch_annual_statements(ticker: str) -> dict:
    """Bilan, compte de résultat et flux des 4 derniers exercices.

    Retourne un dict avec un DataFrame par état, indexés par ligne de poste.
    Peut être partiellement vide selon la couverture Yahoo de la valeur.
    """
    time.sleep(0.3)
    t = yf.Ticker(ticker)
    return {
        "balance_sheet": _clean(t.balance_sheet, BALANCE_KEYS),
        "income_statement": _clean(t.financials, INCOME_KEYS),
        "cashflow": _clean(t.cashflow, CASHFLOW_KEYS),
    }


def _clean(df: pd.DataFrame, keys: list[str]) -> pd.DataFrame:
    if df is None or df.empty:
        return pd.DataFrame()
    rows = [k for k in keys if k in df.index]
    return df.loc[rows] if rows else pd.DataFrame()
