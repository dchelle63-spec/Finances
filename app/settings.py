"""Réglages utilisateur : couleurs des zones, seuils σ, profils de croissance.

Stockés dans data/settings.json, appliqués partout dans l'interface
(graphiques, compteurs, filtres, tableaux).
"""

import copy
import json
from pathlib import Path

SETTINGS_FILE = Path(__file__).resolve().parent.parent / "data" / "settings.json"

def read_json(path: Path):
    """Lit un JSON local : UTF-8 d'abord, repli ANSI Windows (cp1252).

    Les fichiers data/ peuvent avoir été écrits par Excel ou Notepad en
    ANSI ; Python 3.15 lit l'UTF-8 par défaut, d'où ce repli.
    """
    for enc in ("utf-8", "cp1252", "latin-1"):
        try:
            return json.loads(path.read_text(encoding=enc))
        except UnicodeDecodeError:
            continue
    return json.loads(path.read_text(encoding="utf-8", errors="replace"))


DEFAULTS = {
    "strong_sigma": 1.0,
    "extreme_sigma": 2.0,
    "gallery": {"cols_per_row": 2},
    "eodhd_api_key": "",
    "colors": {
        "extreme_low": "#e74c3c",
        "strong_discount": "#2ecc71",
        "discount": "#7dd87d",
        "premium": "#f1c40f",
        "strong_premium": "#e67e22",
        "extreme_high": "#e74c3c",
    },
    "growth": {"hyper_min": 20.0, "growth_min": 5.0},
    "colors_rules": {"good": "#2ecc71", "mid": "#f1c40f", "bad": "#e74c3c"},
    "colors_consensus": {
        "strong_buy": "#1e8449", "buy": "#2ecc71", "hold": "#f1c40f",
        "underperform": "#e67e22", "sell": "#e74c3c",
    },
    "metric_rules": {
        "marge_op": {"good": 10.0, "bad": 5.0},
        "roe": {"good": 12.0, "bad": 8.0},
        "rendement": {"good": 3.0, "bad": 1.0},
        "croissance": {"good": 10.0, "bad": 0.0},
        "pe": {"good": 15.0, "bad": 25.0},
        "dette": {"good": 50.0, "bad": 120.0},
        "beta": {"good": 0.8, "bad": 1.2},
        "tendance": {"good": 5.0, "bad": 0.0},
    },
}


_CACHE: dict = {"key": None, "value": None}


def load_settings() -> dict:
    """Réglages fusionnés (défauts + utilisateur), cache disque par mtime.

    Une copie est renvoyée : les réglages ne sont persistés que par
    save_settings, ce qui évite qu'une mutation locale modifie le cache.
    """
    if SETTINGS_FILE.exists():
        stat = SETTINGS_FILE.stat()
        key = (stat.st_mtime_ns, stat.st_size)
    else:
        key = None
    if _CACHE["key"] == key and _CACHE["value"] is not None:
        return copy.deepcopy(_CACHE["value"])
    settings = json.loads(json.dumps(DEFAULTS))
    if SETTINGS_FILE.exists():
        user = read_json(SETTINGS_FILE)
        for key_name, value in user.items():
            if isinstance(value, dict) and isinstance(settings.get(key_name), dict):
                settings[key_name].update(value)
            else:
                settings[key_name] = value
    _CACHE["key"] = key
    _CACHE["value"] = settings
    return copy.deepcopy(settings)


def save_settings(settings: dict) -> None:
    SETTINGS_FILE.parent.mkdir(parents=True, exist_ok=True)
    SETTINGS_FILE.write_text(json.dumps(settings, indent=2, ensure_ascii=False))
    stat = SETTINGS_FILE.stat()
    _CACHE["key"] = (stat.st_mtime_ns, stat.st_size)
    _CACHE["value"] = copy.deepcopy(settings)
