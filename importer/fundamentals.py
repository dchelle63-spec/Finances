"""Fondamentaux via Yahoo Finance : snapshot courant + états financiers annuels."""

import time

import pandas as pd
import requests
import yfinance as yf

TRANSLATE_URLS = [
    ("https://translate.googleapis.com/translate_a/single",
     {"client": "gtx"}),
    ("https://clients5.google.com/translate_a/single",
     {"client": "dict-chrome-ex"}),
]


def to_french(text: str) -> str | None:
    """Traduit un texte en français (détection auto, repli None si échec)."""
    if not text or len(text) > 20000:
        return None
    chunks, current = [], ""
    for part in text.split(". "):
        if current and len(current) + len(part) > 3500:
            chunks.append(current)
            current = part
        else:
            current = current + ". " + part if current else part
    if current:
        chunks.append(current)
    out = []
    for chunk in chunks:
        translated = None
        for url, extra in TRANSLATE_URLS:
            try:
                r = requests.get(url, params={**extra, "sl": "auto",
                                              "tl": "fr", "dt": "t",
                                              "q": chunk}, timeout=10)
                r.raise_for_status()
                data = r.json()
                translated = "".join(p[0] for p in data[0] if p and p[0])
                break
            except Exception:  # noqa: BLE001
                continue
        if translated is None:
            return None
        out.append(translated)
        time.sleep(0.2)
    return " ".join(out)

INFO_KEYS = [
    "shortName", "longName", "sector", "industry", "country", "website",
    "fullTimeEmployees", "currency",
    "marketCap", "beta", "trailingPE", "forwardPE", "forwardEps", "trailingEps",
    "pegRatio", "trailingPegRatio",
    "dividendYield", "payoutRatio", "dividendRate",
    "fiveYearAvgDividendYield", "trailingAnnualDividendRate",
    "sharesOutstanding",
    "debtToEquity", "totalDebt", "totalCash", "currentRatio",
    "grossMargins", "operatingMargins", "profitMargins", "returnOnEquity",
    "returnOnAssets", "revenueGrowth", "earningsGrowth",
    "fiftyTwoWeekLow", "fiftyTwoWeekHigh", "fiftyTwoWeekChange",
    "priceToBook", "priceToSalesTrailing12Months", "enterpriseToEbitda",
    "freeCashflow", "totalRevenue", "earningsQuarterlyGrowth",
    "bookValue",
    "recommendationKey", "targetMeanPrice", "targetHighPrice",
    "targetLowPrice", "numberOfAnalystOpinions",
    "longBusinessSummary",
]

BALANCE_KEYS = [
    "Total Debt", "Total Assets", "Stockholders Equity", "Cash And Cash Equivalents",
    "Net Debt", "Working Capital", "Total Capitalization",
]

INCOME_KEYS = [
    "Total Revenue", "Operating Revenue", "Operating Income", "Net Income",
    "Gross Profit", "EBITDA", "Diluted EPS", "Basic EPS", "Operating Margin",
    "Net Profit Margin",
]

CASHFLOW_KEYS = [
    "Free Cash Flow", "Operating Cash Flow", "Capital Expenditure",
    "Cash Dividends Paid", "Repurchase Of Capital Stock",
]


def fetch_info(ticker: str) -> dict:
    time.sleep(0.3)
    info = yf.Ticker(ticker).info or {}
    data = {k: info.get(k) for k in INFO_KEYS}
    summary = data.get("longBusinessSummary")
    if summary:
        translated = to_french(summary)
        if translated:
            data["longBusinessSummary"] = translated
    return data


def fetch_shares(ticker: str, years: int = 3) -> dict:
    """Nombre d'actions en circulation : {'from', 'to', 'years'} sur la fenêtre."""
    time.sleep(0.3)
    start = (pd.Timestamp.today() - pd.DateOffset(years=years)).strftime("%Y-%m-%d")
    s = yf.Ticker(ticker).get_shares_full(start=start)
    if s is None or len(s) < 2:
        return {}
    s = s.groupby(s.index).last().sort_index()
    s.index = pd.to_datetime(s.index)
    span = (s.index[-1] - s.index[0]).days / 365.25
    if span < 1.5:
        return {}
    return {"from": float(s.iloc[0]), "to": float(s.iloc[-1]), "years": round(span, 1)}


def fetch_news(ticker: str, limit: int = 8) -> list[dict]:
    """Dernières actualités Yahoo : titre, url, date (formats récents et anciens)."""
    time.sleep(0.3)
    raw = yf.Ticker(ticker).news or []
    out = []
    for item in raw[:limit]:
        provider = None
        if isinstance(item, dict) and isinstance(item.get("content"), dict):
            content = item["content"]
            title = content.get("title")
            url = ((content.get("canonicalUrl") or {}).get("url")
                   or (content.get("clickThroughUrl") or {}).get("url"))
            date = content.get("pubDate") or content.get("displayTime")
            provider = (content.get("provider") or {}).get("displayName")
        else:
            title = item.get("title") if isinstance(item, dict) else None
            url = item.get("link") if isinstance(item, dict) else None
            date = item.get("providerPublishTime") if isinstance(item, dict) else None
            provider = ((item.get("provider") or {}).get("displayName")
                        if isinstance(item, dict) else None)
        if not title:
            continue
        ts = None
        if date:
            try:
                ts = (pd.Timestamp(date, unit="s")
                      if isinstance(date, (int, float)) else pd.Timestamp(date))
            except Exception:  # noqa: BLE001
                ts = None
        out.append({"title": title, "url": url, "date": ts,
                    "provider": provider})
    return out


def fetch_eps_revisions(ticker: str) -> dict:
    """Révisions des estimations EPS annuelles sur 90 jours (Yahoo).

    {période: {"current": estimation actuelle, "90d": il y a 90 jours}}
    pour « 0y » (exercice en cours) et « +1y » (exercice suivant).
    """
    trend = yf.Ticker(ticker).eps_trend
    out: dict = {}
    if trend is None or trend.empty:
        return out
    for period in ("0y", "+1y"):
        if period not in trend.index:
            continue
        row = trend.loc[period]

        def _num(*keys):
            for k in keys:
                if k in trend.columns:
                    v = pd.to_numeric(row.get(k), errors="coerce")
                    if pd.notna(v):
                        return float(v)
            return None
        cur = _num("current", "epsTrendCurrent")
        old = _num("90daysAgo", "epsTrend90daysAgo")
        if cur is not None and old is not None and old != 0:
            out[period] = {"current": cur, "90d": old}
    return out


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
