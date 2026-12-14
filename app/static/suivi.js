// Page Suivi : le journal lisible du bot (connexion, scan des planètes, avertissements).
// Le plus récent en haut : ce que le bot vient de faire se lit sans descendre.
const { el } = window.ui;
const $ = (id) => document.getElementById(id);

// ------------------------------------------------------------------------------------ journal
let logs = [];
function renderLog() {
  const details = $("log-details").checked, level = $("log-level").value, feature = $("log-feature").value;
  const rank = { info: 0, warn: 1, error: 2 };
  const shown = logs.filter((e) => (details || e.event) && (!level || (rank[e.level] ?? 0) >= rank[level]) && (!feature || e.feature === feature)).reverse();
  const box = $("log");
  // En haut : on y reste pour voir arriver les nouvelles lignes. Plus bas (lecture de lignes anciennes) : les nouvelles
  // lignes s'ajoutent au-dessus sans faire bouger ce qu'on lit.
  const atTop = box.scrollTop <= 8;
  const before = box.scrollHeight;
  if (!shown.length) {
    const empty = feature ? "Aucune ligne pour cette fonctionnalité." : details ? "Journal vide." : "Aucun événement important pour l'instant. Cochez « détails techniques » pour tout voir.";
    box.replaceChildren(el("div", { className: "empty-state", textContent: empty }));
    return;
  }
  box.replaceChildren(...shown.map((e) => el("div", { className: `log-line ${e.level}` }, el("span", { className: "ts", textContent: e.ts }), el("span", { className: "log-text", textContent: e.msg }))));
  if (atTop) box.scrollTop = 0;
  else box.scrollTop += box.scrollHeight - before;
}
$("log-details").addEventListener("change", renderLog);
$("log-level").addEventListener("change", renderLog);
$("log-feature").addEventListener("change", renderLog);

// Liste des fonctionnalités du bot (la fonctionnalité de test n'y figure que si elle est affichée dans Réglages).
async function loadFeatures() {
  try {
    const { features } = await (await fetch("/api/features")).json();
    const showTest = localStorage.getItem("boleryos.showTest") === "1";
    const select = $("log-feature");
    for (const f of features) {
      if (f.id === "test" && !showTest) continue;
      select.append(el("option", { value: f.id, textContent: f.label }));
    }
  } catch { /* liste indisponible : le filtre reste sur « Toutes » */ }
}
loadFeatures();

async function refresh() {
  try {
    logs = (await (await fetch("/api/status?limit=400")).json()).logs;
    renderLog();
  } catch { /* le bot redémarre : on réessaie */ }
}
refresh();
setInterval(refresh, 2000);

// ------------------------------------------------------------------------------------ captures d'écran des erreurs
// Section repliée au départ : seuls le titre et le bouton à droite sont visibles (les images ne se chargent qu'à l'ouverture).
$("captures-toggle").addEventListener("click", () => {
  const open = $("captures-body").hidden; // hidden = replié : le clic l'ouvre
  $("captures-body").hidden = !open;
  $("captures-toggle").setAttribute("aria-expanded", String(open));
  $("captures-toggle").textContent = open ? "Replier" : "Déplier";
});
let shownCaptures = null; // null : rien encore dessiné (une liste vide doit afficher son message)
function renderCaptures(list) {
  const key = list.map((c) => c.name).join("|");
  if (key === shownCaptures) return; // rien de neuf : on ne redessine pas (les images restent chargées)
  shownCaptures = key;
  const box = $("captures");
  if (!list.length) {
    box.replaceChildren(el("div", { className: "empty-state", textContent: "Aucune capture pour l'instant." }));
    return;
  }
  box.replaceChildren(...list.map((c) => {
    const src = window.Instance.scope(`/api/captures/${encodeURIComponent(c.name)}`);
    const image = el("img", { src, alt: `Capture de ${c.ts} : ${c.msg}`, loading: "lazy" });
    const caption = el("div", { className: `capture-text ${c.level}` },
      el("span", { className: "ts", textContent: c.ts }), c.msg);
    return el("a", { className: "capture", href: src, target: "_blank", rel: "noopener" }, image, caption);
  }));
}

async function refreshCaptures() {
  try {
    renderCaptures((await (await fetch("/api/captures")).json()).captures);
  } catch { /* le bot redémarre : on réessaie */ }
}
$("captures-clear").addEventListener("click", async () => {
  if (!window.confirm("Effacer toutes les captures d'écran ?")) return;
  try {
    await fetch("/api/captures", { method: "DELETE" });
    shownCaptures = null;
    refreshCaptures();
  } catch { /* échec : la liste reste affichée */ }
});
refreshCaptures();
setInterval(refreshCaptures, 5000);
