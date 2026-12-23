"""Interface graphique Streamlit : analyse d'une valeur + galerie par listes.

Lancement depuis la racine du projet :
    streamlit run app/app.py
"""

import inspect
import json
import re
import sys
from datetime import date
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import quote

import pandas as pd
import plotly.graph_objects as go
import streamlit as st
import streamlit.components.v1 as components

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from analysis.backtest import aggregate as backtest_aggregate
from analysis.backtest import collect_signals as backtest_collect
from analysis.regression import channel_summary, regression_channel  # noqa: E402
from analysis.screener import (DEFAULT_THRESHOLDS,  # noqa: E402
                               dividend_yield_fraction,  # noqa: E402
                               dividend_yield_5y_fraction,  # noqa: E402
                               earnings_growth_median, quality_score)
from app.logos import fetch_logo_bytes, logo_data_uri  # noqa: E402
from app.settings import load_settings, read_json, save_settings  # noqa: E402
from config.universe import UNIVERSE  # noqa: E402
from importer import events as events_importer  # noqa: E402
from importer import eodhd as eodhd_importer  # noqa: E402
from importer import diskcache  # noqa: E402
from importer import fundamentals, prices as price_importer  # noqa: E402
from importer.store import DataStore  # noqa: E402

# Durées de validité du cache disque (heures) : les fondamentaux et
# états financiers bougent lentement.
DISK_TTL_HOURS = {"info": 6, "events": 12, "statements": 168,
                  "pe": 168, "revisions": 72, "shares": 168}

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
LISTS_FILE = DATA_DIR / "lists.json"
WATCHLISTS_FILE = DATA_DIR / "watchlists.json"
SNAPSHOT_FILE = DATA_DIR / "zones_snapshot.json"

st.set_page_config(page_title="Screener PEA", page_icon=":chart:", layout="wide")


@st.cache_data(ttl=600, show_spinner=False)
def load_watchlists() -> dict[str, list[dict]]:
    if WATCHLISTS_FILE.exists():
        return read_json(WATCHLISTS_FILE)
    return {}


@st.cache_data(ttl=600, show_spinner=False)
def load_extra_universe() -> dict:
    """Candidats PEA (Euronext Paris ≥ cap min.) générés par
    scripts/fetch_pea_universe.py -> data/universe_extra.json."""
    path = DATA_DIR / "universe_extra.json"
    if path.exists():
        try:
            return read_json(path)
        except (json.JSONDecodeError, OSError):
            return {}
    return {}


@st.cache_data(ttl=600, show_spinner=False)
def followed_ticker_names() -> dict[str, str]:
    """Valeurs réellement suivies : config + watchlists importées."""
    names = {t: m["name"] for t, m in UNIVERSE.items()}
    for entries in load_watchlists().values():
        for e in entries:
            names[e["ticker"]] = e["name"]
    return names


@st.cache_data(ttl=600, show_spinner=False)
def all_ticker_names() -> dict[str, str]:
    """Univers suivi + candidats PEA si l'option est activée."""
    names = dict(followed_ticker_names())
    if load_settings().get("include_candidates"):
        for t, m in load_extra_universe().get("tickers", {}).items():
            names.setdefault(t, m.get("name", t))
    return names


def display_name(ticker: str) -> str:
    return all_ticker_names().get(ticker, ticker)


@st.cache_data(ttl=86400, show_spinner=False)
def load_lists() -> dict[str, list[str]]:
    lists: dict[str, list[str]] = {}
    if LISTS_FILE.exists():
        lists = read_json(LISTS_FILE)
    for name, entries in load_watchlists().items():
        tickers = [e["ticker"] for e in entries]
        existing = lists.get(name, [])
        lists[name] = existing + [t for t in tickers if t not in existing]
    if not lists:
        lists = {"Favoris": ["AI.PA", "EDEN.PA", "TE.PA"]}
    for name in load_settings().get("deleted_lists", []):
        lists.pop(name, None)
    return lists


def save_lists(lists: dict[str, list[str]]) -> None:
    LISTS_FILE.parent.mkdir(parents=True, exist_ok=True)
    LISTS_FILE.write_text(json.dumps(lists, indent=2, ensure_ascii=False))
    load_lists.clear()


PERIOD_OPTIONS = {"Max": None}
MAX_HISTORY_DAYS = 12500


@st.cache_data(ttl=86400, show_spinner=False)
def get_prices(ticker: str, years: int | None) -> pd.DataFrame | None:
    """Historique de prix complet (import Yahoo 'max') ; retélécharge si la
    fenêtre demandée dépasse les données stockées."""
    path = DATA_DIR / "prices" / f"{ticker.replace('.', '_')}.csv"
    needed_days = MAX_HISTORY_DAYS if years is None else years * 365.25
    if path.exists():
        df = pd.read_csv(path, parse_dates=["date"])
        df.columns = [str(c).lower() for c in df.columns]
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


@st.cache_data(ttl=86400, show_spinner=False)
def get_channel(ticker: str, years: int | None) -> pd.DataFrame | None:
    """Canal de régression sur la fenêtre choisie (calcul mis en cache)."""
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
    disk = diskcache.load(f"info_{ticker}", DISK_TTL_HOURS["info"])
    if disk is not None:
        return disk
    try:
        data = fundamentals.fetch_info(ticker)
    except Exception:  # noqa: BLE001
        return {}
    if data:
        diskcache.save(f"info_{ticker}", data)
    return data


@st.cache_data(ttl=86400, show_spinner=False)
def get_events(ticker: str) -> dict:
    disk = diskcache.load(f"events_{ticker}", DISK_TTL_HOURS["events"])
    if disk is not None:
        return disk
    try:
        data = events_importer.fetch_events(ticker)
    except Exception:  # noqa: BLE001
        return {"earnings": [], "dividends": [], "next_earnings": None,
                "ex_dividend": None}
    if any((data.get("earnings"), data.get("dividends"),
            data.get("next_earnings"), data.get("ex_dividend"))):
        diskcache.save(f"events_{ticker}", data)
    return data


@st.cache_data(ttl=86400, show_spinner=False)
def get_statements(ticker: str) -> dict:
    """États financiers annuels (pour les médianes marge / ROE du score)."""
    disk = diskcache.load(f"statements2_{ticker}", DISK_TTL_HOURS["statements"])
    if disk is not None:
        return disk
    try:
        data = fundamentals.fetch_annual_statements(ticker)
    except Exception:  # noqa: BLE001
        return {}
    if any(df is not None and not df.empty for df in data.values()):
        diskcache.save(f"statements2_{ticker}", data)
    return data


@st.cache_data(ttl=86400, show_spinner=False)
def get_shares_trend(ticker: str) -> dict:
    """Nombre d'actions sur ~3 ans : rachats (baisse) ou dilution (hausse)."""
    disk = diskcache.load(f"shares_{ticker}", DISK_TTL_HOURS["shares"])
    if disk is not None:
        return disk
    try:
        data = fundamentals.fetch_shares(ticker)
    except Exception:  # noqa: BLE001
        return {}
    if data:
        diskcache.save(f"shares_{ticker}", data)
    return data


def peg_value(info: dict) -> float | None:
    """PEG (P/E ÷ croissance) : Yahoo fournit plusieurs clés selon les versions."""
    for key in ("trailingPegRatio", "pegRatio"):
        v = info.get(key)
        if v is not None and 0 < float(v) < 100:
            return float(v)
    return None


def earnings_recap(ticker: str) -> dict:
    """{'beaten', 'missed', 'days'} : surprises de résultats et échéance proche."""
    ev = get_events(ticker)
    today = date.today().isoformat()
    past = [s for s in ev.get("eps_surprises", []) if s[0] < today]
    days = None
    nxt = ev.get("next_earnings")
    if nxt:
        days = (nxt - date.today()).days if nxt >= date.today() else None
    return {"beaten": sum(1 for s in past if s[3] > 0),
            "missed": sum(1 for s in past if s[3] <= 0),
            "days": days}


def shares_annual_pct(ticker: str) -> float | None:
    """Variation annualisée du nombre d'actions (< 0 : rachats)."""
    data = get_shares_trend(ticker)
    if not data or data["years"] < 1.5 or data["from"] <= 0:
        return None
    return (data["to"] / data["from"]) ** (1 / data["years"]) - 1


def get_score(ticker: str, info: dict, zscore: float | None) -> tuple:
    """Score de qualité (score, critères évaluables, critères manqués)."""
    return quality_score(info, zscore,
                         dividend_events=get_events(ticker).get("dividends"),
                         statements=get_statements(ticker))


@st.cache_data(ttl=86400, show_spinner=False)
def get_eps_revisions(ticker: str) -> dict:
    """Révisions des estimations EPS annuelles sur 90 jours (Yahoo)."""
    disk = diskcache.load(f"revisions_{ticker}", DISK_TTL_HOURS["revisions"])
    if disk is not None:
        return disk
    try:
        data = fundamentals.fetch_eps_revisions(ticker)
    except Exception:  # noqa: BLE001
        return {}
    if data:
        diskcache.save(f"revisions_{ticker}", data)
    return data



PARALLEL_WORKERS = 12


def run_parallel(fn, items: list) -> list:
    """Applique fn à chaque élément en parallèle (appels réseau Yahoo),
    en conservant l'ordre ; séquentiel pour une liste courte."""
    if len(items) <= 1:
        return [fn(i) for i in items]
    with ThreadPoolExecutor(max_workers=min(PARALLEL_WORKERS, len(items))) as ex:
        return list(ex.map(fn, items))


def prefetch_basics(tickers: list[str]) -> None:
    """Réchauffe en parallèle les caches info / états financiers /
    événements / canal, utilisés par les vignettes et les filtres."""
    def warm(t: str):
        info = get_info(t)
        get_statements(t)
        get_events(t)
        get_channel(t, None)
        return info
    run_parallel(warm, tickers)


REC_FR = {
    "strong_buy": "Achat fort",
    "buy": "Achat",
    "hold": "Conserver",
    "underperform": "Sous-performance",
    "sell": "Vente",
}

RULE_DEFS = [
    ("Marge op. (%)", "marge_op", True),
    ("ROE (%)", "roe", True),
    ("Rendement (%)", "rendement", True),
    ("Croissances (%)", "croissance", True),
    ("Tendance (%/an)", "tendance", True),
    ("P/E", "pe", False),
    ("Dette/FP (%)", "dette", False),
    ("Bêta", "beta", False),
]

RULE_DEFAULTS = {"marge_op": {"good": 10.0, "bad": 5.0},
                 "roe": {"good": 12.0, "bad": 8.0},
                 "rendement": {"good": 3.0, "bad": 1.0},
                 "croissance": {"good": 10.0, "bad": 0.0},
                 "tendance": {"good": 5.0, "bad": 0.0},
                 "pe": {"good": 15.0, "bad": 25.0},
                 "dette": {"good": 50.0, "bad": 120.0},
                 "beta": {"good": 0.8, "bad": 1.2}}


def rule_color(value, rule_key: str, higher_better: bool = True) -> str:
    """Couleur de lecture d'un indicateur selon les seuils configurés."""
    settings = load_settings()
    if value is None or pd.isna(value):
        return "#555555"
    rule = settings["metric_rules"].get(rule_key, {})
    good, bad = rule.get("good"), rule.get("bad")
    if good is None or bad is None:
        return "#555555"
    colors = settings["colors_rules"]
    if higher_better:
        if value >= good:
            return colors["good"]
        if value <= bad:
            return colors["bad"]
    else:
        if value <= good:
            return colors["good"]
        if value >= bad:
            return colors["bad"]
    return colors["mid"]


def target_price(info: dict) -> float | None:
    """Objectif de cours : moyenne Yahoo, sinon milieu de la fourchette."""
    if info.get("targetMeanPrice"):
        return info["targetMeanPrice"]
    low, high = info.get("targetLowPrice"), info.get("targetHighPrice")
    if low is not None and high is not None:
        return (low + high) / 2
    return info.get("targetMidPrice") or None


def consensus_caption(info: dict, price: float | None) -> str | None:
    rec = info.get("recommendationKey")
    target = target_price(info)
    n_analysts = info.get("numberOfAnalystOpinions")
    if not rec and not target:
        return None
    parts = []
    if rec:
        color = load_settings()["colors_consensus"].get(rec, "#555555")
        parts.append(f"Consensus analystes : "
                     f"<span style='color:{color};font-weight:600'>"
                     f"{REC_FR.get(rec, rec)}</span>")
    if target and price:
        upside = (target / price - 1) * 100
        colors = load_settings()["colors_rules"]
        up_color = colors["good"] if upside >= 0 else colors["bad"]
        parts.append(f"objectif moyen **{target:.2f} €** "
                     f"(<span style='color:{up_color};font-weight:600'>"
                     f"{upside:+.0f} %</span>)")
    if n_analysts:
        parts.append(f"{n_analysts} analystes")
    return " · ".join(parts)


def style_table(df: pd.DataFrame):
    """Colore les cellules des colonnes d'indicateurs selon les règles."""
    styler = df.style
    if not len(df):
        return styler
    for col, key, higher_better in [(c, k, h) for _, k, h in RULE_DEFS
                                    for c in _columns_for_rule(k)]:
        if col in df:
            styler = _style_map(styler, col,
                                lambda v, k=key, h=higher_better:
                                f"color: {rule_color(v, k, h)}")
    if "Potentiel %" in df:
        colors = load_settings()["colors_rules"]
        styler = _style_map(styler, "Potentiel %",
                            lambda v: (f"color: {colors['good']}" if v is not None
                                       and not pd.isna(v) and v > 0 else
                                       f"color: {colors['bad']}" if v is not None
                                       and not pd.isna(v) else "color: #555555"))
    if "Jour %" in df:
        colors = load_settings()["colors_rules"]

        def day_color(v):
            if v is None or pd.isna(v):
                return "color: #555555"
            if v > 0:
                return f"color: {colors['good']}"
            if v < 0:
                return f"color: {colors['bad']}"
            return "color: #e67e22"

        styler = _style_map(styler, "Jour %", day_color)
    if "Consensus" in df:
        cmap = load_settings()["colors_consensus"]
        fr_to_key = {v: k for k, v in REC_FR.items()}
        styler = _style_map(styler, "Consensus",
                            lambda v: (f"color: {cmap[fr_to_key[v]]};font-weight:600"
                                       if v in fr_to_key else "color: #555555"))
    if "Piège" in df:
        styler = _style_map(styler, "Piège",
                            lambda v: (f"color: {TRAP_COLORS.get(v, '#555555')}"
                                       ";font-weight:600"))
    styler = styler.format(formatter={k: _fmt_cell(v) for k, v in TABLE_FORMATTERS.items()
                                     if k in df.columns},
                           na_rep="—")
    return styler


def _columns_for_rule(key: str) -> list[str]:
    return {
        "pe": ["P/E"], "dette": ["Dette/FP"], "beta": ["Bêta"],
        "marge_op": ["Marge op. %"], "roe": ["ROE %"],
        "rendement": ["Rendement %"],
        "croissance": ["Croissance CA %", "Croissance bénéf. %"],
        "tendance": ["Tendance %/an"],
    }.get(key, [])


def _style_map(styler, subset, func):
    if hasattr(styler, "map"):
        return styler.map(func, subset=subset)
    return styler.applymap(func, subset=subset)


TABLE_FORMATTERS = {
    "Cours (€)": "{:.2f}", "Jour %": "{:+.2f} %", "P/E": "{:.1f}", "Rendement %": "{:.1f} %",
    "Rend vs moy5 (pts)": "{:+.1f}", "Payout %": "{:.0f} %", "Dette/FP": "{:.0f}", "Marge op. %": "{:.1f} %",
    "ROE %": "{:.1f} %", "Croissance CA %": "{:.1f} %",
    "Croissance bénéf. %": "{:.1f} %", "Bêta": "{:.2f}", "Z-score": "{:+.2f}",
    "Tendance %/an": "{:.1f}", "Potentiel %": "{:.1f} %",
}


def _fmt_cell(spec: str):
    """Formateur de cellule tolérant aux valeurs manquantes (None, NaN, NA)."""
    def fmt(value):
        if value is None or (isinstance(value, float) and pd.isna(value)) \
                or value is pd.NA:
            return "—"
        try:
            return spec.format(value)
        except (TypeError, ValueError):
            return str(value)
    return fmt


COLUMN_FILTERS = ["P/E", "PEG",
                  "Rendement %", "Rend vs moy5 (pts)", "Payout %", "Dette/FP",
                  "Marge op. %", "ROE %", "Croissance CA %",
                  "Croissance bénéf. %", "Bêta", "Potentiel %"
                  ]
CATEGORICAL_TABLE_COLS: set[str] = set()
MAX_TABLE_ROWS = 200


def _filter_match(value, query: str) -> bool:
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return False
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        for op in (">=", "<=", ">", "<", "="):
            if query.startswith(op):
                try:
                    threshold = float(query[len(op):].replace(",", "."))
                except ValueError:
                    return True
                v = float(value)
                return {">=": v >= threshold, "<=": v <= threshold,
                        ">": v > threshold, "<": v < threshold,
                        "=": v == threshold}[op]
    if isinstance(value, str):
        m = re.fullmatch(r"(\d+(?:[.,]\d+)?)\s*/\s*\d+", value.strip())
        if m:
            for op in (">=", "<=", ">", "<", "="):
                if query.startswith(op):
                    try:
                        threshold = float(query[len(op):].replace(",", "."))
                    except ValueError:
                        return True
                    v = float(m.group(1).replace(",", "."))
                    return {">=": v >= threshold, "<=": v <= threshold,
                            ">": v > threshold, "<": v < threshold,
                            "=": v == threshold}[op]
    return query.lower() in str(value).lower()


def column_filters_state() -> dict[str, str]:
    """Filtres par colonne saisis dans l'expander galerie."""
    state = {}
    for field in COLUMN_FILTERS:
        v = st.session_state.get(f"galcol_{field}")
        if v and str(v).strip() and str(v).strip() != "(tous)":
            state[field] = str(v).strip()
    return state


def apply_column_filters(rows: list[dict],
                         filters: dict[str, str]) -> list[dict]:
    """Filtre les lignes de fondamentaux champ par champ."""
    out = rows
    for field, query in filters.items():
        if field in CATEGORICAL_TABLE_COLS:
            out = [r for r in out if str(r.get(field, "—")) == query]
        else:
            out = [r for r in out if _filter_match(r.get(field), query)]
    return out


def list_star_controls(ticker: str) -> None:
    """Étoile ⭐ à droite du titre d'analyse : listes contenant la valeur
    (avec ✖ pour retirer) et ajout à une autre liste."""
    lists = load_lists()
    member_of = [l for l in lists if ticker in lists[l]]
    with st.popover(f"⭐ Listes ({len(member_of)})"):
        if member_of:
            st.caption("Présente dans :")
            for lname in member_of:
                c1, c2 = st.columns([3, 1])
                c1.markdown(f"⭐ **{lname}**")
                if c2.button("✖", key=f"star_rm_{lname}_{ticker}",
                             use_container_width=True):
                    lists[lname].remove(ticker)
                    save_lists(lists)
                    st.rerun()
        others = [l for l in lists if l not in member_of]
        if others:
            st.caption("Ajouter à :")
            target = st.selectbox("Choisir une liste", others,
                                  key=f"star_add_{ticker}", index=None)
            if st.button("➕ Ajouter", use_container_width=True) and target:
                lists[target].append(ticker)
                save_lists(lists)
                st.rerun()


def show_table(rows: list[dict], key_prefix: str = "table") -> None:
    df = pd.DataFrame(rows)
    st.caption("Cliquez sur un en-tête de colonne pour trier. "
               "L'icône ↗ à droite du nom ouvre l'analyse.")
    config = {
        "Logo": st.column_config.ImageColumn("", width="small"),
        "Fiche": st.column_config.LinkColumn(
            "", display_text="↗", width="small",
            help="Ouvrir l'analyse dans un nouvel onglet"),
    }
    if "Retirer" in df.columns:
        config["Retirer"] = st.column_config.LinkColumn(
            "", display_text="✖", width="small",
            help="Retirer cette valeur de la liste")
    st.dataframe(style_table(df), hide_index=True, column_config=config,
                 use_container_width=True, height=min(800, 40 * len(df) + 90))


def get_logo(ticker: str) -> bytes | None:
    try:
        website = get_info(ticker).get("website")
        data = fetch_logo_bytes(ticker, website)
        if data is None:
            print(f"[logo] {ticker}: website={website!r} -> aucun logo", flush=True)
        return data
    except Exception as exc:  # noqa: BLE001
        print(f"[logo] {ticker}: ERREUR {exc!r}", flush=True)
        return None


def company_logo(ticker: str, width: int = 30) -> None:
    """Logo officiel de la société si disponible, sinon rien."""
    logo = get_logo(ticker)
    if logo:
        st.image(logo, width=width)


ZONE_LABELS = {
    "extreme_low": "décote extrême",
    "strong_discount": "décote forte",
    "discount": "décote",
    "premium": "surcote légère",
    "strong_premium": "surcote forte",
    "extreme_high": "surcote extrême",
}

