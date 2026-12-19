"""Dates d'annonces via Yahoo : résultats, dividendes, calendrier à venir."""

import pandas as pd
import yfinance as yf


def _as_date(value):
    if value is None:
        return None
    ts = pd.Timestamp(value)
    if ts.tzinfo is not None:
        ts = ts.tz_localize(None)
    return ts.date()


def fetch_events(ticker: str, dividend_years: int = 5) -> dict:
    """{'earnings': [date], 'dividends': [(date, montant)], 'next_earnings', 'ex_dividend'}."""
    t = yf.Ticker(ticker)
    events: dict = {"earnings": [], "dividends": [], "next_earnings": None,
                    "ex_dividend": None}

    try:
        ed = t.earnings_dates
        if ed is not None and not ed.empty:
            dates = {_as_date(d) for d in ed.index}
            dates.discard(None)
            events["earnings"] = sorted(dates)
            surprises = []
            for idx, row in ed.iterrows():
                d = _as_date(idx)
                est, rep = row.get("EPS Estimate"), row.get("Reported EPS")
                if d is None or pd.isna(est) or pd.isna(rep) or est == 0:
                    continue
                surprises.append((d.isoformat(), float(est), float(rep),
                                  (float(rep) - float(est)) / abs(float(est))))
            events["eps_surprises"] = sorted(surprises)
    except Exception:  # noqa: BLE001
        pass

    try:
        div = t.dividends
        if div is not None and not div.empty:
            pairs = [(_as_date(d), float(a)) for d, a in div.items()]
            pairs = [(d, a) for d, a in pairs if d is not None]
            if pairs:
                cutoff = pairs[-1][0].toordinal() - int(dividend_years * 365.25)
                events["dividends"] = [(d, a) for d, a in pairs if d.toordinal() >= cutoff]
    except Exception:  # noqa: BLE001
        pass

    try:
        cal = t.calendar or {}
        next_ed = cal.get("Earnings Date")
        if isinstance(next_ed, (list, tuple)):
            next_ed = next_ed[0] if next_ed else None
        events["next_earnings"] = _as_date(next_ed)
        events["ex_dividend"] = _as_date(cal.get("Ex-Dividend Date"))
    except Exception:  # noqa: BLE001
        pass

    return events
