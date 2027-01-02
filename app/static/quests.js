// Quêtes quotidiennes : tous les types de quêtes du jeu, par catégorie, avec deux cases par type — « Accepter » (le bot accepte la
// carte quand elle apparaît) et « Actualiser » (le bot a le droit de la remplacer). Enregistré tout seul à chaque case.
(() => {
  const { el } = window.ui;
  const $ = (id) => document.getElementById(id);
  const api = "/api/quests";
  const METHODS = { PILLARS: "exploration par les Piliers", FLEET: "exploration par la Flotte" };
  let types = [];
  let levels = [];
  let seen = {};
  let declared = {};
  let points = {};
  let writeError = "";
  const chosen = { accept: new Set(), reroll: new Set() };
  let margin = 25;
  let priority = [];
  let levelsOff = {};
  let orderMode = "xp";
  let preview = [];

  const say = (text, kind) => { $("quests-msg").textContent = text; $("quests-msg").className = "msg " + (kind || ""); };
  const errorText = (body) => (Array.isArray(body.detail) ? body.detail.join(" · ") : body.detail || "Refusé.");

  function linked(type) {
    if (!type.features.length) return el("span", { className: "quest-none", textContent: "Pas gérée par le bot" });
    const names = type.features.map((f) => f.label).join(" ou ");
    return el("span", { textContent: names + (type.method ? ` (${METHODS[type.method]})` : "") });
  }

  async function save() {
    say("Enregistrement…");
    try {
      const res = await fetch(api, { method: "PUT", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ accept: [...chosen.accept], reroll: [...chosen.reroll], margin_percent: margin, priority, levels_off: levelsOff, order_mode: orderMode }) });
      const body = await res.json().catch(() => ({}));
      if (!res.ok) { say(errorText(body), "error"); await load(); return; }
      say("Enregistré.", "ok");
    } catch { say("Enregistrement impossible : le bot ne répond pas.", "error"); }
  }

  function box(type, field, label) {
    const locked = field === "accept" && type.never_accepted;  // jamais acceptée par le bot : la case ne servirait à rien
    const input = el("input", { type: "checkbox", checked: !locked && chosen[field].has(type.key), disabled: locked, ariaLabel: `${label} : ${type.title}` });
    input.addEventListener("change", () => {
      chosen[field][input.checked ? "add" : "delete"](type.key);
      save();
    });
    return el("label", { className: "quest-box" }, input, document.createTextNode(" " + label));
  }

  const COLORS = ["Vert", "Bleu", "Violet"];
  const levelOn = (type, color) => chosen.accept.has(type.key) && !(levelsOff[type.key] || []).includes(color);

  /** Case d'un niveau : cochée = le bot peut accepter ce niveau de ce type. Tout décoché = le type n'est plus automatisé. */
  function levelBox(type, lv) {
    const got = (seen[type.key] || {})[String(lv.xp)], mine = (declared[type.key] || {})[lv.name];
    const short = (text) => (/(\d[\d\s\u202f\u00a0,.]*\s*%)/.exec(text) || [null, text])[1];  // « pour 0,125 % de vos points… » → « 0,125 % »
    const objective = got && got.objectives.length ? got.objectives.map(short).join(" ; ") : mine ? short(mine.objective) : "inconnu";
    const unsure = !(got && got.objectives.length);
    const input = el("input", { type: "checkbox", checked: levelOn(type, lv.name), ariaLabel: `${lv.name} : ${type.title}` });
    input.addEventListener("change", () => {
      const off = new Set(levelsOff[type.key] || []);
      if (input.checked) { chosen.accept.add(type.key); off.delete(lv.name); }
      else off.add(lv.name);
      if (COLORS.every((c) => off.has(c))) { chosen.accept.delete(type.key); off.clear(); }
      if (off.size) levelsOff[type.key] = COLORS.filter((c) => off.has(c)); else delete levelsOff[type.key];
      render();
      save();
    });
    return el("label", { className: "quest-level-box" + (input.checked ? " on" : ""), title: `${lv.xp} XP · ${lv.echos} Écho(s) · ${lv.hours} h pour la réussir` }, input,
      el("span", { textContent: objective }), unsure && mine ? el("small", { textContent: "à vérifier" }) : document.createTextNode(""));
  }

  const plural = (n, word) => `${n} ${word}${n > 1 ? "s" : ""}`;

  /** Une ligne par niveau (couleur) : gain de base du jeu, puis les objectifs réellement vus sur des cartes (ou « pas encore vu »). */
  function levelLines(type) {
    const known = seen[type.key] || {};
    const lines = levels.map((lv) => {
      const got = known[String(lv.xp)];
      const base = `${lv.name} · ${lv.xp} XP · ${plural(lv.echos, "Écho")} · ${lv.hours} h`;
      const mine = (declared[type.key] || {})[lv.name];
      // Confirmé par le jeu : on ne montre plus que les objectifs vus (le texte « indiqué par vous » n'a plus de raison d'être).
      const note = mine && mine.status !== "confirmé" ? ` · indiqué par vous : ${mine.objective} (${mine.status})` : "";
      return el("div", { className: got ? "quest-level" : "quest-level quest-none" },
        document.createTextNode(base + " — " + (got ? "objectifs vus : " + (got.objectives.join(" ; ") || "—") : "pas encore vu") + note));
    });
    const extra = Object.keys(known).filter((xp) => !levels.some((lv) => String(lv.xp) === xp));
    extra.forEach((xp) => lines.push(el("div", { className: "quest-level" },
      document.createTextNode(`Autre niveau · ${xp} XP · ${plural(known[xp].echos ?? 0, "Écho")} · ${known[xp].duration || "?"} — objectifs vus : ${known[xp].objectives.join(" ; ") || "—"}`))));
    return el("div", { className: "quest-levels" }, ...lines);
  }

  /** Types « points en % » : ce que le bot a mesuré sur cette instance (base de points, vitesse médiane, nombre de mesures). */
  function measureNote(type) {
    if (!(type.key in points)) return document.createTextNode("");
    const m = points[type.key], rates = [...m.rates].sort((a, b) => a - b);
    const median = rates.length ? rates[Math.floor(rates.length / 2)] : null;
    const nf = new Intl.NumberFormat("fr-FR");
    const text = ` · Mesure (cette instance) : base ${m.base === null ? "inconnue" : nf.format(Math.round(m.base)) + " points"}, `
      + (median === null ? "aucune vitesse mesurée" : `vitesse ${nf.format(Math.round(median))} points/h`) + ` (${rates.length}/3 mesures)`;
    return el("span", { className: "quest-none", textContent: text });
  }

  // Noms courts pour le tableau (une ligne par thème) ; le titre complet du jeu reste dans l'infobulle.
  const SHORT = {
    alliance_technology_donations: "Dons d'alliance", finish_buildings: "Bâtiments terminés", finish_technologies: "Technologies terminées",
    finish_excavations: "Fouilles terminées", finish_excavation_hours: "Fouilles (heures cumulées)", finish_mining_operations: "Forages terminés",
    finish_explorations_all: "Explorations (tout type)", finish_explorations_fleet: "Explorations de flotte", finish_explorations_pillars: "Explorations des Piliers",
    finish_exploration_hours: "Explorations (heures cumulées)", gain_exploration_value_all: "Gains d'exploration (tout type)",
    gain_exploration_value_fleet: "Gains d'exploration de flotte", gain_exploration_value_pillars: "Gains d'exploration des Piliers",
    gain_building_points: "Points de bâtiments", gain_technology_points: "Points de technologies", gain_population_points: "Points de population / armée",
    gain_ship_component_points: "Points de vaisseaux / composants", produce_population_units: "Produire population / unités",
    produce_ships_components: "Produire vaisseaux / composants",
  };

  /** Cellule « Thème » sur une seule ligne (tableau court) : le détail (fonction du bot, règle, mesure) est dans l'infobulle du « i ». */
  function themeCell(type) {
    const details = [type.title, linked(type).textContent];
    if (type.random_gain) details.push("Gain aléatoire : accepté seulement s'il reste au moins 75 % du quota quotidien d'explorations.");
    const measure = measureNote(type).textContent.replace(/^ · /, "");
    if (measure) details.push(measure);
    const info = el("span", { className: "quest-info", textContent: "i", title: details.join("\n"), ariaLabel: `Détails : ${details.join(". ")}` });
    return el("td", {}, el("div", { className: "quest-theme" }, el("strong", { textContent: SHORT[type.key] || type.title, title: type.title }), info));
  }

  /** Répartition des niveaux (couleur de chaque type) : vus dans le jeu / indiqués par vous mais pas encore vus / ni l'un ni l'autre. */
  function levelCounts() {
    const out = { seen: 0, toVerify: 0, none: 0, total: types.length * levels.length };
    types.forEach((t) => levels.forEach((lv) => {
      if ((seen[t.key] || {})[String(lv.xp)]) out.seen += 1;
      else if ((declared[t.key] || {})[lv.name]) out.toVerify += 1;
      else out.none += 1;
    }));
    return out;
  }

  function render() {
    $("quests-margin").value = String(margin);
    const automated = types.filter((t) => t.features.length && !t.never_accepted);
    const never = types.filter((t) => !t.features.length || t.never_accepted);
    const rankOf = (k) => priority.indexOf(k);
    automated.sort((x, y) => rankOf(x.key) - rankOf(y.key));
    const move = (key, step) => {
      const at = automated.findIndex((t) => t.key === key), other = automated[at + step];
      if (!other) return;
      const next = [...priority], i = next.indexOf(key), j = next.indexOf(other.key);
      [next[i], next[j]] = [next[j], next[i]];
      priority = next;
      render();
      save();
    };
    const arrow = (t, text, label, step, off) => {
      const b = el("button", { type: "button", className: `secondary small icon ic ic-only ${ui.arrow[text]}`, title: label, ariaLabel: `${label} : ${t.title}`, disabled: off });
      b.addEventListener("click", () => move(t.key, step));
      return b;
    };
    /** Glisser-déposer : on reste cliqué sur une ligne de thème et on la lâche sur une autre ; elle prend sa place (avant elle en montant, après en descendant). */
    const dropOn = (fromKey, toKey) => {
      if (!fromKey || fromKey === toKey) return;
      const keys = automated.map((t) => t.key), from = keys.indexOf(fromKey), to = keys.indexOf(toKey);
      if (from < 0 || to < 0) return;
      keys.splice(to, 0, keys.splice(from, 1)[0]);
      const slots = priority.map((k, n) => (keys.includes(k) ? n : -1)).filter((n) => n >= 0);  // places des thèmes dans l'ordre complet
      const next = [...priority];
      slots.forEach((n, j) => { next[n] = keys[j]; });
      priority = next;
      render();
      save();
    };
    const draggable = (tr, t) => {
      tr.draggable = true;
      tr.dataset.key = t.key;
      tr.title = "Restez cliqué sur la ligne pour la déplacer";
      tr.addEventListener("dragstart", (e) => { e.dataTransfer.setData("text/plain", t.key); e.dataTransfer.effectAllowed = "move"; tr.classList.add("dragging"); });
      tr.addEventListener("dragend", () => tr.classList.remove("dragging"));
      tr.addEventListener("dragover", (e) => { e.preventDefault(); tr.classList.add("drop-target"); });
      tr.addEventListener("dragleave", () => tr.classList.remove("drop-target"));
      tr.addEventListener("drop", (e) => { e.preventDefault(); tr.classList.remove("drop-target"); dropOn(e.dataTransfer.getData("text/plain"), t.key); });
      return tr;
    };
    const row = (t, i) => draggable(el("tr", {},
      el("td", { className: "quest-rank" }, el("span", { textContent: String(i + 1) }), arrow(t, "▲", "Monter", -1, i === 0), arrow(t, "▼", "Descendre", 1, i === automated.length - 1)),
      themeCell(t),
      ...levels.map((lv) => el("td", {}, levelBox(t, lv))),
      el("td", {}, box(t, "reroll", "Actualiser"))), t);
    const neverRow = (t) => el("tr", {}, el("td", {}, el("strong", { textContent: t.title })),
      el("td", { className: "quest-none", textContent: t.never_accepted ? "lancement manuel du chantier" : "pas de fonction du bot" }), el("td", {}, box(t, "reroll", "Actualiser")));
    $("quests-list").replaceChildren(
      el("div", { className: "quest-block" },
        el("h3", { textContent: `Thèmes que le bot peut faire (${automated.length})` }),
        el("p", { className: "quest-hint", textContent: "Cochez les niveaux que le bot a le droit d'accepter (il vérifie toujours qu'il peut les finir à temps). "
          + "Tout décoché : le bot n'accepte jamais ce thème. Pour changer l'ordre, restez cliqué sur un thème et déplacez-le (ou utilisez les flèches)." }),
        el("table", { className: "quest-table" },
          el("thead", {}, el("tr", {}, ...["Ordre", "Thème", "Vert · 200 XP", "Bleu · 400 XP", "Violet · 700 XP", "Si refusée"].map((h) => el("th", { textContent: h })))),
          el("tbody", {}, ...automated.map(row)))),
      el("details", { className: "quest-block quest-never" }, el("summary", { textContent: `Jamais en automatique (${never.length} types)` }),
        el("p", { className: "quest-hint", textContent: "Le bot ne les accepte jamais. Cochez « Actualiser » pour qu'il remplace la carte quand elle apparaît." }),
        el("table", { className: "quest-table" }, el("thead", {}, el("tr", {}, ...["Type", "Pourquoi", "Si la carte apparaît"].map((h) => el("th", { textContent: h })))),
          el("tbody", {}, ...never.map(neverRow)))));
    document.querySelectorAll('input[name="quests-order"]').forEach((r) => { r.checked = r.value === orderMode; });
    $("quests-preview").replaceChildren(...(preview.length ? preview.map((p) => el("li", { className: p.state === "candidate" ? "" : "quest-none" },
      document.createTextNode(`${p.title}${p.level ? " (" + p.level.toLowerCase() + ", +" + p.xp + " XP)" : ""} — ${p.why}`))) : [el("li", { className: "quest-none", textContent: "Aucune carte disponible au dernier relevé." })]));
    const handled = types.filter((t) => t.features.length).length;
    const count = levelCounts();
    $("quests-status").textContent = `${types.length} types de quêtes dans le jeu ; le bot sait en remplir ${handled}. `
      + `Niveaux : ${count.seen} vus dans le jeu sur ${count.total} · ${count.toVerify} à vérifier (votre chiffre, pas encore vu dans le jeu) `
      + `· ${count.none} sans information (ni vu, ni indiqué par vous).`;
    showWriteError();
  }

  // Une écriture sur disque ratée ne doit pas passer inaperçue : sans elle, les quêtes vues seraient perdues au redémarrage.
  function showWriteError() {
    const box = $("quests-write-error");
    box.textContent = writeError;
    box.hidden = !writeError;
  }

  async function load() {
    try {
      const res = await fetch(api);
      if (!res.ok) throw new Error(String(res.status));
      const body = await res.json();
      types = body.types;
      levels = body.levels;
      seen = body.seen;
      declared = body.declared;
      points = body.points || {};
      writeError = body.write_error || "";
      chosen.accept = new Set(body.settings.accept);
      chosen.reroll = new Set(body.settings.reroll);
      margin = body.settings.margin_percent;
      priority = body.settings.priority;
      levelsOff = body.settings.levels_off || {};
      orderMode = body.settings.order_mode || "xp";
      preview = body.preview || [];
      render();
    } catch { $("quests-status").textContent = "Liste indisponible : le bot ne répond pas."; }
  }

  const VERDICTS = { accept: "serait acceptée maintenant", wait: "attendrait d'avoir assez de jetons", no: "ne serait pas acceptée" };
  $("quests-simulate").addEventListener("click", async () => {
    say("Simulation en cours…");
    try {
      const res = await fetch(api + "/simulate", { method: "POST" });
      const body = await res.json().catch(() => ({}));
      if (!res.ok) { say(errorText(body), "error"); return; }
      const lines = body.cards.map((c) => `${c.title} (durée ${c.duration}) : ${VERDICTS[c.verdict] || c.verdict} — ${c.reason}`);
      if (body.state) lines.unshift(`Jetons : ${body.state.tokens}/${body.state.max}, prochain jeton ${body.state.next_in === null ? "non affiché (2 h supposées)" : "dans " + body.state.next_in + " min"}, technologie prioritaire : ${body.state.priority || "aucune"} ; marge ${body.margin_percent} %.`);
      $("quests-sim").replaceChildren(...lines.map((text) => el("li", { textContent: text })));
      say("Simulation : " + body.result + ".", "ok");
    } catch { say("Simulation impossible : le bot ne répond pas.", "error"); }
  });

  document.querySelectorAll('input[name="quests-order"]').forEach((r) => r.addEventListener("change", () => { orderMode = r.value; save(); }));

  $("quests-margin").addEventListener("change", () => {
    const value = Number($("quests-margin").value);
    if (!Number.isInteger(value) || value < 0 || value > 90) { say("La marge est un nombre entier de 0 à 90 (% du temps imparti).", "error"); $("quests-margin").value = String(margin); return; }
    margin = value;
    save();
  });

  $("quests-scan").addEventListener("click", async () => {
    say("Relevé en cours…");
    try {
      const res = await fetch(api + "/scan", { method: "POST" });
      const body = await res.json().catch(() => ({}));
      if (!res.ok) { say(errorText(body), "error"); return; }
      seen = body.seen;
      declared = body.declared;
      preview = body.preview || [];
      writeError = body.write_error || "";
      render();
      say("Relevé : " + body.result + "." + (writeError ? " Mais il n'a pas pu être enregistré sur le disque." : ""), writeError ? "error" : "ok");
    } catch { say("Relevé impossible : le bot ne répond pas.", "error"); }
  });

  load();
})();