GROWTH_LABELS = {
    "hyper": "🚀 Hypercroissance",
    "croissance": "📈 Croissance",
    "faible": "🐢 Croissance faible",
}


def clear_all_filters() -> None:
    """Callback « ↺ Tout effacer » et selectbox « — » : remet tous les
    filtres à zéro (appelé avant l'instanciation des widgets)."""
    st.session_state["gal_zones"] = []
    st.session_state["gal_growth"] = []
    st.session_state["gal_score"] = 0
    st.session_state["gal_coherent"] = "—"
    st.session_state["gal_opp"] = "—"
    st.session_state["gal_consensus"] = []
    st.session_state["gal_piege"] = []
    st.session_state["gal_revisions"] = "—"
    st.session_state["gal_trend"] = "—"
    st.session_state["gal_preset_pick"] = "—"
    for field in COLUMN_FILTERS:
        st.session_state[f"galcol_{field}"] = ""


def apply_filter_preset(presets: dict) -> None:
    """Callback du selectbox « ⭐ Favori » : applique le favori choisi
    (filtres principaux + filtres de colonnes) avant l'instanciation
    des widgets (sinon Streamlit refuse). « — » (par défaut) efface
    tous les filtres."""
    pick = st.session_state.get("gal_preset_pick")
    if pick not in presets:
        clear_all_filters()
        return
    for field in COLUMN_FILTERS:
        st.session_state[f"galcol_{field}"] = ""
    for key, value in presets[pick].items():
        if key == "gal_coherent" and isinstance(value, bool):
            value = "≥ −2 pts" if value else "—"
        if key == "gal_trend" and isinstance(value, (int, float)):
            value = "—" if value <= -50 else str(int(value))
        if key.startswith("galcol_") and key[len("galcol_"):] not in COLUMN_FILTERS:
            continue
        st.session_state[key] = value


def add_members(list_name: str, by_label: dict[str, str]) -> None:
    """Callback du multiselect « ➕ Ajouter des valeurs » (gestion)."""
    adds = st.session_state.get(f"gest_add_{list_name}") or []
    if not adds:
        return
    lists = load_lists()
    for label in adds:
        ticker = by_label.get(label)
        if ticker and ticker not in lists.get(list_name, []):
            lists[list_name].append(ticker)
    save_lists(lists)
    st.session_state[f"gest_add_{list_name}"] = []


def filters_description(selected_zones: list, selected_growth: list,
                        min_score: int, coherent_level: str, opp_level: str,
                        selected_consensus: list,
                        selected_trap: list, rev_level: str,
                        trend_level: str,
                        cfilters: dict[str, str]) -> str:
    """Résumé lisible des filtres galerie actifs (« » si aucun)."""
    parts = []
    if selected_zones:
        parts.append("Zone : " + ", ".join(
            ZONE_LABELS[z] for z in selected_zones))
    if trend_level != "—":
        parts.append(f"Tendance ≥ {trend_level} %/an")
    if selected_growth:
        parts.append("Profil : " + ", ".join(
            GROWTH_LABELS[g] for g in selected_growth))
    if min_score:
        parts.append(f"Qualité ≥ {min_score} ★")
    if selected_trap:
        parts.append("Piège : " + ", ".join(selected_trap))
    if rev_level != "—":
        parts.append(f"Révisions EPS {rev_level}")
    if coherent_level != "—":
        parts.append(f"Bénéfices vs cours {coherent_level}")
    if opp_level != "—":
        parts.append(f"Opp. {opp_level}")
    if selected_consensus:
        parts.append("Consensus : " + ", ".join(selected_consensus))
    parts.extend(f"{field} {query}" for field, query in cfilters.items())
    return " · ".join(parts)


def zone_color(zone: str) -> str:
    return load_settings()["colors"].get(zone, "#888888")


def current_zone(zscore: float) -> str:
    s = load_settings()
    strong, extreme = s["strong_sigma"], s["extreme_sigma"]
    if zscore < -extreme:
        return "extreme_low"
    if zscore < -strong:
        return "strong_discount"
    if zscore < 0:
        return "discount"
    if zscore < strong:
        return "premium"
    if zscore < extreme:
        return "strong_premium"
    return "extreme_high"


def growth_class(info: dict, statements: dict | None = None) -> tuple[str, str] | None:
    growth = (earnings_growth_median(statements)
              if statements else None)
    if growth is None:
        growth = info.get("earningsGrowth")
    if growth is None:
        return None
    thresholds = load_settings()["growth"]
    pct = growth * 100
    detail = f" · BPA {pct:+.0f} %/an"
    if pct >= thresholds["hyper_min"]:
        return ("hyper", GROWTH_LABELS["hyper"] + detail)
    if pct >= thresholds["growth_min"]:
        return ("croissance", GROWTH_LABELS["croissance"] + detail)
    return ("faible", GROWTH_LABELS["faible"] + detail)


@st.cache_data(ttl=21600, show_spinner=False)
def zone_map(years) -> dict:
    """Zone, z-score et tendance des valeurs suivies (6 h) ; les
    candidats PEA (non suivis) n'y entrent pas."""
    out: dict[str, dict] = {}
    for t in followed_ticker_names():
        df = get_channel(t, years)
        if df is None or df.empty:
            continue
        s = channel_summary(df)
        out[t] = {"zone": current_zone(s["zscore"]), "zscore": s["zscore"],
                  "trend": s["annual_trend_pct"]}
    return out


def load_snapshot() -> dict:
    if SNAPSHOT_FILE.exists():
        return read_json(SNAPSHOT_FILE)
    return {}


def save_snapshot(zm: dict) -> None:
    SNAPSHOT_FILE.parent.mkdir(parents=True, exist_ok=True)
    SNAPSHOT_FILE.write_text(json.dumps({t: e["zone"] for t, e in zm.items()},
                                        ensure_ascii=False))


@st.cache_data(ttl=86400, show_spinner=False)
def get_pe_history(ticker: str) -> tuple[pd.Series | None, str]:
    """Historique d'EPS annuels pour reconstituer le P/E.

    Source EODHD (importée au préalable, ~15 exercices) si disponible,
    sinon Yahoo (limité aux ~4 derniers exercices). Retourne (série, source).
    """
    cached = eodhd_importer.load_eps_history(ticker)
    if cached:
        try:
            eps = pd.Series({pd.Timestamp(k): float(v) for k, v in cached.items()
                             if v is not None and pd.notna(v)}).dropna()
            if len(eps) >= 2:
                return eps.sort_index(), "EODHD"
        except (TypeError, ValueError):
            pass
    disk = diskcache.load(f"pe_{ticker}", DISK_TTL_HOURS["pe"])
    if disk is not None:
        return disk
    try:
        stmts = fundamentals.fetch_annual_statements(ticker)
        stmt = stmts.get("income_statement")
        if stmt is None or stmt.empty or "Diluted EPS" not in stmt.index:
            return None, "yahoo"
        row = stmt.loc["Diluted EPS"]
        eps = pd.Series({pd.Timestamp(k): float(v) for k, v in row.items()
                         if v is not None and pd.notna(v)}).dropna()
        result = (eps.sort_index() if len(eps) >= 2 else None), "yahoo"
        if result[0] is not None:
            diskcache.save(f"pe_{ticker}", result)
        return result
    except Exception:  # noqa: BLE001
        return None, "yahoo"


def panel_info(text: str) -> None:
    """Ligne d'info sous un graphique : taille réduite, couleur normale."""
    st.markdown(f"<span style='font-size:0.82rem'>{text}</span>",
                unsafe_allow_html=True)


def panel_title(text: str) -> None:
    """Titre de panneau en texte plein et foncé (st.caption grise tout)."""
    st.markdown(f"**{text}**")


def chart_layout(fig: go.Figure, ytitle: str | None = None,
                 barmode: str | None = None, b: int = 46) -> None:
    """Style commun des graphiques d'historiques : police foncée bien
    visible, légende horizontale sous le graphique."""
    fig.update_layout(height=220, template="plotly_white", barmode=barmode,
                      margin=dict(l=10, r=10, t=5, b=b),
                      font=dict(color="#1a1a2e", size=13),
                      legend=dict(orientation="h", yanchor="top", y=-0.22,
                                  font=dict(size=13, color="#1a1a2e"),
                                  bgcolor="rgba(0,0,0,0)"),
                      yaxis=dict(title=ytitle,
                                 tickfont=dict(size=13, color="#1a1a2e"),
                                 title_font=dict(size=13, color="#1a1a2e"),
                                 nticks=6),
                      xaxis=dict(tickfont=dict(size=13, color="#1a1a2e")))


def pe_figure(df: pd.DataFrame, eps: pd.Series) -> tuple:
    """P/E reconstitué = cours / EPS annuel maintenu jusqu'au résultat suivant."""
    prices = df.set_index("date")["close"]
    grid = eps.index.union(prices.index)
    eps_daily = eps.reindex(grid).ffill().reindex(prices.index)
    pe = (prices / eps_daily).dropna()
    pe = pe[(pe > 0) & (pe < 200)]
    median = float(pe.median())
    q1 = float(pe.quantile(0.25))
    q3 = float(pe.quantile(0.75))
    fig = go.Figure()
    fig.add_trace(go.Scatter(
        x=[pe.index[0], pe.index[-1], pe.index[-1], pe.index[0]],
        y=[q1, q1, q3, q3], name="Zone habituelle (Q1–Q3)",
        fill="toself", fillcolor="rgba(122,165,216,0.18)",
        line=dict(width=0), hoverinfo="skip"))
    fig.add_trace(go.Scatter(x=pe.index, y=pe, name="P/E",
                             line=dict(width=1, color="#1a1a2e"),
                             hovertemplate="%{x|%d/%m/%Y} : %{y:.1f}<extra></extra>"))
    fig.add_trace(go.Scatter(x=pe.index, y=[median] * len(pe),
                             name=f"Médiane : {median:.1f}",
                             line=dict(dash="dash", width=1.2, color="#e94560")))
    fig.add_trace(go.Scatter(x=[pe.index[-1]], y=[pe.iloc[-1]], name="P/E actuel",
                             mode="markers",
                             marker=dict(size=10, color="#2563eb"),
                             hovertemplate="P/E actuel : %{y:.1f}<extra></extra>"))
    fig.update_layout(height=300, template="plotly_white",
                      margin=dict(l=20, r=20, t=40, b=60),
                      font=dict(color="#1a1a2e", size=13),
                      hovermode="x unified",
                      legend=dict(orientation="h", yanchor="top", y=-0.22,
                                  font=dict(size=13, color="#1a1a2e"),
                                  bgcolor="rgba(0,0,0,0)"),
                      yaxis=dict(tickfont=dict(size=13, color="#1a1a2e"),
                                 title=dict(font=dict(size=13,
                                                      color="#1a1a2e"))),
                      xaxis=dict(tickfont=dict(size=13, color="#1a1a2e")))
    return fig, float(pe.iloc[-1]), median, q1, q3


def _stmt_series(stmt: dict, table: str, key: str) -> pd.Series:
    """Série numérique annuelle d'un poste des états financiers Yahoo."""
    df = (stmt or {}).get(table)
    if df is None or df.empty or key not in df.index:
        return pd.Series(dtype=float)
    s = df.loc[key]
    if isinstance(s, pd.DataFrame):
        s = s.iloc[0]
    s = pd.to_numeric(s, errors="coerce").dropna()
    s.index = pd.to_datetime(s.index, errors="coerce")
    s = s[s.index.notna()].sort_index()
    return s[~s.index.duplicated(keep="last")]


@st.cache_data(ttl=86400, show_spinner=False)
def quality_history(ticker: str) -> pd.DataFrame | None:
    """Indicateurs de qualité par exercice (marges, ROE, EPS, FCF, dette).

    Yahoo ne fournit que ~4 exercices annuels : le graphique est
    construit sur les exercices disponibles.
    """
    stmt = get_statements(ticker)
    if not stmt:
        return None
    ni = _stmt_series(stmt, "income_statement", "Net Income")
    margin = _stmt_series(stmt, "income_statement", "Operating Margin")
    if margin.empty:
        op_inc = _stmt_series(stmt, "income_statement", "Operating Income")
        revenue = _stmt_series(stmt, "income_statement", "Total Revenue")
        if revenue.empty:
            revenue = _stmt_series(stmt, "income_statement",
                                   "Operating Revenue")
        margin = op_inc / revenue.replace(0, float("nan"))
    eps = _stmt_series(stmt, "income_statement", "Diluted EPS")
    if eps.empty:
        eps = _stmt_series(stmt, "income_statement", "Basic EPS")
    if eps.empty:
        shares = (get_info(ticker) or {}).get("sharesOutstanding")
        if shares:
            eps = ni / shares
    equity = _stmt_series(stmt, "balance_sheet", "Stockholders Equity")
    debt = _stmt_series(stmt, "balance_sheet", "Total Debt")
    fcf = _stmt_series(stmt, "cashflow", "Free Cash Flow")
    div = _stmt_series(stmt, "cashflow", "Cash Dividends Paid").abs()

    def ratio(a: pd.Series, b: pd.Series, scale: float = 100) -> pd.Series:
        b_safe = b.replace(0, float("nan"))
        r = (a / b_safe * scale).replace(
            [float("inf"), float("-inf")], float("nan"))
        return r.dropna()

    qh = pd.DataFrame({
        "Marge op. %": margin * 100,
        "ROE %": ratio(ni, equity),
        "EPS": eps,
        "Dette/FP %": ratio(debt, equity),
        "FCF (M€)": fcf / 1e6,
        "Résultat net (M€)": ni / 1e6,
        "Dividendes (M€)": div / 1e6,
    }).dropna(how="all")
    qh.index = pd.to_datetime(qh.index)
    if len(qh) < 2:
        return None
    return qh


def quality_figure(qh: pd.DataFrame) -> go.Figure:
    """Graphique marges / ROE (%) + EPS (axe droit) par exercice."""
    fig = go.Figure()
    for col, name, color, dash in (
            ("Marge op. %", "Marge op. %", "#3498db", "solid"),
            ("ROE %", "ROE %", "#2ecc71", "solid"),
            ("EPS", "EPS", "#f39c12", "dot")):
        s = qh[col].dropna()
        fig.add_trace(go.Scatter(
            x=pd.to_datetime(s.index).year, y=s, name=name,
            mode="lines+markers",
            yaxis="y2" if name == "EPS" else "y",
            line=dict(width=2, color=color, dash=dash)))
    fig.update_layout(
        height=340, template="plotly_white", font=dict(color="#1a1a2e",
                                                       size=13),
        margin=dict(l=55, r=75, t=30, b=45),
        yaxis=dict(title="%", ticksuffix=" %",
                   tickfont=dict(size=13, color="#1a1a2e"),
                   title_font=dict(size=13, color="#1a1a2e")),
        yaxis2=dict(overlaying="y", side="right", showgrid=False,
                    tickfont=dict(size=13, color="#1a1a2e")),
        xaxis=dict(tickfont=dict(size=13, color="#1a1a2e")),
        legend=dict(orientation="h", yanchor="bottom", y=1.0,
                    xanchor="left", x=0, font=dict(size=13, color="#1a1a2e")),
        hovermode="x unified")
    return fig


def fcf_quality(qh: pd.DataFrame | None, info: dict) -> dict:
    """FCF / résultat net et couverture du dividende (dernier exercice)."""
    out = {"fcf_ratio": None, "coverage": None, "payout": None}
    if qh is not None and not qh.empty:
        def last_val(col: str) -> float | None:
            s = qh[col].dropna()
            return float(s.iloc[-1]) if not s.empty else None
        ni, fcf, div = (last_val("Résultat net (M€)"),
                        last_val("FCF (M€)"), last_val("Dividendes (M€)"))
        if ni is not None and fcf is not None and ni > 0:
            out["fcf_ratio"] = fcf / ni
        if div is not None and ni is not None and div > 0 and ni > 0:
            out["coverage"] = ni / div
    if out["coverage"] is None and info.get("payoutRatio"):
        pr = info["payoutRatio"]
        if pr > 0:
            out["coverage"] = 1 / pr
    return out


def value_trap_risk(ticker: str, info: dict) -> tuple[str, str, list[str]]:
    """Verdict « piège à valeur » : signaux d'érosion du modèle économique.

    Retourne (couleur, verdict, détails). Couleur : vert = pas de signal
    d'érosion, orange = vigilance, rouge = érosion probable, gris =
    données insuffisantes.
    """
    qh = quality_history(ticker)
    details: list[str] = []
    bad = warn = 0
    if qh is None:
        return "gris", "⚪ Données insuffisantes pour juger de l'érosion", details
    span = f"{qh.index[0]:%Y} → {qh.index[-1]:%Y}"

    def trend(col: str, bad_at: float, warn_at: float, higher_better: bool,
               unit: str, digits: int = 1) -> None:
        nonlocal bad, warn
        s = qh[col].dropna()
        if len(s) < 2:
            return
        diff = float(s.iloc[-1] - s.iloc[0])
        desc = (f"{col} : {s.iloc[0]:.{digits}f} → {s.iloc[-1]:.{digits}f} "
                f"{unit} ({span})")
        worsening = diff <= bad_at if higher_better else diff >= bad_at
        soft = diff <= warn_at if higher_better else diff >= warn_at
        if worsening:
            details.append(f"🔴 {desc} — dégradation nette")
            bad += 1
        elif soft:
            details.append(f"⚠️ {desc} — léger tassement")
            warn += 1
        elif diff > 0 if higher_better else diff < 0:
            details.append(f"✅ {desc} — en amélioration")
        else:
            details.append(f"✅ {desc} — stable")

    trend("Marge op. %", -2, -1, True, "pts")
    trend("ROE %", -5, -2.5, True, "pts")
    eps = qh["EPS"].dropna()
    if len(eps) >= 2:
        first, last = float(eps.iloc[0]), float(eps.iloc[-1])
        desc = f"EPS : {first:.2f} → {last:.2f} ({span})"
        if first > 0:
            chg = last / first - 1
            if chg <= -0.2:
                details.append(f"🔴 {desc} — recul marqué")
                bad += 1
            elif chg <= -0.1:
                details.append(f"⚠️ {desc} — recul modéré")
                warn += 1
            else:
                details.append(f"✅ {desc} — stable ou en hausse")
        elif first < 0 < last:
            details.append(f"✅ {desc} — retour aux bénéfices")
        elif first < 0 and last < 0:
            if last < first:
                details.append(f"🔴 {desc} — pertes creusées")
                bad += 1
            else:
                details.append(f"⚠️ {desc} — pertes en réduction")
                warn += 1
    de = qh["Dette/FP %"].dropna()
    if len(de) >= 2:
        diff = float(de.iloc[-1] - de.iloc[0])
        desc = f"Dette/FP : {de.iloc[0]:.0f} % → {de.iloc[-1]:.0f} % ({span})"
        if diff >= 40:
            details.append(f"🔴 {desc} — endettement en forte hausse")
            bad += 1
        elif diff >= 20:
            details.append(f"⚠️ {desc} — endettement en hausse")
            warn += 1
        elif diff > 5:
            details.append(f"⚠️ {desc} — hausse contenue, à surveiller")
        elif diff < 0:
            details.append(f"✅ {desc} — endettement en baisse")
        else:
            details.append(f"✅ {desc} — stable")
    fcf_s = qh["FCF (M€)"].dropna()
    ni_s = qh["Résultat net (M€)"].dropna()
    if not fcf_s.empty:
        if fcf_s.iloc[-1] < 0:
            details.append("🔴 FCF négatif sur le dernier exercice")
            bad += 1
        elif not ni_s.empty and ni_s.iloc[-1] > 0:
            ratio = float(fcf_s.iloc[-1] / ni_s.iloc[-1])
            if ratio < 0:
                details.append("🔴 FCF négatif sur le dernier exercice")
                bad += 1
            elif ratio < 0.5:
                details.append(f"⚠️ FCF / résultat net : {ratio * 100:.0f} % "
                               "— bénéfices peu convertis en cash")
                warn += 1
            else:
                details.append(f"✅ FCF / résultat net : {ratio * 100:.0f} %")
    div_s = qh["Dividendes (M€)"].dropna()
    if not div_s.empty and not ni_s.empty and div_s.iloc[-1] > 0:
        if ni_s.iloc[-1] <= 0:
            details.append("🔴 Dividende versé sans bénéfice pour le couvrir")
            bad += 1
        else:
            cover = float(ni_s.iloc[-1] / div_s.iloc[-1])
            if cover < 1:
                details.append(f"🔴 Dividende non couvert par le résultat "
                               f"(couverture {cover:.2f}x)")
                bad += 1
            elif cover < 1.5:
                details.append(f"⚠️ Couverture du dividende faible : {cover:.2f}x")
                warn += 1
            else:
                details.append(f"✅ Dividende couvert par le résultat "
                               f"({cover:.2f}x)")
    elif not qh["Dividendes (M€)"].dropna().size:
        details.append("ℹ️ Pas de dividende versé sur la période (neutre "
                       "pour ce verdict)")
    divs = get_events(ticker).get("dividends") or []
    if divs:
        s = pd.Series({pd.Timestamp(d): a for d, a in divs}).sort_index()
        today = pd.Timestamp.now().normalize()
        annual = s.groupby(s.index.year).sum()
        done = annual[annual.index < today.year]
        peak = float(done.tail(3).max()) if len(done) else 0.0
        if peak > 0 and not s.empty:
            last_date = s.index[-1]
            win = s[s.index > last_date - pd.Timedelta(days=365)]
            if float(win.sum()) > 1.25 * peak and len(win) > 1:
                win = win.iloc[1:]
            ttm = float(win.sum())
            if ttm < peak * 0.8:
                details.append(f"🔴 Dividende sur 12 mois : {ttm:.2f} "
                               f"vs pic annuel {peak:.2f} — coupé de "
                               f"{(1 - ttm / peak) * 100:.0f} %")
                bad += 1
    rev = get_eps_revisions(ticker)
    rev_labels = {"0y": "exercice en cours", "+1y": "exercice suivant"}
    rev_bad = rev_warn = False
    for period in ("0y", "+1y"):
        d = rev.get(period)
        if not d:
            continue
        cur, old = d["current"], d["90d"]
        chg = cur / old - 1 if old else 0.0
        desc = (f"Estimations EPS ({rev_labels[period]}) : {cur:.2f} "
                f"vs {old:.2f} il y a 90 j")
        if chg <= -0.05:
            details.append(f"🔴 {desc} — révisions baissières")
            rev_bad = True
        elif chg <= -0.02:
            details.append(f"⚠️ {desc} — révisions en léger recul")
            rev_warn = True
        elif chg >= 0.02:
            details.append(f"✅ {desc} — révisions en hausse")
        else:
            details.append(f"✅ {desc} — révisions stables")
    if rev_bad:
        bad += 1
    elif rev_warn:
        warn += 1
    elif not rev:
        details.append("ℹ️ Révisions de consensus indisponibles (couverture "
                       "analystes insuffisante)")
    if not (bad or warn):
        verdict = ("🟢 Pas de signal d'érosion — décote vraisemblablement "
                   "passagère (à recouper avec la concurrence et la "
                   "gestion)")
    elif bad >= 2:
        verdict = ("🔴 Érosion probable : plusieurs signaux de dégradation "
                   "— décote possiblement justifiée")
    elif bad == 1:
        verdict = ("🟠 Vigilance : un signal de dégradation caractérisé — "
                   "à surveiller avant d'acheter")
    else:
        verdict = "🟠 Vigilance : signaux faibles mais présents"
    return ("rouge" if bad >= 2 else
            "orange" if (bad or warn) else "vert"), verdict, details


