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

Quatre vues :
- **Analyse d'une valeur** : recherche (ticker ou nom), liste déroulante,
  graphique interactif du canal (zoom, survol) avec le nom de la société
  en titre, indicateur de profil de croissance, indicateurs clés (bêta,
  P/E, rendement, dette, marges, ROE, z-score), gestion des listes
  personnalisées dans la barre latérale.
- **Galerie des listes** : tous les graphiques de la liste choisie côte
  à côte (listes stockées dans `data/lists.json`), filtres par zone,
  tendance minimale et profil de croissance, et **listes automatiques**
  par zone (Décote extrême, Décote, Surcote, Surcote extrême) calculées
  sur toutes les valeurs suivies.
- **Gestion des listes** : création, renommage, suppression de listes,
  édition des membres, et tableau des fondamentaux (cours, P/E,
  rendement, dette/FP, marges, ROE, croissances CA et bénéfices, bêta,
  z-score, zone, tendance) triable par colonne.
- **Réglages** : seuils σ des zones (forte, extrême), couleurs de chaque
  zone (appliquées aux graphiques, compteurs et listes), seuils des
  profils de croissance. Sauvegardés dans `data/settings.json`.

Profils de croissance (croissance annuelle du CA, Yahoo) :
🚀 Hypercroissance ≥ 20 %/an · 📈 Croissance ≥ 5 %/an · 🐢 Croissance
faible en dessous (seuils modifiables dans Réglages).

Autres fonctionnalités :
- **Consensus analystes** : recommandation (colorée : vert = achat,
  rouge = vente, jaune = conserver — couleurs configurables), objectif
  moyen (avec potentiel vs cours) et nombre d'analystes (Yahoo) en vue
  analyse, colonnes « Consensus » / « Potentiel % » dans les tableaux.
- **Couleurs de lecture configurables** (Réglages) : seuils bon/moyen/
  mauvais pour marge op., ROE, rendement, croissances, P/E, dette/FP et
  bêta — appliqués aux tuiles de la vue analyse et aux cellules des
  tableaux.
- **Décote extrême : examiner la raison** — en décote extrême, la vue
  analyse affiche un bloc de contexte : variation 52 semaines, écart au
  plus haut, P/E forward vs trailing, croissances attendues, actualités
  récentes cliquables et business model de la société.
- **Score screener** (0-6) affiché en vue analyse (détail des critères
  dans un expander), en badge dans la galerie et en colonne des tableaux.
- **Recherche restreinte à une liste** : la vue analyse permet de
  limiter la recherche aux valeurs d'une liste choisie.
- **Filtres de galerie** regroupés dans un expander, avec compteur
  « X valeurs affichées sur Y · N filtre(s) actif(s) ».
- **Historique du P/E** (expander en vue analyse) : P/E reconstitué à
  partir des EPS annuels Yahoo (~4 exercices, pas 10 ans) avec médiane
  et P/E actuel.
- **Alertes de changement de zone** : la galerie compare l'état actuel
  des zones au dernier relevé (`data/zones_snapshot.json`) et liste les
  valeurs qui ont changé de zone ; bouton « Marquer comme vu » pour
  figer l'état.
- **Galerie** : au-delà de 12 valeurs, choix entre graphiques paginés
  (12 par page) et tableau compact des fondamentaux.

Les logos des sociétés sont téléchargés (favicon Google, puis
DuckDuckGo, puis Clearbit) et mis en cache dans `data/logos/` ; à défaut,
un badge avec les initiales de la valeur est affiché.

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

## Historique et fenêtre du canal

Les prix sont importés **depuis l'introduction en bourse** (`period="max"`,
souvent 20-30 ans chez Yahoo, moins pour les introductions récentes).
La **fenêtre du canal** (10 / 20 / 30 ans ou Max) se choisit dans la barre
latérale de l'interface et s'applique à l'analyse et à la galerie ; la
régression est recalculée sur la fenêtre. Pour étendre des CSV existants
importés avant ce changement : relancez `python scripts\import_universe.py`
(les fichiers sont réécrits) ou supprimez `data\prices\`.

Attention : sur 20-30 ans, la droite de régression intègre des changements
structurels (périmètre, sectorisation, crises) — la décote y est plus
indicative que sur 10 ans.

## Limites connues (Yahoo Finance)

- Fondamentaux des petites valeurs parfois absents ou approximatifs (à
  recouper avec les rapports annuels).
- Les PME renommées ou rachetées changent de ticker ou disparaissent.
- Pas d'historique de BNA > 4 exercices : la décote P/E vs médiane 10 ans
  nécessitera une source de données plus complète (ex. EODHD).
