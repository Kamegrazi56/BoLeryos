// Évènement de Fouilles (GRAZI-289) : bouton « Rechercher l'évènement » (manuel), évènement suivi (nom, ouverture, fin,
// objectifs) et réglages (prise en compte, Fouilles de 24 h la veille, marge avant la fin). Chaque réglage s'enregistre dès
// qu'on le change.
(() => {
  const $ = (id) => document.getElementById(id);
  const api = "/api/excavations/event";
  const DEFAULT_NAME = "Évènement Fouilles";
  const GOAL_NAMES = { duration_3h: "3 h", duration_6h: "6 h", duration_12h: "12 h", duration_24h: "24 h", mira: "avec Mira" };
  let saving = false;

  const say = (text, kind) => { $("dig-msg").textContent = text; $("dig-msg").className = "msg " + (kind || ""); };
  const when = (ts) => new Date(ts * 1000).toLocaleString("fr-FR", { weekday: "short", day: "numeric", month: "numeric", hour: "2-digit", minute: "2-digit", timeZone: "Europe/Paris" });

  // Le titre garde sa bulle d'aide (dernier enfant) : seul le texte du nom change.
  function showName(name) {
    const title = $("dig-title");
    if (title.firstChild && title.firstChild.nodeType === Node.TEXT_NODE) title.firstChild.textContent = `${name} `;
    $("tab-digevent").textContent = name;
  }

  function statusText(ev, enabled) {
    if (!ev || !ev.id) return "Aucun évènement suivi : cliquez sur « Rechercher l'évènement » quand un évènement de Fouilles est annoncé.";
    const now = Date.now() / 1000;
    const span = `ouverture ${when(ev.starts_at)}, fin ${when(ev.ends_at)}`;
    if (ev.ends_at && ev.ends_at <= now) return `Évènement terminé (${span}). Recherchez le suivant quand il sera annoncé.`;
    const off = enabled ? "" : " Pris en compte : non (les Fouilles partent comme réglées).";
    if (ev.starts_at && ev.starts_at > now) return `Évènement à venir : ${span}.${off}`;
    const goals = (ev.goals || []).map((g) => `${GOAL_NAMES[g.family] || g.family} : ${g.progress}/${g.goal}`).join(" · ");
    return `Évènement en cours : ${span}.${goals ? ` Fouilles réussies — ${goals}.` : ""}${off}`;
  }

  function render(data) {
    const ev = data.event;
    showName((ev && ev.title) || DEFAULT_NAME);
    $("dig-status").textContent = statusText(ev, data.enabled);
    $("dig-search-msg").textContent = ev && ev.search_note ? `Dernière recherche (${when(ev.searched_at)}) : ${ev.search_note}` : "";
    $("dig-search").disabled = !!data.searching;
    $("dig-search").textContent = data.searching ? "Recherche en cours…" : "Rechercher l'évènement";
    if (saving) return;
    $("dig-enabled").checked = !!data.enabled;
    $("dig-pre").checked = !!data.pre;
    if (document.activeElement !== $("dig-margin")) $("dig-margin").value = data.margin_min;
  }

  async function save(patch) {
    saving = true;
    say("Enregistrement…");
    try {
      const res = await fetch(api, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(patch) });
      const body = await res.json();
      if (!res.ok) throw new Error(Array.isArray(body.detail) ? body.detail.join(" · ") : "Refusé.");
      saving = false;
      render(body);
      say("Enregistré.", "ok");
    } catch (err) {
      saving = false;
      say(err.message && err.message !== "Failed to fetch" ? err.message : "Le bot ne répond pas : rien n'est enregistré.", "error");
    }
  }

  $("dig-enabled").addEventListener("change", () => save({ enabled: $("dig-enabled").checked }));
  $("dig-pre").addEventListener("change", () => save({ pre: $("dig-pre").checked }));
  $("dig-margin").addEventListener("change", () => {
    const n = Number($("dig-margin").value);
    if (!Number.isInteger(n) || n < 0 || n > 720) { say("Marge : un nombre entier de 0 à 720 minutes.", "error"); return; }
    save({ margin_min: n });
  });
  $("dig-search").addEventListener("click", async () => {
    $("dig-search").disabled = true;
    $("dig-search").textContent = "Recherche en cours…";
    try {
      render(await (await fetch(api + "/search", { method: "POST" })).json());
    } catch {
      $("dig-search-msg").textContent = "Le bot ne répond pas.";
      $("dig-search").disabled = false;
    }
  });

  async function refresh() {
    try {
      render(await (await fetch(api)).json());
    } catch { /* le bot redémarre : on réessaie */ }
  }
  refresh();
  setInterval(refresh, 5000);
})();
