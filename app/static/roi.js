// ROI des lancements de construction : coût du niveau suivant des trois mines, gain de production et temps de remboursement.
// Le calcul est fait par le bot (roi.py) ; cette page ne fait que l'afficher.
(() => {
  const { el } = window.ui;
  const $ = (id) => document.getElementById(id);
  const NAMES = { "mine-de-fer": "Mine de Fer", "extracteur-de-cristal": "Extracteur de Cristal", "synthetiseur-d-ether": "Synthétiseur d'Éther" };
  const RESOURCES = { fer: "Fer", cristal: "Cristal", ether: "Éther" };
  let roi = { rows: [], read_at: null, error: "", reading: false };
  let refreshing = false; // relevé demandé par le bouton en cours

  /** 1 234 · 12,3 k · 4,56 M · 7,89 Md : trois chiffres significatifs, lisible d'un coup d'œil. */
  function compact(value) {
    const units = [[1e9, " Md"], [1e6, " M"], [1e3, " k"]];
    for (const [size, suffix] of units) {
      if (Math.abs(value) >= size) return (value / size).toLocaleString("fr-FR", { maximumFractionDigits: 2 }) + suffix;
    }
    return Math.round(value).toLocaleString("fr-FR");
  }

  /** 7,5 h · 2 j 3 h · 41 j : durée de remboursement. */
  function span(hours) {
    if (hours < 48) return `${hours.toLocaleString("fr-FR", { maximumFractionDigits: 1 })} h`;
    const days = Math.floor(hours / 24);
    return days >= 100 ? `${days} j` : `${days} j ${Math.round(hours - days * 24)} h`;
  }

  function costTitle(row) {
    return Object.entries(row.costs).map(([k, v]) => `${RESOURCES[k] || k} : ${v === null ? "?" : Math.round(v).toLocaleString("fr-FR")}`).join(" · ");
  }

  /** « Ajouter à la file » : met ce niveau dans la liste d'objectifs de la planète (sans jamais baisser un objectif déjà plus haut). */
  function queueButton(row) {
    const queue = window.constructionQueue;
    const goal = queue && queue.ready() ? queue.goal(row.building, row.planet) : undefined;
    const inQueue = goal !== undefined && goal >= row.next_level;
    const name = `${NAMES[row.building] || row.building} niveau ${row.next_level} sur ${row.planet}`;
    const button = el("button", {
      type: "button", className: "secondary small add-queue", disabled: !queue || !queue.ready() || inQueue,
      textContent: inQueue ? `Dans la file (niv. ${goal})` : "Ajouter à la file",
      title: inQueue ? "Déjà dans la liste d'objectifs de cette planète" : `Ajouter à la liste d'objectifs : ${name}`,
      ariaLabel: inQueue ? `Déjà dans la file : ${name}` : `Ajouter à la file : ${name}`,
    });
    button.addEventListener("click", () => { if (queue.add(row.building, row.planet, row.next_level)) render(); });
    return button;
  }

  function render() {
    const when = roi.read_at ? `Coûts relevés le ${new Date(roi.read_at * 1000).toLocaleString("fr-FR")}.` : "Pas encore de relevé : cliquez sur « Relever les coûts ».";
    $("roi-info").textContent = (roi.error ? `${roi.error} — ` : "") + (roi.reading ? "Relevé en cours…" : when);
    $("roi-info").classList.toggle("warn", Boolean(roi.error));
    $("roi-refresh").disabled = Boolean(roi.reading);
    const box = $("roi-table");
    if (!roi.rows.length) {
      box.replaceChildren(el("p", { className: "empty-state", textContent: "Aucun coût relevé pour l'instant." }));
      return;
    }
    const heads = ["Planète", "Bâtiment", "Niveau", "Coût (éq. Fer)", "Gain par heure (éq. Fer)", "Remboursé en", "Énergie en plus par heure", "File de construction"];
    const rows = roi.rows.map((r, i) => el("tr", { className: i === 0 ? "reached" : "" },
      el("th", { scope: "row", className: "bname", textContent: r.planet }),
      el("td", { textContent: NAMES[r.building] || r.building }),
      el("td", { textContent: `${r.level} → ${r.next_level}` }),
      el("td", { title: costTitle(r), textContent: compact(r.cost_fer) }),
      el("td", { textContent: compact(r.gain_fer_per_hour) }),
      el("td", { textContent: span(r.payback_hours) }),
      el("td", { textContent: compact(r.energy_extra) }),
      el("td", {}, queueButton(r))));
    box.replaceChildren(el("table", { className: "inv roi-table" }, el("thead", {}, el("tr", {}, ...heads.map((h) => el("th", { scope: "col", textContent: h })))), el("tbody", {}, ...rows)));
  }

  $("roi-refresh").addEventListener("click", async () => {
    refreshing = true;
    roi = { ...roi, reading: true, error: "" };
    render();
    try {
      const res = await fetch("/api/constructions/roi/refresh", { method: "POST" });
      roi = res.ok ? (await res.json()).roi : { ...roi, reading: false, error: "Relevé refusé." };
    } catch { roi = { ...roi, reading: false, error: "Relevé impossible : le bot ne répond pas." }; } finally { refreshing = false; }
    render();
  });

  async function load() {
    try {
      const data = await (await fetch("/api/constructions")).json();
      if (!refreshing) { roi = data.roi; render(); } // pendant un relevé demandé, c'est la réponse du bouton qui fait foi
    } catch { /* le bot redémarre : on réessaie */ }
  }
  load();
  window.addEventListener("constructions-queue", render); // la liste d'objectifs a changé (ajout, suppression, relecture du bot)
  setInterval(load, 5000); // le calcul dépend aussi des recherches de l'inventaire, relevé par ailleurs
})();
