# Finances — Screener PEA / PEA-PME

Atelier d'analyse quantitative pour un investisseur de moyen/long terme sur
les valeurs françaises éligibles PEA / PEA-PME :

- **Import** de données Yahoo Finance : prix 10 ans + fondamentaux (bilan,
  compte de résultat, cashflow), stockés en CSV/JSON locaux
- **Screener** combinant bêta, endettement, marges, ROE, rendement du dividende
  et position dans le canal long terme
- **Canaux de régression logarithmique** ±1σ / ±2σ en échelle log (PNG par valeur)

Outil personnel d'aide à la décision : ceci n'est pas un conseil en
investissement.

## Installation

```bash
pip install -r requirements.txt
```

Sous Windows, si `pip` n'est pas reconnu :

```bat
python -m pip install -r requirements.txt
```

## Usage

```bash
python3 scripts/import_universe.py                        # import univers complet, 10 ans
python3 scripts/import_universe.py --tickers AI.PA,TE.PA  # valeurs spécifiques
python3 scripts/channels.py                               # canaux de régression (PNG)
python3 - <<'EOF'
import sys; sys.path.insert(0, '.')
from pathlib import Path
from analysis.screener import screen
screen(Path('data')).to_csv('data/screening.csv', index=False)
EOF
```

## Interface graphique

```bash
streamlit run app/app.py
```

Deux vues :
- **Analyse d'une valeur** : recherche (ticker ou nom), liste déroulante,
  graphique interactif du canal (zoom, survol) avec le nom de la société
  en titre, indicateurs clés (bêta, P/E, rendement, dette, marges, ROE,
  z-score), gestion des listes personnalisées dans la barre latérale.
- **Galerie des listes** : tous les graphiques de la liste choisie côte
  à côte (listes stockées dans `data/lists.json`).

Les données d'une valeur manquante sont importées automatiquement au
premier affichage.

## Import de watchlists (courtier / TradingView)

```bash
python scripts\import_watchlists.py --dir chemin\vers\mes_csv --validate
```

Lit tous les `.csv` du dossier (colonnes « Nom » et « Symbole »), un fichier
= une liste (nom du fichier avant `_Watchlist`). Comme les tickers des
courtiers diffèrent souvent de ceux de Yahoo (`HRMS.PA` -> `RMS.PA` pour
Hermès, `AIRP.PA` -> `AI.PA` pour Air Liquide...), `--validate` vérifie
chaque ticker : alias connus, puis recherche par nom en secours, et écarte
les valeurs introuvables avec un message. Sortie : `data/watchlists.json`,
chargée automatiquement par l'interface (listes visibles dans la galerie,
valeurs disponibles dans la recherche).

## Univers

`config/universe.py` contient ~86 valeurs SBF 120 (+ quelques PEA-PME)
dont les tickers ont été vérifiés sur Yahoo Finance. Les valeurs délistées
ou mal mappées par Yahoo (Vallourec, Vusion, Emeis...) sont écartées et
documentées en tête de fichier.

## Structure

```
config/universe.py      univers suivi (tickers, segment PEA/PEA-PME, style)
importer/               prix + fondamentaux + stockage
analysis/               canal de régression log, screener
scripts/                points d'entrée CLI
data/                   sorties (non versionnées)
```

## Limites connues (Yahoo Finance)

- Fondamentaux des petites valeurs parfois absents ou approximatifs (à
  recouper avec les rapports annuels).
- Les PME renommées ou rachetées changent de ticker ou disparaissent.
- Pas d'historique de BNA > 4 exercices : la décote P/E vs médiane 10 ans
  nécessitera une source de données plus complète (ex. EODHD).
