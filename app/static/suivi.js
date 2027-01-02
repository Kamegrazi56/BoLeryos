// Page Journal : le journal lisible du bot (connexion, scan des planètes, avertissements).
// Le plus récent en haut : ce que le bot vient de faire se lit sans descendre.
const { el } = window.ui;
const $ = (id) => document.getElementById(id);

// ------------------------------------------------------------------------------------ journal
let logs = [];
const labels = new Map();
const rows = new Map();

function heading() {
  const instance = Instance.summary()?.instances.find(i => i.id === Instance.current());
  $("log-title").textContent = instance ? "Journal de " + instance.name : "Journal";
  $("journal-scope").textContent = labels.get($("log-feature").value) || "";
}
window.addEventListener("boleryos:instances", heading);

function renderLog(reset = false) {
  heading();
  const details = $("log-details").checked, level = $("log-level").value, feature = $("log-feature").value;
  const rank = { info: 0, warn: 1, error: 2 };
  const shown = logs.filter(e => (details || e.event) && rank[Journal.severity(e)] >= (rank[level] ?? 0) && (!feature || e.feature === feature)).reverse();
  const box = $("log");
  const top = box.getBoundingClientRect().top;
  const anchor = !reset && box.scrollTop > 8 && [...box.children].find(n => n.getBoundingClientRect().bottom > top);
  const offset = anchor && anchor.getBoundingClientRect().top;
  $("journal-date").textContent = shown.length ? Journal.date(shown[0]) : "";
  // Réutiliser les nœuds conserve le focus, les détails ouverts et la sélection du texte.
  const alive = new Set(logs.map(e => e.t));
  for (const key of rows.keys()) if (!alive.has(key)) rows.delete(key);
  const visible = new Set(shown.map(e => e.t));
  for (const child of [...box.children]) if (!visible.has(child.logTime)) child.remove();
  for (const [index, e] of shown.entries()) {
    if (!rows.has(e.t)) {
      const node = Journal.row(e, labels.get(e.feature));
      node.logTime = e.t;
      rows.set(e.t, node);
    }
    const node = rows.get(e.t);
    if (box.children[index] !== node) box.insertBefore(node, box.children[index] || null);
  }
  if (!shown.length) {
    const empty = feature ? "Aucune ligne pour cette fonctionnalité." : details ? "Journal vide." : "Aucun événement important pour l’instant.";
    box.append(el("div", { className: "empty-state", textContent: empty }));
  }
  if (anchor?.isConnected) box.scrollTop += anchor.getBoundingClientRect().top - offset;
  else if (!anchor) box.scrollTop = 0;
}
for (const id of ["log-details", "log-level", "log-feature"]) $(id).addEventListener("change", () => renderLog(true));

// Liste des fonctionnalités du bot (la fonctionnalité de test n'y figure que si elle est affichée dans Réglages).
async function loadFeatures() {
  try {
    const { features } = await (await fetch("/api/features")).json();
    // Les lancements manuels restent filtrables dans le journal après le retrait du minuteur.
    features.push({id: "ships", label: "Construction vaisseaux"});
    const showTest = localStorage.getItem("boleryos.showTest") === "1";
    const select = $("log-feature");
    for (const f of features) {
      if (f.id === "test" && !showTest) continue;
      labels.set(f.id, f.label);
      select.append(el("option", { value: f.id, textContent: f.label }));
    }
  } catch { /* liste indisponible : le filtre reste sur « Toutes » */ }
}

async function refresh() {
  try {
    const response = await fetch("/api/status?limit=400");
    if (!response.ok) return;
    logs = (await response.json()).logs;
  } catch { return; } // Le bot peut être en cours de redémarrage.
  renderLog();
}
loadFeatures().then(refresh);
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
