# Favicon BoLeryos

Proposition à faire valider par l’utilisateur avant intégration.
Reprise de l’hexagone existant `.brand-mark` : cyan #4fd8ff vers violet #a78bfa, fond transparent. Création locale sans ressource tierce.

Fichiers : SVG vectoriel, ICO 16/32/48 px, PNG 16/32/48/180/192/512 px. `apercu.png` montre les onglets clairs/sombres et les tailles réelles.

Après validation, copier `favicon.svg`, `favicon.ico` et `favicon-32.png` sous `app/static/`, puis remplacer `<link rel="icon" href="data:,">` dans home.html, ecran.html, reglages.html et suivi.html par :

```html
<link rel="icon" href="/static/favicon.ico" sizes="16x16 32x32 48x48">
<link rel="icon" type="image/png" sizes="32x32" href="/static/favicon-32.png">
<link rel="icon" type="image/svg+xml" sizes="any" href="/static/favicon.svg">
```

Les PNG 180/192/512 sont des exports complémentaires ; aucune déclaration PWA nécessaire pour une favicon.
Vérifier les quatre pages, le chargement HTTP des ressources et l’affichage dans un onglet ; le cache navigateur peut conserver l’ancienne icône.

Régénération : `python3 design/favicon/generate.py` (Pillow). Dimensions PNG et entrées ICO vérifiées par le script ; aperçu contrôlé visuellement. Interface non modifiée.