def channel_figure(df: pd.DataFrame, ticker: str, summary: dict,
                   height: int = 560) -> go.Figure:
    name = display_name(ticker)
    zone = current_zone(summary["zscore"])
    label = ZONE_LABELS[zone]
    color = zone_color(zone)
    compact = height < 340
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

    trend_val = summary["annual_trend_pct"]
    trend_arrow = "↗" if (trend_val or 0) >= 0 else "↘"
    fig.update_layout(
        title=None,
        title_font_color="#1a1a2e",
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        yaxis=dict(type="log",
                   title="Cours (log)" if not compact else None),
        height=height,
        margin=dict(l=10 if compact else 20, r=10 if compact else 20,
                    t=10, b=16 if compact else 64),
        legend=(dict(orientation="h", yanchor="top", y=-0.06,
                     font=dict(size=11), tracegroupgap=4)
                if not compact else None),
        showlegend=not compact,
        hovermode="x unified",
    )
    return fig


def coherence_gap(trend_pct: float | None, info: dict,
                  statements: dict) -> float | None:
    """Écart (croissance EPS + rendement) − tendance prix, en points."""
    eps = earnings_growth_median(statements)
    if trend_pct is None or eps is None:
        return None
    div_yield = dividend_yield_fraction(info)
    return eps + (div_yield or 0.0) - trend_pct / 100.0


def coherence_filter(trend_pct: float | None, info: dict,
                     statements: dict, threshold: float = -0.02) -> bool:
    """Vrai lorsque la croissance suit la tendance prix (écart ≥ seuil)."""
    gap = coherence_gap(trend_pct, info, statements)
    return gap is not None and gap >= threshold


COHERENCE_OPTIONS = ["—", "≥ −2 pts", "≥ −5 pts", "≥ −10 pts"]
COHERENCE_THRESHOLDS = {"≥ −2 pts": -0.02, "≥ −5 pts": -0.05,
                        "≥ −10 pts": -0.10}
OPPORTUNITY_OPTIONS = ["—", "≥ 1", "≥ 2", "≥ 3", "≥ 3,5", "≥ 4"]
OPPORTUNITY_THRESHOLDS = {"≥ 1": 1.0, "≥ 2": 2.0, "≥ 3": 3.0,
                          "≥ 3,5": 3.5, "≥ 4": 4.0}
CONSENSUS_OPTIONS = list(REC_FR.values()) + ["Sans avis"]
TRAP_EMOJI = {"vert": "🟢", "gris": "⚪", "orange": "🟠", "rouge": "🔴"}
TRAP_LABELS = {"vert": "🟢 Aucun signal", "gris": "⚪ Indéterminé",
               "orange": "🟠 À surveiller", "rouge": "🔴 Alerte"}
TRAP_OPTIONS = list(TRAP_LABELS.values())
TRAP_COLORS = {"🟢": "#2ecc71", "⚪": "#888888", "🟠": "#f39c12",
               "🔴": "#e74c3c"}
REVISIONS_OPTIONS = ["—", "≥ +2 %", "≥ 0 %", "> −5 %"]
TREND_OPTIONS = ["—"] + [str(i) for i in range(2, 31, 2)]


def coherence_render(trend_pct: float | None, info: dict,
                     statements: dict) -> bool:
    """Verdict sur une ligne + 3 chiffres en colonnes compactes
    (tendance, fondamentaux, écart) : hauteur d'un paragraphe."""
    gap = coherence_gap(trend_pct, info, statements)
    if gap is None:
        return False
    eps = earnings_growth_median(statements)
    div_yield = dividend_yield_fraction(info)
    fund = eps + (div_yield or 0.0)
    gap_pts = round(gap * 100)
    if gap >= -0.02:
        emoji, label, color = ("✅", "tendance adossée aux bénéfices",
                               "green")
    elif gap >= -0.10:
        emoji, label, color = ("🟠", "croissance modérément inférieure "
                               "à la tendance", "orange")
    else:
        emoji, label, color = ("🔴", "décote suspecte : croissance "
                               "nettement inférieure", "red")
    arrow = "↗" if trend_pct >= 0 else "↘"
    st.markdown(f"⚖️ **Bénéfices vs cours** → :{color}[{emoji} {label}]")
    detail = f" (EPS {eps * 100:+.1f}"
    if div_yield:
        detail += f" · rend. {div_yield * 100:.1f}"
    detail += ")"
    ecolor = "#c0392b" if gap_pts < 0 else "#1e7e34"
    if gap_pts < 0:
        ecart = f"~{abs(gap_pts)} pts/an au-delà des fondamentaux"
    else:
        ecart = "dans les fondamentaux, multiple stable"
    st.markdown(
        chip_html("Tendance prix", f"{arrow} {trend_pct:+.1f} %/an", "#1a1a2e")
        + chip_html("Fondamentaux", f"{fund * 100:+.1f} %/an{detail}",
                    "#1a1a2e")
        + chip_html("Écart", ecart, ecolor), unsafe_allow_html=True)
    return True


def text_synthesis(ticker: str, info: dict, summary: dict, score: int,
                   max_score: int, failed: list[str]) -> str:
    """Synthèse structurée : points forts, vigilance, tendance, résumé."""
    z = summary["zscore"]
    trend = summary.get("annual_trend_pct")
    statements = get_statements(ticker)
    eps_g = earnings_growth_median(statements)
    div_y = dividend_yield_fraction(info)
    gap = coherence_gap(trend, info, statements)
    good: list[str] = []
    warn: list[str] = []
    ratio = score / max_score if max_score else 0
    if ratio >= 0.7:
        good.append(f"Qualité solide : {score}/{max_score} critères de "
                    "qualité respectés.")
    elif ratio <= 0.4:
        warn.append(f"Qualité fragile : seulement {score}/{max_score} "
                    "critères respectés.")
    if failed:
        warn.append("Critères non respectés : " + " · ".join(failed) + ".")
    if eps_g is not None and eps_g >= 0.03:
        good.append(f"Bénéfices en croissance (+{eps_g * 100:.1f} %/an en "
                    "médiane).")
    elif eps_g is not None and eps_g < -0.02:
        warn.append(f"Bénéfices en recul ({eps_g * 100:+.1f} %/an).")
    rev_g = info.get("revenueGrowth")
    if rev_g is not None and rev_g >= 0.03:
        good.append(f"Activité en croissance (CA {rev_g * 100:+.0f} % sur "
                    "le dernier exercice).")
    op = info.get("operatingMargins")
    if op is not None and op >= 0.08:
        good.append(f"Marges confortables (marge opérationnelle "
                    f"{op * 100:.1f} %).")
    roe = info.get("returnOnEquity")
    if roe is not None and roe >= 0.12:
        good.append(f"Bonne rentabilité (ROE {roe * 100:.1f} %).")
    dte = info.get("debtToEquity")
    if dte is not None and dte <= 50:
        good.append(f"Bilan solide (dette limitée à {dte:.0f} % des fonds "
                    "propres).")
    elif dte is not None and dte > 150:
        warn.append(f"Dette élevée ({dte:.0f} % des fonds propres).")
    fwd, trail = info.get("forwardPE"), info.get("trailingPE")
    if fwd and trail and fwd > trail * 1.05:
        warn.append("Les bénéfices attendus sont en baisse (P/E "
                    "prévisionnel au-dessus du P/E passé).")
    divs = get_events(ticker).get("dividends") or []
    if divs:
        s = pd.Series({pd.Timestamp(d): a for d, a in divs}).sort_index()
        annual = s.groupby(s.index.year).sum()
        full_years = annual.iloc[:-1] if len(annual) > 1 else annual
        streak = 0
        for i in range(len(full_years) - 1, 0, -1):
            if full_years.iloc[i] > full_years.iloc[i - 1]:
                streak += 1
            else:
                break
        if streak >= 2:
            good.append(f"Dividende en hausse depuis {streak} ans.")
    qh = quality_history(ticker)
    fq = fcf_quality(qh, info)
    if fq["coverage"] is not None:
        if fq["coverage"] >= 1.5:
            good.append(f"Dividende largement couvert ({fq['coverage']:.1f}x "
                        "par le FCF).")
        elif fq["coverage"] >= 1:
            warn.append(f"Dividende juste couvert ({fq['coverage']:.1f}x par "
                        "le FCF) : peu de marge de manœuvre.")
        else:
            warn.append(f"Dividende NON couvert par le FCF "
                        f"({fq['coverage']:.1f}x).")
    payout = info.get("payoutRatio")
    if payout is not None and payout > 0.8:
        warn.append(f"Taux de distribution élevé ({payout * 100:.0f} %) : "
                    "les prochaines hausses de dividende seront limitées.")
    price = info.get("currentPrice") or info.get("regularMarketPrice")
    eps_b, eps_src = get_pe_history(ticker)
    full = get_prices(ticker, None)
    if eps_b is not None and not eps_b.empty and full is not None \
            and not full.empty:
        _, current_pe, median_pe, q1, q3 = pe_figure(full, eps_b)
        if current_pe > q3:
            warn.append(f"Valorisation haute : P/E {current_pe:.1f} au-"
                        f"dessus de sa zone habituelle (médiane "
                        f"{median_pe:.1f}).")
        elif current_pe <= median_pe:
            good.append(f"Valorisation contenue : P/E {current_pe:.1f} sous "
                        f"sa médiane historique ({median_pe:.1f}).")
    est = get_eps_revisions(ticker)
    revs = [d["current"] / d["90d"] - 1 for d in est.values()
            if d.get("90d") and d.get("current")]
    if revs and min(revs) <= -0.02:
        warn.append(f"Estimations des analystes en baisse sur 90 j "
                    f"({min(revs) * 100:+.1f} %).")
    vt_color, vt_verdict, _ = value_trap_risk(ticker, info)
    if vt_color in ("orange", "rouge"):
        warn.append(vt_verdict)
    tend: list[str] = []
    if trend is not None:
        fund = (eps_g or 0) + (div_y or 0)
        base = (f"**📈 Tendance** — le canal progresse de "
                f"{trend:+.1f} %/an")
        if eps_g is not None:
            base += (f" ; les fondamentaux (bénéfices {eps_g * 100:+.1f} "
                     f"+ dividende {(div_y or 0) * 100:.1f}) en expliquent "
                     f"{fund * 100:+.1f}")
        base += "."
        tend.append(base)
        if gap is not None:
            if gap >= -0.02:
                tend.append("Le cours suit les bénéfices : la tendance est "
                             "fondée sur les fondamentaux et peut continuer.")
            elif gap >= -0.10:
                tend.append(f"Le cours monte ~{abs(round(gap * 100))} pts/an "
                             "plus vite que les fondamentaux : une part de la "
                             "hausse vient du multiple, elle ne se "
                             "recomposera pas.")
            else:
                tend.append("Le marché valorisait plus de croissance que "
                             "l'entreprise n'en délivre : tendance à prendre "
                             "avec prudence.")
    elif z > 0:
        tend.append("**📈 Tendance** — le cours est au-dessus de sa "
                     "tendance historique.")
    target = info.get("targetMeanPrice")
    nana = info.get("numberOfAnalystOpinions")
    if z <= -1 and ratio >= 0.7:
        resume = ("**🧭 En résumé** — valeur de qualité en décote notable "
                  "sous sa tendance : configuration favorable à étudier "
                  "sérieusement.")
    elif z > 0 and gap is not None and gap < -0.02:
        resume = ("**🧭 En résumé** — belle entreprise, mais le prix paie "
                  "déjà plus que la croissance : la performance passée ne se "
                  "reproduira pas telle quelle, patienter.")
    elif z > 0:
        resume = ("**🧭 En résumé** — le cours paie déjà plus que sa "
                  "tendance historique : pas de marge de sécurité, "
                  "patienter.")
    elif gap is not None and gap < -0.10:
        resume = ("**🧭 En résumé** — décote séduisante en apparence, mais "
                  "le marché la justifie peut-être : vérifier les signaux "
                  "d'érosion avant d'acheter.")
    elif ratio >= 0.7:
        resume = ("**🧭 En résumé** — entreprise de qualité à un prix proche "
                  "de sa valeur : le rendement futur devrait ressembler à la "
                  "croissance des bénéfices plus le dividende.")
    else:
        resume = ("**🧭 En résumé** — profil à surveiller : la décote existe "
                  "mais la qualité ne suit pas encore.")
    if target and price:
        tend.append(f"**🎯 Consensus analystes** — {nana or 0} avis, "
                    f"objectif moyen {target:.2f} € "
                    f"({(target / price - 1) * 100:+.0f} % vs cours).")
    return {"good": good, "warn": warn, "tendance": tend, "resume": resume}


def channel_caption(summary: dict, years_label: str, compact: bool = False) -> str:
    zone = current_zone(summary["zscore"])
    color = zone_color(zone)
    return (f"Canal {years_label} · "
            f"<span style='color:{color};font-weight:600'>{ZONE_LABELS[zone]}</span> · "
            f"z-score {summary['zscore']:+.2f}")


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


def chip_html(label: str, value: str, color: str, title: str = "") -> str:
    tip = f' title="{title}"' if title else ""
    return (f"<span{tip} style='display:inline-block;border:1px solid #d8d8e0;"
            f"border-radius:6px;padding:3px 10px;background:#fafbff;margin:0 6px 4px 0'>"
            f"<span style='font-size:0.78rem;color:#5a5a6a'>{label} </span>"
            f"<b style='font-size:0.95rem;color:{color}'>{value}</b></span>")


def data_chips(ticker: str, info: dict) -> str:
    """Chips pédagogiques en tête de fiche : PEG, P/E forward, échéance de
    résultats, surprises, rachats/dilution (absente = pas de chip)."""
    chips = []
    peg = peg_value(info)
    if peg is not None:
        color = "#2ecc71" if peg < 1 else ("#f39c12" if peg > 2 else "#1a1a2e")
        chips.append(chip_html(
            "PEG", f"{peg:.1f}".replace(".", ","), color,
            "PEG = P/E ÷ croissance des bénéfices : combien paie-t-on chaque "
            "point de croissance ? < 1 : croissance pas chère · 1-2 : "
            "raisonnable · > 2 : chère. Calcul Yahoo, à recouper."))
    trail, fwd = info.get("trailingPE"), info.get("forwardPE")
    if fwd and trail:
        color = ("#2ecc71" if fwd < trail * 0.95
                 else "#e74c3c" if fwd > trail * 1.05 else "#1a1a2e")
        chips.append(chip_html(
            "P/E forward", f"{fwd:.0f}x vs {trail:.0f}x", color,
            "P/E sur les bénéfices attendus (forward) vs bénéfices du dernier "
            "exercice (trailing). Plus bas = le marché attend des bénéfices en "
            "hausse : la décote peut se résorber d'elle-même."))
    rec = earnings_recap(ticker)
    if rec["days"] is not None:
        chips.append(chip_html(
            "📅 Résultats", f"dans {rec['days']} j",
            "#f39c12" if rec["days"] <= 30 else "#888888",
            "Prochaine annonce des résultats : les cours réagissent souvent "
            "fortement. Acheter une décote juste avant = accepter ce risque."))
    if rec["beaten"] + rec["missed"]:
        total = rec["beaten"] + rec["missed"]
        rate = rec["beaten"] / total
        color = ("#2ecc71" if rate >= 0.75
                 else "#e74c3c" if rate < 0.4 else "#1a1a2e")
        chips.append(chip_html(
            "Résultats battus", f"{rec['beaten']}/{total}", color,
            "Derniers trimestres publiés : fois où le bénéfice a dépassé "
            "l'estimation des analystes. Battre souvent = exécution fiable ; "
            "manquer souvent = méfiance justifiée."))
    pct = shares_annual_pct(ticker)
    if pct is not None:
        label = "rachats" if pct < -0.001 else ("dilution" if pct > 0.001 else "stable")
        color = ("#2ecc71" if pct <= -0.01
                 else "#e74c3c" if pct >= 0.02 else "#1a1a2e")
        chips.append(chip_html(
            "Actions", f"{pct * 100:+.1f} %/an ({label})", color,
            "Variation annuelle du nombre d'actions sur ~3 ans. En baisse : "
            "l'entreprise rachète ses titres (chaque action détient plus "
            "d'entreprise, l'EPS monte plus vite). En hausse : dilution."))
    return "".join(chips)


def metric_row(info: dict, summary: dict, df: pd.DataFrame,
               score: tuple | None = None) -> str | None:
    zone = current_zone(summary["zscore"])
    zcolor = zone_color(zone)

    def fmt(value, pct=False, digits=2):
        if value is None:
            return "—"
        return f"{value * 100:.1f} %" if pct else f"{value:.{digits}f}"

    cols = st.columns(10)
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
    if score:
        s, max_s = score
        colored_metric(cols[1], "Score qualité", f"{s}/{max_s}",
                       score_color(s, max_s))
    else:
        colored_metric(cols[1], "Score qualité", "—", "#555555")
    trend = summary.get("annual_trend_pct")
    colored_metric(cols[2], "Tendance /an",
                   f"{trend:+.1f} %" if trend is not None else "—",
                   rule_color(trend, "tendance"))
    colored_metric(cols[3], "Bêta", fmt(info.get("beta")),
                   rule_color(info.get("beta"), "beta", higher_better=False))
    colored_metric(cols[4], "P/E",
                   fmt(info.get("trailingPE"), digits=1), zcolor)
    dy = dividend_yield_fraction(info)
    colored_metric(cols[5], "Rendement",
                   fmt(dy, pct=True) if dy else "—",
                   rule_color(dy * 100 if dy else None, "rendement"))
    colored_metric(cols[6], "Dette / FP", fmt(info.get("debtToEquity"), digits=0),
                   rule_color(info.get("debtToEquity"), "dette", higher_better=False))
    margin = info.get("operatingMargins")
    roe = info.get("returnOnEquity")
    colored_metric(cols[7], "Marge op.", fmt(margin, pct=True),
                   rule_color(margin * 100 if margin is not None else None, "marge_op"))
    colored_metric(cols[8], "ROE", fmt(roe, pct=True),
                   rule_color(roe * 100 if roe is not None else None, "roe"))
    colored_metric(cols[9], "Z-score canal", f"{summary['zscore']:+.2f}", zcolor)
    avg_yield = dividend_yield_5y_fraction(info)
    if dy is not None and avg_yield:
        diff = dy * 100 - avg_yield
        diff_color = "#2ecc71" if diff >= 0 else "#e74c3c"
        return (f"<span style='font-size:0.85rem'>Rendement vs moyenne 5 ans : "
                f"<span style='color:{diff_color};font-weight:600'>"
                f"{diff:+.1f} pts</span> ({dy * 100:.1f} % vs {avg_yield:.1f} %)"
                f"</span>")
    return None



