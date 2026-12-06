// Scan des Errants : heure du scan quotidien, lancement manuel, classement par points ou par planète du joueur ; un clic sur un Errant déplie ses positions.
(() => {
  const { el } = window.ui;
  const $ = (id) => document.getElementById(id);
  const api = "/api/errants";
  const number = (n) => (n === null || n === undefined ? "?" : n.toLocaleString("fr-FR"));
  let data = null; // dernière réponse du bot
  let dirty = false; // heure modifiée mais pas enregistrée : la relecture périodique ne l'écrase pas
  let shown = ""; // signature du dernier tableau dessiné (évite de tout redessiner toutes les 3 s)
  const open = new Set(); // Errants dont les positions sont dépliées
  const openGroups = new Set(); // planètes du joueur dont le groupe est déplié
  const VIEW_KEY = "boleryos-errants-vue";
  let view = localStorage.getItem(VIEW_KEY) === "planets" ? "planets" : "points";

  const say = (text, kind) => { $("err-msg").textContent = text; $("err-msg").className = "msg " + (kind || ""); };
  const errorText = (body) => (Array.isArray(body.detail) ? body.detail.join(" · ") : body.detail || "Refusé.");

  // Copie dans le presse-papiers ; repli par une zone de texte cachée quand le navigateur refuse l'API (page servie en http hors localhost).
  async function copyText(text) {
    try { await navigator.clipboard.writeText(text); return true; } catch { /* API refusée : repli ci-dessous */ }
    const area = el("textarea", { value: text });
    area.style.cssText = "position:fixed;opacity:0;top:0;left:0";
    document.body.appendChild(area);
    area.select();
    let ok = false;
    try { ok = document.execCommand("copy"); } catch { ok = false; }
    area.remove();
    return ok;
  }

  // Dernière adresse copiée : son bouton garde « Copié ✓ » jusqu'à ce qu'une autre adresse soit copiée (même après un redessin du tableau).
  let copiedAddress = "";
  const copyLabel = (address) => (address === copiedAddress ? "Copié ✓" : "Copier");

  // Petit bouton « Copier » : copie l'adresse de la planète sans toucher à la ligne (pas de dépliage au clic).
  function copyButton(address) {
    const btn = el("button", { type: "button", className: "secondary small copy-coords", textContent: copyLabel(address) });
    btn.dataset.address = address;
    btn.title = `Copier ${address}`;
    btn.setAttribute("aria-label", `Copier les coordonnées ${address}`);
    btn.addEventListener("click", async (event) => {
      event.stopPropagation();
      if (!(await copyText(address))) {
        btn.textContent = "Échec";
        setTimeout(() => { btn.textContent = copyLabel(address); }, 1500);
        return;
      }
      copiedAddress = address;
      document.querySelectorAll("button.copy-coords").forEach((b) => { b.textContent = copyLabel(b.dataset.address); });
    });
    return btn;
  }

  window.errantCopyButton = copyButton; // réutilisé par le tableau des Errants retenus par le sondage (errant-probe.js)

  function statusLine(s) {
    const counts = `${s.errants} Errant(s), ${s.planets} planète(s), ${s.points_read} fiche(s) de points lue(s)${s.errors ? `, ${s.errors} erreur(s)` : ""}`;
    if (s.running) return `Scan en cours — ${s.message}${s.sector ? ` : secteur ${s.sector}, sous-zone ${s.zone_done}/${s.zone_total}` : ""} — ${counts}.`;
    if (s.started) return `Dernier scan (${s.source}, ${s.started} → ${s.finished}) : ${s.message} — ${counts}.`;
    return "Aucun scan lancé.";
  }

  function summaryLine(r) {
    if (!r.scanned_at) return "Aucun relevé pour l'instant.";
    const factions = Object.entries(data.factions).map(([id, label]) => `${label} ${r.factions[id] || 0}`).join(", ");
    return `Dernier relevé : ${r.scanned_at} (${r.source})${r.complete ? "" : ", incomplet"} — ${r.errants.length} Errant(s), ${r.planet_count} planète(s) — ${factions}.`;
  }

  function rowsFor(e) {
    const isOpen = open.has(e.name);
    const name = el("button", { type: "button", className: "link", textContent: e.name });
    name.setAttribute("aria-expanded", String(isOpen));
    const row = el("tr", { className: "errant-row" },
      el("td", { className: "num", textContent: String(e.rank) }), el("td", {}, name),
      el("td", { textContent: data.factions[e.faction] || "inconnue" }),
      el("td", { className: "num", textContent: number(e.points) }), el("td", { className: "num", textContent: String(e.planets.length) }));
    row.addEventListener("click", () => { if (open.has(e.name)) open.delete(e.name); else open.add(e.name); shown = ""; renderTable(); });
    if (!isOpen) return [row];
    const places = el("ul", {}, ...e.planets.map((p) => el("li", {}, el("span", { textContent: `${p.planet} — ${p.address} ` }), copyButton(p.address))));
    return [row, el("tr", {}, el("td", { colSpan: 5, className: "errant-places" }, places))];
  }

  function groupTable(entries) {
    const head = el("tr", {}, ...["Rang", "Errant", "Faction", "Points", "Position", "Distance"].map((t) => el("th", { textContent: t })));
    const rows = entries.map((e) => el("tr", {},
      el("td", { className: "num", textContent: String(e.rank) }), el("td", { textContent: e.name }),
      el("td", { textContent: data.factions[e.faction] || "inconnue" }), el("td", { className: "num", textContent: number(e.points) }),
      el("td", {}, el("span", { textContent: `${e.planet} — ${e.address} ` }), copyButton(e.address)),
      el("td", { className: "num", textContent: e.distance === undefined ? "?" : number(Math.round(e.distance)) })));
    return el("table", { className: "inv errants" }, el("thead", {}, head), el("tbody", {}, ...rows));
  }

  function groupBlock(title, key, entries) {
    const box = el("details", {}, el("summary", { textContent: `${title} — ${entries.length} planète(s) d'Errant` }), entries.length ? groupTable(entries) : el("p", { className: "hint", textContent: "Aucun Errant." }));
    box.open = openGroups.has(key);
    box.addEventListener("toggle", () => { if (box.open) openGroups.add(key); else openGroups.delete(key); });
    return box;
  }

  function renderGroups() {
    const g = data.groups;
    const note = $("err-groups-note");
    note.hidden = false;
    if (!data.result.scanned_at) note.textContent = "Aucun relevé pour l'instant.";
    else if (!g.planets.length) note.textContent = "Vos planètes ne sont pas encore connues du bot (onglet Planètes).";
    else if (!g.calibrated) note.textContent = "La place des secteurs n'est pas connue : lancez un scan (le calibrage a lieu en fin de scan).";
    else note.textContent = `Distances en unités de carte ; écart moyen du calibrage : ${g.residual}. Un Errant apparaît sous chacune de ses planètes.`;
    const signature = `${data.result.scanned_at}|${g.calibrated}|${g.planets.map((p) => p.planet + p.entries.length).join(",")}|${g.unknown.length}`;
    if (signature === shown) return;
    shown = signature;
    const blocks = g.planets.map((p) => groupBlock(`${p.planet} (${p.coords})`, p.planet, p.entries));
    if (g.unknown.length) blocks.push(groupBlock("Position inconnue", "?", g.unknown));
    $("err-groups").replaceChildren(...blocks);
  }

  function renderTable() {
    const r = data.result;
    $("err-ranking").hidden = view !== "points";
    $("err-groups").hidden = view !== "planets";
    $("err-groups-note").hidden = view !== "planets";
    if (view === "planets") return renderGroups();
    const signature = `${r.scanned_at}|${[...open].join(",")}`;
    if (signature === shown) return;
    shown = signature;
    $("err-body").replaceChildren(...r.errants.flatMap(rowsFor));
  }

  document.querySelectorAll('input[name="err-view"]').forEach((radio) => {
    radio.checked = radio.value === view;
    radio.addEventListener("change", () => {
      view = radio.value;
      try { localStorage.setItem(VIEW_KEY, view); } catch { /* stockage refusé : le choix n'est gardé que pour cette page */ }
      shown = "";
      if (data) renderTable();
    });
  });

  function renderStatus() {
    const s = data.status;
    $("err-status").textContent = statusLine(s);
    $("err-summary").textContent = summaryLine(data.result);
    $("err-start").disabled = s.running;
    $("err-stop").hidden = !s.running;
    $("err-next").textContent = data.next_auto ? `Prochain scan automatique : ${data.next_auto}.` : "Aucun scan automatique programmé.";
  }

  function render() {
    if (!dirty) $("err-time").value = data.settings.time;
    renderStatus();
    renderTable();
  }

  async function send(url, options) {
    const res = await fetch(url, options);
    const body = await res.json().catch(() => ({}));
    return { ok: res.ok, body };
  }

  async function save(time) {
    const { ok, body } = await send(api, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ time }) });
    if (!ok) { say(errorText(body), "error"); return false; }
    data = body;
    dirty = false;
    render();
    return true;
  }

  $("err-time").addEventListener("input", () => { dirty = true; });
  $("err-save").addEventListener("click", async () => {
    say("Enregistrement…");
    try { if (await save($("err-time").value)) say("Enregistré.", "ok"); } catch { say("Enregistrement impossible : le bot ne répond pas.", "error"); }
  });
  $("err-clear").addEventListener("click", async () => {
    try { $("err-time").value = ""; if (await save("")) say("Plus de scan automatique.", "ok"); } catch { say("Le bot ne répond pas.", "error"); }
  });
  $("err-start").addEventListener("click", async () => {
    try {
      const { ok, body } = await send(api + "/start", { method: "POST" });
      if (!ok) { say(errorText(body), "error"); return; }
      data = body;
      renderStatus();
      say("Scan lancé : il démarre dès que le passage en cours est fini.", "ok");
    } catch { say("Le bot ne répond pas.", "error"); }
  });
  $("err-stop").addEventListener("click", async () => {
    try {
      const { body } = await send(api + "/stop", { method: "POST" });
      data = body;
      renderStatus();
      say("Arrêt demandé : la lecture en cours se termine.", "ok");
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
