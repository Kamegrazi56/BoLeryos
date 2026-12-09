// Fonderie (événement « Fonderies Khar'Zul ») : délai après l'impact, reconnaissance de l'attaque groupée, scan des recycleurs,
// choix des recycleurs à envoyer par planète, programmation de l'envoi et dernier résultat.
(() => {
  const { el } = window.ui;
  const $ = (id) => document.getElementById(id);
  const api = "/api/foundry";
  const UNITS = ["Recycleur I", "Recycleur II"];
  let data = null;
  let dirtyDelay = false;
  let shown = "";

  const say = (text, kind) => { $("fdry-msg").textContent = text; $("fdry-msg").className = "msg " + (kind || ""); };
  const errorText = (body) => (Array.isArray(body.detail) ? body.detail.join(" · ") : body.detail || "Refusé.");
  const clock = (ts) => new Date(ts * 1000).toLocaleTimeString("fr-FR", { hour: "2-digit", minute: "2-digit", second: "2-digit", timeZone: "Europe/Paris" });
  const STATUS = { sent: "envoyé", skipped: "sauté", failed: "échec" };

  function operationSentence() {
    const op = data.operation;
    if (!op) return "Aucune attaque reconnue pour l'instant.";
    const send = op.engagement_at + data.settings.delay_s;
    return `${op.target} (${op.address}) : impact à ${clock(op.engagement_at)}, envoi prévu à ${clock(send)} (délai de ${data.settings.delay_s} s). `
      + `Lu à ${clock(op.read_at)}.` + (op.note ? ` Attention : ${op.note}.` : "");
  }

  function statusSentence() {
    const a = data.armed;
    const parts = [];
    if (a) {
      parts.push(`Envoi programmé à ${clock(a.send_at)} (impact ${clock(a.operation.engagement_at)} + ${a.delay_s} s) vers ${a.operation.address}, ${a.planets.length} planète(s).`);
      if (!data.enabled) parts.push("La fonctionnalité est désactivée : rien ne partira tant qu'elle ne sera pas activée.");
    } else parts.push("Rien de programmé.");
    if (data.busy) parts.push(`Lecture en cours (${data.busy}).`);
    return parts.join(" ");
  }

  function resultLines() {
    const r = data.result;
    const a = data.armed;
    const planets = a ? a.planets.filter((p) => p.status) : r ? r.planets : [];
    const lines = planets.map((p) => {
      const what = p.counts ? UNITS.filter((u) => p.counts[u]).map((u) => `${p.counts[u]} × ${u}`).join(" + ") : "";
      return `${p.name} : ${STATUS[p.status] || p.status}${what ? " — " + what : ""}${p.note ? " (" + p.note + ")" : ""}`;
    });
    if (!a && r) lines.unshift(`Dernier envoi (prévu à ${clock(r.send_at)}) : ${r.summary}.`);
    return lines;
  }

  function stockCell(planet, unit) { return el("td", { className: "num", textContent: String(planet.stocks[unit] || 0) }); }

  function inputCell(planet, unit) {
    const max = planet.stocks[unit] || 0;
    const chosen = (data.selection[planet.name] || {})[unit] || 0;
    const input = el("input", { type: "number", min: "0", max: String(max), step: "1", value: String(chosen), disabled: max === 0 });
    input.setAttribute("aria-label", `${unit} à envoyer depuis ${planet.name}`);
    input.dataset.planet = planet.name;
    input.dataset.unit = unit;
    const all = el("button", { type: "button", className: "secondary", textContent: "Tout", disabled: max === 0, title: "Tout le stock" });
    all.addEventListener("click", () => { input.value = String(max); saveSelection(); });
    input.addEventListener("change", saveSelection);
    return el("td", {}, input, " ", all);
  }

  function renderTable() {
    const planets = (data.scan && data.scan.planets) || [];
    const key = JSON.stringify([data.scan, data.selection]);
    $("fdry-table").hidden = planets.length === 0;
    $("fdry-scan-note").textContent = !data.scan ? "Aucun scan pour l'instant : lancez « Scanner les recycleurs »."
      : planets.length ? `Scan de ${clock(data.scan.read_at)} : ${planets.length} planète(s) avec des recycleurs. Mettez 0 pour ne rien envoyer d'un type.` : "Le scan ne trouve aucun recycleur sur vos planètes.";
    if (key === shown || $("fdry-rows").contains(document.activeElement)) return; // pas de redessin pendant une saisie
    shown = key;
    $("fdry-rows").replaceChildren(...planets.map((p) => el("tr", {}, el("td", { textContent: p.name }),
      stockCell(p, UNITS[0]), inputCell(p, UNITS[0]), stockCell(p, UNITS[1]), inputCell(p, UNITS[1]))));
  }

  function render() {
    if (!dirtyDelay) $("fdry-delay").value = data.settings.delay_s;
    $("fdry-operation").textContent = operationSentence();
    $("fdry-status").textContent = statusSentence();
    $("fdry-result").replaceChildren(...resultLines().map((t) => el("li", { textContent: t })));
    const working = !!data.busy;
    $("fdry-recognize").disabled = $("fdry-scan").disabled = working;
    $("fdry-arm").disabled = working || !data.operation;
    $("fdry-disarm").disabled = !data.armed;
    renderTable();
  }

  function selectionFromForm() {
    const out = {};
    document.querySelectorAll("#fdry-rows input").forEach((input) => {
      const n = Math.floor(Number(input.value));
      if (!(n >= 1)) return;
      const max = Number(input.max);
      (out[input.dataset.planet] = out[input.dataset.planet] || {})[input.dataset.unit] = Math.min(n, max);
    });
    return out;
  }

  async function call(path, method, body, working) {
    if (working) say(working);
    try {
      const res = await fetch(api + path, { method, headers: { "Content-Type": "application/json" }, body: body ? JSON.stringify(body) : undefined });
      const answer = await res.json().catch(() => ({}));
      if (!res.ok) { say(errorText(answer), "error"); return false; }
      data = answer;
      shown = "";
      render();
      if (answer.message) say(answer.message, "ok");
      return true;
    } catch { say("Le bot ne répond pas.", "error"); return false; }
  }

  const saveSelection = () => call("/selection", "PUT", { selection: selectionFromForm() });

  $("fdry-delay").addEventListener("input", () => { dirtyDelay = true; });
  $("fdry-save").addEventListener("click", async () => {
    const ok = await call("", "PUT", { delay_s: Math.floor(Number($("fdry-delay").value)) }, "Enregistrement…");
    if (ok) { dirtyDelay = false; render(); say("Enregistré.", "ok"); }
  });
  $("fdry-recognize").addEventListener("click", () => call("/recognize", "POST", null, "Lecture de la page Opérations…"));
  $("fdry-scan").addEventListener("click", () => call("/scan", "POST", null, "Scan des recycleurs, planète par planète…"));
  $("fdry-arm").addEventListener("click", async () => {
    await saveSelection();
    await call("/arm", "POST", null, "Programmation…");
  });
  $("fdry-disarm").addEventListener("click", () => call("/arm", "DELETE", null, "Annulation…"));

  async function refresh() {
    try {
      data = await (await fetch(api)).json();
      render();
    } catch { /* le bot redémarre : on réessaie */ }
  }
  refresh();
  setInterval(refresh, 5000);
})();
