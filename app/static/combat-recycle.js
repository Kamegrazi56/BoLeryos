// Recyclage de combat : délai après le combat, cas surveillés, lecture des Capteurs à la demande et suivi des combats repérés.
(() => {
  const { el } = window.ui;
  const $ = (id) => document.getElementById(id);
  const api = "/api/combat-recycle";
  let data = null;
  let dirty = false;

  const say = (text, kind) => { $("cmb-msg").textContent = text; $("cmb-msg").className = "msg " + (kind || ""); };
  const errorText = (body) => (Array.isArray(body.detail) ? body.detail.join(" · ") : body.detail || "Refusé.");
  const clock = (ts) => new Date(ts * 1000).toLocaleTimeString("fr-FR", { hour: "2-digit", minute: "2-digit", second: "2-digit", timeZone: "Europe/Paris" });
  const MODE = { group: "Attaque groupée", solo: "Mon attaque", defense: "Attaque contre moi" };
  const STATE = { sent: "envoyé", skipped: "sauté", failed: "échec" };
  const what = (counts) => Object.entries(counts || {}).map(([unit, n]) => `${n} × ${unit}`).join(" + ");

  function statusSentence() {
    const parts = [];
    parts.push(data.last_scan_at ? `Dernière lecture des Capteurs à ${clock(data.last_scan_at)} : ${data.scan_note}.` : "Aucune lecture des Capteurs pour l'instant.");
    if (!data.enabled) parts.push("La fonctionnalité est désactivée : rien ne partira tant qu'elle ne sera pas activée.");
    if (data.busy) parts.push(`En cours : ${data.busy}.`);
    return parts.join(" ");
  }

  function jobRow(job) {
    const state = job.state ? `${STATE[job.state] || job.state}${job.note ? " — " + job.note : ""}` : "en attente";
    const departure = job.sent_at ? `${clock(job.sent_at)} (${what(job.counts)})` : clock(job.depart_at);
    return el("tr", {}, ...[MODE[job.mode] || job.mode, job.source, job.target, clock(job.combat_at), departure, state].map((text) => el("td", { textContent: text })));
  }

  function options(id, placeholder, items) {
    const select = $(id);
    const signature = JSON.stringify([placeholder, items]);
    if (select.dataset.options === signature) return;
    const previous = select.value;
    select.replaceChildren(new Option(placeholder, ""), ...items.map(([value, name]) => new Option(name, value)));
    select.dataset.options = signature;
    if (items.some(([value]) => value === previous)) select.value = previous;
  }

  function updateProgram() {
    $("cmb-program").disabled = !!data?.busy || !$("cmb-group").value || !$("cmb-source").value;
  }

  function render() {
    if (!dirty) {
      $("cmb-delay").value = data.settings.delay_s;
      $("cmb-scan").value = data.settings.scan_minutes;
      $("cmb-solo").checked = data.settings.solo;
      $("cmb-defense").checked = data.settings.defense;
    }
    const groups = data.groups.filter((g) => g.combat_at * 1000 > Date.now());
    options("cmb-group", groups.length ? "Choisir une attaque" : "Aucune attaque lue",
      groups.map((g) => [g.id, `${g.to} · ${g.target} · ${clock(g.combat_at)}`]));
    options("cmb-source", Object.keys(data.planets).length ? "Choisir une planète" : "Scannez vos planètes",
      Object.entries(data.planets).map(([coords, name]) => [coords, `${name} · ${coords}`]));
    $("cmb-group-scan").disabled = !!data.busy;
    updateProgram();
    $("cmb-status").textContent = statusSentence();
    const jobs = [...data.jobs].sort((a, b) => b.combat_at - a.combat_at);
    $("cmb-table").hidden = jobs.length === 0;
    $("cmb-rows").replaceChildren(...jobs.map(jobRow));
    $("cmb-scan-now").disabled = !!data.busy;
    $("cmb-cancel").disabled = !data.jobs.some((job) => !job.state);
  }

  async function call(method, path, body, working) {
    if (working) say(working);
    try {
      const res = await fetch(api + path, { method, headers: { "Content-Type": "application/json" }, body: body ? JSON.stringify(body) : undefined });
      const answer = await res.json().catch(() => ({}));
      if (!res.ok) { say(errorText(answer), "error"); return false; }
      data = answer;
      render();
      if (answer.message) say(answer.message, "ok");
      return true;
    } catch { say("Le bot ne répond pas.", "error"); return false; }
  }

  ["cmb-delay", "cmb-scan", "cmb-solo", "cmb-defense"].forEach((id) => $(id).addEventListener("input", () => { dirty = true; }));
  $("cmb-save").addEventListener("click", async () => {
    const body = { delay_s: Math.floor(Number($("cmb-delay").value)), scan_minutes: Math.floor(Number($("cmb-scan").value)),
      solo: $("cmb-solo").checked, defense: $("cmb-defense").checked };
    if (await call("PUT", "", body, "Enregistrement…")) { dirty = false; render(); say("Enregistré.", "ok"); }
  });
  $("cmb-scan-now").addEventListener("click", () => call("POST", "/scan", null, "Lecture des Capteurs…"));
  $("cmb-group-scan").addEventListener("click", () => call("POST", "/groups/scan", null, "Lecture des attaques groupées…"));
  for (const id of ["cmb-group", "cmb-source"]) $(id).addEventListener("change", updateProgram);
  $("cmb-program").addEventListener("click", async () => {
    if (dirty) return say("Enregistrez vos réglages avant de programmer le recyclage.", "error");
    const body = { choice_id: $("cmb-group").value, coords: $("cmb-source").value };
    if (await call("POST", "/groups", body, "Programmation…")) {
      $("cmb-group").value = "";
      updateProgram();
    }
  });
  $("cmb-cancel").addEventListener("click", () => call("DELETE", "/pending", null, "Annulation…"));

  async function refresh() {
    try {
      data = await (await fetch(api)).json();
      render();
    } catch { /* le bot redémarre : on réessaie */ }
  }
  refresh();
  setInterval(refresh, 5000);
})();
