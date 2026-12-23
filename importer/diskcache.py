"""Cache disque persistant pour les données Yahoo (data/cache/).

Contrairement au cache Streamlit (perdu à chaque redémarrage), ce cache
survit aux sessions : les fondamentaux, événements et news ne sont
re-téléchargés que lorsque leur durée de validité est dépassée. Les
réponses vides ne sont pas mises en cache, pour retenter plus tard.
"""

import pickle
import time
from pathlib import Path

CACHE_DIR = Path(__file__).resolve().parent.parent / "data" / "cache"


def _path(name: str) -> Path:
    return CACHE_DIR / f"{name}.pkl"


def load(name: str, max_age_hours: float):
    path = _path(name)
    if not path.exists():
        return None
    age_hours = (time.time() - path.stat().st_mtime) / 3600
    if age_hours > max_age_hours:
        return None
    try:
        return pickle.loads(path.read_bytes())
    except Exception:  # noqa: BLE001
        return None


def save(name: str, payload) -> None:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    _path(name).write_bytes(pickle.dumps(payload))


def clear() -> int:
    """Supprime tous les caches disque ; retourne le nombre de fichiers."""
    count = 0
    for path in CACHE_DIR.glob("*.pkl"):
        path.unlink(missing_ok=True)
        count += 1
    return count
