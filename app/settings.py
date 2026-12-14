"""Réglages utilisateur : couleurs des zones, seuils σ, profils de croissance.

Stockés dans data/settings.json, appliqués partout dans l'interface
(graphiques, compteurs, filtres, tableaux).
"""

import json
from pathlib import Path

SETTINGS_FILE = Path(__file__).resolve().parent.parent / "data" / "settings.json"

DEFAULTS = {
    "strong_sigma": 1.0,
    "extreme_sigma": 2.0,
    "colors": {
        "extreme_low": "#e74c3c",
        "strong_discount": "#2ecc71",
        "discount": "#7dd87d",
        "premium": "#f1c40f",
        "strong_premium": "#e67e22",
        "extreme_high": "#e74c3c",
    },
    "growth": {"hyper_min": 20.0, "growth_min": 5.0},
}


def load_settings() -> dict:
    settings = json.loads(json.dumps(DEFAULTS))
    if SETTINGS_FILE.exists():
        user = json.loads(SETTINGS_FILE.read_text())
        for key, value in user.items():
            if isinstance(value, dict) and isinstance(settings.get(key), dict):
                settings[key].update(value)
            else:
                settings[key] = value
    return settings


def save_settings(settings: dict) -> None:
    SETTINGS_FILE.parent.mkdir(parents=True, exist_ok=True)
    SETTINGS_FILE.write_text(json.dumps(settings, indent=2, ensure_ascii=False))
