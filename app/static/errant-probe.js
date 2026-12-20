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

  const strong = (text) => el("strong", { textContent: String(text) });

  // Ligne 1 du résumé : ce que le classement contient pour la planète de départ choisie (ou pourquoi il est vide).
  function summaryNodes() {
    const c = data.counts;
    const s = data.settings;
    if (!s.planet) return ["Choisissez une planète de départ."];
    if (!c.classified) return ["Aucun Errant classé sous cette planète : lancez un scan des Errants (avec le calibrage)."];
    const names = s.factions.map((id) => data.factions[id] || id).join(", ");
    return [strong(number(c.classified)), " planètes d'Errants rattachées à ", strong(s.planet), " — ", strong(number(c.in_factions)), ` Errants « ${names} »`];
  }

  function previewLine() {
    const c = data.counts;
    if (!data.settings.planet || !c.classified) return "";
    const reuse = $("probe-reuse").checked;
    return `${number(reuse ? c.in_factions : c.available)} à sonder maintenant · Délai : ${data.settings.delay_hours} h${reuse ? " · déjà sondées reprises" : ""}`;
  }

  // État de la séance : libellé court, couleur (classe) et, si utile, le détail du bot.
  function sessionState(s) {
    if (s.running) return { label: "En cours", kind: "running", detail: s.message === "sondage en cours" ? "" : s.message };
    if (!s.started) return { label: "Aucune séance", kind: "", detail: "" };
    const m = s.message || "";
    if (m.startsWith("terminé")) return { label: "Terminé", kind: "done", detail: m === "terminé" ? "" : m };
    if (m.startsWith("erreur")) return { label: "Erreur", kind: "failed", detail: m };
    return { label: m.startsWith("interrompu") ? "Interrompu" : "Arrêté", kind: "stopped", detail: m };
  }

  function renderSummary() {
    const s = data.status;
    const state = sessionState(s);
    $("probe-summary").replaceChildren(...summaryNodes());
    $("probe-preview").textContent = previewLine();
    $("probe-progress").textContent = s.started ? `${s.sent} / ${s.count}` : "– / –";
    $("probe-status").textContent = state.label;
    $("probe-status").className = `probe-state ${state.kind}`;
    const where = s.started ? `Séance : ${s.planet} · ${methodLabel(s.method)}` : "Lancez un premier sondage.";
    $("probe-session").textContent = state.detail ? `${where} · ${state.detail}` : where;
    [["probed", s.probed], ["over", s.over], ["skipped", s.skipped], ["errors", s.errors]].forEach(([id, value]) => {
      const cell = $(`probe-n-${id}`);
      cell.textContent = s.started ? String(value) : "–";
      cell.classList.toggle("empty", !s.started || !value); // un zéro n'a pas besoin de couleur
    });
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

  function retainedRows(rows) {
    const last = new Map();
    rows.forEach((r, i) => { if (r.session_label) last.set(r.session_id, i); });
    return rows.flatMap((r, i) => {
      const row = retainedRow(r);
      if (last.get(r.session_id) !== i) return [row];
      const label = el("td", { colSpan: 9 }, el("strong", { textContent: r.session_label }));
      return [el("tr", {}, label), row];
    });
  }

  function renderTables() {
    const rows = visibleRetained();
    const signature = JSON.stringify([data.retained.map((r) => [r.address, r.at, r.over, !!r.attacked, r.faction, r.session_id, r.session_label]), [...hidden].sort(), data.sessions.length, data.settings.minimums, data.status.running, data.status.message]);
    $("probe-sessions-title").textContent = `Séances effectuées (${data.sessions.length})`;
    $("probe-retained-title").textContent = rows.length === data.counts.retained ? `Errants retenus (${data.counts.retained})` : `Errants retenus (${rows.length} affichés sur ${data.counts.retained})`;
    $("probe-retained-note").textContent = !data.counts.retained ? "Aucun Errant retenu pour l'instant."
      : `${data.counts.probed} planète(s) sondée(s) au total ; seules celles où une ressource atteint son minimum sont listées (les plus récentes d'abord).${rows.length ? "" : " Aucune ne correspond aux factions affichées."}`;
    if (signature === shown) return;
    shown = signature;
    renderFilter();
    $("probe-sessions").replaceChildren(...data.sessions.map(sessionRow));
    $("probe-body").replaceChildren(...retainedRows(rows));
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
    renderSummary();
    $("probe-start").disabled = data.status.running;
    $("probe-stop").hidden = !data.status.running;
    $("probe-clear-list").disabled = data.status.running;
    $("probe-clear-memory").disabled = data.status.running;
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

  // Vider la liste (affichage seulement) et vider la mémoire (planètes redevenues sondables) : deux gestes distincts (GRAZI-264).
  function clearButton(id, path, question, done) {
    $(id).addEventListener("click", async () => {
      if (!window.confirm(question)) return;
      try {
        const { ok, body } = await send(`${api}/${path}`, { method: "POST" });
        if (!ok) { say(errorText(body), "error"); return; }
        data = body;
        shown = "";
        render();
        say(done, "ok");
      } catch { say("Le bot ne répond pas.", "error"); }
    });
  }
  clearButton("probe-clear-list", "clear-list", "Vider la liste des Errants retenus ? Les planètes déjà sondées restent en mémoire : elles ne seront pas resondées pendant le délai.",
              "Liste vidée : la mémoire des planètes déjà sondées est gardée.");
  clearButton("probe-clear-memory", "clear-memory", "Oublier les planètes déjà sondées ? Elles pourront être sondées de nouveau ; la liste des Errants retenus reste affichée.",
              "Mémoire vidée : les planètes déjà sondées redeviennent sondables.");

  async function refresh() {
    try {
      data = await (await fetch(api)).json();
      render();
    } catch { /* le bot redémarre : on réessaie */ }
  }
  refresh();
  setInterval(refresh, 3000);
})();