def _fmt_amount(value, currency: str = " €") -> str:
    if value is None or pd.isna(value):
        return "—"
    for div, unit in ((1e9, " Md"), (1e6, " M"), (1e3, " k")):
        if abs(value) >= div:
            return f"{value / div:,.1f}".replace(",", " ") + unit + currency
    return f"{value:,.0f}".replace(",", " ") + currency


def _fmt_ratio(value, pct: bool = False, digits: int = 1) -> str:
    if value is None or pd.isna(value):
        return "—"
    return f"{value * 100:.{digits}f} %" if pct else f"{value:.{digits}f}"


def score_color(score: int, max_score: int) -> str:
    """Couleur du score : vert ≥ 70 %, rouge ≤ 40 %, jaune entre les deux."""
    ratio = score / max_score if max_score else None
    colors = load_settings()["colors_rules"]
    if ratio is None:
        return "#555555"
    return (colors["good"] if ratio >= 0.7
            else colors["bad"] if ratio <= 0.4 else colors["mid"])


def summary_text(ticker: str, info: dict) -> str:
    """Description d'activité en français, retentée et cachée si besoin."""
    text = info.get("longBusinessSummary") or ""
    if not text:
        return "_Description de l'activité indisponible pour cette valeur._"
    cached = diskcache.load(f"summary_fr_{ticker}", 720)
    if cached is not None:
        return cached
    translated = fundamentals.to_french(text)
    if translated:
        diskcache.save(f"summary_fr_{ticker}", translated)
        return translated
    return (text + "\n\n_(traduction en français indisponible : la "
            "connexion au service de traduction a échoué)_")


def business_section(ticker: str, info: dict) -> None:
    """Fiche « métier » : identité, cartes d'indicateurs, dividende, description."""
    bits = []
    if info.get("sector"):
        bits.append(f"**Secteur** : {info['sector']}")
    if info.get("industry"):
        bits.append(f"**Industrie** : {info['industry']}")
    if info.get("country"):
        bits.append(f"**Pays** : {info['country']}")
    if info.get("website"):
        bits.append(f"[Site web]({info['website']})")
    if bits:
        st.markdown(" · ".join(bits))
    green, red, dark = "#1e7e34", "#c0392b", "#1a1a2e"

    def group(col, label: str, cards: list[tuple[str, str, str]]) -> None:
        cells = "".join(
            f"<div style='padding:5px 2px'>"
            f"<div style='font-size:0.78rem;color:#5a5a6a;line-height:1.25'>"
            f"{name}</div>"
            f"<div style='font-size:1.06rem;font-weight:700;color:{color}'>"
            f"{value}</div></div>"
            for name, value, color in cards)
        head = ("<div style='background:#12657f;color:#ffffff;"
                "font-size:0.92rem;font-weight:700;padding:5px 12px'>"
                + label + "</div>")
        html = ("<div style='border:1px solid #e3e3ec;border-radius:10px;"
                "overflow:hidden;background:#fafbff;height:100%'>" + head +
                "<div style='padding:6px 12px;display:grid;"
                "grid-template-columns:1fr 1fr;column-gap:10px;row-gap:0'>"
                + cells + "</div></div>")
        col.markdown(html, unsafe_allow_html=True)

    if info.get("fullTimeEmployees"):
        st.markdown(f"**Effectif** : "
                    f"{info['fullTimeEmployees']:,}".replace(",", " ")
                    + " salariés")
    gcol = st.columns(4)
    group(gcol[0], "Taille & activité", [
        ("Capitalisation", _fmt_amount(info.get("marketCap")), dark),
        ("Chiffre d'affaires", _fmt_amount(info.get("totalRevenue")), dark),
        ("Flux de trésorerie libre", _fmt_amount(info.get("freeCashflow")),
         dark),
        ("P/B (cours / actif net)",
         _fmt_ratio(info.get("priceToBook")) or "—", dark),
    ])

    def growth_color(v: float | None) -> str:
        if v is None:
            return dark
        return green if v >= 0.05 else (red if v <= -0.05 else dark)

    op, roe = info.get("operatingMargins"), info.get("returnOnEquity")
    group(gcol[2], "Rentabilité & croissance", [
        ("Marge opérationnelle", _fmt_ratio(op, pct=True),
         green if (op or 0) >= 0.08
         else (red if (op is not None and op < 0.04) else dark)),
        ("ROE", _fmt_ratio(roe, pct=True),
         green if (roe or 0) >= 0.12
         else (red if (roe is not None and roe < 0.08) else dark)),
        ("Croissance du CA", _fmt_ratio(info.get("revenueGrowth"), pct=True),
         growth_color(info.get("revenueGrowth"))),
        ("Croissance des bénéfices",
         _fmt_ratio(info.get("earningsGrowth"), pct=True),
         growth_color(info.get("earningsGrowth"))),
    ])
    trail, fwd = info.get("trailingPE"), info.get("forwardPE")
    div_y = dividend_yield_fraction(info)
    payout = info.get("payoutRatio")
    avg_yield = dividend_yield_5y_fraction(info)
    group(gcol[1], "Valorisation & dividende", [
        ("P/E", _fmt_ratio(trail) if trail else "—", dark),
        ("P/E prévisionnel", _fmt_ratio(fwd) if fwd else "—", dark),
        ("Rendement du dividende", _fmt_ratio(div_y, pct=True) or "—",
         green if (div_y or 0) >= 0.03 else dark),
        ("Taux de distribution",
         _fmt_ratio(payout, pct=True) if payout is not None else "—",
         green if (payout is not None and payout <= 0.6)
         else (red if (payout is not None and payout > 1) else dark)),
    ])
    dte, cur = info.get("debtToEquity"), info.get("currentRatio")
    group(gcol[3], "Bilan & liquidité", [
        ("Dette / fonds propres",
         f"{dte:.0f} %" if dte is not None else "—",
         green if (dte is not None and dte <= 50)
         else (red if (dte or 0) > 150 else dark)),
        ("Trésorerie", _fmt_amount(info.get("totalCash")), dark),
        ("Dette totale", _fmt_amount(info.get("totalDebt")), dark),
        ("Liquidité courante",
         _fmt_ratio(cur, digits=2) if cur is not None else "—",
         green if (cur or 0) >= 1.5
         else (red if (cur is not None and cur < 1) else dark)),
    ])
    bits = []
    if info.get("dividendRate"):
        bits.append(f"**Dividende annuel courant** : "
                    f"{info['dividendRate']:.2f} €")
    if avg_yield:
        bits.append(f"rendement moyen 5 ans : {avg_yield * 100:.1f} %")
    price = info.get("currentPrice") or info.get("regularMarketPrice")
    low, high = info.get("fiftyTwoWeekLow"), info.get("fiftyTwoWeekHigh")
    if price and low and high:
        bits.append(f"fourchette 52 semaines : {low:.2f} – {high:.2f} € "
                    f"(cours {price:.2f} €)")
    if bits:
        st.markdown("<div style='margin-top:10px'>" + " · ".join(bits)
                    + "</div>", unsafe_allow_html=True)
    st.markdown("---")
    st.markdown(summary_text(ticker, info))


def discount_red_flags(info: dict) -> list[str]:
    """Signaux de dégradation présents dans les données, pour lire une décote."""
    flags = []
    payout = info.get("payoutRatio")
    if payout is not None and payout > 1:
        flags.append(f"taux de distribution {payout * 100:.0f} % > 100 % : "
                     "dividende non couvert par les bénéfices")
    rev = info.get("revenueGrowth")
    if rev is not None and rev < -0.05:
        flags.append(f"chiffre d'affaires en recul ({rev * 100:+.0f} % sur l'exercice)")
    earn = info.get("earningsGrowth")
    if earn is not None and earn < -0.10:
        flags.append(f"bénéfices en forte baisse ({earn * 100:+.0f} %)")
    fwd, trail = info.get("forwardPE"), info.get("trailingPE")
    if fwd and trail and fwd > trail * 1.05:
        flags.append(f"P/E forward ({fwd:.1f}) > trailing ({trail:.1f}) : "
                     "dégradation des bénéfices attendue")
    dte = info.get("debtToEquity")
    if dte is not None and dte > 150:
        flags.append(f"dette/fonds propres élevée ({dte:.0f} %)")
    low = info.get("fiftyTwoWeekLow")
    price = info.get("currentPrice") or info.get("regularMarketPrice")
    if price and low and price <= low * 1.05:
        flags.append("cours collé au plus bas de l'année (≤ +5 % du plus bas 52s)")
    if not flags:
        flags.append("aucun signal de dégradation dans les données Yahoo : "
                     "piste d'une surréaction du marché, à confirmer manuellement.")
    return flags


def discount_entry(df: pd.DataFrame, extreme_sigma: float) -> tuple | None:
    """Entrée dans la zone extrême : (date, baisse depuis le sommet précédent)."""
    if df is None or df.empty or "zscore" not in df:
        return None
    below = df.index[df["zscore"] <= -extreme_sigma]
    if below.empty:
        return None
    above = df.index[df["zscore"] > -extreme_sigma]
    entry_pos = 0 if above.empty else df.index.get_loc(above[-1]) + 1
    if entry_pos >= len(df):
        return None
    entry_date = df["date"].iloc[entry_pos]
    window = df["close"].iloc[max(0, entry_pos - 130):entry_pos + 1]
    peak = float(window.max())
    drop = (float(df["close"].iloc[-1]) / peak - 1) * 100
    return entry_date, drop


def view_analysis(focus_ticker: str | None = None) -> None:
    lists = load_lists()
    list_filter = st.sidebar.selectbox("Restreindre à une liste",
                                       ["Toutes les valeurs"] + list(lists))
    tickers = sorted(all_ticker_names())
    if list_filter != "Toutes les valeurs":
        allowed = set(lists[list_filter])
        tickers = [t for t in tickers if t in allowed]
    if not tickers:
        st.sidebar.warning(f"Aucune valeur dans « {list_filter} ».")
        return
    labels = [f"{t} — {display_name(t)}" for t in tickers]
    index = tickers.index(focus_ticker) if focus_ticker in tickers else 0
    choice = st.sidebar.selectbox("Valeur analysée", labels, index=index)
    ticker = choice.split(" — ")[0]

    with st.spinner(f"Chargement de {display_name(ticker)}..."):
        df = get_channel(ticker, st.session_state.get("years"))
    if df is None or df.empty:
        st.error(f"Données insuffisantes pour {display_name(ticker)} ({ticker}) "
                 f"sur la fenêtre choisie (valeur cotée plus récemment ?).")
        return
    summary = channel_summary(df)
    info = get_info(ticker)
    score, max_score, failed = get_score(ticker, info, summary["zscore"])

    head_logo, head_title, head_star = st.columns([1, 20, 2])
    with head_logo:
        company_logo(ticker, 44)
    with head_title:
        profile = growth_class(info, get_statements(ticker))
        badge = f" · {profile[1]}" if profile else ""
        st.subheader(f"{display_name(ticker)} ({ticker}){badge}")
    with head_star:
        list_star_controls(ticker)
    yield_note = metric_row(info, summary, df, score=(score, max_score))
    price = info.get("currentPrice") or info.get("regularMarketPrice")
    if price is None and not df.empty:
        price = float(df["close"].iloc[-1])
    consensus = consensus_caption(info, price)
    summary_line = " · ".join(part for part in (yield_note, consensus) if part)
    if summary_line:
        st.markdown(summary_line, unsafe_allow_html=True)
    chips = data_chips(ticker, info)
    if chips:
        st.markdown(chips, unsafe_allow_html=True)
    st.markdown(opportunity_banner(ticker, info, summary, score, max_score),
                unsafe_allow_html=True)
    st.plotly_chart(channel_figure(df, ticker, summary, height=560),
                    use_container_width=True, height=560, theme=None)
    if not coherence_render(summary["annual_trend_pct"], info,
                            get_statements(ticker)):
        st.caption("⚖️ Bénéfices vs cours : croissance des bénéfices "
                   "indisponible pour cette valeur (états financiers Yahoo "
                   "insuffisants).")
    st.caption("Données Yahoo Finance, à recouper avant toute décision.")
    with st.expander(f"🎯 Détail du score qualité ({score}/{max_score})"):
        if failed:
            st.markdown("Critères **non** respectés : " + " · ".join(f"_{f}_" for f in failed))
        else:
            st.markdown("Tous les critères sont respectés ✅")
        st.caption("Seuls les critères évaluables comptent (données absentes = "
                   "ignoré). Bêta ≤ 0,9 · dette/FP ≤ 120 % · marge op. ≥ 8 % "
                   "et ROE ≥ 8 % (médiane des exercices disponibles, pas le "
                   "seul dernier bilan) · rendement ≥ 3 % · rendement ≥ "
                   "moyenne 5 ans · dividende couvert par le FCF · dividende "
                   "stable ou croissant sur 5 ans · z-score ≤ 0.")
    with st.expander("🪤 Piège à valeur ? Qualité dans le temps"):
        vt_color, vt_verdict, vt_details = value_trap_risk(ticker, info)
        vt_hex = {"vert": "#2ecc71", "orange": "#f39c12",
                  "rouge": "#e74c3c", "gris": "#888888"}[vt_color]
        st.markdown(f"<div style='font-weight:700;font-size:1.02rem;"
                    f"line-height:1.5;padding:2px 0 10px;color:{vt_hex}'>"
                    f"{vt_verdict}</div>", unsafe_allow_html=True)
        qh = quality_history(ticker)
        fq = fcf_quality(qh, info)

        def chip(label: str, value: str, color: str) -> str:
            return (f"<span style='display:inline-block;border:1px solid "
                    f"#d8d8e0;border-radius:6px;padding:3px 10px;"
                    f"background:#fafbff;margin:0 6px 4px 0'>"
                    f"<span style='font-size:0.78rem;color:#5a5a6a'>{label} "
                    f"</span><b style='font-size:0.95rem;color:{color}'>"
                    f"{value}</b></span>")
        rev = get_eps_revisions(ticker)
        revs = [d["current"] / d["90d"] - 1 for d in rev.values()
                if d.get("90d") and d.get("current")]
        if revs:
            worst = min(revs)
            rev_val = f"{worst * 100:+.1f} %"
            rev_color = ("#e74c3c" if worst <= -0.05
                         else "#f39c12" if worst <= -0.02 else "#2ecc71")
        else:
            rev_val, rev_color = "—", "#888888"
        st.markdown(
            chip("FCF / Résultat net",
                 f"{fq['fcf_ratio'] * 100:.0f} %"
                 if fq["fcf_ratio"] is not None else "—",
                 "#e74c3c" if (fq["fcf_ratio"] is not None
                               and fq["fcf_ratio"] < 0.5) else "#2ecc71")
            + chip("Couverture du dividende",
                   f"{fq['coverage']:.2f}x"
                   if fq["coverage"] is not None else "—",
                   "#e74c3c" if (fq["coverage"] is not None
                                 and fq["coverage"] < 1)
                   else "#f39c12" if (fq["coverage"] is not None
                                      and fq["coverage"] < 1.5)
                   else "#2ecc71")
            + chip("Révisions EPS 90 j", rev_val, rev_color)
            + chip("Payout (Yahoo)",
                   f"{info['payoutRatio'] * 100:.0f} %"
                   if info.get("payoutRatio") else "—", "#1a1a2e"),
            unsafe_allow_html=True)
        left, right = st.columns([1, 1.35])
        with left:
            if vt_details:
                st.markdown(
                    "<div style='font-size:0.85rem;line-height:1.55'>"
                    + "<br>".join(vt_details) + "</div>",
                    unsafe_allow_html=True)
            else:
                st.caption("Aucun critère évaluable pour cette valeur.")
        with right:
            if qh is None:
                st.caption("États financiers Yahoo insuffisants pour tracer "
                           "la qualité dans le temps.")
            else:
                st.plotly_chart(quality_figure(qh), use_container_width=True,
                                height=330, theme=None)
                st.caption(f"{qh.index[0]:%Y} → {qh.index[-1]:%Y} · Yahoo "
                           "fournit ~4-5 exercices annuels.")
    with st.expander("📊 Historiques financiers — dividende · BPA · "
                     "P/E · cash-flow"):
        green, orange, red, gray = "#1e7e34", "#b26a00", "#c0392b", "#5a5a6a"

        def cs(text: str, color: str) -> str:
            return (f"<span style='color:{color};font-weight:600'>"
                    f"{text}</span>")

        col_l, col_r = st.columns(2)
        with col_l:
            panel_title("💵 Dividende vs BPA (€ / action) — couverture")
            divs = get_events(ticker).get("dividends") or []
            eps_b, eps_src = get_pe_history(ticker)
            if not divs:
                st.caption("Pas de dividende sur les 5 dernières années.")
            else:
                s = pd.Series({pd.Timestamp(d): a for d, a in divs}
                              ).sort_index()
                annual = s.groupby(s.index.year).sum()
                years = sorted(set(annual.index.astype(int))
                               | (set(eps_b.index.year.astype(int))
                                  if eps_b is not None and not eps_b.empty
                                  else set()))
                div_by = {int(y): float(v) for y, v in annual.items()}
                eps_by = ({int(y.year): float(v)
                           for y, v in eps_b.items()}
                          if eps_b is not None and not eps_b.empty else {})
                fig = go.Figure()
                fig.add_trace(go.Bar(
                    x=[str(y) for y in years],
                    y=[div_by.get(y, 0) for y in years],
                    name="Dividende", marker_color="#7aa5d8",
                    hovertemplate="%{x} : %{y:.2f} €<extra></extra>"))
                if eps_by:
                    fig.add_trace(go.Bar(
                        x=[str(y) for y in years],
                        y=[eps_by.get(y, 0) for y in years],
                        name="BPA", marker_color="#2ecc71",
                        hovertemplate="%{x} : %{y:.2f} €<extra></extra>"))
                chart_layout(fig, ytitle="€ / action", barmode="group")
                st.plotly_chart(fig, use_container_width=True, height=220,
                                theme=None)
                ttm_val = dividend_ttm(s)
                full_years = annual.iloc[:-1] if len(annual) > 1 else annual
                caption = (f"Dernier versement {float(s.iloc[-1]):.2f} € le "
                           f"{s.index[-1]:%d/%m/%Y}"
                           + (f" · sur 12 mois {ttm_val:.2f} €"
                              if ttm_val > 0 else ""))
                if len(full_years) >= 2 and full_years.iloc[0] > 0:
                    cagr = ((full_years.iloc[-1] / full_years.iloc[0])
                            ** (1 / (len(full_years) - 1)) - 1)
                    ccol = green if cagr >= 0 else red
                    emoji = "📈" if cagr >= 0 else "📉"
                    caption += (" · " + cs(f"{emoji} tendance "
                                           f"{cagr * 100:+.0f} %/an", ccol))
                streak = 0
                for i in range(len(full_years) - 1, 0, -1):
                    if full_years.iloc[i] > full_years.iloc[i - 1]:
                        streak += 1
                    else:
                        break
                caption += f" · hausses consécutives : {streak} an(s)"
                if (eps_b is not None and not eps_b.empty
                        and ttm_val > 0 and eps_b.iloc[-1] > 0):
                    cover = float(eps_b.iloc[-1] / ttm_val)
                    if cover >= 2:
                        caption += (" · " + cs(f"✅ couvert {cover:.1f}x "
                                               "par le BPA", green))
                    elif cover >= 1:
                        caption += (" · " + cs(f"⚠️ juste couvert "
                                               f"{cover:.1f}x", orange))
                    else:
                        caption += (" · " + cs(f"🔴 non couvert "
                                               f"({cover:.1f}x)", red))
                panel_info(caption)
        with col_r:
            panel_title("📊 BPA réalisé (plein) et estimé (hachuré, €)")
            if eps_b is None or eps_b.empty:
                st.caption("Historique du BPA indisponible.")
            else:
                rev = get_eps_revisions(ticker)
                est0 = (rev.get("0y") or {}).get("current")
                est1 = (rev.get("+1y") or {}).get("current")
                last_year = int(eps_b.index[-1].year)
                rx, ry = list(eps_b.index.year.astype(str)), list(eps_b)
                ex, ey = [], []
                if est0 and last_year + 1 > last_year and float(est0) > 0:
                    ex.append(str(last_year + 1))
                    ey.append(float(est0))
                if est1 and float(est1) > 0:
                    ex.append(str(last_year + 2))
                    ey.append(float(est1))
                fig = go.Figure()
                fig.add_trace(go.Bar(
                    x=rx, y=ry, name="BPA réalisé", marker_color="#7aa5d8",
                    hovertemplate="%{x} : %{y:.2f} €<extra></extra>"))
                if ex:
                    fig.add_trace(go.Bar(
                        x=ex, y=ey, name="Estimation",
                        marker_color="rgba(122,165,216,0.55)",
                        marker_pattern_shape="/",
                        hovertemplate="%{x} (est.) : %{y:.2f} €<extra></extra>"))
                chart_layout(fig, ytitle="€ / action")
                st.plotly_chart(fig, use_container_width=True, height=220,
                                theme=None)
                bits = [f"BPA {eps_b.iloc[-1]:.2f} €",
                        f"médiane {eps_b.median():.2f} €"]
                cagr = _cagr_label(eps_b)
                if cagr:
                    bits.append(cs(f"{'📈' if cagr.startswith('+') else '📉'} "
                                   f"tendance {cagr}",
                                   green if cagr.startswith("+") else red))
                neg = eps_b[eps_b <= 0]
                if not neg.empty:
                    bits.append(cs(f"🔴 pertes : "
                                   f"{', '.join(str(y) for y in neg.index.year)}",
                                   red))
                src = ("~15 exercices (EODHD)" if eps_src == "EODHD"
                       else f"{eps_b.index.min():%Y}–{eps_b.index.max():%Y}"
                            " (Yahoo, ~4 exercices)")
                panel_info(" · ".join(bits) + f" · {src}.")
        st.divider()
        col_l, col_r = st.columns(2)
        with col_l:
            panel_title("📈 P/E — cours / BPA annuel")
            eps, eps_source = get_pe_history(ticker)
            if eps is None:
                st.caption("Historique de bénéfices insuffisant pour "
                           "reconstituer un P/E.")
            else:
                full = get_prices(ticker, None)
                if full is None or full.empty:
                    st.caption("Historique de cours indisponible.")
                else:
                    fig, current_pe, median_pe, q1, q3 = pe_figure(full, eps)
                    st.plotly_chart(fig, use_container_width=True,
                                    height=220, theme=None)
                    if current_pe <= median_pe:
                        status = cs("🙂 sous la médiane : plus bas "
                                    "qu'habituellement", green)
                    elif current_pe <= q3:
                        status = cs("😐 dans sa zone habituelle", gray)
                    elif current_pe <= q3 * 1.15:
                        status = cs("😕 au-dessus de sa zone habituelle",
                                    orange)
                    else:
                        status = cs("🔴 nettement au-dessus de sa zone "
                                    "habituelle", red)
                    panel_info(f"P/E actuel {current_pe:.1f} · médiane "
                               f"{median_pe:.1f} · "
                               + status
                               + (" · source EODHD" if eps_source == "EODHD"
                                  else " · Yahoo (~4 exercices)"))
        with col_r:
            panel_title("💹 Cash-flows (millions) — OCF · FCF · résultat net")
            stmt = get_statements(ticker)
            ocf = _stmt_series(stmt, "cashflow", "Operating Cash Flow")
            fcf = _stmt_series(stmt, "cashflow", "Free Cash Flow")
            ni = _stmt_series(stmt, "income_statement", "Net Income")
            if ocf.empty and fcf.empty:
                st.caption("Cash-flow indisponible (états financiers "
                           "Yahoo insuffisants).")
            else:
                fig = go.Figure()
                if not ocf.empty:
                    fig.add_trace(go.Bar(
                        x=ocf.index.year.astype(str), y=ocf / 1e6,
                        name="OCF", marker_color="#7aa5d8",
                        hovertemplate="%{x} : %{y:,.0f} M<extra></extra>"))
                if not fcf.empty:
                    fig.add_trace(go.Bar(
                        x=fcf.index.year.astype(str), y=fcf / 1e6,
                        name="FCF", marker_color="#2ecc71",
                        hovertemplate="%{x} : %{y:,.0f} M<extra></extra>"))
                if not ni.empty:
                    fig.add_trace(go.Bar(
                        x=ni.index.year.astype(str), y=ni / 1e6,
                        name="Résultat net", marker_color="#e9a23b",
                        hovertemplate="%{x} : %{y:,.0f} M<extra></extra>"))
                chart_layout(fig, ytitle="millions", barmode="group")
                st.plotly_chart(fig, use_container_width=True, height=220,
                                theme=None)
                sym = {"EUR": "€", "USD": "$", "GBP": "£"}.get(
                    (info.get("currency") or "").upper(), "")
                bits = []
                if not ocf.empty:
                    bits.append(f"OCF {ocf.iloc[-1] / 1e6:,.0f} M{sym}")
                if not fcf.empty:
                    bits.append(f"FCF {fcf.iloc[-1] / 1e6:,.0f} M{sym}")
                if not ni.empty:
                    bits.append(f"RN {ni.iloc[-1] / 1e6:,.0f} M{sym}")
                if not ocf.empty and ocf.iloc[0] > 0 and ocf.iloc[-1] > 0:
                    p = _cagr_label(ocf)
                    bits.append(cs(f"OCF {p}",
                                   green if p.startswith("+") else red))
                if not fcf.empty and fcf.iloc[0] > 0 and fcf.iloc[-1] > 0:
                    p = _cagr_label(fcf)
                    bits.append(cs(f"FCF {p}",
                                   green if p.startswith("+") else red))
                if not fcf.empty and not ni.empty and ni.iloc[-1] > 0:
                    if fcf.iloc[-1] >= ni.iloc[-1]:
                        bits.append(cs("✅ FCF ≥ résultat net", green))
                    elif fcf.iloc[-1] >= 0.7 * ni.iloc[-1]:
                        bits.append(cs("⚠️ FCF un peu sous le RN", orange))
                    else:
                        bits.append(cs("🔴 FCF << RN : bénéfices sans cash, "
                                       "vigilance", red))
                panel_info(" · ".join(bits))
    with st.expander("🏢 Entreprise & données clés"):
        business_section(ticker, info)
    with st.expander("📝 Synthèse de l'analyse — ce qui va, ce qui coince"):
        syn = text_synthesis(ticker, info, summary, score, max_score,
                             failed)

        def syn_card(col, label: str, items: list[str], header: str) -> None:
            bullets = "".join(
                f"<li style='margin-bottom:4px'>{item}</li>" for item in items)
            col.markdown(
                "<div style='border:1px solid #e3e3ec;border-radius:10px;"
                "overflow:hidden;background:#fafbff;height:100%'>"
                f"<div style='background:{header};color:#ffffff;"
                "font-size:0.92rem;font-weight:700;padding:5px 12px'>"
                + label + "</div><div style='padding:8px 12px;"
                "font-size:0.9rem;line-height:1.5'><ul style='margin:0;"
                "padding-left:16px'>" + (bullets or "<li>—</li>")
                + "</ul></div></div>", unsafe_allow_html=True)

        cols = st.columns(2)
        syn_card(cols[0], "✅ Ce qui va", syn["good"], "#1e7e34")
        syn_card(cols[1], "⚠️ Ce qui coince / à surveiller", syn["warn"],
                 "#b26a00")
        st.markdown("<div style='height:10px'></div>", unsafe_allow_html=True)
        st.markdown("\n".join(syn["tendance"]))
        st.markdown(syn["resume"])


