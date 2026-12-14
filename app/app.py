"""Interface graphique Streamlit : analyse d'une valeur + galerie par listes.

Lancement depuis la racine du projet :
    streamlit run app/app.py
"""

import json
import sys
import urllib.request
from pathlib import Path

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from analysis.regression import channel_summary, regression_channel  # noqa: E402
from config.universe import UNIVERSE  # noqa: E402
from importer import events as events_importer  # noqa: E402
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


PERIOD_OPTIONS = {"10 ans": 10, "20 ans": 20, "30 ans": 30, "Max": None}
MAX_HISTORY_DAYS = 12500


@st.cache_data(ttl=86400, show_spinner=False)
def get_prices(ticker: str, years: int | None) -> pd.DataFrame | None:
    """Historique de prix complet (import Yahoo 'max') ; retélécharge si la
    fenêtre demandée dépasse les données stockées."""
    path = DATA_DIR / "prices" / f"{ticker.replace('.', '_')}.csv"
    needed_days = MAX_HISTORY_DAYS if years is None else years * 365.25
    if path.exists():
        df = pd.read_csv(path, parse_dates=["date"])
        if len(df) >= 2:
            span_days = (df["date"].iloc[-1] - df["date"].iloc[0]).days
            if span_days >= needed_days * 0.98:
                return df
    try:
        store = DataStore(DATA_DIR)
        df = price_importer.fetch_prices(ticker, "max")
        store.save_prices(ticker, df)
        return df
    except Exception:  # noqa: BLE001
        return None


def get_channel(ticker: str, years: int | None) -> pd.DataFrame | None:
    """Canal de régression sur la fenêtre choisie."""
    df = get_prices(ticker, years)
    if df is None or df.empty:
        return None
    if years is not None:
        cutoff = df["date"].max() - pd.DateOffset(years=years)
        df = df[df["date"] >= cutoff]
    if len(df) < 250:
        return None
    return regression_channel(df.reset_index(drop=True))


@st.cache_data(ttl=86400, show_spinner=False)
def get_info(ticker: str) -> dict:
    try:
        return fundamentals.fetch_info(ticker)
    except Exception:  # noqa: BLE001
        return {}


@st.cache_data(ttl=86400, show_spinner=False)
def get_events(ticker: str) -> dict:
    try:
        return events_importer.fetch_events(ticker)
    except Exception:  # noqa: BLE001
        return {"earnings": [], "dividends": [], "next_earnings": None,
                "ex_dividend": None}


@st.cache_data(ttl=86400, show_spinner=False)
def get_logo(ticker: str) -> str | None:
    site = get_info(ticker).get("website")
    if not site:
        return None
    try:
        domain = site.split("//")[1].split("/")[0].replace("www.", "")
        url = f"https://www.google.com/s2/favicons?domain={domain}&sz=64"
        return urllib.request.urlopen(url, timeout=8).read()
    except Exception:  # noqa: BLE001
        return None




ZONE_LABELS = {
    "extreme_low": ("décote extrême (≤ -2σ)", "#e74c3c"),
    "strong_discount": ("décote forte (-2σ à -1σ)", "#2ecc71"),
    "discount": ("décote (0 à -1σ)", "#7dd87d"),
    "premium": ("surcote légère (0 à +1σ)", "#f1c40f"),
    "strong_premium": ("surcote forte (+1σ à +2σ)", "#e67e22"),
    "extreme_high": ("surcote extrême (≥ +2σ)", "#e74c3c"),
}


def current_zone(zscore: float) -> str:
    if zscore < -2:
        return "extreme_low"
    if zscore < -1:
        return "strong_discount"
    if zscore < 0:
        return "discount"
    if zscore < 1:
        return "premium"
    if zscore < 2:
        return "strong_premium"
    return "extreme_high"


def _price_at(df: pd.DataFrame, d) -> float | None:
    idx = df["date"].searchsorted(pd.Timestamp(d))
    if idx == 0 or idx > len(df):
        return None
    return float(df["close"].iloc[idx - 1])


