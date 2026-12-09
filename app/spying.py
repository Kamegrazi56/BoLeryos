"""Constantes communes aux Errants : ressources d'un rapport, plafond d'un minimum et factions.

Les réglages et la campagne d'espionnage manuelle (ancien onglet Espionnage) ont été supprimés ; l'ancien fichier `spying.json`
d'une instance n'est plus lu.
"""

from __future__ import annotations

RESOURCES = ("Fer", "Cristal", "Éther")
MAX_AMOUNT = 10**15
# Factions des Errants (wiki) ; dans la Galaxie, l'image d'avatar de l'Errant commence par l'identifiant (« noctes-01-… »).
FACTIONS = {"noctes": "Noctes", "veyrs": "Veyrs", "haldens": "Haldens"}