def view_gallery() -> None:
    lists = load_lists()
    options = ["Toutes les valeurs"] + list(lists)
    favorites = [o for o in options[1:] if o in favorite_lists()]
    if favorites:
        default_idx = options.index(favorites[0])
    elif "Favoris" in options:
        default_idx = options.index("Favoris")
    elif len(options) > 1:
        default_idx = 1
    else:
        default_idx = 0

    years = st.session_state.get("years")
    with st.spinner("Calcul des zones de toutes les valeurs suivies..."):
        zm = zone_map(years)

    presets = load_settings().get("filter_presets", {}).get("galerie", {})

    def apply_opportunities() -> None:
        st.session_state["gal_zones"] = ["extreme_low", "strong_discount",
                                         "discount"]
        st.session_state["gal_trend"] = "—"
        st.session_state["gal_growth"] = []
        st.session_state["gal_score"] = 5
        st.session_state["gal_coherent"] = "≥ −5 pts"
        st.session_state["gal_preset_pick"] = "—"
        for field in COLUMN_FILTERS:
            st.session_state[f"galcol_{field}"] = (
                "(tous)" if field in CATEGORICAL_TABLE_COLS else "")

    hlist, hfav, hgear, hopp = st.columns([2.1, 2.2, 0.4, 1.3])
    with hlist:
        chosen = st.selectbox("Liste affichée", options, index=default_idx,
                              format_func=mark_favorite)
    with hopp:
        st.markdown("&nbsp;", unsafe_allow_html=True)
        st.button("🎯 Opportunités", use_container_width=True,
                  on_click=apply_opportunities,
                  help="Toutes les zones de décote + qualité ≥ 5 ★ + "
                       "bénéfices vs cours (≥ −5 pts) : la short-list à étudier.")
    with hfav:
        pick = st.selectbox("⭐ Favori (application immédiate)",
                            ["—"] + list(presets), key="gal_preset_pick",
                            on_change=apply_filter_preset, args=(presets,))
    with hgear:
        st.markdown("&nbsp;", unsafe_allow_html=True)

        def current_preset() -> dict:
            preset = {"gal_zones": st.session_state.get("gal_zones", []),
                      "gal_trend": st.session_state.get("gal_trend", "—"),
                      "gal_growth": st.session_state.get("gal_growth", []),
                      "gal_score": st.session_state.get("gal_score", 0),
                      "gal_coherent": st.session_state.get("gal_coherent", "—"),
                      "gal_opp": st.session_state.get("gal_opp", "—"),
                      "gal_consensus": st.session_state.get("gal_consensus", []),
                      "gal_piege": st.session_state.get("gal_piege", []),
                      "gal_revisions": st.session_state.get("gal_revisions", "—")}
            for field in COLUMN_FILTERS:
                key = f"galcol_{field}"
                default = "(tous)" if field in CATEGORICAL_TABLE_COLS else ""
                preset[key] = st.session_state.get(key, default)
            return preset

        def save_preset() -> None:
            name = (st.session_state.get("gal_preset_name") or "").strip()
            if not name:
                return
            settings = load_settings()
            galerie = settings.setdefault("filter_presets", {}).setdefault("galerie", {})
            existed = name in galerie
            galerie[name] = current_preset()
            save_settings(settings)
            st.session_state["gal_preset_pick"] = name
            st.session_state["gal_preset_name"] = ""
            st.toast(f"Favori « {name} » {'mis à jour' if existed else 'sauvegardé'}.")

        def update_preset(name: str) -> None:
            settings = load_settings()
            galerie = settings.setdefault("filter_presets", {}).setdefault("galerie", {})
            galerie[name] = current_preset()
            save_settings(settings)
            st.session_state["gal_preset_name"] = ""
            st.toast(f"Favori « {name} » mis à jour.")

        def delete_preset(name: str) -> None:
            settings = load_settings()
            del settings["filter_presets"]["galerie"][name]
            save_settings(settings)
            st.session_state["gal_preset_pick"] = "—"
            st.toast(f"Favori « {name} » supprimé.")

        def rename_preset(old: str, new: str) -> None:
            if not new:
                return
            settings = load_settings()
            galerie = settings["filter_presets"]["galerie"]
            if new == old:
                return
            if new in galerie:
                st.toast(f"« {new} » existe déjà : renommage annulé.")
                return
            galerie[new] = galerie.pop(old)
            save_settings(settings)
            st.session_state["gal_preset_pick"] = new
            st.session_state["gal_preset_name"] = ""
            st.toast(f"Favori « {old} » renommé en « {new} ».")

        with st.popover("⚙️", help="Gérer les favoris de filtres"):
            st.caption("💾 sauve les filtres actuels sous le nom saisi · "
                       "✏️ et 🗑️ agissent sur le favori sélectionné dans "
                       "« ⭐ Favori ».")
            st.text_input("Nom du favori", label_visibility="collapsed",
                          key="gal_preset_name",
                          placeholder=("Nouveau nom pour « %s »…" % pick)
                          if pick != "—" else "Nom du nouveau favori…")
            st.button("💾 Sauver les filtres actuels", use_container_width=True,
                      on_click=save_preset,
                      help="Zones + filtres principaux + filtres de colonnes.")
            if pick != "—":
                st.button(f"💾 Mettre à jour « {pick} »", use_container_width=True,
                          on_click=update_preset, args=(pick,),
                          help="Remplace les filtres du favori sélectionné par "
                               "ceux affichés actuellement.")
                cr, cd = st.columns(2)
                if cr.button("✏️ Renommer", use_container_width=True,
                             help=f"Renommer « {pick} » avec le nom saisi "
                                  "ci-dessus",
                             on_click=rename_preset,
                             args=(pick, st.session_state.get("gal_preset_name", ""))):
                    pass
                if cd.button("🗑️ Supprimer", use_container_width=True,
                             help=f"Effacer « {pick} »",
                             on_click=delete_preset, args=(pick,)):
                    pass
    if chosen == "Toutes les valeurs":
        tickers = sorted(all_ticker_names())
        if (load_settings().get("include_candidates")
                and load_extra_universe().get("tickers")):
            st.caption("Univers suivi **+ candidats PEA** (Euronext Paris "
                       "≥ 50 M€). Les candidats n'ont pas de zone ni de "
                       "tendance calculée : ils n'apparaissent que sans "
                       "filtre principal (opportunité, décote, qualité, "
                       "piège, révisions, consensus, tendance, bénéfices "
                       "vs cours).")
    else:
        tickers = list(lists[chosen])
    with st.expander("🔎 Filtres", expanded=False):
        f0, f0b = st.columns([6, 1])
        f0.caption("Texte « contient » ; numériques : >, >=, <, <=, = "
                   "(ex. « >15 »).")
        f0b.button("↺ Tout effacer", use_container_width=True,
                   on_click=clear_all_filters,
                   help="Remet tous les filtres (y compris les colonnes) "
                        "à zéro.")
        z1, c1, c2, c3, c4, c5 = st.columns(6)
        opp_level = z1.selectbox(
            "🎯 Opportunité min.", OPPORTUNITY_OPTIONS, key="gal_opp",
            **_wpx(240),
            help="Note « Opportunité 1-2 ans » (0-5) du bandeau de fiche : "
                 "synthèse des 5 critères ci-dessous. Les valeurs sans "
                 "décote ou sans canal sont écartées.")
        c1, c2, c3, c4, c5 = st.columns(5)
        min_score = c1.selectbox(
            "1️⃣ ⭐ Qualité min.", list(range(0, 10)),
            format_func=lambda v: "—" if v == 0 else f"≥ {v} ★", key="gal_score",
            **_wpx(240),
            help="Score qualité (critères respectés ÷ évaluables). Barème "
                 "opportunité : ≥ 80 % du max +1 · ≥ 60 % +0,5.")
        selected_zones = c2.multiselect(
            "2️⃣ Décote/Surcote (z-score)", list(ZONE_LABELS),
            format_func=lambda k: ZONE_LABELS[k], key="gal_zones",
            **_wpx(240),
            help="Position du cours dans le canal de régression, en "
                 "écarts-types : décote extrême (≤ −2σ), décote forte "
                 "(≤ −1σ), décote (< 0 σ), surcotes (> 0 σ). Barème "
                 "opportunité : ≤ −2σ +2 · ≤ −1σ +1 · ≤ 0 +0,5.")
        coherent_level = c3.selectbox(
            "3️⃣ ⚖️ Bénéfices vs cours", COHERENCE_OPTIONS, key="gal_coherent",
            **_wpx(240),
            help="Garde les valeurs dont la hausse de cours s'explique par "
                 "les fondamentaux. Décomposition de Bogle : sur longue "
                 "période, le rendement = croissance des bénéfices + "
                 "dividende (part durable) + variation du multiple P/E (part "
                 "spéculative, qui ne dure pas). ≥ −2 pts : stricte · "
                 "≥ −5 pts : souple · ≥ −10 pts : élimine seulement les "
                 "tendances non adossées aux bénéfices ; peut être long au "
                 "premier calcul.")
        selected_trap = c4.multiselect(
            "4️⃣ 🪤 Piège à valeur", TRAP_OPTIONS, key="gal_piege",
            **_wpx(240),
            help="Signaux d'érosion du modèle économique (marges, ROE, "
                 "dette…). Barème opportunité : 🟢 +1 · 🟠 / ⚪ 0 · 🔴 −1.")
        rev_level = c5.selectbox(
            "5️⃣ 📈 Révisions EPS 90 j", REVISIONS_OPTIONS, key="gal_revisions",
            **_wpx(240),
            help="Révisions des estimations de bénéfice sur 90 jours "
                 "(pire révision retenue). Barème opportunité : ≥ +2 % "
                 "+0,5 · −2 à +2 % 0 · −2 à −5 % −0,5 · ≤ −5 % −1.")
        d1, d2, d3 = st.columns(3)
        selected_consensus = d1.multiselect(
            "🫱🏻‍🫲🏼 Consensus", CONSENSUS_OPTIONS, key="gal_consensus",
            **_wpx(240),
            help="Recommandation moyenne des analystes (Yahoo). « Sans avis » "
                 "= pas de recommandation publiée.")
        selected_growth = d2.multiselect(
            "Profil de croissance", list(GROWTH_LABELS),
            format_func=lambda k: GROWTH_LABELS[k], key="gal_growth",
            **_wpx(240))
        trend_level = d3.selectbox(
            "📉 Tendance min. (%/an)", TREND_OPTIONS, key="gal_trend",
            **_wpx(240),
            help="Croissance annuelle du cours sur le canal (régression "
                 "logarithmique, toutes périodes).")
        coherent_only = coherent_level != "—"
        st.caption("Colonnes du tableau :")
        grid = st.columns(len(COLUMN_FILTERS))
        for col, field in zip(grid, COLUMN_FILTERS):
            with col:
                if field in CATEGORICAL_TABLE_COLS:
                    st.selectbox(field, ["(tous)"] + list(ZONE_LABELS.values()),
                                 key=f"galcol_{field}", **_wpx(110))
                else:
                    st.text_input(field, key=f"galcol_{field}", **_wpx(110))
    cfilters = column_filters_state()
    n_active = (len(selected_zones) + len(selected_growth)
                + (1 if min_score else 0) + (1 if coherent_only else 0)
                + (1 if opp_level != "—" else 0)
                + (1 if rev_level != "—" else 0)
                + (1 if trend_level != "—" else 0)
                + len(selected_trap) + len(selected_consensus)
                + len(cfilters))
    if n_active:
        def visible(t: str) -> bool:
            e = zm.get(t)
            if not e:
                return False
            if selected_zones and e["zone"] not in selected_zones:
                return False
            if trend_level != "—" and e["trend"] < float(trend_level):
                return False
            info = get_info(t)
            sc = mx = 0
            if min_score or opp_level != "—":
                sc, mx, _ = get_score(t, info, e.get("zscore"))
                if min_score and sc < min_score:
                    return False
            if selected_trap:
                trap = TRAP_LABELS.get(value_trap_risk(t, info)[0],
                                       TRAP_LABELS["gris"])
                if trap not in selected_trap:
                    return False
            if rev_level != "—":
                revs = [d["current"] / d["90d"] - 1
                        for d in get_eps_revisions(t).values()
                        if d.get("90d") and d.get("current")]
                if not revs:
                    return False
                worst = min(revs)
                if rev_level == "≥ +2 %" and worst < 0.02:
                    return False
                if rev_level == "≥ 0 %" and worst < 0:
                    return False
                if rev_level == "> −5 %" and worst <= -0.05:
                    return False
            if selected_consensus:
                rec = REC_FR.get(info.get("recommendationKey"), "Sans avis")
                if rec not in selected_consensus:
                    return False
            if opp_level != "—":
                pts, _ = opportunity_breakdown(
                    t, info, e.get("zscore"), e.get("trend"), sc, mx)
                if pts is None or pts < OPPORTUNITY_THRESHOLDS.get(
                        opp_level, 0.0):
                    return False
            if selected_growth:
                g = growth_class(info, get_statements(t))
                if g is None or g[0] not in selected_growth:
                    return False
            if coherent_only and not coherence_filter(
                    e["trend"], info, get_statements(t),
                    COHERENCE_THRESHOLDS.get(coherent_level, -0.02)):
                return False
            return True
        tickers = [t for t, ok in
                   zip(tickers, run_parallel(visible, tickers)) if ok]

    rows = None
    if cfilters:
        with st.spinner("Chargement des fondamentaux..."):
            rows_all = fundamentals_rows(tickers, zm)
        kept = [(t, r) for t, r in zip(tickers, rows_all)
                if all((str(r.get(f, "—")) == q if f in CATEGORICAL_TABLE_COLS
                        else _filter_match(r.get(f), q))
                       for f, q in cfilters.items())]
        tickers = [t for t, _ in kept]
        rows = [r for _, r in kept]

    counts: dict[str, int] = {}
    for t in tickers:
        e = zm.get(t)
        if e:
            counts[e["zone"]] = counts.get(e["zone"], 0) + 1
    n = len(tickers)
    n_cand = sum(1 for t in tickers if t not in zm)
    discount = counts.get("discount", 0) + counts.get("strong_discount", 0) + counts.get("extreme_low", 0)
    premium = counts.get("premium", 0) + counts.get("strong_premium", 0) + counts.get("extreme_high", 0)
    summary_line = (f"**{chosen}** — {n} valeurs · "
                    f":green[Décote : {discount}] (dont {counts.get('extreme_low', 0)} extrême) · "
                    f":yellow[Surcote : {premium}] (dont {counts.get('extreme_high', 0)} extrême) · "
                    f"fenêtre : {st.session_state.get('years_label', 'Max')}")
    if n_cand:
        summary_line += f" · :gray[{n_cand} candidat(s) PEA non suivi(s)]"
    if n_active:
        summary_line += f" · **{n_active} filtre(s) actif(s)**"
    if not tickers:
        st.info("Aucune valeur ne correspond à la liste / aux filtres actifs.")
        return

    alerts = []
    snapshot = load_snapshot()
    if not snapshot:
        save_snapshot(zm)
    else:
        alerts = [(t, snapshot[t], zm[t]["zone"]) for t in zm
                  if t in snapshot and snapshot[t] != zm[t]["zone"]]
    if alerts:
        summary_line += (f" · :orange[🔔 {len(alerts)} changement(s) de zone] "
                         "depuis le dernier relevé")
        left, right = st.columns([7, 2])
        left.markdown(summary_line)
        with right.popover("Voir le détail"):
            for t, old, new in sorted(alerts, key=lambda x: x[2]):
                st.markdown(f"- **{display_name(t)}** : "
                            f"{ZONE_LABELS.get(old, old)} → {ZONE_LABELS.get(new, new)}")
            if st.button("📌 Marquer comme vu (figer l'état actuel)"):
                save_snapshot(zm)
                st.rerun()
    else:
        st.markdown(summary_line)

    settings = load_settings()
    gallery = settings.setdefault("gallery", {})
    saved_cols = int(gallery.get("cols_per_row", 2))
    page_size = 8 if saved_cols == 1 else 12 if saved_cols <= 4 else 24
    pages = ((len(tickers) + page_size - 1) // page_size) or 1

    cdisp, ccols, cpage = st.columns([2.2, 1.9, 1.6])
    with cdisp:
        lc, wc = st.columns([0.55, 2.2])
        with lc:
            st.markdown("<div style='padding-top:0.55rem'>Affichage</div>",
                        unsafe_allow_html=True)
        with wc:
            display_mode = st.radio("Affichage",
                                    ["Graphiques", "Tableau compact"],
                                    horizontal=True, key="gal_display",
                                    label_visibility="collapsed")
    if display_mode == "Graphiques":
        with ccols:
            glc, gwc = st.columns([1.55, 1])
            with glc:
                st.markdown(
                    "<div style='padding-top:0.55rem'>Vignettes par ligne</div>",
                    unsafe_allow_html=True)
            with gwc:
                cols_choice = st.selectbox(
                    "Vignettes par ligne", [1, 2, 3, 4, 5, 6],
                    index=[1, 2, 3, 4, 5, 6].index(int(gallery.get("cols_per_row", 2))),
                    format_func=lambda n: f"{n} par ligne",
                    label_visibility="collapsed")
        cols_per_row = int(cols_choice)
        if cols_per_row != gallery.get("cols_per_row"):
            gallery["cols_per_row"] = cols_per_row
            save_settings(settings)
        with cpage:
            plc, pwc = st.columns([0.3, 1.4])
            with pwc:
                page = (st.selectbox("Page", range(1, pages + 1),
                                     format_func=lambda p: f"Page {p} / {pages}",
                                     label_visibility="collapsed")
                        if pages > 1 else 1)
            if pages > 1:
                with plc:
                    st.markdown("<div style='padding-top:0.55rem'>Page</div>",
                                unsafe_allow_html=True)
    else:
        cols_per_row = saved_cols
        page = 1
        table_limit = int(gallery.get("table_limit", MAX_TABLE_ROWS))
        with cpage:
            tlc, twc = st.columns([0.75, 1.15])
            with tlc:
                st.markdown(
                    f"<div style='padding-top:0.55rem'>Limite · "
                    f"{len(tickers)} val.</div>",
                    unsafe_allow_html=True)
            with twc:
                table_limit = st.selectbox(
                    "Limite tableau", [50, 100, 150, 200],
                    index=[50, 100, 150, 200].index(
                        min(table_limit, 200) if table_limit in (50, 100, 150, 200)
                        else MAX_TABLE_ROWS),
                    format_func=lambda n: f"{n} valeurs",
                    label_visibility="collapsed")
        if table_limit != gallery.get("table_limit"):
            gallery["table_limit"] = table_limit
            save_settings(settings)
    # Hauteur proportionnelle à la largeur estimée de colonne (~1500 px
    # de contenu pleine largeur), ratio ~0.55, plafonnée et plancher.
    chart_height = min(560, max(140, int(1500 / cols_per_row * 0.55)))

    filters_desc = filters_description(
        selected_zones, selected_growth, min_score, coherent_level, opp_level,
        selected_consensus, selected_trap, rev_level,
        trend_level, cfilters)
    if filters_desc:
        st.caption("🔎 " + filters_desc)

    if display_mode == "Tableau compact":
        shown_table = tickers[:table_limit]
        if len(tickers) > table_limit:
            st.caption(f"⚠️ Affichage limité aux {table_limit} premières "
                       f"valeurs sur {len(tickers)}.")
        with st.spinner("Chargement des fondamentaux..."):
            rows = fundamentals_rows(shown_table, zm)
        show_table(rows, key_prefix="galerie")
        return

    shown = (tickers[(page - 1) * page_size: page * page_size]
             if pages > 1 else tickers)
    with st.spinner("Chargement des vignettes..."):
        prefetch_basics(shown)

    for i in range(0, len(shown), cols_per_row):
        cols = st.columns(cols_per_row)
        for col, ticker in zip(cols, shown[i:i + cols_per_row]):
            with col:
                with st.container(border=True):
                    head_logo, head_name, head_link = st.columns([1, 12, 1])
                    with head_logo:
                        company_logo(ticker, 30)
                    with head_name:
                        info = get_info(ticker)
                        score, max_score, _ = get_score(ticker, info,
                                                        zm.get(ticker, {}).get("zscore"))
                        trend = zm.get(ticker, {}).get("trend")
                        arrow = "↗" if (trend or 0) >= 0 else "↘"
                        trend_color = (rule_color(trend, "tendance")
                                       if trend is not None else "#555555")
                        trend_str = (f"{trend:+.1f} %/an" if trend is not None
                                     else "—")
                        opp_pts, _ = opportunity_breakdown(
                            ticker, info, zm.get(ticker, {}).get("zscore"),
                            trend, score, max_score)
                        opp_str = (f"{opp_pts:.1f}".replace(".", ",")
                                   .replace(",0", "")
                                   if opp_pts is not None else None)
                        opp_hex = ("#2ecc71" if (opp_pts or 0) >= 3.5
                                   else "#f39c12" if (opp_pts or 0) >= 2
                                   else "#e74c3c")
                        vt_color, vt_verdict, _ = value_trap_risk(
                            ticker, info)
                        trap_emoji = TRAP_EMOJI.get(vt_color, "⚪")
                        st.markdown(
                            f"<div style='font-size:0.95rem;line-height:1.3'>"
                            f"<b>{display_name(ticker)} ({ticker})</b> "
                            f"<span style='color:#f1c40f'>★</span>"
                            f"<b style='color:{score_color(score, max_score)}'>"
                            f"{score}/{max_score}</b>"
                            f" · <b style='color:{trend_color}'>{arrow} {trend_str}</b>"
                            + (f" · 🎯 <b style='color:{opp_hex}' "
                               f"title=\"Opportunité 1-2 ans : {opp_str}/5\">"
                               f"{opp_str}</b>" if opp_str else "")
                            + (f" <span title=\"Piège à valeur : "
                               f"{vt_verdict}\">{trap_emoji}</span>")
                            + "</div>",
                            unsafe_allow_html=True)
                    with head_link:
                        st.markdown(
                            f'<div style="text-align:right">'
                            f'<a href="?view=analyse&ticker={quote(ticker)}" '
                            f'target="_blank" title="Ouvrir l\'analyse dans un '
                            f'nouvel onglet" style="text-decoration:none;'
                            f'color:#8a8a98;font-size:1.05rem">↗</a></div>',
                            unsafe_allow_html=True)
                    df = get_channel(ticker, st.session_state.get("years"))
                    if df is None or df.empty:
                        st.warning(f"{display_name(ticker)} ({ticker}) : données indisponibles")
                        continue
                    summary = channel_summary(df)
                    st.plotly_chart(channel_figure(df, ticker, summary,
                                                   height=chart_height),
                                    use_container_width=True, height=chart_height, theme=None)
                    st.caption(channel_caption(summary, st.session_state.get("years_label", "10 ans"),
                                               compact=True),
                               unsafe_allow_html=True)
        if i + cols_per_row < len(tickers):
            st.write("")


def fiche_url(ticker: str) -> str:
    """URL absolue de la fiche (les liens relatifs ne marchent pas dans
    les cellules de st.dataframe)."""
    host = ""
    try:
        host = st.context.headers.get("Host", "")
    except Exception:  # noqa: BLE001
        host = ""
    if host:
        return f"http://{host}/?fiche={ticker}"
    return f"?fiche={ticker}"


def remove_url(ticker: str, list_name: str) -> str:
    """URL de retrait d'une valeur d'une liste (cellules st.dataframe :
    lien absolu nécessaire, paramètres traités dans main())."""
    host = ""
    try:
        host = st.context.headers.get("Host", "")
    except Exception:  # noqa: BLE001
        host = ""
    q = quote(list_name, safe="")
    if host:
        return f"http://{host}/?gest_del={ticker}&gest_list={q}"
    return f"?gest_del={ticker}&gest_list={q}"


def remove_member(list_name: str, ticker: str) -> None:
    """Retire une valeur d'une liste (bouton ✖ du tableau de gestion)."""
    lists = load_lists()
    if list_name in lists and ticker in lists[list_name]:
        lists[list_name].remove(ticker)
        save_lists(lists)
        st.toast(f"**{ticker}** retiré de « {list_name} »")
    st.session_state["gest_chosen"] = list_name


@st.cache_data(ttl=1800, show_spinner=False)
def fundamental_row(ticker: str, zm: dict) -> dict:
    """Ligne de fondamentaux d'une valeur (mise en cache 30 min)."""
    info = get_info(ticker)
    profile = growth_class(info, get_statements(ticker))
    e = zm.get(ticker, {})
    price = info.get("currentPrice") or info.get("regularMarketPrice")
    day_chg = info.get("regularMarketChangePercent")
    if price is None or day_chg is None:
        chan = get_channel(ticker, None)
        if chan is not None and not chan.empty:
            if price is None:
                price = float(chan["close"].iloc[-1])
            if day_chg is None and len(chan) >= 2:
                prev = float(chan["close"].iloc[-2])
                if prev:
                    day_chg = (float(chan["close"].iloc[-1]) / prev - 1) * 100
    rev = info.get("revenueGrowth")
    earn = info.get("earningsGrowth")
    div_yield = dividend_yield_fraction(info)
    payout = info.get("payoutRatio")
    score, max_score, failed = get_score(ticker, info, e.get("zscore"))
    avg_yield = dividend_yield_5y_fraction(info)
    yield_diff = (round(div_yield * 100 - avg_yield * 100, 1)
                  if div_yield is not None and avg_yield else float("nan"))

    def r(key, digits=1, scale=1.0):
        v = info.get(key)
        return round(v * scale, digits) if v is not None else float("nan")

    return {
        "Logo": logo_data_uri(ticker, info.get("website")),
        "Valeur": f"{display_name(ticker)} ({ticker})",
        "Fiche": fiche_url(ticker),
        "Profil": profile[1] if profile else "—",
        "Score": f"{score}/{max_score}",
        "Opp.": (round(pts_opp, 1)
                 if (pts_opp := opportunity_breakdown(
                     ticker, info, e.get("zscore"), e.get("trend"),
                     score, max_score)[0]) is not None else float("nan")),
        "Piège": TRAP_EMOJI.get(value_trap_risk(ticker, info)[0], "⚪"),
        "Qualité %": (round(score / max_score * 100)
                      if max_score else float("nan")),
        "PEG": (round(p, 2) if (p := peg_value(info)) is not None
                else float("nan")),
        "Cours (€)": round(price, 2) if price else float("nan"),
        "Jour %": (round(day_chg, 2)
                   if day_chg is not None else float("nan")),
        "P/E": r("trailingPE"),
        "Rendement %": (round(div_yield * 100, 1)
                        if div_yield is not None else float("nan")),
        "Rend vs moy5 (pts)": yield_diff,
        "Payout %": (round(payout * 100)
                     if payout is not None else float("nan")),
        "Dette/FP": r("debtToEquity", 0),
        "Marge op. %": r("operatingMargins", scale=100),
        "ROE %": r("returnOnEquity", scale=100),
        "Croissance CA %": (round(rev * 100, 1)
                            if rev is not None else float("nan")),
        "Croissance bénéf. %": (round(earn * 100, 1)
                                if earn is not None else float("nan")),
        "Bêta": r("beta", 2),
        "Z-score": (e.get("zscore")
                    if e.get("zscore") is not None else float("nan")),
        "Zone": ZONE_LABELS.get(e.get("zone", ""), "—"),
        "Tendance %/an": (e.get("trend")
                          if e.get("trend") is not None else float("nan")),
        "Consensus": REC_FR.get(info.get("recommendationKey"),
                                info.get("recommendationKey") or "—"),
        "Potentiel %": (round((target / price - 1) * 100, 1)
                        if (target := target_price(info)) and price
                        else float("nan")),
        "Critères manqués": ", ".join(failed) or "—",
    }


@st.cache_data(ttl=1800, show_spinner=False)
def fundamentals_rows(tickers: list[str], zm: dict) -> list[dict]:
    """Lignes de fondamentaux d'un tableau, calculées en parallèle."""
    return run_parallel(lambda t: fundamental_row(t, zm), list(tickers))


def favorite_lists() -> list[str]:
    """Listes marquées comme favorites (⭐) dans les paramètres."""
    return load_settings().get("favorite_lists", [])


def mark_favorite(name: str) -> str:
    return ("⭐ " + name) if name in favorite_lists() else name


def toggle_favorite_list(name: str) -> None:
    settings = load_settings()
    favs = settings.setdefault("favorite_lists", [])
    if name in favs:
        favs.remove(name)
    else:
        favs.append(name)
    save_settings(settings)
    st.rerun()


def view_manage() -> None:
    lists = load_lists()
    c1, c2 = st.columns([5, 1])
    chosen = c1.selectbox("Liste gérée", list(lists), format_func=mark_favorite,
                          key="gest_chosen")
    with c2.popover("⚙️ Gérer"):
        st.markdown("**Créer une liste**")
        create_name = st.text_input("Nom de la nouvelle liste",
                                    label_visibility="collapsed",
                                    placeholder="Nom de la nouvelle liste…",
                                    key="gest_new")
        if st.button("➕ Créer", use_container_width=True) \
                and create_name.strip() and create_name.strip() not in lists:
            lists[create_name.strip()] = []
            save_lists(lists)
            settings = load_settings()
            if create_name.strip() in settings.get("deleted_lists", []):
                settings["deleted_lists"].remove(create_name.strip())
                save_settings(settings)
            st.rerun()
        st.markdown("**Renommer / supprimer**")
        new_name = st.text_input("Nouveau nom", label_visibility="collapsed",
                                 placeholder=f"Nouveau nom pour « {chosen} »…",
                                 key="gest_ren")
        cren, cdel = st.columns(2)
        if cren.button("✏️ Renommer", use_container_width=True) \
                and new_name.strip():
            lists[new_name.strip()] = lists.pop(chosen)
            save_lists(lists)
            settings = load_settings()
            deleted = settings.setdefault("deleted_lists", [])
            if chosen not in deleted:
                deleted.append(chosen)
            save_settings(settings)
            for key in ("gest_chosen", f"gest_fav_{chosen}",
                        f"gest_add_{chosen}"):
                st.session_state.pop(key, None)
            st.rerun()
        if cdel.button("🗑️ Supprimer", use_container_width=True):
            del lists[chosen]
            save_lists(lists)
            settings = load_settings()
            deleted = settings.setdefault("deleted_lists", [])
            if chosen not in deleted:
                deleted.append(chosen)
            save_settings(settings)
            for key in ("gest_chosen", f"gest_fav_{chosen}",
                        f"gest_add_{chosen}"):
                st.session_state.pop(key, None)
            st.rerun()
        st.markdown("**Favori**")
        is_fav = chosen in favorite_lists()
        if st.checkbox("⭐ Liste favorite", value=is_fav,
                       key=f"gest_fav_{chosen}") != is_fav:
            toggle_favorite_list(chosen)

    names = all_ticker_names()
    options = sorted(f"{t} — {names[t]}" for t in names)
    by_label = {f"{t} — {names[t]}": t for t in names}
    st.multiselect(
        f"➕ Ajouter des valeurs à « {chosen} » (recherchez, sélectionnez : "
        "c'est ajouté)",
        [o for o in options if by_label[o] not in lists[chosen]],
        key=f"gest_add_{chosen}", on_change=add_members,
        args=(chosen, by_label))

    st.subheader(f"Fondamentaux — {chosen}")
    st.caption("Cliquez sur un en-tête de colonne pour trier. Croissances : variation "
               "annuelle du chiffre d'affaires / des bénéfices (Yahoo, dernier exercice). "
               "Le bouton ✖ retire la valeur de la liste (un onglet s'ouvre, la liste "
               "est mise à jour).")
    if not lists[chosen]:
        st.info("Liste vide.")
        return
    with st.spinner("Chargement des fondamentaux..."):
        rows = fundamentals_rows(lists[chosen],
                                 zone_map(st.session_state.get("years")))
    for r, t in zip(rows, lists[chosen]):
        r["Retirer"] = remove_url(t, chosen)
    rows = [{k: r[k] for k in ("Logo", "Valeur", "Fiche", "Retirer")}
            | {k: v for k, v in r.items()
               if k not in ("Logo", "Valeur", "Fiche", "Retirer")}
            for r in rows]
    show_table(rows, key_prefix="gestion")


GLOSSARY_SECTION_STYLES = {
    "Canal & zones": ("🛰️", "#2563eb"),
    "Valorisation & dividende": ("💰", "#1e8449"),
    "Qualité financière": ("🏭", "#b9770e"),
    "Croissance & signaux": ("🌱", "#7d3c98"),
    "Méthodes de calcul": ("🧮", "#1a1a2e"),
}

GLOSSARY_TERM_ICONS = {
    "Canal de régression": "📉", "Bandes ±1σ / ±2σ": "📐", "Z-score": "🎯",
    "Zones": "🗺️", "Fenêtre Max": "🗓️", "Bêta": "🌊", "P/E": "💹",
    "EPS / BNA": "🧮", "Rendement": "💵", "Rend vs moy5 (pts)": "📊",
    "Payout %": "✂️", "Dividende couvert par FCF": "🏦", "Dette/FP": "⚖️",
    "Marge op. %": "🏭", "ROE": "🏆", "Score qualité (X/N)": "⭐",
    "Croissance CA / bénéfices": "📈", "Profils 🚀 📈 🐢": "🏅",
    "Bénéfices vs cours": "⚖️", "Consensus / Potentiel %": "🧑‍💼",
    "Var. 52 semaines / écart au plus haut": "📆",
    "Piège à valeur": "🪤", "FCF / Résultat net": "💰",
    "Couverture du dividende": "🛡️", "Révisions de consensus": "🔄",
    "Opportunité (1-2 ans)": "🎯",
}

def _calc_table(rows: list[tuple[str, str]], header: tuple[str, str]) -> str:
    """Petit tableau HTML pour les méthodes de calcul du glossaire."""
    head = "".join(f"<th>{h}</th>" for h in header)
    body = "".join(
        f"<tr><td class='gk'>{a}</td><td>{b}</td></tr>" for a, b in rows)
    return f"<table class='gtable'><tr>{head}</tr>{body}</table>"


_QUALITY_ROWS = [
    ("Bêta", f"≤ {DEFAULT_THRESHOLDS['beta_max']:.1f}".replace(".", ",")),
    ("Dette / FP", f"≤ {DEFAULT_THRESHOLDS['debt_to_equity_max']:.0f} %"),
    ("Marge op. (médiane exercices)",
     f"≥ {DEFAULT_THRESHOLDS['op_margin_min'] * 100:.0f} %"),
    ("ROE (médiane exercices)",
     f"≥ {DEFAULT_THRESHOLDS['roe_min'] * 100:.0f} %"),
    ("Rendement",
     f"≥ {DEFAULT_THRESHOLDS['dividend_yield_min'] * 100:.0f} %"),
    ("Rendement vs moyenne 5 ans", "≥ moyenne"),
    ("Dividende couvert par le FCF", "FCF ≥ dividende versé"),
    ("Dividende sur 5 ans", "stable ou croissant"),
    ("Z-score canal", f"≤ {DEFAULT_THRESHOLDS['zscore_max']:.0f}"),
]

_OPP_ROWS = [
    ("Décote (z-score)", "≤ −2σ : +2 · ≤ −1σ : +1 · ≤ 0 : +0,5 · "
                         "surcote : pas de note (« — »)"),
    ("Score qualité", "≥ 80 % du max : +1 · ≥ 60 % : +0,5"),
    ("Piège à valeur", "🟢 : +1 · 🟠 / ⚪ : 0 · 🔴 : −1"),
    ("Révisions EPS 90 j", "≥ +2 % : +0,5 · −2 à +2 % : 0 · "
                           "−2 à −5 % : −0,5 · ≤ −5 % : −1"),
    ("Bénéfices vs cours", "≥ −2 pts : +0,5 · −2 à −10 pts : −0,5 · "
                           "< −10 pts : −1"),
]

GLOSSARY = [
    ("Canal & zones", [
        ("Canal de régression",
         "Droite ajustée sur le logarithme du cours sur tout l'historique "
         "(fenêtre Max) : c'est la tendance prix long terme, exprimée en "
         "%/an. Elle ne « sait » rien des fondamentaux : elle décrit ce que "
         "le marché a valorisé, pas ce que la société vaut."),
        ("Bandes ±1σ / ±2σ",
         "Couloirs autour de la droite, construits sur l'écart-type (σ) des "
         "écarts entre le cours et la droite. Environ 2 séances sur 3 "
         "restent entre ±1σ et 19 sur 20 entre ±2σ."),
        ("Z-score",
         "Position du cours actuel dans le canal, en unités de σ : 0 = sur "
         "la tendance, −1 = à la bande basse −1σ, +2 = bande haute +2σ. "
         "C'est la mesure de sur/sous-évaluation relative à l'histoire de "
         "la valeur elle-même."),
        ("Zones",
         "Décote extrême (z < −2σ) · forte décote (z < −σ) · décote légère "
         "(−σ < z < 0) · surcote légère (0 < z < +σ) · forte surcote "
         "(z > +σ) · surcote extrême (z > +2σ). Les seuils sont réglables "
         "dans l'onglet Zones & graphique."),
        ("Fenêtre Max",
         "La régression utilise tout l'historique disponible du cours "
         "(≈ 10 ans et plus), ce qui ancre la tendance sur un cycle complet "
         "plutôt que sur les seuls derniers mois."),
    ]),
    ("Valorisation & dividende", [
        ("Bêta",
         "Sensibilité du cours aux mouvements du marché : 1 = comme le "
         "marché, > 1 = amplifie, < 1 = plus defensif. Un bêta faible rend "
         "les z-scores plus stables ; un bêta élevé gonfle artificiellement "
         "les bandes du canal."),
        ("P/E",
         "Cours / bénéfice par action des 12 derniers mois (trailing). "
         "Nombre d'années de bénéfices actuels que « paie » le cours. À "
         "comparer à la médiane historique de la valeur et à son secteur, "
         "pas à une norme absolue."),
        ("EPS / BNA",
         "Bénéfice par action (earnings per share), base du P/E et de la "
         "croissance des bénéfices utilisée dans « Bénéfices vs "
         "cours »."),
        ("Rendement",
         "Dividende des 12 derniers mois / cours. 100 € de cours payant 3 € "
         "de dividende = 3 %. Seule une partie du retour total : la "
         "croissance du cours fait le reste."),
        ("Rend vs moy5 (pts)",
         "Écart entre le rendement actuel et la moyenne des 5 dernières "
         "années, en points de %. Un rendement nettement au-dessus de sa "
         "moyenne historique signale souvent un cours déprimé (ou un "
         "dividende exceptionnel à vérifier)."),
        ("Payout %",
         "Part du bénéfice distribuée en dividendes. Sous ~60 % le "
         "dividende est généralement confortable ; au-delà de ~80 % il "
         "dépend de la stabilité des résultats."),
        ("Dividende couvert par FCF",
         "Le free cash flow (trésorerie réellement générée) couvre-t-il le "
         "dividende versé ? Plus robuste que le payout comptable : une "
         "société peut afficher un bénéfice sans cash."),
    ]),
    ("Qualité financière", [
        ("Dette/FP",
         "Dette nette / fonds propres (gearing), en %. Au-dessus de ~100 % "
         "l'endettement pèse : il amplifie les difficultés en retournement "
         "et rend le dividende fragile."),
        ("Marge op. %",
         "Résultat opérationnel / chiffre d'affaires. La médiane des ~4 "
         "derniers exercices est utilisée pour lisser les années "
         "exceptionnelles. Reflète le pouvoir de fixation des prix."),
        ("ROE",
         "Return on equity : bénéfice / fonds propres. La médiane des ~4 "
         "derniers exercices mesure l'efficacité à faire fructifier les "
         "capitaux propres ; > ~10 % de façon répétée est un marqueur de "
         "qualité."),
        ("Score qualité (X/N)",
         "Note sur N critères évaluables : bêta, Dette/FP, marge op., ROE, "
         "rendement ≥ 3 %, rendement ≥ moyenne 5 ans, dividende couvert par "
         "le FCF, dividende stable, z ≤ 0. Vise la qualité, pas la "
         "valorisation : il se lit avec le z-score. Barème détaillé : "
         "section « Méthodes de calcul »."),
        ("FCF / Résultat net",
         "Free cash flow / bénéfice net (dernier exercice). Mesure la "
         "qualité comptable des bénéfices : > 80 %, les profits se "
         "convertissent en cash ; < 50 %, les bénéfices restent sur le "
         "papier ou sont absorbés par le réinvestissement — signe d'un "
         "modèle sous pression."),
        ("Couverture du dividende",
         "Bénéfice net / dividende versé (en x). > 1,5x : dividende "
         "confortable ; 1 à 1,5x : serré ; < 1x : le dividende n'est pas "
         "couvert par le résultat — risque de coupe ou d'endettement."),
        ("Piège à valeur",
         "Verdict sur l'érosion du modèle économique, à distinguer d'une "
         "décote passagère : évolution de la marge op., du ROE, des EPS, "
         "de la Dette/FP, FCF négatif, dividende non couvert ou coupé, et "
         "révisions des estimations EPS sur 90 jours. 🟢 pas de signal "
         "d'érosion · 🟠 vigilance (1 signal) · 🔴 érosion probable "
         "(2 signaux ou plus). Se lit avec la « Bénéfices vs cours » et le "
         "graphique de qualité."),
        ("Révisions de consensus",
         "Estimations de bénéfice par action pour l'exercice en cours et "
         "le suivant, comparées à ce qu'elles étaient il y a 90 jours "
         "(Yahoo). Des révisions en hausse (+2 % ou plus) combinées à une "
         "décote sont un signal d'achat ; des révisions baissières "
         "(-5 % ou plus) répétées signalent un piège à valeur."),
        ("Opportunité (1-2 ans)",
         "Note 0-5 en tête de fiche combinant décote, score qualité, "
         "verdict « piège à valeur », révisions des estimations et "
         "« bénéfices vs cours ». Barème détaillé : section « Méthodes de "
         "calcul ». Lecture : ≥ 3,5 🟢 favorable · 2 à 3,5 🟠 intérêt "
         "partiel · < 2 🔴 décote absente ou justifiée."),
    ]),
    ("Croissance & signaux", [
        ("Croissance CA / bénéfices",
         "Variation annuelle du chiffre d'affaires et des bénéfices "
         "(Yahoo, dernier exercice). Brut de cyclisme et d'effets de base : "
         "à lire sur plusieurs années."),
        ("Profils 🚀 📈 🐢",
         "Classement selon la croissance du bénéfice par action (médiane "
         "des ~3 derniers exercices, sinon dernier exercice Yahoo) : "
         "hypercroissance (≥ seuil 🚀), croissance (≥ seuil 📈), faible en "
         "dessous — seuils réglables dans l'onglet Indicateurs."),
        ("Bénéfices vs cours",
         "Compare la hausse de cours du canal à ce qu'expliquent les "
         "fondamentaux.<br><br>"
         "<b>Décomposition de Bogle</b> : sur longue période, rendement = "
         "croissance des bénéfices + dividende (part « fondamentale », "
         "durable) + variation du multiple P/E (part « spéculative » : le "
         "marché paie chaque euro de bénéfice plus cher, ça ne dure pas)."
         "<br><br>"
         "<b>Deux lectures de l'écart</b> :<br>"
         "• <b>Écart ≈ 0</b> → le cours a suivi les bénéfices, le multiple "
         "est resté stable : la tendance est « fondée sur les "
         "fondamentaux » et peut continuer.<br>"
         "• <b>Tendance ≫ EPS + rendement</b> → une partie de la "
         "performance passée vient d'une <i>re-rating</i> (le marché paie "
         "de plus en plus cher le même bénéfice) : ça ne peut pas durer "
         "indéfiniment, une décote par rapport à cette tendance est moins "
         "significative car la « norme » elle-même est gonflée.<br><br>"
         "<b>Exemple</b> : tendance +10,8 %/an, EPS +6 %/an, rendement "
         "1 % → fondamentaux 7 %/an, re-rating ~4 pts/an : une partie de "
         "la hausse passée ne se reproduira pas.<br><br>"
         "<b>Seuils</b> (écart fondamentaux − tendance, en points) :<br>"
         "• ≥ −2 pts : la croissance suit la tendance, une décote serait "
         "vraisemblablement excessive "
         "<span style='color:green'>(vert)</span><br>"
         "• −2 à −10 pts : croissance modérément en retrait "
         "<span style='color:orange'>(orange)</span><br>"
         "• &lt; −10 pts : le marché valorisait plus de croissance que la "
         "société n'en délivre — décote suspecte, risque de casse de "
         "régime <span style='color:red'>(rouge)</span>."),
        ("PEG",
         "P/E ÷ croissance des bénéfices (Yahoo) : combien paie-t-on chaque "
         "point de croissance ? &lt; 1 : croissance pas chère · 1-2 : "
         "raisonnable · &gt; 2 : chère. Une décote avec un PEG bas est "
         "beaucoup plus intéressante qu'à PEG élevé. Calcul Yahoo basé sur "
         "sa croissance estimée : à recouper avec la croissance réelle."),
        ("P/E forward",
         "P/E calculé sur les bénéfices <b>attendus</b> des prochains "
         "exercices, à comparer au P/E « trailing » (dernier exercice "
         "publié). Forward plus bas = le marché anticipe des bénéfices en "
         "hausse : la décote peut se résorber d'elle-même. Forward plus "
         "haut = dégradation attendue, décote souvent justifiée."),
        ("Consensus / Potentiel %",
         "Recommandation moyenne des analystes (achat à vente) et objectif "
         "de cours moyen, en % au-dessus/en-dessous du cours (Yahoo). "
         "Opinion retardée sur l'action : un indice, pas un signal."),
        ("Surprises de résultats",
         "Écart entre le bénéfice annoncé et l'estimation des analystes, "
         "trimestre par trimestre. Battre souvent (🟢 3/4 et plus) = "
         "exécution fiable ; manquer souvent = la méfiance du marché est "
         "justifiée. La date des prochains résultats est aussi un risque : "
         "les cours réagissent fortement à l'annonce."),
        ("Nombre d'actions (rachats / dilution)",
         "Variation annuelle du nombre d'actions en circulation (~3 ans). "
         "En baisse : l'entreprise rachète ses propres titres — chaque "
         "action détient plus d'entreprise, le bénéfice par action monte "
         "plus vite que le bénéfice total. En hausse : dilution des "
         "actionnaires (paiement en actions, levée de capital)."),
        ("Var. 52 semaines / écart au plus haut",
         "Performance sur un an glissant et distance au plus haut des 52 "
         "dernières semaines. Contexte de momentum, utile pour repérer une "
         "chute brutale à mettre en regard des fondamentaux."),
    ]),
    ("Méthodes de calcul", [
        ("Méthode : score qualité (X/N)",
         "Score = critères <b>respectés</b> ÷ critères <b>évaluables</b> "
         "(donnée absente = ignoré, non pénalisé). Seuils par défaut :"
         + _calc_table(_QUALITY_ROWS, ("Critère", "Seuil"))
         + "Vise la qualité, pas la valorisation : se lit avec le z-score."),
        ("Méthode : score opportunité (0-5)",
         "Somme des points ci-dessous, bornée à 0-5 :"
         + _calc_table(_OPP_ROWS, ("Composante", "Barème"))
         + "Lecture : ≥ 3,5 🟢 favorable à étudier · 2 à 3,5 🟠 intérêt "
           "partiel · < 2 🔴 décote absente ou justifiée. Un indicateur "
           "de tri, pas un conseil d'achat."),
    ]),
]


def _bpart(text: str, color: str) -> str:
    return f"<span style='color:{color};font-weight:600'>{text}</span>"


def opportunity_breakdown(ticker: str, info: dict, zscore: float | None,
                          trend_pct: float | None, score: int,
                          max_score: int) -> tuple[float | None, list[str]]:
    """Note « Opportunité 1-2 ans » (0-5) et ses composantes.

    Retourne (None, [décote]) si pas de décote (z > 0 ou inconnu) :
    la note n'a de sens qu'en zone de « soldes ».
    """
    if zscore is None:
        return None, ["pas de canal, décote inconnue"]
    parts = [_bpart(f"Décote {round(zscore, 1) + 0.0:+.1f}σ", "#1e7e34")]
    if zscore > 0:
        return None, parts
    pts = 0.0
    if zscore <= -2:
        pts += 2
    elif zscore <= -1:
        pts += 1
    else:
        pts += 0.5
    ratio = score / max_score if max_score else 0
    if ratio >= 0.8:
        pts += 1
    elif ratio >= 0.6:
        pts += 0.5
    qcolor = ("#1e7e34" if ratio >= 0.6
              else ("#b26a00" if ratio >= 0.4 else "#c0392b"))
    parts.append(_bpart(f"Qualité {score}/{max_score}", qcolor))
    vt_color, _, _ = value_trap_risk(ticker, info)
    trap = {"vert": ("🟢", 1, "#1e7e34"), "gris": ("⚪", 0, "#5a5a6a"),
            "orange": ("🟠", 0, "#b26a00"), "rouge": ("🔴", -1, "#c0392b")
            }[vt_color]
    pts += trap[1]
    parts.append(_bpart(f"Piège {trap[0]}", trap[2]))
    rev = get_eps_revisions(ticker)
    revs = [d["current"] / d["90d"] - 1 for d in rev.values()
            if d.get("90d") and d.get("current")]
    if revs:
        worst = min(revs)
        parts.append(_bpart(f"Révisions {worst * 100:+.0f} %",
                            "#1e7e34" if worst >= 0 else "#c0392b"))
        if worst >= 0.02:
            pts += 0.5
        elif worst <= -0.05:
            pts -= 1
        elif worst <= -0.02:
            pts -= 0.5
    gap = coherence_gap(trend_pct, info, get_statements(ticker))
    if gap is not None:
        gap_r = round(gap * 100)
        gtxt = (f"Bénéfices vs cours {gap_r:+d} pts".replace("+0", "0")
                if gap_r else "Bénéfices vs cours 0 pts")
        gcolor = ("#1e7e34" if gap_r >= -2
                  else ("#c0392b" if gap_r < -10 else "#b26a00"))
        parts.append(_bpart(gtxt, gcolor))
        if gap_r >= -2:
            pts += 0.5
        elif gap_r < -10:
            pts -= 1
        else:
            pts -= 0.5
    return max(0.0, min(5.0, pts)), parts


def opportunity_banner(ticker: str, info: dict, summary: dict,
                       score: int, max_score: int) -> str:
    """Bandeau « Opportunité 1-2 ans » en tête de fiche."""
    pts, parts = opportunity_breakdown(ticker, info, summary["zscore"],
                                       summary.get("annual_trend_pct"),
                                       score, max_score)
    if pts is None:
        return (f"<div style='border-left:4px solid #888888;background:"
                f"#fafbff;padding:6px 12px;border-radius:6px;font-size:"
                f"0.95rem;line-height:1.5' title='La note d'opportunité "
                f"n\\'est calculée qu\\'en décote : ici le cours est au-dessus "
                f"de sa tendance'><b>🎯 Opportunité : —</b> "
                f"· pas de décote ({parts[0]}) : rien à acheter en "
                f"« soldes » pour l'instant <a href='?view=glossaire' "
                f"style='color:#2563eb;text-decoration:none;font-size:"
                f"0.85rem'>📖 Glossaire</a></div>")
    label = f"{pts:.1f}".replace(".", ",").replace(",0", "")
    hexcolor = "#2ecc71" if pts >= 3.5 else ("#f39c12" if pts >= 2
                                             else "#e74c3c")
    tooltip = ("Note 0-5 = décote (z-score) + score qualité + verdict "
               "« piège à valeur » + révisions des estimations sur 90 j + "
               "bénéfices vs cours. Horizon de lecture : 1 à 2 ans. "
               "≥ 3,5 : setup favorable à étudier ; 2-3,5 : intérêt "
               "partiel ; < 2 : décote absente ou justifiée.")
    return (f"<div style='border-left:4px solid {hexcolor};background:"
            f"#fafbff;padding:6px 12px;border-radius:6px;font-size:0.95rem;"
            f"line-height:1.5' title='{tooltip}'><b style='color:{hexcolor}'>"
            f"🎯 Opportunité : {label}/5</b> — {' · '.join(parts)} "
            f"<a href='?view=glossaire' style='color:#2563eb;text-decoration:"
            f"none;font-size:0.85rem'>📖 Glossaire</a></div>")


def view_principle() -> None:
    """Onglet pédagogique : le principe de l'outil, expliqué simplement."""
    st.subheader("📖 Le principe de l'outil")
    st.caption("Lisible en 3 minutes — aucun jargon sans explication.")

    with st.container(border=True):
        st.markdown(
            "**🎯 L'idée en une phrase :** acheter des **bonnes entreprises** "
            "quand leur **prix est anormalement bas**, et savoir si cette "
            "baisse est une **aubaine** ou un **signal d'alarme**.")

    st.markdown("#### 🛒 1 · L'histoire des soldes")
    st.markdown(
        "Imagine une boutique qui vend toujours ses vêtements entre 90 et "
        "110 €. Chaque jour, le prix bouge un peu, mais il reste autour de "
        "100 €. Soudain, la même chemise est vendue **60 €** : soit c'est "
        "une **affaire** (même qualité, prix cassé), soit la boutique sait "
        "quelque chose que tu ne sais pas (un défaut caché).")
    st.markdown(
        "Pour une action, c'est pareil. Son prix monte en général comme une "
        "plante qui pousse : **pas en ligne droite**, mais autour d'une "
        "tendance de fond. L'outil trace un **couloir** (le « canal ») "
        "autour de cette tendance sur 10 ans ou plus :")
    st.markdown(
        "- **Cours dans le couloir** → prix normal.\n"
        "- **Cours sous le couloir** → en « soldes » : c'est la **décote** "
        "(plus on est bas, plus la zone est verte).\n"
        "- **Cours au-dessus du couloir** → prix de fou, on paie cher.")

    st.markdown("#### ⚠️ 2 · Soldes ne veut pas dire bonne affaire")
    st.markdown(
        "Une action peut être à −40 % pour deux raisons opposées :")
    left, right = st.columns(2)
    with left, st.container(border=True):
        st.markdown("**😁 L'aubaine**")
        st.caption("Le marché panique pour une raison passagère (mauvaise "
                   "annonce, crise du secteur), mais l'entreprise reste "
                   "solide : marges stables, clients fidèles, dividende "
                   "maintenu. Historiquement, ces excès de panique se "
                   "corrigent en 1 à 2 ans.")
    with right, st.container(border=True):
        st.markdown("**😢 Le piège**")
        st.caption("Le prix baisse parce que l'entreprise se **détériore "
                   "vraiment** : marges qui fondent, clients qui partent, "
                   "dividende menacé. La décote n'est pas une erreur du "
                   "marché — elle est méritée. Acheter ici, c'est acheter "
                   "une chute de prix qui continue.")

    st.markdown("#### 🧪 3 · Les 4 questions que l'outil répond")
    q1, q2 = st.columns(2)
    with q1, st.container(border=True):
        st.markdown("**1 · Bonne entreprise ?** → **Score qualité**")
        st.caption("Marges, rentabilité (ROE), dette, dividende régulier : "
                   "une note sur N critères. On ne veut acheter que des "
                   "bonnes élèves.")
    with q2, st.container(border=True):
        st.markdown("**2 · Vraiment décotée ?** → **Canal & zones**")
        st.caption("La position du cours dans le couloir, mesurée en "
                   "écarts-types (z-score). Sous −1σ c'est soldé, sous −2σ "
                   "c'est les soldes d'été : statistiquement rare.")
    q3, q4 = st.columns(2)
    with q3, st.container(border=True):
        st.markdown("**3 · Baisse justifiée ?** → **Bénéfices vs cours**")
        st.caption("La hausse d'une action = les bénéfices qui montent + "
                   "ce que le marché accepte de payer pour eux. Si "
                   "l'entreprise continue de croître comme avant, une "
                   "grosse décote est suspecte (le marché s'est trompé). "
                   "Si sa croissance s'est effondrée, la baisse est "
                   "logique.")
    with q4, st.container(border=True):
        st.markdown("**4 · Modèle intact ?** → **Verdict « piège à valeur »**")
        st.caption("Sur plusieurs années : les marges et la rentabilité "
                   "tiennent-elles ? Les bénéfices grimpent-ils ? Les "
                   "analystes croient-ils encore (révisions des "
                   "estimations) ? Le dividende est-il conservé ?")
    st.success("**Verdict 🟢** = décote possiblement passagère · "
               "**🟠** = un signal d'alerte · **🔴** = érosion probable, "
               "la prudence s'impose.")

    st.markdown("#### 🗺️ 4 · La méthode en 4 étapes")
    st.markdown(
        "1. **Galerie des listes** → repérer les valeurs dans les zones "
        "vertes (décote) d'une liste que tu suis.\n"
        "2. **Ouvrir la fiche** (↗) → regarder le canal : la décote est-elle "
        "rare ou fréquente pour cette valeur ?\n"
        "3. **Lire le verdict 🪤** et le score qualité : est-ce l'aubaine ou "
        "le piège ?\n"
        "4. **Décider** : 🟢 + décote forte + croissance cohérente → à "
        "étudier sérieusement. Sinon → passer son chemin, il y aura "
        "d'autres occasions.")

    st.markdown("#### ⏳ 5 · Et sur 1 à 2 ans ?")
    st.markdown(
        "Une décote peut **durer des mois** avant de se corriger — c'est "
        "pourquoi l'outil raisonne sur un horizon de **1 à 2 ans**, pas sur "
        "quelques jours. Trois règles d'or :")
    st.markdown(
        "- **Diversifier** : jamais tout sur une valeur, même en 🟢 "
        "(l'outil se trompe parfois).\n"
        "- **Suivre l'actualité** de l'entreprise (fiche → actualités et "
        "prochains résultats) : la décote se corrige quand la raison de la "
        "baisse disparaît.\n"
        "- **Être patient** : le verdict dit « le risque semble faible », "
        "pas « le cours va remonter le mois prochain ».")

    st.caption("⚠️ L'outil aide à **comprendre**, il ne décide pas à ta "
               "place : données Yahoo Finance, parfois incomplètes, à "
               "recouper avant toute décision. Ce n'est pas un conseil "
               "en investissement.")


def render_glossary() -> None:
    """Glossaire : sections repliables, recherche et cartes (Réglages et
    page dédiée). Style inspiré de l'aide GED : bleus #1d6fa5 / #10456a,
    cartes blanches bordées, tableaux à en-tête dégradé."""
    st.markdown(
        "<style>"
        ".gcard{border:1px solid #c5d4e3;border-left:4px solid #1d6fa5;"
        "border-radius:8px;padding:8px 14px;margin-bottom:0.45rem;"
        "background:#fff;box-shadow:0 1px 3px rgba(16,69,106,.10)}"
        ".gcard .gterm{font-weight:700;color:#10456a;font-size:0.95rem}"
        ".gcard .gdef{font-size:0.85rem;line-height:1.55;color:#1e293b;"
        "margin-top:2px}"
        ".gtable{border-collapse:collapse;width:100%;font-size:0.82rem;"
        "margin-top:6px;background:#fff}"
        ".gtable th{background:linear-gradient(180deg,#dcebf8,#c9dff1);"
        "color:#10456a;border:1px solid #b6c6d8;border-bottom:2px solid "
        "#1d6fa5;padding:5px 8px;text-align:left}"
        ".gtable td{border:1px solid #c9dff1;padding:5px 8px;"
        "vertical-align:top}"
        ".gtable tr:nth-child(even) td{background:#f7fafd}"
        ".gtable td.gk{font-weight:600;white-space:nowrap}"
        "</style>", unsafe_allow_html=True)
    search = st.text_input("🔍 Rechercher un terme", "").strip().lower()
    if search:
        st.caption(f"Filtrage sur « {search} » — videz le champ pour tout "
                   "afficher.")
    for section, entries in GLOSSARY:
        visible = [(t, d) for t, d in entries
                   if not search or search in t.lower()
                   or search in d.lower() or search in section.lower()]
        if not visible:
            continue
        icon, color = GLOSSARY_SECTION_STYLES.get(section, ("📖", "#1a1a2e"))
        label = (f"{icon} {section} · {len(visible)} terme"
                 f"{'s' if len(visible) > 1 else ''}")
        with st.expander(label, expanded=bool(search)):
            for term, definition in visible:
                term_icon = GLOSSARY_TERM_ICONS.get(term, "•")
                st.markdown(
                    f"<div class='gcard' style='border-left-color:{color}'>"
                    f"<div class='gterm'>{term_icon} {term}</div>"
                    f"<div class='gdef'>{definition}</div></div>",
                    unsafe_allow_html=True)


def view_glossary_page() -> None:
    """Glossaire seul, accessible depuis les bandeaux de la fiche."""
    st.subheader("📖 Glossaire")
    render_glossary()



def _cagr_label(s: pd.Series) -> str:
    """Taux de progression annualisé d'une série, vide si non calculable."""
    if len(s) < 2:
        return ""
    first, last = float(s.iloc[0]), float(s.iloc[-1])
    if first > 0 and last > 0:
        cagr = (last / first) ** (1 / (len(s) - 1)) - 1
        return f"{cagr * 100:+.0f} %/an"
    return ""


def dividend_ttm(s: pd.Series) -> float:
    """Somme des versements des 12 derniers mois, ancrée sur le dernier
    versement ; si la fenêtre contient deux paiements annuels (drift
    < 365 j), le plus ancien est retiré (artefact de doublon)."""
    if s.empty:
        return 0.0
    today = pd.Timestamp.now().normalize()
    annual = s.groupby(s.index.year).sum()
    done = annual[annual.index < today.year]
    peak = float(done.tail(3).max()) if len(done) else 0.0
    win = s[s.index > s.index[-1] - pd.Timedelta(days=365)]
    if peak > 0 and float(win.sum()) > 1.25 * peak and len(win) > 1:
        win = win.iloc[1:]
    return float(win.sum())


def view_backtest() -> None:
    st.subheader("🧪 Backtest des décotes")
    st.caption("À chaque date passée, le canal est recalculé en ne voyant "
               "que les prix antérieurs (fenêtre expanding) : signal = "
               "z-score sous le seuil. Performance mesurée = cours futur "
               "à 6/12/24 mois. Le marché = médiane de toutes les "
               "évaluations de l'univers sur les mêmes périodes. Limites : "
               "les fondamentaux ne sont pas historisés (le score "
               "Opportunité complet ne peut pas être rejoué) et "
               "l'univers actuel introduit un biais de survivant.")
    lists = load_settings().get("lists", {})
    universe = st.selectbox("Univers backtesté",
                            ["Toutes les valeurs"] + list(lists))
    if universe == "Toutes les valeurs":
        tickers = sorted(all_ticker_names())
    else:
        tickers = list(lists.get(universe, []))
    tickers = [t for t in tickers if get_prices(t, None) is not None]
    if not tickers:
        st.warning("Aucun historique de prix pour cet univers.")
        return
    st.caption(f"{len(tickers)} valeurs · une évaluation par mois · "
               "premier calcul long (cache ensuite).")

    @st.cache_data(show_spinner=False)
    def run(tickers_key: tuple) -> list[dict]:
        dfs = {t: get_prices(t, None) for t in tickers_key}
        return backtest_collect({t: d for t, d in dfs.items() if d is not None})

    if st.button("▶️ Lancer le backtest", type="primary"):
        with st.spinner(f"Rejeu du canal sur {len(tickers)} valeurs…"):
            st.session_state["bt_records"] = run(tuple(tickers))
    records = st.session_state.get("bt_records")
    if not records:
        st.info("Cliquez sur ▶️ Lancer le backtest.")
        return
    rows = backtest_aggregate(records)
    if not rows:
        st.warning("Pas assez d'historique pour un seul signal.")
        return
    res = pd.DataFrame(rows)
    res["écart (pts)"] = ((res["median_signal"]
                           - res["median_marche"]) * 100).round(1)
    res["réussite"] = (res["reussite"] * 100).round(0).astype(int).astype(str) + " %"
    res["signal (médiane)"] = (res["median_signal"] * 100).round(1)
    res["marché (médiane)"] = (res["median_marche"] * 100).round(1)
    res["tendance (médiane)"] = res["median_tendance"].round(1)
    st.markdown("**Résultats par seuil de décote et horizon :**")
    st.dataframe(res[["seuil", "horizon", "signaux", "evaluables", "valeurs",
                      "réussite", "signal (médiane)", "marché (médiane)",
                      "écart (pts)", "tendance (médiane)"]],
                 use_container_width=True, hide_index=True)
    st.caption("Lecture : « écart (pts) » = médiane des rendements des "
               "signaux moins médiane du marché, en points de %. "
               "« tendance » = croissance annuelle médiane du canal au "
               "moment du signal (rendement attendu si retour à la "
               "tendance).")

    sig = pd.DataFrame(records)
    sig = sig[sig["zscore"] <= -1]
    if not sig.empty:
        st.markdown("**Signaux ≤ −1σ par valeur :**")
        grp = (sig.groupby("ticker")
               .agg(signaux=("zscore", "size"),
                    premiere=("date", "min"), derniere=("date", "max"),
                    r12=("r252", "median"))
               .reset_index())
        grp["r12"] = (grp["r12"] * 100).round(1)
        grp.columns = ["ticker", "signaux", "1er signal", "dernier signal",
                       "12 mois (médiane %)"]
        st.dataframe(grp, use_container_width=True, hide_index=True)


def view_settings() -> None:
    s = load_settings()
    tab_zones, tab_ind, tab_cons, tab_src, tab_glo = st.tabs(
        ["🏞️ Zones & graphique", "📊 Indicateurs", "🧑‍💼 Consensus analystes",
         "🔑 Sources de données", "📖 Glossaire"])

    with tab_glo:
        render_glossary()

    with tab_zones:
        st.markdown(":blue[**🎚️ Seuils des zones**]")
        st.caption("Les seuils σ classent la position actuelle du cours par rapport à la "
                   "régression : zone colorée, compteurs, listes automatiques et filtres.")
        col1, col2 = st.columns(2)
        s["strong_sigma"] = col1.number_input("Seuil zone forte (±σ)", min_value=0.5,
                                              max_value=3.0, step=0.1,
                                              value=float(s["strong_sigma"]))
        s["extreme_sigma"] = col2.number_input("Seuil zone extrême (±σ)", min_value=1.0,
                                               max_value=4.0, step=0.1,
                                               value=float(s["extreme_sigma"]))
        st.markdown(":blue[**🎨 Couleurs des zones**]")
        with st.container(border=True):
            cols = st.columns(6)
            for i, key in enumerate(ZONE_LABELS):
                s["colors"][key] = cols[i].color_picker(
                    ZONE_LABELS[key], s["colors"].get(key, "#888888"),
                    key=f"color_{key}")
        st.markdown(":blue[**🚀 Profils de croissance**]")
        st.caption("Classement selon la croissance annuelle du bénéfice par "
                   "action (BPA) : médiane des ~3 derniers exercices (états "
                   "financiers), sinon dernier exercice (Yahoo) — à distinguer "
                   "de la **tendance** du canal, qui est la pente du **cours** : "
                   "les deux peuvent différer fortement pour une même valeur.")
        col1, col2 = st.columns(2)
        s["growth"]["hyper_min"] = col1.slider("🚀 Hypercroissance à partir de (%/an)",
                                               5.0, 50.0, float(s["growth"]["hyper_min"]), 1.0)
        s["growth"]["growth_min"] = col2.slider("📈 Croissance à partir de (%/an)",
                                                0.0, 20.0, float(s["growth"]["growth_min"]), 1.0)

    with tab_ind:
        st.caption("Ces couleurs et seuils s'appliquent aux tuiles de la vue Analyse et "
                   "aux cellules des tableaux. Exceptions : le **P/E** et le **z-score** "
                   "suivent la couleur de la zone du cours (onglet Zones & graphique).")
        cr = s.setdefault("colors_rules", {})
        with st.container(border=True):
            cols = st.columns(3)
            cr["good"] = cols[0].color_picker("Bonne valeur", cr.get("good", "#2ecc71"),
                                              key="rule_good")
            cr["mid"] = cols[1].color_picker("Moyenne", cr.get("mid", "#f1c40f"),
                                             key="rule_mid")
            cr["bad"] = cols[2].color_picker("Mauvaise valeur", cr.get("bad", "#e74c3c"),
                                             key="rule_bad")
        st.markdown(":blue[**🔔 Seuils**] — « bon » = bonne valeur (vert), "
                    "« mauvais » = préoccupante (rouge), entre les deux : jaune. "
                    "Pour P/E, Dette/FP et Bêta, « bon » est un maximum (≤) ; "
                    "pour les autres, un minimum (≥).")
        mr = s.setdefault("metric_rules", {})
        label_to_key = {label: key for label, key, _ in RULE_DEFS}
        rule_rows = pd.DataFrame([
            {"Indicateur": label,
             "bon": float(mr.get(key, RULE_DEFAULTS[key])["good"]),
             "mauvais": float(mr.get(key, RULE_DEFAULTS[key])["bad"])}
            for label, key, _ in RULE_DEFS
        ])
        edited_rules = st.data_editor(
            rule_rows, hide_index=True, num_rows="fixed",
            disabled=["Indicateur"], key="rules_editor",
            column_config={
                "bon": st.column_config.NumberColumn(
                    "bon", step=0.5, help="seuil « bonne valeur » (vert)"),
                "mauvais": st.column_config.NumberColumn(
                    "mauvais", step=0.5, help="seuil « préoccupant » (rouge)"),
            })
        for _, row in edited_rules.iterrows():
            key = label_to_key[row["Indicateur"]]
            rule = mr.setdefault(key, dict(RULE_DEFAULTS[key]))
            if row["bon"] is not None and not pd.isna(row["bon"]):
                rule["good"] = float(row["bon"])
            if row["mauvais"] is not None and not pd.isna(row["mauvais"]):
                rule["bad"] = float(row["mauvais"])

    with tab_cons:
        st.caption("Couleur de la recommandation dans la ligne consensus (vue Analyse) "
                   "et la colonne « Consensus » des tableaux. Le potentiel de l'objectif "
                   "moyen suit les couleurs de lecture (onglet Indicateurs) : vert ≥ 0, "
                   "rouge < 0.")
        cc = s.setdefault("colors_consensus", {})
        cols = st.columns(5)
        for i, (key, label) in enumerate(REC_FR.items()):
            cc[key] = cols[i].color_picker(label, cc.get(key, "#555555"),
                                           key=f"cons_{key}")

    with tab_src:
        st.caption("Clé optionnelle pour EODHD, qui fournit un historique de BNA "
                   "longue durée (~15 exercices) là où Yahoo s'arrête à ~4. La clé "
                   "reste stockée localement dans data/settings.json (non versionné). "
                   "L'historique s'importe une fois pour toutes, puis l'interface "
                   "lit le cache local : aucun appel API au fil de l'eau.")
        s["eodhd_api_key"] = st.text_input(
            "Clé API EODHD", value=s.get("eodhd_api_key", ""), type="password",
            help="Créée sur eodhd.com (offre payante ou essai).")
        if st.button("⬇️ Importer l'historique EODHD (toutes les valeurs suivies)"):
            if not (s.get("eodhd_api_key") or "").strip():
                st.error("Renseignez d'abord la clé API EODHD ci-dessus, "
                         "puis enregistrez les réglages.")
            else:
                save_settings(s)
                tickers = sorted(all_ticker_names())
                progress = st.progress(0.0, text="Import EODHD...")
                results = []
                for i, t in enumerate(tickers):
                    results.extend(eodhd_importer.import_universe([t], pause=0.0))
                    progress.progress((i + 1) / len(tickers),
                                      text=f"Import EODHD... {t}")
                ok = [t for t, status in results if status.startswith("OK")]
                st.cache_data.clear()
                st.success(f"Import terminé : {len(ok)}/{len(tickers)} valeurs.")
                for t, status in results:
                    if not status.startswith("OK"):
                        st.caption(f"{t} : {status}")

        st.markdown("---")
        st.caption("Candidats PEA : univers élargi « actions Euronext Paris "
                   "≥ 50 M€ de capitalisation », récupéré via le screener "
                   "Yahoo (aucun abonnement). Générer / rafraîchir le fichier : "
                   "`python scripts/fetch_pea_universe.py`")
        extra = load_extra_universe()
        n_extra = len(extra.get("tickers", {}))
        fetched = extra.get("fetched_at", "")
        if n_extra:
            st.caption(f"**{n_extra} candidat(s)** dans "
                       f"`data/universe_extra.json`"
                       + (f" (récupéré le {fetched[:10]})." if fetched else "."))
        else:
            st.caption("Aucun fichier de candidats — lancez d'abord le script.")
        s["include_candidates"] = st.checkbox(
            "Inclure les candidats PEA dans « Toutes les valeurs », la "
            "gestion et la recherche",
            value=s.get("include_candidates", False),
            help="Les candidats ne sont pas « suivis » : pas de zone ni de "
                 "tendance calculée tant qu'ils ne sont pas ajoutés à une "
                 "liste ; les historiques se téléchargent à la demande, "
                 "page affichée par page.")

    if st.button("💾 Enregistrer les réglages"):
        save_settings(s)
        st.cache_data.clear()
        st.rerun()


def _wpx(px: int) -> dict:
    """width= natif en pixels si la version de Streamlit le supporte."""
    params = inspect.signature(st.selectbox).parameters
    return {"width": px} if "width" in params else {}


def inject_css() -> None:
    """Compactage global : barre supérieure masquée, hauteur des champs
    réduite, puces multiselect vertes. Injecté depuis une iframe de
    composant qui écrit la feuille de style dans la page principale :
    toutes les voies HTML classiques (st.markdown, st.html) sont
    nettoyées par DOMPurify dans les versions récentes de Streamlit."""
    css = (
        "[data-testid='stHeader'] {display: none;}"
        ".block-container {padding-top: 0.7rem; padding-bottom: 1.2rem;}"
        "[data-testid='stVerticalBlock'] {gap: 0.45rem;}"
        "[data-testid='stExpander'] {margin-top: 0.1rem; margin-bottom: 0.1rem;}"
        "[data-testid='stDataFrame'] {margin-top: 0.1rem;}"
        "[data-testid='stTabs'] [data-baseweb='tab'] {padding: 4px 10px;}"
        ".stApp div[data-baseweb='select'] > div"
        " {min-height: 1.9rem !important; padding-top: 2px !important;"
        " padding-bottom: 2px !important; font-size: 0.85rem !important;}"
        ".stApp input[type='text'], .stApp input[type='number']"
        " {min-height: 1.9rem !important; padding: 2px 8px !important;"
        " font-size: 0.85rem !important;}"
        ".stApp span[data-baseweb='tag']"
        " {background:#e8f5e9 !important; border:1px solid #a5d6a7 !important;"
        " color:#1b5e20 !important; font-size:0.78rem !important;"
        " padding:2px 6px !important;}"
        ".stApp span[data-baseweb='tag'] svg"
        " {width:0.9rem !important; height:0.9rem !important;}")
    js = ("<script>(function(){try{"
          "var d=window.parent.document;"
          "if(d.getElementById('app-compact')){return;}"
          "var s=d.createElement('style');"
          f"s.id='app-compact';s.textContent={json.dumps(css)};"
          "d.head.appendChild(s);"
          "}catch(e){}})()</script>")
    components.html(js, height=0, scrolling=False)


def main() -> None:
    inject_css()
    st.sidebar.title("Screener PEA / PEA-PME")
    st.sidebar.caption(f"{len(all_ticker_names())} valeurs suivies · v.compact")
    if st.sidebar.button("🔄 Actualiser les données", use_container_width=True):
        st.cache_data.clear()
        diskcache.clear()
        st.rerun()
    st.session_state["years"] = None
    st.session_state["years_label"] = "Max"

    query = st.query_params
    focus = query.get("fiche") or query.get("ticker")
    if query.get("gest_del"):
        remove_member(query.get("gest_list", ""), query["gest_del"])
        query["view"] = "gestion"
        del query["gest_del"]
        del query["gest_list"]
    if query.get("view") == "analyse" or query.get("fiche"):
        view_analysis(focus_ticker=focus)
    elif query.get("view") == "glossaire":
        view_glossary_page()
    elif query.get("view") == "gestion":
        view_manage()
    else:
        view = st.sidebar.radio("Vue", ["📖 Principe", "Analyse d'une valeur",
                                        "Galerie des listes",
                                        "🧪 Backtest",
                                        "Gestion des listes", "Réglages"])
        if view == "📖 Principe":
            view_principle()
        elif view == "Analyse d'une valeur":
            view_analysis(focus_ticker=focus)
        elif view == "Galerie des listes":
            view_gallery()
        elif view == "🧪 Backtest":
            view_backtest()
        elif view == "Gestion des listes":
            view_manage()
        else:
            view_settings()

    st.sidebar.markdown("---")
    st.sidebar.caption("[Logos provided by Logo.dev](https://logo.dev)")


main()