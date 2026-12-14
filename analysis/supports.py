"""Détection automatique de supports horizontaux sur l'historique des cours.

Les niveaux sont calculés en échelle logarithmique : creux locaux
regroupés par proximité (±3 % en log) ; un niveau n'est retenu qu'après
≥ 3 touches, sa solidité étant le nombre de touches et la fraîcheur du
dernier test.

Rappel : ces niveaux reflètent le passé et perdent leur sens après un
changement de régime de la société (même biais que le canal).
"""

import math

import pandas as pd

PIVOT_WINDOW = 120          # séances (~6 mois) de part et d'autre d'un creux
CLUSTER_TOLERANCE = 0.03    # regroupement des creux à ±3 % (log)
MIN_TOUCHES = 3             # touches minimales pour valider un niveau
MAX_LEVELS = 3              # niveaux horizontaux tracés au maximum


def _pivot_low_indices(close: pd.Series, window: int = PIVOT_WINDOW) -> list[int]:
    """Indices des minimaux locaux (plus bas que `window` séances voisines)."""
    values = close.to_numpy(dtype=float)
    half = window // 2
    pivots = []
    for i in range(half, len(values) - half):
        segment = values[i - half:i + half + 1]
        if values[i] == segment.min() and segment.argmin() == half:
            pivots.append(i)
    return pivots


def horizontal_supports(df: pd.DataFrame, window: int = PIVOT_WINDOW,
                        tolerance: float = CLUSTER_TOLERANCE,
                        min_touches: int = MIN_TOUCHES,
                        max_levels: int = MAX_LEVELS) -> list[dict]:
    """Niveaux horizontaux solides, triés du plus solide au plus faible.

    Retourne [{'price', 'touches', 'last'}] ; « last » est la date du
    dernier test du niveau.
    """
    pivots = _pivot_low_indices(df["close"], window)
    if len(pivots) < min_touches:
        return []
    levels: list[dict] = []
    for i in pivots:
        price = float(df["close"].iloc[i])
        date = df["date"].iloc[i]
        for level in levels:
            if abs(math.log(price / level["price"])) <= math.log1p(tolerance):
                level["touches"] += 1
                if date > level["last"]:
                    level["last"] = date
                break
        else:
            levels.append({"price": price, "touches": 1, "last": date})
    solid = [level for level in levels if level["touches"] >= min_touches]
    solid.sort(key=lambda level: (-level["touches"],
                                  -pd.Timestamp(level["last"]).value))
    return solid[:max_levels]


