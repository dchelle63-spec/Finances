"""Interface graphique Streamlit : analyse d'une valeur + galerie des favoris.

Lancement depuis la racine du projet :
    streamlit run app/app.py
"""

import json
import sys
from pathlib import Path

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from analysis.regression import channel_summary, regression_channel  # noqa: E402
from config.universe import UNIVERSE  # noqa: E402
from importer import fundamentals, prices as price_importer  # noqa: E402
from importer.store import DataStore  # noqa: E402

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
FAVORITES_FILE = DATA_DIR / "favorites.json"

st.set_page_config(page_title="Screener PEA", page_icon=":chart:", layout="wide")


def load_favorites() -> list[str]:
    if FAVORITES_FILE.exists():
        return json.loads(FAVORITES_FILE.read_text())
    return ["AI.PA", "EDEN.PA", "TE.PA"]


def save_favorites(tickers: list[str]) -> None:
    FAVORITES_FILE.parent.mkdir(parents=True, exist_ok=True)
    FAVORITES_FILE.write_text(json.dumps(tickers, indent=2))


@st.cache_data(ttl=3600, show_spinner=False)
def get_channel(ticker: str) -> pd.DataFrame | None:
    """Historique + canal de régression ; importe les données si absentes."""
    path = DATA_DIR / "prices" / f"{ticker.replace('.', '_')}.csv"
    if not path.exists():
        try:
            store = DataStore(DATA_DIR)
            df = price_importer.fetch_prices(ticker, "10y")
            store.save_prices(ticker, df)
        except Exception:  # noqa: BLE001
            return None
    return regression_channel(pd.read_csv(path, parse_dates=["date"]))


@st.cache_data(ttl=86400, show_spinner=False)
def get_info(ticker: str) -> dict:
    try:
        return fundamentals.fetch_info(ticker)
    except Exception:  # noqa: BLE001
        return {}


def channel_figure(df: pd.DataFrame, ticker: str, summary: dict) -> go.Figure:
    fig = go.Figure()
    fig.add_trace(go.Scatter(x=df["date"], y=df["band_2u"], name="+2σ",
                             line=dict(width=1, dash="dot", color="#2d4059"), hoverinfo="skip"))
    fig.add_trace(go.Scatter(x=df["date"], y=df["band_2d"], name="-2σ",
                             line=dict(width=1, dash="dot", color="#2d4059"),
                             fill="tonexty", fillcolor="rgba(122,165,216,0.05)", hoverinfo="skip"))
    fig.add_trace(go.Scatter(x=df["date"], y=df["band_1u"], name="+1σ",
                             line=dict(width=1, color="#7aa5d8"), hoverinfo="skip"))
    fig.add_trace(go.Scatter(x=df["date"], y=df["band_1d"], name="-1σ",
                             line=dict(width=1, color="#7aa5d8"),
                             fill="tonexty", fillcolor="rgba(122,165,216,0.12)", hoverinfo="skip"))
    fig.add_trace(go.Scatter(x=df["date"], y=df["trend"], name="Régression",
                             line=dict(width=1.5, dash="dash", color="#e94560")))
    fig.add_trace(go.Scatter(x=df["date"], y=df["close"], name="Cours",
                             line=dict(width=1.2, color="#1a1a2e"),
                             hovertemplate="%{x|%d/%m/%Y} : %{y:.2f} €<extra></extra>"))
    fig.update_layout(
        title=f"{ticker} — canal de régression log 10 ans "
              f"(z-score {summary['zscore']}, tendance {summary['annual_trend_pct']} %/an)",
        yaxis=dict(type="log", title="Cours (log)"),
        height=560, margin=dict(l=20, r=20, t=60, b=20),
        legend=dict(orientation="h", yanchor="bottom", y=1.0),
        hovermode="x unified",
    )
    return fig


def metric_row(info: dict, summary: dict) -> None:
    def fmt(value, pct=False, digits=2):
        if value is None:
            return "—"
        return f"{value * 100:.1f} %" if pct else f"{value:.{digits}f}"

    cols = st.columns(7)
    cols[0].metric("Bêta", fmt(info.get("beta")))
    cols[1].metric("P/E", fmt(info.get("trailingPE"), digits=1))
    cols[2].metric("Rendement", fmt(info.get("dividendYield") / 100 if info.get("dividendYield") else None, pct=True))
    cols[3].metric("Dette / FP", fmt(info.get("debtToEquity"), digits=0))
    cols[4].metric("Marge op.", fmt(info.get("operatingMargins"), pct=True))
    cols[5].metric("ROE", fmt(info.get("returnOnEquity"), pct=True))
    cols[6].metric("Z-score canal", f"{summary['zscore']:+.2f}" if summary else "—")


def view_analysis() -> None:
    favorites = load_favorites()
    labels = [f"{t} — {UNIVERSE.get(t, {}).get('name', '')}" for t in sorted(UNIVERSE)]
    choice = st.sidebar.selectbox("Valeur analysée", labels, index=0)
    ticker = choice.split(" — ")[0]

    star = "★ Favori" if ticker in favorites else "☆ Ajouter aux favoris"
    if st.sidebar.button(star, use_container_width=True):
        if ticker in favorites:
            favorites.remove(ticker)
        else:
            favorites.append(ticker)
        save_favorites(favorites)
        st.rerun()

    with st.spinner(f"Chargement de {ticker}..."):
        df = get_channel(ticker)
    if df is None or df.empty:
        st.error(f"Impossible de charger les données de {ticker}.")
        return
    summary = channel_summary(df)
    info = get_info(ticker)

    metric_row(info, summary)
    st.plotly_chart(channel_figure(df, ticker, summary), use_container_width=True)
    st.caption("z < -1 : cours sous la bande -1σ (décote vs tendance) · z < -2 : extrême. "
               "Données Yahoo Finance, à recouper avant toute décision.")


def view_gallery() -> None:
    favorites = load_favorites()
    if not favorites:
        st.info("Aucun favori : ajoutez des valeurs depuis l'onglet Analyse.")
        return
    cols_per_row = 2
    for i in range(0, len(favorites), cols_per_row):
        cols = st.columns(cols_per_row)
        for col, ticker in zip(cols, favorites[i:i + cols_per_row]):
            with col:
                df = get_channel(ticker)
                if df is None or df.empty:
                    st.warning(f"{ticker} : données indisponibles")
                    continue
                st.plotly_chart(channel_figure(df, ticker, channel_summary(df)),
                                use_container_width=True)


def main() -> None:
    st.sidebar.title("Screener PEA / PEA-PME")
    view = st.sidebar.radio("Vue", ["Analyse d'une valeur", "Galerie des favoris"])
    if view == "Analyse d'une valeur":
        view_analysis()
    else:
        view_gallery()


main()
