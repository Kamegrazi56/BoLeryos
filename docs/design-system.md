# Charte graphique de BoLeryos (design system)

Contrat graphique unique de l'interface du bot. Il reprend les 7 phases du « Guide méthodologique UI / UX » (GRAZI-243) et les choix validés par le propriétaire, phase par phase, sur maquettes. Toute nouvelle page ou tout nouveau composant doit le respecter.

**Thème : spatial et futuriste, sombre uniquement.** Le fil conducteur est le bouton « BOT : ON » : des coins coupés en biais, une lueur cyan.

> État : **charte validée et appliquée à l'interface** (GRAZI-243). Elle a été testée sur le faux jeu (tests de pages) ; **elle n'est pas encore vérifiée sur le vrai jeu (instance Kael)**.

---

## Phase 1 — Intention et densité

| Question | Choix |
|---|---|
| Usage principal | Outil de pilotage : tableaux, files d'attente, réglages. Densité d'information utile. |
| Éclairage | Thème **sombre uniquement** (consultation longue). Pas de thème clair. |
| Tempérament | **Moderne et fluide** (maquette B de la phase 1), avec la signature technique des coins coupés (phase 5). |

Critère de validation : on privilégie la lisibilité des tableaux sans les étirer ni les charger d'ornements.

## Phase 2 — Couleurs

Règle 60 / 30 / 10 : neutres (60 %), textes (30 %), un seul accent (10 %).

| Rôle | Nom | Valeur | Contraste sur `bg-surface` |
|---|---|---|---|
| Fond global | `bg-base` | `#070B16` | — |
| Cartes, panneaux | `bg-surface` | `#0E1526` | — |
| Menus, fenêtres, survol | `bg-elevated` | `#172038` | — |
| Texte principal | `text-primary` | `#E7F0FF` | 15,9:1 |
| Texte secondaire | `text-secondary` | `#9AA9C7` | 7,7:1 |
| Texte atténué | `text-muted` | `#7383A3` | 4,8:1 |
| Accent (repos) | `accent` | `#4FD8FF` | 10,9:1 |
| Accent (survol) | `accent-hover` | `#7DE6FF` | 12,7:1 |
| Accent (fond subtil) | `accent-subtle` | `rgba(79, 216, 255, 0.15)` | — |
| Succès | `state-ok` | `#34D399` | 9,5:1 |
| Avertissement | `state-warn` | `#FBBF24` | 10,9:1 |
| Erreur | `state-err` | `#FB7185` | 6,8:1 |
| Information | `state-info` | `#60A5FA` | 7,2:1 |
| Bordure | `border` | `rgba(255, 255, 255, 0.08)` | — |
| Bordure appuyée | `border-strong` | `rgba(255, 255, 255, 0.14)` | — |

