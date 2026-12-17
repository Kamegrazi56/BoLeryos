// Évènement de Fouilles (« Appel des profondeurs », GRAZI-289) : le nom de l'évènement lu dans le jeu et une seule case pour que
// le bot le prenne en compte ou non. La case s'enregistre dès qu'on la change.
(() => {
  const $ = (id) => document.getElementById(id);
  const api = "/api/excavations/event";
  const DEFAULT_NAME = "Appel des profondeurs";
  let saving = false;

  const say = (text, kind) => { $("dig-msg").textContent = text; $("dig-msg").className = "msg " + (kind || ""); };

  // Le titre garde sa bulle d'aide (dernier enfant) : seul le texte du nom change.
  function showName(name) {
    const title = $("dig-title");
    if (title.firstChild && title.firstChild.nodeType === Node.TEXT_NODE) title.firstChild.textContent = `${name} `;
    $("tab-digevent").textContent = name;
  }

  function render(data) {
    showName((data.event && data.event.title) || DEFAULT_NAME);
    if (!saving) $("dig-enabled").checked = !!data.enabled;
  }

  $("dig-enabled").addEventListener("change", async () => {
    saving = true;
    say("Enregistrement…");
    try {
      const res = await fetch(api, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ enabled: $("dig-enabled").checked }) });
      if (!res.ok) throw new Error(String(res.status));
      render(await res.json());
      say("Enregistré.", "ok");
    } catch {
      say("Le bot ne répond pas : la case n'est pas enregistrée.", "error");
    }
    saving = false;
  });

  async function refresh() {
    try {
      render(await (await fetch(api)).json());
    } catch { /* le bot redémarre : on réessaie */ }
  }
  refresh();
  setInterval(refresh, 5000);
})();
