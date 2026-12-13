// Sondage des Errants classés : réglages (planète de départ, moyen, nombre, minimums, délai), lancement manuel, séances effectuées et
// tableau des Errants retenus (au moins une ressource au-dessus de son minimum). Aucune automatisation.
(() => {
  const { el } = window.ui;
  const $ = (id) => document.getElementById(id);
  const api = "/api/errants/probe";
  const number = (n) => (n === null || n === undefined ? "?" : n.toLocaleString("fr-FR"));
  let data = null; // dernière réponse du bot
  let dirty = false; // saisie pas encore enregistrée : la relecture périodique ne l'écrase pas
  let shown = ""; // signature du dernier tableau dessiné
  let hidden = new Set(); // factions masquées dans le tableau des retenus (simple affichage : rien n'est enregistré ni changé pour le bot)

  const say = (text, kind) => { $("probe-msg").textContent = text; $("probe-msg").className = "msg " + (kind || ""); };
  const errorText = (body) => (Array.isArray(body.detail) ? body.detail.join(" · ") : body.detail || "Refusé.");
  const methodLabel = (id) => data.methods[id] || id;

  // « 2026-12-06 09:54:12 » → « 06/12/2026 09:54 » ; une date déjà au format du jeu est gardée telle quelle.
  function stamp(text) {
    const m = /^(\d{4})-(\d{2})-(\d{2}) (\d{2}:\d{2})/.exec(text || "");
    return m ? `${m[3]}/${m[2]}/${m[1]} ${m[4]}` : text || "";
  }

  // La liste se vide chaque jour : dans « Rapport du », seule l'heure compte (« 06/12/2026 09:54 » → « 09:54 »).
  const timeOnly = (text) => { const m = /(\d{1,2}:\d{2})(?::\d{2})?\s*$/.exec(text || ""); return m ? m[1] : text || ""; };

  function statusLine(s) {
    const counts = `${s.probed} planète(s) sondée(s), ${s.over} retenue(s), ${s.skipped} écartée(s)${s.errors ? `, ${s.errors} erreur(s)` : ""}`;
    if (s.running) return `Sondage en cours (${methodLabel(s.method)}, ${s.planet}) — ${s.message} : ${s.sent}/${s.count} lancé(s) — ${counts}.`;
    if (s.started) return `Dernière séance (${methodLabel(s.method)}, ${s.planet}, ${s.started} → ${s.finished}) : ${s.message} — ${counts}.`;
    return "Aucun sondage lancé.";
  }

  function previewLine() {
    const c = data.counts;
    if (!data.settings.planet) return "Choisissez une planète de départ.";
    if (!c.classified) return "Aucun Errant classé sous cette planète : lancez un scan des Errants (avec le calibrage).";
    const todo = $("probe-reuse").checked ? c.in_factions : c.available;
    const factions = c.in_factions === c.classified ? "" : `, dont ${c.in_factions} des factions cochées`;
    return `${c.classified} planète(s) d'Errant classée(s) sous cette planète${factions} ; ${todo} à sonder maintenant (délai de ${data.settings.delay_hours} h${$("probe-reuse").checked ? ", déjà sondées reprises" : ""}).`;
  }

  function sessionRow(s) {
    const cells = [s.day || "", s.started, s.planet, methodLabel(s.method), String(s.probed), String(s.over), String(s.skipped), String(s.errors), s.message];
    return el("tr", {}, ...cells.map((text, i) => el("td", { className: i >= 4 && i <= 7 ? "num" : "", textContent: text })));
  }

  // Barre (ou débarre) la ligne d'un Errant déjà attaqué ; la marque est gardée par le bot, donc retrouvée après rechargement.
  async function toggleAttacked(r) {
    try {
      const { ok, body } = await send(api + "/attacked", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ address: r.address, attacked: !r.attacked }) });
      if (!ok) { say(errorText(body), "error"); return; }
      data = body;
      render();
    } catch { say("Le bot ne répond pas.", "error"); }
  }

  function attackedButton(r) {
    const btn = el("button", { type: "button", className: "secondary small", textContent: r.attacked ? "Rétablir" : "Attaqué" });
    btn.title = r.attacked ? `Retirer la marque « attaqué » de ${r.name}` : `Barrer la ligne de ${r.name} (déjà attaqué)`;
    btn.addEventListener("click", () => toggleAttacked(r));
    return btn;
  }

  function retainedRow(r) {
    const minimums = data.settings.minimums;
    const amounts = data.resources.map((name) => el("td", { className: "num" + (minimums[name] > 0 && r.resources[name] >= minimums[name] ? " over" : ""), textContent: number(r.resources[name]) }));
    return el("tr", { className: r.attacked ? "attacked" : "" }, el("td", { textContent: r.name }), el("td", { textContent: data.factions[r.faction] || "inconnue" }),
      el("td", {}, el("span", { textContent: `${r.planet} — ${r.address} ` }), window.errantCopyButton(r.address)), el("td", { className: "attack-cell" }, attackedButton(r)),
      ...amounts, el("td", { textContent: timeOnly(r.report_at || stamp(r.at)) }), el("td", { textContent: methodLabel(r.method) }));
  }

  // Une faction inconnue du jeu reste visible tant que « inconnue » n'est pas décochée : on la range sous la clé « inconnue ».
  const factionKey = (r) => (data.factions[r.faction] ? r.faction : "inconnue");
  const visibleRetained = () => data.retained.filter((r) => !hidden.has(factionKey(r)));

  // Cases d'affichage du tableau : elles ne changent pas les « Factions à sonder » ci-dessus, qui pilotent les envois du bot.
  function renderFilter() {
    const counts = {};
    data.retained.forEach((r) => { counts[factionKey(r)] = (counts[factionKey(r)] || 0) + 1; });
    const entries = Object.entries(data.factions);
    if (counts.inconnue) entries.push(["inconnue", "inconnue"]);
    $("probe-filter").replaceChildren(el("legend", { textContent: "Afficher les factions" }), ...entries.map(([id, label]) => {
      const box = el("input", { type: "checkbox", checked: !hidden.has(id), ariaLabel: `Afficher les Errants ${label}` });
      box.dataset.faction = id;
      return el("label", { className: "switch" }, box, ` ${label} (${counts[id] || 0})`);
    }));
  }

  function renderTables() {
    const rows = visibleRetained();
    const signature = JSON.stringify([data.retained.map((r) => [r.address, r.at, r.over, !!r.attacked, r.faction]), [...hidden].sort(), data.sessions.length, data.settings.minimums, data.status.running, data.status.message]);
    $("probe-sessions-title").textContent = `Séances effectuées (${data.sessions.length})`;
    $("probe-retained-title").textContent = rows.length === data.counts.retained ? `Errants retenus (${data.counts.retained})` : `Errants retenus (${rows.length} affichés sur ${data.counts.retained})`;
    $("probe-retained-note").textContent = !data.counts.retained ? "Aucun Errant retenu pour l'instant."
      : `${data.counts.probed} planète(s) sondée(s) au total ; seules celles où une ressource atteint son minimum sont listées (les plus récentes d'abord).${rows.length ? "" : " Aucune ne correspond aux factions affichées."}`;
    if (signature === shown) return;
    shown = signature;
    renderFilter();
    $("probe-sessions").replaceChildren(...data.sessions.map(sessionRow));
    $("probe-body").replaceChildren(...rows.map(retainedRow));
  }

  function renderForm() {
    const s = data.settings;
    const planets = [["", "— choisir —"], ...data.planets.map((p) => [p, p])];
    if (s.planet && !data.planets.includes(s.planet)) planets.push([s.planet, s.planet]);
    $("probe-planet").replaceChildren(...planets.map(([value, text]) => el("option", { value, textContent: text })));
    $("probe-planet").value = s.planet;
    $("probe-method").replaceChildren(...Object.entries(data.methods).map(([value, text]) => el("option", { value, textContent: text })));
    $("probe-method").value = s.method;
    $("probe-count").value = String(s.count);
    $("probe-delay").value = String(s.delay_hours);
    $("probe-nearest").checked = !!s.nearest_first;
    $("probe-minimums").replaceChildren(...data.resources.map((r) => {
      const input = el("input", { type: "number", min: "0", step: "1", value: String(s.minimums[r] || 0), ariaLabel: `Minimum ${r}` });
      input.dataset.resource = r;
      return el("label", {}, `Minimum ${r} `, input);
    }));
    // Une case par faction : un Errant d'une faction décochée ne reçoit ni Drone ni Sonde.
    $("probe-factions").replaceChildren(el("legend", { textContent: "Factions à sonder" }), ...Object.entries(data.factions).map(([id, label]) => {
      const box = el("input", { type: "checkbox", checked: s.factions.includes(id), ariaLabel: `Sonder les ${label}` });
      box.dataset.faction = id;
      return el("label", { className: "switch" }, box, ` ${label}`);
    }));
  }

  function render() {
    if (!dirty) renderForm();
    $("probe-status").textContent = statusLine(data.status);
    $("probe-preview").textContent = previewLine();
    $("probe-start").disabled = data.status.running;
    $("probe-stop").hidden = !data.status.running;
    $("probe-reset").disabled = data.status.running;
    renderTables();
  }

  function formValue() {
    const minimums = {};
    document.querySelectorAll("#probe-minimums input[data-resource]").forEach((i) => { minimums[i.dataset.resource] = Number(i.value) || 0; });
    const factions = [...document.querySelectorAll("#probe-factions input[data-faction]:checked")].map((i) => i.dataset.faction);
    return { planet: $("probe-planet").value, method: $("probe-method").value, count: Number($("probe-count").value) || 0,
             delay_hours: Number($("probe-delay").value) || 0, minimums, factions, nearest_first: $("probe-nearest").checked };
  }

  async function send(url, options) {
    const res = await fetch(url, options);
    const body = await res.json().catch(() => ({}));
    return { ok: res.ok, body };
  }

  ["probe-planet", "probe-method"].forEach((id) => $(id).addEventListener("change", () => { dirty = true; }));
  ["probe-count", "probe-delay"].forEach((id) => $(id).addEventListener("input", () => { dirty = true; }));
  $("probe-minimums").addEventListener("input", () => { dirty = true; });
  $("probe-factions").addEventListener("change", () => { dirty = true; });
  $("probe-nearest").addEventListener("change", () => { dirty = true; });
  $("probe-filter").addEventListener("change", (event) => {
    const id = event.target.dataset.faction;
    if (!id || !data) return;
    if (event.target.checked) hidden.delete(id); else hidden.add(id);
    renderTables();
  });
  $("probe-reuse").addEventListener("change", () => { if (data) $("probe-preview").textContent = previewLine(); });

  async function save() {
    const { ok, body } = await send(api, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(formValue()) });
    if (!ok) { say(errorText(body), "error"); return false; }
    data = body;
    dirty = false;
    shown = "";
    render();
    return true;
  }

  $("probe-save").addEventListener("click", async () => {
    say("Enregistrement…");
    try { if (await save()) say("Enregistré.", "ok"); } catch { say("Enregistrement impossible : le bot ne répond pas.", "error"); }
  });

  $("probe-start").addEventListener("click", async () => {
    try {
      if (dirty && !(await save())) return; // on lance avec les réglages affichés
      const options = { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ reuse: $("probe-reuse").checked }) };
      const { ok, body } = await send(api + "/start", options);
      if (!ok) { say(errorText(body), "error"); return; }
      data = body;
      render();
      say("Sondage lancé : le bot est sur OFF et les autres fonctionnalités sont arrêtées.", "ok");
    } catch { say("Le bot ne répond pas.", "error"); }
  });

  $("probe-stop").addEventListener("click", async () => {
    try {
      const { body } = await send(api + "/stop", { method: "POST" });
      data = body;
      render();
      say("Arrêt demandé : la planète en cours se termine.", "ok");
    } catch { say("Le bot ne répond pas.", "error"); }
  });

  $("probe-reset").addEventListener("click", async () => {
    if (!window.confirm("Vider la liste des Errants retenus et oublier les planètes déjà sondées ? Les réglages sont gardés.")) return;
    try {
      const { ok, body } = await send(api + "/reset", { method: "POST" });
      if (!ok) { say(errorText(body), "error"); return; }
      data = body;
      shown = "";
      render();
      say("Liste vidée : les planètes déjà sondées sont oubliées.", "ok");
    } catch { say("Le bot ne répond pas.", "error"); }
  });

  async function refresh() {
    try {
      data = await (await fetch(api)).json();
      render();
    } catch { /* le bot redémarre : on réessaie */ }
  }
  refresh();
  setInterval(refresh, 3000);
})();
