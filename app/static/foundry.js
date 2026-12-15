// Fonderie (événement « Fonderies Khar'Zul ») : délai après l'impact, reconnaissance de l'attaque groupée, scan des recycleurs,
// choix des recycleurs à envoyer par planète, programmation de l'envoi et dernier résultat.
(() => {
  const { el } = window.ui;
  const $ = (id) => document.getElementById(id);
  const api = "/api/foundry";
  const UNITS = ["Recycleur I", "Recycleur II"];
  const SENT_UNIT = "Recycleur II"; // seul type proposé à l'envoi dans le tableau « Recycleurs à envoyer »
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
    const arrive = op.engagement_at + data.settings.delay_s;
    const warn = data.settings.target && data.settings.target !== op.address ? ` Attention : votre cible (${data.settings.target}) n'est pas l'adresse de l'attaque (${op.address}).` : "";
    return `${op.target} (${op.address}) : impact à ${clock(op.engagement_at)}, arrivée voulue à ${clock(arrive)} (X = ${data.settings.delay_s} s). `
      + `Lu à ${clock(op.read_at)}.` + (op.note ? ` Attention : ${op.note}.` : "") + warn;
  }

  function statusSentence() {
    const a = data.armed;
    const parts = [];
    if (a) {
      parts.push(`Envoi programmé vers ${a.target} : impact ${clock(a.operation.engagement_at)}, arrivée voulue à ${clock(a.arrive_at)}, ${a.planets.length} planète(s).`);
      if (!data.enabled) parts.push("La fonctionnalité est désactivée : rien ne partira tant qu'elle ne sera pas activée.");
    } else parts.push("Rien de programmé.");
    if (data.busy) parts.push(`En cours : ${data.busy}.`);
    return parts.join(" ");
  }

  const trip = (s) => (s ? `${Math.floor(s / 60)} min ${String(Math.round(s % 60)).padStart(2, "0")} s` : "");
  const what = (counts) => (counts ? UNITS.filter((u) => counts[u]).map((u) => `${counts[u]} × ${u}`).join(" + ") : "");

  /** Une ligne du plan : planète, recycleurs, trajet, heure de DÉPART calculée par le bot, arrivée voulue, état. */
  function planRow(p, arriveAt) {
    const departure = p.sent_at ? `${clock(p.sent_at)} (envoyé)` : p.depart_at ? clock(p.depart_at) : p.status ? "" : "après l'impact";
    const state = p.status ? `${STATUS[p.status] || p.status}${p.note ? " — " + p.note : ""}` : p.note || "à envoyer";
    return el("tr", {}, ...[p.name, what(p.counts), trip(p.travel_s), departure, p.status === "skipped" || p.status === "failed" ? "" : clock(arriveAt), state]
      .map((text) => el("td", { textContent: text })));
  }

  function renderPlan() {
    const a = data.armed;
    const r = data.result;
    const planets = a ? a.planets : r ? r.planets : [];
    $("fdry-plan").hidden = planets.length === 0;
    $("fdry-plan-rows").replaceChildren(...planets.map((p) => planRow(p, a ? a.arrive_at : r.arrive_at)));
    $("fdry-result").replaceChildren(...(!a && r ? [el("li", { textContent: `Dernier envoi (arrivée voulue à ${clock(r.arrive_at)}) : ${r.summary}.` })] : []));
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
    // Seul le Recycleur II est proposé : on ne garde que les planètes qui en ont en stock.
    const planets = ((data.scan && data.scan.planets) || []).filter((p) => (p.stocks[SENT_UNIT] || 0) > 0);
    const key = JSON.stringify([data.scan, data.selection]);
    $("fdry-table").hidden = planets.length === 0;
    $("fdry-scan-note").textContent = !data.scan ? "Aucun scan pour l'instant : lancez « Scanner les recycleurs »."
      : planets.length ? `Scan de ${clock(data.scan.read_at)} : ${planets.length} planète(s) avec des Recycleurs II. Mettez 0 pour n'en envoyer aucun.` : "Le scan ne trouve aucun Recycleur II sur vos planètes.";
    if (key === shown || $("fdry-rows").contains(document.activeElement)) return; // pas de redessin pendant une saisie
    shown = key;
    $("fdry-rows").replaceChildren(...planets.map((p) => el("tr", {}, el("td", { textContent: p.name }),
      stockCell(p, SENT_UNIT), inputCell(p, SENT_UNIT))));
  }

  function render() {
    if (!dirtyDelay) { $("fdry-delay").value = data.settings.delay_s; $("fdry-target").value = data.settings.target; }
    $("fdry-operation").textContent = operationSentence();
    $("fdry-status").textContent = statusSentence();
    renderPlan();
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

  ["fdry-delay", "fdry-target"].forEach((id) => $(id).addEventListener("input", () => { dirtyDelay = true; }));
  $("fdry-save").addEventListener("click", async () => {
    const ok = await call("", "PUT", { delay_s: Math.floor(Number($("fdry-delay").value)), target: $("fdry-target").value.trim() }, "Enregistrement…");
    if (ok) { dirtyDelay = false; render(); say("Enregistré.", "ok"); }
  });
  $("fdry-recognize").addEventListener("click", () => call("/recognize", "POST", null, "Lecture de la page Opérations…"));
  $("fdry-scan").addEventListener("click", () => call("/scan", "POST", null, "Scan des recycleurs, planète par planète…"));
  $("fdry-arm").addEventListener("click", async () => {
    await saveSelection();
    await call("/arm", "POST", null, "Lecture des trajets, planète par planète…");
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
