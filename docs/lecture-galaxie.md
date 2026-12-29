# Lire la galaxie pour le forage

## Forage par secteur

Sur Kael, le 29 décembre 2026, la consultation directe de deux sous-zones depuis la vue d’ensemble a renvoyé les adresses, les ressources et les positions des mines. Une mine en cours d’exploitation figurait toujours dans la liste. Le bot doit donc comparer les résultats aux missions du compte.

Le lecteur `app/mining_sectors.py` utilise la session de l’univers courant. Il lit les références de la galaxie avec `GET /map/continuous/bootstrap`, recherche la position de chaque départ avec `POST /map/continuous/search`, puis lit `POST /galaxy/sectors/list` avec le filtre des mines. Chaque lettre comporte cinq sous-zones de vingt rangées. Toutes les pages d’une sous-zone gardent les mêmes paramètres, sauf le curseur `afterRef`. Le lecteur exige le total annoncé d’adresses distinctes et s’arrête après douze pages au maximum. Il ne demande aucun lancement au serveur par cette voie.

## Lecture de la carte en secours

Observer les réponses reçues par le navigateur dès l’ouverture de la carte. La liste visible peut ne montrer qu’une partie des objets. Le jeu peut aussi charger la suite avant le premier défilement.

1. Sur `/map/continuous/window`, vérifier que `projection.boundsMilli` correspond à la zone attendue. Une vue `SUMMARY` ne suffit pas pour conclure à l’absence de mines. Utiliser les objets de la vue `DETAIL`.
2. Tant que `pagination.nextAfterRef` indique une suite, chercher d’abord dans les réponses déjà reçues de `/map/continuous/list/page`. Réutiliser la logique de `app/galaxy_pages.py`. Vérifier `windowId`, `generation` et le champ `afterRef` de la requête. Ne défiler que si la page manque. Continuer avec le `nextAfterRef` de chaque réponse.
3. Regrouper les objets par `ref`. Comparer leur nombre au total annoncé avant filtrage. En cas de page manquante, de curseur répété ou de total incohérent, marquer la lecture incomplète. Signaler séparément un déplacement qui n’a pas atteint la zone.
4. Retenir les objets de type `MINING` avec une adresse, une ressource demandée (`miningResourceType`) et une position (`positionMilli`). Exclure les adresses déjà occupées. Pour choisir la mine la plus proche, comparer toutes les pages de la zone à partir de la position du départ.

## Comparaison des lecteurs de carte sur le faux jeu

Dans `tests/mock_game.py`, la première page contient une planète et 24 Errants. La seconde contient l’unique mine de fer. Pour simuler le chargement anticipé, fournir cette seconde réponse à `_more_objects` avant tout défilement, sans nouvelle réponse ensuite.

| Lecture | Objets lus | Résultat |
| --- | ---: | --- |
| Forage avant modification | 25/26 | Mine manquée, lecture incomplète |
| Suivi des pages des fouilles | 26/26 | Mine retrouvée |
| Même suivi avec une autre zone, une autre génération ou un autre curseur (trois essais distincts) | 25/26 | Page écartée, lecture incomplète |

Ce test isole la réception anticipée. Le journal de Kael indique des lectures incomplètes sans préciser leur cause. Pour la vérifier, relever sur un même passage le nombre d’objets distincts lus et attendus, les pages reçues avant défilement et les déplacements confirmés.