def channel_figure(df: pd.DataFrame, ticker: str, summary: dict,
                   events: dict | None = None) -> go.Figure:
    name = display_name(ticker)
    zone = current_zone(summary["zscore"])
    label, color = ZONE_LABELS[zone]
    fig = go.Figure()

    lines = [
        ("band_2d", "-2σ", "#2d4059", "dot"),
        ("band_1d", "-1σ", "#7aa5d8", "solid"),
        ("band_1u", "+1σ", "#7aa5d8", "solid"),
        ("band_2u", "+2σ", "#2d4059", "dot"),
    ]
    for col, name_, line_color, dash in lines:
        fig.add_trace(go.Scatter(x=df["date"], y=df[col], name=name_,
                                 line=dict(width=1, dash=dash, color=line_color),
                                 hoverinfo="skip"))

    if zone == "extreme_low":
        lower, upper = df["band_2d"], df["band_1d"]
    elif zone == "strong_discount":
        lower, upper = df["band_2d"], df["band_1d"]
    elif zone == "discount":
        lower, upper = df["band_1d"], df["trend"]
    elif zone == "premium":
        lower, upper = df["trend"], df["band_1u"]
    elif zone == "strong_premium":
        lower, upper = df["band_1u"], df["band_2u"]
    else:
        lower, upper = df["band_1u"], df["band_2u"]

    if not hasattr(lower, "__len__"):
        lower = pd.Series([lower] * len(df), index=df.index)
    if not hasattr(upper, "__len__"):
        upper = pd.Series([upper] * len(df), index=df.index)

    fig.add_trace(go.Scatter(x=df["date"], y=lower, name=label, legendgroup="zone",
                             line=dict(width=0), hoverinfo="skip", showlegend=False))
    fig.add_trace(go.Scatter(x=df["date"], y=upper, name=label, legendgroup="zone",
                             fill="tonexty", fillcolor=hex_to_rgba(color, 0.35),
                             line=dict(width=0), hoverinfo="skip"))

    if zone == "extreme_low":
        fig.add_trace(go.Scatter(x=df["date"], y=df["close"].where(df["zscore"] < -2),
                                 name="Cours en décote extrême",
                                 line=dict(width=2.4, color="#145a32")))
    elif zone == "extreme_high":
        fig.add_trace(go.Scatter(x=df["date"], y=df["close"].where(df["zscore"] > 2),
                                 name="Cours en surcote extrême",
                                 line=dict(width=2.4, color="#7b241c")))

    fig.add_trace(go.Scatter(x=df["date"], y=df["trend"], name="Régression",
                             line=dict(width=1.2, dash="dash", color="#e94560")))
    fig.add_trace(go.Scatter(x=df["date"], y=df["close"], name="Cours",
                             line=dict(width=0.8, color="#1a1a2e"),
                             hovertemplate="%{x|%d/%m/%Y} : %{y:.2f} €<extra></extra>"))

    if events:
        lo, hi = df["date"].min(), df["date"].max()
        marked = [(d, _price_at(df, d)) for d in events.get("earnings", [])
                  if d is not None and lo <= pd.Timestamp(d) <= hi]
        marked = [(d, v) for d, v in marked if v is not None]
        if marked:
            fig.add_trace(go.Scatter(x=[d for d, _ in marked], y=[v for _, v in marked],
                                     name="Résultats", mode="markers",
                                     marker=dict(symbol="diamond", size=9, color="#2563eb"),
                                     hovertemplate="Résultats %{x|%d/%m/%Y}<extra></extra>"))
        divs = [(d, a, _price_at(df, d)) for d, a in events.get("dividends", [])
                if d is not None and lo <= pd.Timestamp(d) <= hi]
        divs = [(d, a, v) for d, a, v in divs if v is not None]
        if divs:
            fig.add_trace(go.Scatter(x=[d for d, _, _ in divs], y=[v for _, _, v in divs],
                                     name="Détachement dividende", mode="markers",
                                     marker=dict(symbol="triangle-down", size=8, color="#8e44ad"),
                                     customdata=[a for _, a, _ in divs],
                                     hovertemplate="Dividende %{x|%d/%m/%Y} : "
                                                   "%{customdata:.2f} €<extra></extra>"))
    fig.update_layout(
        title=f"{name} ({ticker}) — {label}",
        yaxis=dict(type="log", title="Cours (log)"),
        height=560, margin=dict(l=20, r=20, t=60, b=90),
        legend=dict(orientation="h", yanchor="top", y=-0.12,
                    font=dict(size=11), tracegroupgap=4),
        hovermode="x unified",
    )
    return fig


