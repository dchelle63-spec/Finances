"""Univers de départ : valeurs PEA / PEA-PME suivies.

`segment` : "PEA" (grandes/moyennes caps Euronext Paris) ou "PEA-PME".
`style`   : "defensif" (non cyclique), "cyclique", "retournement", "croissance".

Modifiez librement cette liste : chaque ticker est importé indépendamment,
et les tickers introuvables sont signalés sans bloquer les autres.
"""

UNIVERSE = {
    # Défensives / rendement
    "AI.PA":   {"name": "Air Liquide",          "segment": "PEA",     "style": "defensif"},
    "SAN.PA":  {"name": "Sanofi",               "segment": "PEA",     "style": "defensif"},
    "BN.PA":   {"name": "Danone",               "segment": "PEA",     "style": "defensif"},
    "ORA.PA":  {"name": "Orange",               "segment": "PEA",     "style": "defensif"},
    "VIE.PA":  {"name": "Veolia",               "segment": "PEA",     "style": "defensif"},
    "SW.PA":   {"name": "Sodexo",               "segment": "PEA",     "style": "defensif"},
    "SK.PA":   {"name": "S.E.B.",               "segment": "PEA",     "style": "cyclique"},
    "LR.PA":   {"name": "Legrand",              "segment": "PEA",     "style": "defensif"},
    "OR.PA":   {"name": "L'Oréal",              "segment": "PEA",     "style": "defensif"},
    "MERY.PA": {"name": "Mercialys",            "segment": "PEA",     "style": "defensif"},
    "GFC.PA":  {"name": "Gecina",               "segment": "PEA",     "style": "defensif"},
    "ITP.PA":  {"name": "Interparfums",         "segment": "PEA",     "style": "defensif"},
    "RUI.PA":  {"name": "Rubis",                "segment": "PEA",     "style": "defensif"},
    # Mid caps
    "TE.PA":   {"name": "Technip Energies",     "segment": "PEA",     "style": "croissance"},
    "GET.PA":  {"name": "Getlink",              "segment": "PEA",     "style": "defensif"},
    "EDEN.PA": {"name": "Edenred",              "segment": "PEA",     "style": "croissance"},
    "DBV.PA":  {"name": "DBV Technologies",     "segment": "PEA",     "style": "croissance"},
    "MAU.PA":  {"name": "Maurel & Prom",        "segment": "PEA",     "style": "cyclique"},
    "NEX.PA":  {"name": "Nexans",               "segment": "PEA",     "style": "cyclique"},
    "GNFT.PA": {"name": "Genfit",               "segment": "PEA-PME", "style": "croissance"},
    "CLARI.PA":{"name": "Clariane",             "segment": "PEA-PME", "style": "retournement"},
}

REFERENCE_INDEX = "^FCHI"  # CAC 40, pour bêta et surperformance
