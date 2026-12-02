// Scan des Errants : heure du scan quotidien, lancement manuel, classement par points ; un clic sur un Errant déplie ses positions.
(() => {
  const { el } = window.ui;
  const $ = (id) => document.getElementById(id);
  const api = "/api/errants";
  const number = (n) => (n === null || n === undefined ? "?" : n.toLocaleString("fr-FR"));
  let data = null; // dernière réponse du bot
  let dirty = false; // heure modifiée mais pas enregistrée : la relecture périodique ne l'écrase pas
  let shown = ""; // signature du dernier tableau dessiné (évite de tout redessiner toutes les 3 s)
  const open = new Set(); // Errants dont les positions sont dépliées

  const say = (text, kind) => { $("err-msg").textContent = text; $("err-msg").className = "msg " + (kind || ""); };
  const errorText = (body) => (Array.isArray(body.detail) ? body.detail.join(" · ") : body.detail || "Refusé.");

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
    const places = el("ul", {}, ...e.planets.map((p) => el("li", { textContent: `${p.planet} — ${p.address}` })));
    return [row, el("tr", {}, el("td", { colSpan: 5, className: "errant-places" }, places))];
  }

  function renderTable() {
    const r = data.result;
    const signature = `${r.scanned_at}|${[...open].join(",")}`;
    if (signature === shown) return;
    shown = signature;
    $("err-body").replaceChildren(...r.errants.flatMap(rowsFor));
  }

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