def channel_caption(summary: dict, years_label: str) -> str:
    zone = current_zone(summary["zscore"])
    _, color = ZONE_LABELS[zone]
    return (f"Canal de régression logarithmique {years_label} · zone active : "
            f"<span style='color:{color};font-weight:600'>{ZONE_LABELS[zone][0]}</span> · "
            f"z-score : {summary['zscore']:+.2f} · tendance : {summary['annual_trend_pct']} %/an")


def hex_to_rgba(hex_color: str, alpha: float) -> str:
    h = hex_color.lstrip("#")
    r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    return f"rgba({r},{g},{b},{alpha})"


def colored_metric(col, label: str, value: str, color: str) -> None:
    col.markdown(
        f"<div style='border:1px solid #d8d8e0;border-radius:6px;padding:6px 12px;"
        f"background:#fafbff;height:100%'>"
        f"<div style='font-size:0.78rem;color:#5a5a6a'>{label}</div>"
        f"<div style='font-size:1.55rem;font-weight:600;color:{color}'>{value}</div>"
        f"</div>", unsafe_allow_html=True)


def metric_row(info: dict, summary: dict, df: pd.DataFrame) -> None:
    zone = current_zone(summary["zscore"])
    _, zone_color = ZONE_LABELS[zone]

    def fmt(value, pct=False, digits=2):
        if value is None:
            return "—"
        return f"{value * 100:.1f} %" if pct else f"{value:.{digits}f}"

    cols = st.columns(8)
    price = info.get("currentPrice") or info.get("regularMarketPrice")
    prev = info.get("previousClose")
    if price is None and not df.empty:
        price = float(df["close"].iloc[-1])
        prev = float(df["close"].iloc[-2]) if len(df) > 1 else None
    delta = None
    if price and prev:
        delta = f"{(price / prev - 1) * 100:+.2f} %"
    label = "Cours actuel" if info.get("currentPrice") or info.get("regularMarketPrice") \
        else "Dernier cours connu"
    cols[0].metric(label, fmt(price) + (" €" if price else ""), delta=delta)
    cols[1].metric("Bêta", fmt(info.get("beta")))
    colored_metric(cols[2], "P/E (même zone que le cours)",
                   fmt(info.get("trailingPE"), digits=1), zone_color)
    cols[3].metric("Rendement", fmt(info.get("dividendYield") / 100 if info.get("dividendYield") else None, pct=True))
    cols[4].metric("Dette / FP", fmt(info.get("debtToEquity"), digits=0))
    cols[5].metric("Marge op.", fmt(info.get("operatingMargins"), pct=True))
    cols[6].metric("ROE", fmt(info.get("returnOnEquity"), pct=True))
    colored_metric(cols[7], "Z-score canal", f"{summary['zscore']:+.2f}", zone_color)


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
    st.sidebar.caption(f"{len(lists[active_list])} valeur(s) dans cette liste")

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
        df = get_channel(ticker, st.session_state.get("years"))
    if df is None or df.empty:
        st.error(f"Données insuffisantes pour {display_name(ticker)} ({ticker}) "
                 f"sur la fenêtre choisie (valeur cotée plus récemment ?).")
        return
    summary = channel_summary(df)
    info = get_info(ticker)

    logo = get_logo(ticker)
    if logo:
        head_logo, head_title = st.columns([1, 22])
        with head_logo:
            st.image(logo, width=44)
        with head_title:
            st.subheader(f"{display_name(ticker)} ({ticker})")
    else:
        st.subheader(f"{display_name(ticker)} ({ticker})")
    metric_row(info, summary, df)
    events = get_events(ticker) if st.session_state.get("show_events", True) else None
    st.plotly_chart(channel_figure(df, ticker, summary, events),
                    use_container_width=True, height=560, theme=None)
    upcoming = []
    if events and events.get("next_earnings"):
        upcoming.append(f"Prochains résultats : {events['next_earnings'].strftime('%d/%m/%Y')}")
    if events and events.get("ex_dividend"):
        upcoming.append(f"Prochain détachement : {events['ex_dividend'].strftime('%d/%m/%Y')}")
    footer = [channel_caption(summary, st.session_state.get("years_label", "10 ans"))]
    footer.extend(upcoming)
    footer.append("Données Yahoo Finance, à recouper avant toute décision.")
    st.caption(" · ".join(footer), unsafe_allow_html=True)
    with st.expander("Qu'est-ce que la décote extrême ?"):
        st.markdown(
            "Le **z-score** mesure la position du cours par rapport à la droite de "
            "régression logarithmique, en nombre d'écarts-types (σ). Une **décote "
            "extrême** (z ≤ -2) signifie que le cours est à plus de 2σ sous la "
            "tendance de long terme : statistiquement rare (environ 2 à 3 % du temps "
            "si le cours suivait une loi normale).\n\n"
            "Deux lectures possibles :\n"
            "- **Décote vraie** : le marché excède la mauvaise nouvelle — "
            "historiquement des zones d'achat intéressantes pour des sociétés dont "
            "les fondamentaux restent solides.\n"
            "- **Casse structurelle** : le marché anticipe un changement de régime "
            "(perte d'avantage concurrentiel, dilution, suppression du dividende, "
            "endettement). Le canal étant construit sur l'historique, il ne « sait » "
            "pas que la société a changé.\n\n"
            "La bande -1σ/-2σ est alors colorée en vert et le tronçon de cours "
            "au-delà de -2σ en **vert foncé** : c'est un signal d'examen, pas un "
            "signal d'achat. Vérifiez dettes, marges et ROE dans les indicateurs "
            "ci-dessus avant toute décision.")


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

    years = st.session_state.get("years")
    counts: dict[str, int] = {}
    with st.spinner("Calcul des zones de la liste..."):
        for t in tickers:
            df = get_channel(t, years)
            if df is None or df.empty:
                continue
            z = channel_summary(df)["zscore"]
            counts[current_zone(z)] = counts.get(current_zone(z), 0) + 1
    n = sum(counts.values())
    discount = counts.get("discount", 0) + counts.get("strong_discount", 0) + counts.get("extreme_low", 0)
    premium = counts.get("premium", 0) + counts.get("strong_premium", 0) + counts.get("extreme_high", 0)
    st.markdown(
        f"**{chosen}** — {n} valeurs · "
        f":green[Décote : {discount}] (dont {counts.get('extreme_low', 0)} extrême) · "
        f":yellow[Surcote : {premium}] (dont {counts.get('extreme_high', 0)} extrême) · "
        f"fenêtre : {st.session_state.get('years_label', '10 ans')}")
    cols_per_row = 2
    for i in range(0, len(tickers), cols_per_row):
        cols = st.columns(cols_per_row)
        for col, ticker in zip(cols, tickers[i:i + cols_per_row]):
            with col:
                with st.container(border=True):
                    logo = get_logo(ticker)
                    if logo:
                        head_logo, head_name = st.columns([1, 12])
                        with head_logo:
                            st.image(logo, width=30)
                        with head_name:
                            st.caption(f"**{display_name(ticker)}**")
                    df = get_channel(ticker, st.session_state.get("years"))
                    if df is None or df.empty:
                        st.warning(f"{display_name(ticker)} ({ticker}) : données indisponibles")
                        continue
                    summary = channel_summary(df)
                    events = get_events(ticker) if st.session_state.get("show_events", True) else None
                    st.plotly_chart(channel_figure(df, ticker, summary, events),
                                    use_container_width=True, height=430, theme=None)
                    st.caption(channel_caption(summary, st.session_state.get("years_label", "10 ans")),
                               unsafe_allow_html=True)
        if i + cols_per_row < len(tickers):
            st.write("")
            st.divider()


def main() -> None:
    st.sidebar.title("Screener PEA / PEA-PME")
    st.sidebar.caption(f"{len(all_ticker_names())} valeurs suivies")
    years_label = st.sidebar.selectbox("Fenêtre du canal", list(PERIOD_OPTIONS))
    st.session_state["years"] = PERIOD_OPTIONS[years_label]
    st.session_state["years_label"] = years_label
    st.session_state["show_events"] = st.sidebar.checkbox(
        "Marquer les annonces (résultats, dividendes)", value=True)
    view = st.sidebar.radio("Vue", ["Analyse d'une valeur", "Galerie des listes"])
    if view == "Analyse d'une valeur":
        view_analysis()
    else:
        view_gallery()


main()
