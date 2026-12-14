"""Interface graphique Streamlit : analyse d'une valeur + galerie par listes.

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
LISTS_FILE = DATA_DIR / "lists.json"
WATCHLISTS_FILE = DATA_DIR / "watchlists.json"

st.set_page_config(page_title="Screener PEA", page_icon=":chart:", layout="wide")


@st.cache_data(ttl=600, show_spinner=False)
def load_watchlists() -> dict[str, list[dict]]:
    if WATCHLISTS_FILE.exists():
        return json.loads(WATCHLISTS_FILE.read_text())
    return {}


@st.cache_data(ttl=600, show_spinner=False)
def all_ticker_names() -> dict[str, str]:
    """Univers config + toutes les valeurs des watchlists importées."""
    names = {t: m["name"] for t, m in UNIVERSE.items()}
    for entries in load_watchlists().values():
        for e in entries:
            names[e["ticker"]] = e["name"]
    return names


def display_name(ticker: str) -> str:
    return all_ticker_names().get(ticker, ticker)


def load_lists() -> dict[str, list[str]]:
    lists: dict[str, list[str]] = {}
    if LISTS_FILE.exists():
        lists = json.loads(LISTS_FILE.read_text())
    for name, entries in load_watchlists().items():
        tickers = [e["ticker"] for e in entries]
        existing = lists.get(name, [])
        lists[name] = existing + [t for t in tickers if t not in existing]
    if not lists:
        lists = {"Favoris": ["AI.PA", "EDEN.PA", "TE.PA"]}
    return lists


def save_lists(lists: dict[str, list[str]]) -> None:
    LISTS_FILE.parent.mkdir(parents=True, exist_ok=True)
    LISTS_FILE.write_text(json.dumps(lists, indent=2, ensure_ascii=False))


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
    name = display_name(ticker)
    fig = go.Figure()
    fig.add_trace(go.Scatter(x=df["date"], y=df["band_2u"], name="+2σ",
                             line=dict(width=1, dash="dot", color="#2d4059"), hoverinfo="skip"))
    fig.add_trace(go.Scatter(x=df["date"], y=df["band_2d"], name="-2σ",
                             line=dict(width=1, dash="dot", color="#2d4059"),
                             fill="tonexty", fillcolor="rgba(122,165,216,0.04)", hoverinfo="skip"))
    fig.add_trace(go.Scatter(x=df["date"], y=df["band_1u"], name="+1σ",
                             line=dict(width=1, color="#7aa5d8"), hoverinfo="skip"))
    fig.add_trace(go.Scatter(x=df["date"], y=df["band_1d"], name="-1σ",
                             line=dict(width=1, color="#7aa5d8"),
                             fill="tonexty", fillcolor="rgba(122,165,216,0.07)", hoverinfo="skip"))

    zones = [
        ((df["zscore"] < -2), "rgba(231,76,60,0.40)", "≥ +2σ / ≤ -2σ : extrême", "red"),
        (((df["zscore"] >= -2) & (df["zscore"] < -1)), "rgba(46,204,113,0.45)",
         "-1σ à -2σ : décote forte", "green"),
        (((df["zscore"] >= -1) & (df["zscore"] < 0)), "rgba(46,204,113,0.20)",
         "0 à -1σ : décote", "lightgreen"),
        (((df["zscore"] >= 0) & (df["zscore"] < 1)), "rgba(241,196,15,0.30)",
         "0 à +1σ : surcote légère", "yellow"),
        (((df["zscore"] >= 1) & (df["zscore"] < 2)), "rgba(230,126,34,0.35)",
         "+1σ à +2σ : surcote forte", "orange"),
    ]
    x = df["date"]
    for mask, color, label, key in zones:
        base = df["trend"].where(mask)
        upper = df["close"].where(mask)
        fig.add_trace(go.Scatter(x=x, y=base, name=label, legendgroup=f"zone_{key}",
                                 line=dict(width=0), hoverinfo="skip", showlegend=False))
        fig.add_trace(go.Scatter(x=x, y=upper, name=label, legendgroup=f"zone_{key}",
                                 fill="tonexty", fillcolor=color,
                                 line=dict(width=0), hoverinfo="skip",
                                 showlegend=key in ("green", "yellow")))

    fig.add_trace(go.Scatter(x=x, y=df["trend"], name="Régression",
                             line=dict(width=1.5, dash="dash", color="#e94560")))
    fig.add_trace(go.Scatter(x=x, y=df["close"], name="Cours",
                             line=dict(width=1.2, color="#1a1a2e"),
                             hovertemplate="%{x|%d/%m/%Y} : %{y:.2f} €<extra></extra>"))
    fig.update_layout(
        title=f"{name} ({ticker})",
        yaxis=dict(type="log", title="Cours (log)"),
        height=560, margin=dict(l=20, r=20, t=60, b=20),
        legend=dict(orientation="h", yanchor="bottom", y=1.0, font=dict(size=11)),
        hovermode="x unified",
    )
    return fig


def channel_caption(summary: dict) -> str:
    return (f"Canal de régression logarithmique 10 ans · z-score : {summary['zscore']:+.2f} · "
            f"tendance : {summary['annual_trend_pct']} %/an · "
            f"bande cours-régression colorée selon la position : vert = décote, "
            f"jaune/orange/rouge = surcote")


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


def search_tickers(query: str) -> list[str]:
    """Tickers filtrés par la recherche (ticker ou nom, insensible à la casse)."""
    names = all_ticker_names()
    if not query.strip():
        return sorted(names)
    q = query.strip().lower()
    return [t for t in sorted(names)
            if q in t.lower() or q in names[t].lower()]


def view_analysis() -> None:
    lists = load_lists()
    query = st.sidebar.text_input("🔎 Rechercher une valeur", placeholder="ticker ou nom...")
    matches = search_tickers(query)
    if not matches:
        st.sidebar.warning("Aucune valeur ne correspond à la recherche.")
        return
    labels = [f"{t} — {display_name(t)}" for t in matches]
    choice = st.sidebar.selectbox("Valeur analysée", labels, index=0)
    ticker = choice.split(" — ")[0]

    list_names = list(lists)
    active_list = st.sidebar.selectbox("Liste active", list_names)

    in_list = ticker in lists[active_list]
    label = f"➖ Retirer de « {active_list} »" if in_list else f"➕ Ajouter à « {active_list} »"
    if st.sidebar.button(label, use_container_width=True):
        if in_list:
            lists[active_list].remove(ticker)
        else:
            lists[active_list].append(ticker)
        save_lists(lists)
        st.rerun()

    new_name = st.sidebar.text_input("Nouvelle liste", placeholder="ex: Valeurs défensives")
    if st.sidebar.button("Créer la liste (avec la valeur affichée)", use_container_width=True):
        if new_name.strip() and new_name.strip() not in lists:
            lists[new_name.strip()] = [ticker]
            save_lists(lists)
            st.rerun()

    with st.spinner(f"Chargement de {display_name(ticker)}..."):
        df = get_channel(ticker)
    if df is None or df.empty:
        st.error(f"Impossible de charger les données de {display_name(ticker)} ({ticker}).")
        return
    summary = channel_summary(df)
    info = get_info(ticker)

    st.subheader(f"{display_name(ticker)} ({ticker})")
    metric_row(info, summary)
    st.plotly_chart(channel_figure(df, ticker, summary), use_container_width=True)
    st.caption(channel_caption(summary))
    st.caption("z < -1 : cours sous la bande -1σ (décote vs tendance) · z < -2 : extrême. "
               "Données Yahoo Finance, à recouper avant toute décision.")


def view_gallery() -> None:
    lists = load_lists()
    if not lists:
        st.info("Aucune liste : créez-en une depuis l'onglet Analyse.")
        return
    chosen = st.selectbox("Liste affichée", list(lists),
                          index=min(len(lists) - 1, list(lists).index("Favoris")))
    tickers = lists[chosen]
    if not tickers:
        st.info(f"La liste « {chosen} » est vide : ajoutez des valeurs depuis l'onglet Analyse.")
        return
    cols_per_row = 2
    for i in range(0, len(tickers), cols_per_row):
        cols = st.columns(cols_per_row)
        for col, ticker in zip(cols, tickers[i:i + cols_per_row]):
            with col:
                df = get_channel(ticker)
                if df is None or df.empty:
                    st.warning(f"{display_name(ticker)} ({ticker}) : données indisponibles")
                    continue
                summary = channel_summary(df)
                st.plotly_chart(channel_figure(df, ticker, summary),
                                use_container_width=True)
                st.caption(channel_caption(summary))


def main() -> None:
    st.sidebar.title("Screener PEA / PEA-PME")
    st.sidebar.caption(f"{len(all_ticker_names())} valeurs suivies")
    view = st.sidebar.radio("Vue", ["Analyse d'une valeur", "Galerie des listes"])
    if view == "Analyse d'une valeur":
        view_analysis()
    else:
        view_gallery()


main()
