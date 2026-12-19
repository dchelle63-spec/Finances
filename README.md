# Finances — Screener PEA / PEA-PME

Atelier d'analyse quantitative pour un investisseur de moyen/long terme sur
les valeurs françaises éligibles PEA / PEA-PME :

- **Import** de données Yahoo Finance : prix 10 ans + fondamentaux (bilan,
  compte de résultat, cashflow), stockés en CSV/JSON locaux
- **Screener** combinant bêta, endettement, marges et ROE (médiane des
  exercices), qualité du dividende (rendement vs moyenne 5 ans, couverture
  par le FCF, stabilité sur 5 ans) et position dans le canal long terme
- **Canaux de régression logarithmique** ±1σ / ±2σ en échelle log (PNG par valeur)
- **Interface Streamlit** : analyse par valeur, galerie de vignettes (taille
  réglable, mémorisée), fiche « métier » par société (secteur, capitalisation,
  P/B, P/S, payout…), contexte en cas de décote extrême (date d'entrée en zone,
  baisse depuis le sommet, signaux de dégradation, actualités), tableaux
  filtrables colonne par colonne (texte ou comparaisons >, <, =)
- **EODHD (optionnel)** : historique de BNA longue durée (~15 exercices) pour
  reconstituer un P/E sur 10 ans et plus, au-delà des ~4 exercices de Yahoo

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
python3 scripts/import_eodhd.py                           # BNA longue durée (clé EODHD requise)
python3 - <<'EOF'
import sys; sys.path.insert(0, '.')
from pathlib import Path
from analysis.screener import screen
screen(Path('data')).to_csv('data/screening.csv', index=False)
EOF
```

Chaque vignette de la galerie propose un lien « Ouvrir l'analyse dans un
nouvel onglet » ; l'analyse directe d'une valeur est aussi adressable par URL :
`?view=analyse&ticker=AI.PA`.

## Performance / cache

Deux niveaux de cache :

- **Mémoire** (Streamlit) : canaux de régression, réglages, listes —
  recalculés uniquement à expiration ou redémarrage.
- **Disque** (`data/cache/`, non versionné) : fondamentaux, événements,
  news, états financiers et historique P/E Yahoo survivent aux
  redémarrages — fondamentaux 6 h, événements 12 h, news 6 h, états
  financiers et P/E 7 jours. Les réponses vides ne sont pas mises en
  cache. Le bouton « 🔄 Actualiser les données » de la barre latérale
  vide les deux caches et re-télécharge tout.

## EODHD (optionnel)

Yahoo ne fournit que ~4 exercices de BNA. Avec une clé API EODHD
(Réglages → Sources de données, stockée localement dans `data/settings.json`),
`scripts/import_eodhd.py` préremplit `data/eodhd/` avec les EPS annuels ;
l'interface lit ce cache avant de retomber sur Yahoo.

## Interface graphique

```bash
streamlit run app/app.py
```

Quatre vues :
- **Analyse d'une valeur** : recherche (ticker ou nom, tapée directement
  dans la liste déroulante), **bandeau « 🎯 Opportunité 1-2 ans »**
  (note 0-5 combinant décote, score qualité, verdict piège à valeur,
  révisions des estimations et « bénéfices vs cours » — en tête de
  fiche), graphique
  interactif du canal (zoom, survol)
  avec le nom de la société en titre, ligne « ⚖️ Bénéfices vs cours »
  (décomposition de Bogle : tendance prix = fondamentaux — bénéfices +
  dividende — + re-rating du multiple ; croissance EPS médiane +
  rendement vs tendance prix), indicateur de
  profil de croissance, indicateurs clés (bêta, P/E, rendement, dette,
  marges, ROE, z-score).
- **Galerie des listes** : tous les graphiques de la liste choisie côte
  à côte (listes stockées dans `data/lists.json`), plus l'option
  **« Toutes les valeurs »** (univers entier suivi). La liste affichée
  par défaut est la première liste **⭐ favorite** (sinon « Favoris »,
  sinon la première liste) — jamais « Toutes les valeurs ». Le
  **tableau compact est paginé** : seuls les fondamentaux de la page
  affichée sont calculés. Filtres par zone, tendance minimale, note
  minimale, profil de croissance et « bénéfices vs cours » à seuil
  choisissable (croissance EPS + rendement vs tendance prix : ≥ −2 pts
  stricte, ≥ −5 pts souple, ≥ −10 pts élimine les tendances non adossées
  aux bénéfices). Le bouton
  **« 🎯 Opportunités »** (en-tête de la galerie) applique d'un clic la
  short-list : toutes les zones de décote + note ≥ 5 ★ + « bénéfices
  vs cours » (≥ −5 pts).
- **Gestion des listes** : création, renommage, suppression et favori
  dans un popover « ⚙️ Gérer » ; ajout de valeurs par un multiselect
  avec recherche, et retrait par le bouton ✖ à droite du nom dans le
  tableau des fondamentaux (cours, P/E,
  rendement, dette/FP, marges, ROE, croissances CA et bénéfices, bêta,
  z-score, zone, tendance) triable par colonne.
- **📖 Principe** : onglet pédagogique expliquant la méthode (soldes,
  décote, piège à valeur, horizon 1-2 ans) en langage simple.
- **Réglages** : seuils σ des zones (forte, extrême), couleurs de chaque
  zone (appliquées aux graphiques, compteurs et listes), seuils des
  profils de croissance, et **glossaire** des indicateurs (canal, z-score,
  zones, P/E, PEG, P/E forward, rendement, payout, Dette/FP, marge op.,
  ROE, score qualité, bénéfices vs cours, consensus, surprises de
  résultats, rachats/dilution…). Sauvegardés dans `data/settings.json`.

Profils de croissance (croissance annuelle du CA, Yahoo) :
Profils établis sur la croissance du bénéfice par action (médiane ~3
exercices) : 🚀 Hypercroissance ≥ 20 %/an · 📈 Croissance ≥ 5 %/an ·
🐢 Croissance faible en dessous (seuils modifiables dans Réglages).

Autres fonctionnalités :
- **Cohérence décote** (`analysis/screener.py::earnings_growth_median`) :
  compare la tendance prix long terme (pente du canal) à la croissance
  annuelle médiane du bénéfice par action (≤ 3 transitions, états
  financiers Yahoo) augmentée du rendement du dividende. Écart ≥ −2 pts :
  décote vraisemblablement excessive si décote (vert) ; −2 à −10 pts :
  croissance modérément inférieure (orange) ; < −10 pts : décote
  suspecte, risque de casse de régime (rouge).
- **Piège à valeur ? Qualité dans le temps** (vue analyse, expander
  « 🪤 ») : verdict 🟢/🟠/🔴 distinguant une décote passagère d'une
  érosion du modèle économique — évolution de la marge op., du ROE, des
  EPS et de la Dette/FP entre le premier et le dernier exercice
  disponible, FCF négatif, dividende non couvert ou coupé (12 mois vs
  pic), et **révisions des estimations EPS sur 90 jours** (exercice en
  cours et suivant) ; graphique marges / ROE / EPS par exercice (~4-5
  ans, Yahoo) et badges FCF/résultat net, couverture du dividende et
  payout.
- **Historique du dividende** (expander « 💵 ») : total versé par année
  sur 5 ans (barres), dernier versement, dividende sur 12 mois et
  progression première → dernière année complète.
- **Consensus analystes** : recommandation (colorée : vert = achat,
  rouge = vente, jaune = conserver — couleurs configurables), objectif
  moyen (avec potentiel vs cours) et nombre d'analystes (Yahoo) en vue
  analyse, colonnes « Consensus » / « Potentiel % » dans les tableaux.
- **Couleurs de lecture configurables** (Réglages) : seuils bon/moyen/
  mauvais pour marge op., ROE, rendement, croissances, P/E, dette/FP et
  bêta — appliqués aux tuiles de la vue analyse et aux cellules des
  tableaux.
- **Décote extrême : examiner la raison** — en décote extrême, la vue
  analyse affiche un bloc de contexte : date d'entrée en zone et baisse
  depuis le sommet précédent, prochains résultats, variation 52 semaines,
  écart au plus haut, P/E forward vs trailing, **signaux de dégradation
  détectés automatiquement** (dividende non couvert, recul du CA ou des
  bénéfices, P/E forward > trailing, dette élevée, cours au plus bas),
  objectif analystes, actualités récentes cliquables et business model.
- **Entreprise & données clés** (expander en vue analyse) : secteur,
  industrie, pays, effectif, capitalisation, chiffre d'affaires, flux
  libres, valeur comptable, P/B, P/S, EV/EBITDA, taux de distribution,
  rendement moyen 5 ans et description de l'activité.
- **Score qualité** (critères évaluables, affiché « X/N ») : bêta,
  dette/FP, marge op. et ROE en **médiane sur les exercices disponibles**
  (et non le seul dernier bilan), rendement ≥ 3 %, rendement ≥ **moyenne
  5 ans** du dividende, **dividende couvert par le FCF**, dividende
  **stable ou croissant sur 5 ans**, z-score ≤ 0. Affiché en vue analyse
  (détail des critères dans un expander), en badge dans la galerie et en
  colonne des tableaux ; l'écart rendement vs moyenne 5 ans apparaît en
  vue analyse et en colonne « Rend vs moy5 (pts) ».
- **Recherche restreinte à une liste** : la vue analyse permet de
  limiter la recherche aux valeurs d'une liste choisie.
- **Filtres de galerie** regroupés dans un expander repliable en haut de
  page : filtres principaux en 4 zones — 1) 🎯 opportunité min. (la
  synthèse, seule en tête) ; 2) les 5 critères numérotés du barème
  (1️⃣ qualité min., 2️⃣ décote/surcote (z-score, zones) : décote
  extrême ≤ −2σ, décote forte ≤ −1σ, décote, surcotes,
  3️⃣ « bénéfices vs cours », 4️⃣ piège à valeur 🟢⚪🟠🔴,
  5️⃣ révisions EPS 90 j) ; 3) consensus, profil de croissance,
  tendance min. par pas de 2 (2-30 %) ; 4) filtres par colonne du
  tableau, sur une seule ligne
  (texte « contient »
  ; numériques `>`, `>=`, `<`, `<=`, `=`). Le verdict « piège à valeur »
  est affiché en couleur dans le tableau (colonne Piège) et sur les
  vignettes (emoji après le badge 🎯). Favoris de filtres — le
  choix dans le selectbox « ⭐ Favori » applique le favori immédiatement,
  le popover « ⚙️ » regroupe la sauvegarde (nom + 💾), le renommage (✏️)
  et la suppression (🗑️) du favori sélectionné, un bouton « ↺ Tout effacer »
  réinitialise. L'en-tête tient sur une ligne : liste affichée, ⭐ Favori
  (application immédiate, 🗑️ suppression, champ + 💾 sauvegarde y
  compris les colonnes) ; l'expander « 🔎 Filtres » s'ouvre dessous,
  pleine largeur. Au-dessus des graphiques, une ligne
  décrit les filtres actifs (ex. « Zone : décote forte · P/E < 15 »).
  Les listes peuvent être marquées **⭐ favorites** (gestion des listes
  et galerie).
- **Historique du P/E** (expander en vue analyse) : P/E reconstitué à
  partir des EPS annuels, source EODHD (~15 exercices) si importée, sinon
  Yahoo (~4 exercices), avec médiane et P/E actuel.
- **Alertes de changement de zone** : la galerie compare l'état actuel
  des zones au dernier relevé (`data/zones_snapshot.json`) et liste les
  valeurs qui ont changé de zone ; bouton « Marquer comme vu » pour
  figer l'état.
- **Galerie** : au-delà de 12 valeurs, choix entre graphiques paginés
  (12 par page) et tableau compact des fondamentaux. Nombre de vignettes
  par ligne réglable (1 à 4, via une liste, mémorisé automatiquement) ;
  la hauteur des graphiques est proportionnelle à la largeur. Chaque
  vignette propose un lien « ↗ » pour ouvrir l'analyse dans un nouvel
  onglet.
- **Filtre unique** : un seul jeu de filtres (expander « 🔎 Filtres de
  la galerie ») pilote à la fois les graphiques et le tableau compact ;
  il n'y a pas de filtres distincts au niveau des tableaux. Les filtres
  par colonne du tableau sont dans l'expander galerie (texte
  « contient » ; numériques : `>`, `>=`, `<`, `<=`, `=`, ex. « >15 »).
  Un résumé des filtres actifs s'affiche au-dessus de l'affichage.
  Le choix Graphiques / Tableau compact est mémorisé et indépendant des
  filtres. Les tableaux affichent le nom de la valeur suivi d'une
  icône « ↗ » (LinkColumn) qui ouvre l'analyse dans un nouvel onglet.
  Dans la gestion
  des listes, un bouton « ✖ » à droite de la désignation retire la
  valeur de la liste. Les pourcentages (rendement, marges,
  ROE, payout) sont affichés avec une décimale et le signe %.
- **Tableaux** : colonne « Jour % » (variation du cours du jour, en
  vert/rouge/orange comme les graphiques) juste après « Cours (€) » ;
  filtrable.
- **⭐ Listes en vue analyse** : à droite du titre du graphique, un
  popover « ⭐ Listes (n) » montre les listes contenant la valeur
  (avec ✖ pour retirer) et permet de l'ajouter à une autre liste
  (selectbox + bouton). Les listes intégrées importées (PEA, PEA-PME…) peuvent
  être supprimées : elles sont mémorisées dans
  `deleted_lists` (settings) et ne sont pas recréées par l'import ;
  les recréer avec le même nom les restaure.
- **Galerie** : « Vignettes par ligne » est affiché à droite du choix
  Graphiques / Tableau compact et n'apparaît qu'en mode graphiques.
- **Candidats PEA** : univers élargi « actions Euronext Paris ≥ 50 M€
  de capitalisation » généré par `scripts/fetch_pea_universe.py` (screener
  Yahoo, aucun abonnement) dans `data/universe_extra.json` ; activable
  dans Réglages → Sources de données (« Inclure les candidats PEA »).
  Les candidats ne sont pas suivis (pas de zone ni de tendance) tant
  qu'ils ne sont pas ajoutés à une liste ; les graphiques se chargent
  à la demande, page par page.

Le **logo officiel** des sociétés est recherché via Clearbit (à partir du
site officiel connu de Yahoo) et mis en cache dans `data/logos/` ; s'il
est indisponible, rien n'est affiché (pas de logo de remplacement).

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
importer/               prix + fondamentaux + stockage + EODHD optionnel
app/                    interface Streamlit (analyse, galerie, réglages)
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
  nécessite la source optionnelle EODHD (voir section dédiée).