Règles :
- Pas de noir pur. Le texte principal doit rester à 4,5:1 minimum sur `bg-surface` (WCAG AA).
- **Un seul accent : le cyan.** Il est réservé aux boutons principaux, aux liens, aux éléments actifs ou sélectionnés. Le violet n'est plus un accent d'interface.
- Chaque état (succès, avertissement, erreur, information) existe en couleur de texte / icône et en fond léger (la même couleur à 15 % d'opacité).
- Aucune couleur écrite en dur dans les composants : toujours une variable de cette charte.

## Phase 3 — Typographie

- **Familles (2)** : **Space Grotesk** (titres et interface) et **JetBrains Mono** (chiffres des tableaux, horaires, identifiants, journaux ; `font-variant-numeric: tabular-nums`).
- **Taille de base : 16 px**, échelle de ratio 1,25.

| Rôle | Taille | Interligne | Usage |
|---|---|---|---|
| Titre de page (H1) | 31 px | 1,2 | Titre de la page |
| Titre de section (H2) | 25 px | 1,25 | Blocs majeurs |
| Sous-titre (H3) | 20 px | 1,3 | Titres de cartes et de panneaux |
| Corps | 16 px | 1,5 | Texte courant |
| Secondaire / label | 14 px | 1,4 | Libellés de formulaires, tableaux, menus |
| Petit / métadonnée | 12 px | 1,4 | Horodatages, badges. Jamais en dessous de 12 px. |

- Longueur de ligne des paragraphes : 65 caractères maximum (`max-width: 65ch`).
- Les polices sont **hébergées dans l'application** (aucun appel à Google Fonts).

## Phase 4 — Espacements et grille

- Grille de base **4 px** : tous les `padding`, `margin` et `gap` sont dans `4, 8, 12, 16, 24, 32, 48, 64`. Aucune valeur intermédiaire.

| Palier | Rôle |
|---|---|
| 4 – 8 px | Icône ↔ libellé ; éléments très liés |
| 12 – 16 px | Intérieur d'un bouton, d'un champ, d'une petite carte |
| 24 px | Entre deux cartes ; intérieur d'un panneau |
| 32 – 48 px | Entre deux sections d'une page |
| 64 px | Exceptionnel (haut de page) |

- **Conteneur : 1280 px maximum**, centré, sur toutes les pages (aujourd'hui 1180 et 1280 selon la page).
- **12 colonnes** sur ordinateur (gouttière 24 px), **4 colonnes** sur mobile (marges 16 px).

## Phase 5 — Formes, bordures et profondeurs

Signature : **coins coupés** (angles biseautés en haut à gauche et en bas à droite) sur les éléments d'action et les surfaces flottantes.

| Élément | Forme |
|---|---|
| Boutons, badges, pastilles du bandeau | Coins coupés de **8 px** |
| Menus déroulants, fenêtres | Coins coupés de **12 px** |
| Cartes et panneaux | Arrondi **12 px** |
| Champs de saisie | Arrondi **6 px** |
| Élément à l'intérieur d'une carte | Arrondi **6 px** (toujours moins arrondi que son conteneur) |

- Surfaces au repos : bordure de **1 px** (`border`), **aucune ombre**.
- Surfaces flottantes (menus, fenêtres) : une ombre douce (`drop-shadow(0 12px 20px rgba(0, 0, 0, 0.6))`), appliquée sur un conteneur parent.
- Les coins coupés se font avec `clip-path`. Limite connue (identique au bot actuel) : la bordure ne suit pas le coin biseauté ; un `clip-path` rogne aussi l'ombre et le contour de focus, d'où le parent qui porte le `filter`.
- **Barres de défilement** (GRAZI-253) : fines (12 px de zone, poignée de 4 px), sans piste visible, poignée arrondie **cyan de l'accent** (40 %, 75 % au survol, 100 % pendant le glisser) au lieu du gris du navigateur ; règle globale dans `style.css` (Chromium via `::-webkit-scrollbar`, Firefox via `scrollbar-color`).

## Phase 6 — Icônes

- **Une seule bibliothèque : Lucide.** Filaire (outline) uniquement, jamais de mélange avec des icônes pleines.
- **Trois tailles** : 16 px (boutons, badges, lignes de tableau), 20 px (navigation, en-têtes de cartes), 24 px (états vides, titres).
- **Trait constant de 1,5 px**, extrémités arrondies.
- Les icônes sont **embarquées dans l'application** (SVG locaux), sans appel réseau. Elles remplacent les symboles texte actuels (`+`, `×`, `✓`, `▲`, `▼`).
- Les icônes héritent la couleur du texte (`currentColor`).

## Phase 7 — Mouvement et états interactifs

**Durée : 200 à 250 ms pour toutes les transitions** (choix du propriétaire, qui remplace les 120–150 ms du guide pour les micro-interactions). Convention : 200 ms pour les boutons, champs et cases ; 250 ms pour les menus, fenêtres et tiroirs. On anime uniquement `opacity`, `transform`, `filter`, `box-shadow`, `border-color`, `background-color`.

États obligatoires de chaque composant interactif :

| État | Règle |
|---|---|
| Repos | Style de base. |
| Survol | **Halo lumineux cyan** : `drop-shadow(0 0 8px rgba(79, 216, 255, 0.7))` (champs : bordure cyan à 55 %). |
| Focus clavier | **Contour blanc de 2 px, décalé, qui suit la forme**, toujours visible. Champs : bordure cyan + halo de 3 px. Jamais de `outline: none` sans remplacement. |
| Désactivé | Opacité **40 %** et curseur « interdit » (`not-allowed`). |
| Chargement | Icône de chargement (Lucide `loader-circle`, rotation) + libellé « En cours » ; bouton non cliquable. |
| Erreur | Fond rouge léger, texte et icône `state-err`, icône d'alerte, message clair en français. |

Ajout proposé (à valider) : réduire ou supprimer les animations si l'utilisateur a demandé « moins d'animations » (`prefers-reduced-motion`).

---

## Jetons CSS de référence

```css
:root {
  /* Couleurs */
  --bg-base: #070B16;  --bg-surface: #0E1526;  --bg-elevated: #172038;
  --text-primary: #E7F0FF;  --text-secondary: #9AA9C7;  --text-muted: #7383A3;
  --accent: #4FD8FF;  --accent-hover: #7DE6FF;  --accent-subtle: rgba(79, 216, 255, 0.15);
  --state-ok: #34D399;  --state-warn: #FBBF24;  --state-err: #FB7185;  --state-info: #60A5FA;
  --border: rgba(255, 255, 255, 0.08);  --border-strong: rgba(255, 255, 255, 0.14);
  /* Typographie */
  --font-ui: "Space Grotesk", system-ui, sans-serif;
  --font-mono: "JetBrains Mono", ui-monospace, monospace;
  --fs-h1: 31px;  --fs-h2: 25px;  --fs-h3: 20px;  --fs-body: 16px;  --fs-label: 14px;  --fs-small: 12px;
  /* Espacements (multiples de 4) */
  --sp-1: 4px;  --sp-2: 8px;  --sp-3: 12px;  --sp-4: 16px;  --sp-6: 24px;  --sp-8: 32px;  --sp-12: 48px;  --sp-16: 64px;
  --container: 1280px;
  /* Formes */
  --r-field: 6px;  --r-card: 12px;  --cut-s: 8px;  --cut-l: 12px;
  /* Mouvement */
  --dur-fast: 200ms;  --dur-slow: 250ms;
}
```

## Où c'est dans le code

| Fichier | Rôle |
|---|---|
| `app/static/tokens.css` | Jetons de ce document (couleurs, tailles, espacements, formes, durées) et déclaration des polices hébergées. |
| `app/static/style.css` | Styles de l'interface : toutes les couleurs et mesures viennent des jetons (restent en dur : le fond d'étoiles décoratif, les ombres, le noir de la zone qui affiche l'écran du jeu). |
| `app/static/icons.css` + `app/static/icons/*.svg` | Icônes Lucide dessinées par masque CSS (couleur du texte, aucun JavaScript). Usage : `class="ic ic-plus"` (+ `ic-20` / `ic-24`, `ic-only` pour un bouton réduit à son icône). |
| `app/static/fonts/*.woff2` | Space Grotesk et JetBrains Mono (licence SIL OFL), sous-ensembles latin et latin étendu. |

## Choix de réalisation

- **Coins coupés sans `clip-path`** : deux triangles retirés par dégradés, plus un liseré de 1 px. Ainsi le halo du survol et le contour du focus (`filter`) suivent la forme. Le fond de ces éléments doit être **opaque** (jetons `--fill-*`). Limite : la diagonale n'est pas lissée comme un tracé vectoriel.
- **Exceptions volontaires** : l'interrupteur (glissière) et les pastilles d'état rondes (points de couleur) restent ronds ; les listes déroulantes natives du navigateur ne sont pas à coins coupés.
- **Majuscules** : seulement pour le bouton « BOT : ON / OFF », les petites rubriques (`eyebrow`, titres de groupes du menu), les pastilles d'état et le bandeau de mode. Les titres et les boutons sont en casse normale.
- **Violet** : retiré de toute l'interface et du fond. Le **favicon reste cyan et violet** (décision du propriétaire, `design/favicon/`).
- **Bouton « BOT : ON »** : dégradé vert conservé (décision du propriétaire) ; sa forme passe par un masque sur `::before` pour que le halo et le contour du focus la suivent.
- **Symboles remplacés par des icônes** : flèches Monter / Descendre, flèches des groupes repliables (qui suivent `aria-expanded`), `+` des boutons d'ajout, croix de fermeture du tiroir, « ? » et « i » des aides, navigation du bandeau. Restent en texte : le « × » de multiplication, « ↻ » (ligne répétée) et « ✓ » de « Copié ✓ ».
- **Chargement** : un bouton avec `aria-busy="true"` affiche l'icône qui tourne et ne réagit plus. Les boutons « Enregistrer » (id en `-save`) passent seuls dans cet état tant que les requêtes lancées par leur clic sont en vol (`app/static/shell.js`).
- **Moins d'animations** : désactivées si le système le demande (`prefers-reduced-motion`).

Maquettes de référence : `design/maquettes/phase-1` à `phase-7` (3 variantes par phase ; choix retenus : phase 1 B, phase 2 A, phase 3 C + 16 px, phase 4 1280 px, phase 5b B, phase 6 A, phase 7 A).
