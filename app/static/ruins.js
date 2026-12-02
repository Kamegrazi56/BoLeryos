// Recyclage des ruines (événement « Ruée de Ruines ») : vaisseau, quantité (nombre ou « Max »), marge, intervalle entre vagues,
// bouton « La vague est apparue » et état de la vague en cours.
(() => {
  const { el } = window.ui;
  const $ = (id) => document.getElementById(id);
  const api = "/api/ruins";
  let data = null;
  let dirty = false;

  const say = (text, kind) => { $("ruin-msg").textContent = text; $("ruin-msg").className = "msg " + (kind || ""); };
  const errorText = (body) => (Array.isArray(body.detail) ? body.detail.join(" · ") : body.detail || "Refusé.");
  const clock = (ts) => new Date(ts * 1000).toLocaleTimeString("fr-FR", { hour: "2-digit", minute: "2-digit" });
  const number = (id) => ($(id).value === "" ? null : Number($(id).value));
  const IDS = ["ruin-unit", "ruin-mode", "ruin-count", "ruin-margin", "ruin-check", "ruin-cadence-auto", "ruin-cadence-min", "ruin-cadence-max"];

  function statusSentence() {
    const d = data;
    if (d.pending) {
      const w = d.wave;
      const progress = w && w.found ? ` ${w.found} ruine(s) trouvée(s), ${w.launched} recyclée(s), ${w.skipped} non traitée(s).` : " Recherche des ruines en cours.";
      return `Vague signalée à ${clock(d.pending.at)} (${d.pending.source}).` + progress;
    }
    const parts = [];
    if (d.last_wave) parts.push(`Dernière vague à ${clock(d.last_wave.at)} : ${d.last_wave.launched} ruine(s) recyclée(s) sur ${d.last_wave.ruins} (${d.last_wave.recyclers} recycleur(s)).`);
    else parts.push("Aucune vague traitée pour l'instant.");
    if (d.expected) parts.push(` Prochaine vague attendue entre ${clock(d.expected[0])} et ${clock(d.expected[1])}.`);
    else parts.push(" Dernière vague inconnue : le bot cherche les ruines à chaque vérification, jusqu'à ce qu'une vague apparaisse.");
    if (d.enabled && d.next_check) parts.push(` Prochaine vérification à ${clock(d.next_check)}.`);
    if (!d.enabled) parts.push(" La fonctionnalité est désactivée : le pop-up n'est pas lu et le bouton est refusé.");
    return parts.join("");
  }

  function renderRules() {
    const r = data.rules;
    const lines = r ? [
      r.per_wave != null ? `Ruines par vague : ${r.per_wave}` : null,
      r.cadence_min != null ? `Intervalle entre deux vagues : ${r.cadence_min}–${r.cadence_max} min` : null,
      r.ceiling != null ? `Plafond : ${r.ceiling} recycleurs par mission` : null,
      r.display_min != null ? `Durée d'affichage : ${r.display_min}–${r.display_max} min` : null,
    ].filter(Boolean) : ["Règles de l'événement pas encore lues (le bot les lit une fois par jour, ou avec le bouton)."];
    $("ruin-rules-list").replaceChildren(...lines.map((t) => el("li", { textContent: t })));
  }

  function render() {
    const s = data.settings;
    $("ruin-unit").value = s.unit;
    $("ruin-mode").value = s.mode;
    $("ruin-count").value = s.count;
    $("ruin-count").disabled = s.mode === "max";
    $("ruin-margin").value = s.margin_s;
    $("ruin-check").value = s.check_every;
    $("ruin-cadence-auto").checked = s.cadence_auto;
    $("ruin-cadence-min").value = s.cadence_min ?? "";
    $("ruin-cadence-max").value = s.cadence_max ?? "";
    $("ruin-cadence-min").disabled = $("ruin-cadence-max").disabled = s.cadence_auto;
    renderStatus();
  }

  function renderStatus() {
    $("ruin-status").textContent = statusSentence();
    renderRules();
    $("ruin-rules").disabled = !!data.scanning;
  }

  const formValue = () => ({
    unit: $("ruin-unit").value, mode: $("ruin-mode").value, count: number("ruin-count") ?? 1, margin_s: number("ruin-margin") ?? 0, check_every: number("ruin-check") ?? 10,
    cadence_auto: $("ruin-cadence-auto").checked, cadence_min: number("ruin-cadence-min"), cadence_max: number("ruin-cadence-max"),
  });
  IDS.forEach((id) => $(id).addEventListener("input", () => {
    dirty = true;
    $("ruin-count").disabled = $("ruin-mode").value === "max";
    $("ruin-cadence-min").disabled = $("ruin-cadence-max").disabled = $("ruin-cadence-auto").checked;
  }));

  async function send(path, method, body, working, done) {
    say(working);
    try {
      const res = await fetch(api + path, { method, headers: { "Content-Type": "application/json" }, body: body ? JSON.stringify(body) : undefined });
      const answer = await res.json().catch(() => ({}));
      if (!res.ok) { say(errorText(answer), "error"); return false; }
      const keep = dirty && method !== "PUT" ? formValue() : null;
      data = answer;
      if (keep) data.settings = keep;
      if (method === "PUT") dirty = false;
      render();
      say(answer.message || done, "ok");
      return true;
    } catch { say("Le bot ne répond pas.", "error"); return false; }
  }

  $("ruin-save").addEventListener("click", () => send("", "PUT", formValue(), "Enregistrement…", "Enregistré."));
  $("ruin-trigger").addEventListener("click", () => send("/trigger", "POST", null, "Signalement de la vague…", "Vague signalée."));
  $("ruin-rules").addEventListener("click", () => send("/rules", "POST", null, "Lecture des règles dans le jeu…", "Règles relues."));

  async function refresh() {
    try {
      const fresh = await (await fetch(api)).json();
      if (!data || !dirty) { data = fresh; render(); return; }
      data = { ...fresh, settings: formValue() };
      renderStatus();
    } catch { /* le bot redémarre : on réessaie */ }
  }
  refresh();
  setInterval(refresh, 5000);
})();
