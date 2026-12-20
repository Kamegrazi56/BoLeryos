# Emblème BoLeryos

Le fichier `favicon.svg` est la source du monogramme B sur fond bleu nuit. Son anneau doré et ses éclats bleus rappellent l’univers d’Aleryos. Le dessin est autonome, sans police ni image externe.

Pour régénérer les exports, utiliser `python3 design/favicon/generate.py` avec Pillow, Playwright, Chromium et les polices DejaVu Sans. La variable `CHROMIUM_PATH` permet de choisir le navigateur.

Le script crée les PNG (16, 32, 48, 180, 192 et 512 px), le fichier ICO (16, 32 et 48 px) et un aperçu sur fond clair et sombre. Il copie le SVG, le PNG de 32 px et l’ICO sous `app/static/`.

Les cinq pages utilisent les mêmes icônes. Lors d’un changement de dessin, actualiser la version dans les liens des onglets et le fond de `.brand-mark` pour éviter la réutilisation d’une ancienne icône en cache.
