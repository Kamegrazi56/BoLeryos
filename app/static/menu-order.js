// Menu des Réglages : ordre des onglets choisi par l'utilisateur, à l'intérieur de chaque section (GRAZI-177).
// Les sections (titres) restent en place. L'ordre est enregistré avec les préférences de l'instance.
(() => {
  const nav = document.querySelector(".side-nav");
  if (!nav) return;
  const toolsMenu = nav.dataset.order === "outils";
  const storageKey = "boleryos.outils.ordre";
  const isGroup = (node) => node.classList.contains("side-group");
  const tabs = () => [...nav.querySelectorAll('[role="tab"]')];

  /** Titre de section qui précède l'onglet : c'est lui qui dit à quelle section l'onglet appartient. */
  function groupOf(tab) {
    let node = tab.previousElementSibling;
    while (node && !isGroup(node)) node = node.previousElementSibling;
    return node;
  }
  const sameGroup = (a, b) => groupOf(a) === groupOf(b);

  /** Range les onglets de chaque section selon `order` ; un onglet inconnu de la liste garde sa place relative, en fin de section. */
  function applyOrder(order) {
    const rank = (tab) => { const i = order.indexOf(tab.dataset.tab); return i < 0 ? Infinity : i; };
    if (toolsMenu) {
      nav.append(...tabs().sort((a, b) => rank(a) - rank(b)));
      return;
    }
    [...nav.querySelectorAll(".side-group")].forEach((header) => {
      const members = tabs().filter((t) => groupOf(t) === header);
      members.sort((a, b) => (rank(a) === rank(b) ? 0 : rank(a) < rank(b) ? -1 : 1));
      let anchor = header;
      members.forEach((t) => { anchor.after(t); anchor = t; });
    });
  }

  const say = (text, kind) => {
    const msg = document.getElementById("save-msg");
    if (msg) { msg.textContent = text; msg.className = "save-state " + (kind || ""); }
  };
  async function save() {
    const menu_order = tabs().map((t) => t.dataset.tab);
    if (toolsMenu) {
      try { localStorage.setItem(storageKey, JSON.stringify(menu_order)); }
      catch { /* L’ordre reste valable pour cette page. */ }
      return;
    }
    try {
      const res = await fetch("/api/preferences", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ menu_order }) });
      say(res.ok ? "Ordre du menu enregistré." : "Ordre du menu refusé.", res.ok ? "ok" : "error");
    } catch { say("Enregistrement impossible : le bot ne répond pas.", "error"); }
  }

  /** Place `tab` avant ou après `target` (même section uniquement). */
  function place(tab, target, after) {
    if (tab === target || !sameGroup(tab, target)) return false;
    if (after) target.after(tab); else target.before(tab);
    return true;
  }

  // --- glisser-déposer à la souris
  let dragged = null;
  const clearMarks = () => tabs().forEach((t) => t.classList.remove("drop-before", "drop-after"));
  const lowerHalf = (event, target) => { const r = target.getBoundingClientRect(); return event.clientY > r.top + r.height / 2; };
  tabs().forEach((tab) => {
    tab.draggable = true;
    tab.addEventListener("dragstart", (event) => {
      if (toolsMenu && !event.ctrlKey) { event.preventDefault(); return; }
      dragged = tab;
      tab.classList.add("dragging");
      event.dataTransfer.effectAllowed = "move";
      event.dataTransfer.setData("text/plain", tab.dataset.tab);
    });
    tab.addEventListener("dragend", () => { tab.classList.remove("dragging"); clearMarks(); dragged = null; });
    tab.addEventListener("dragover", (event) => {
      if (!dragged || dragged === tab || !sameGroup(dragged, tab)) return;
      event.preventDefault(); // autorise le dépôt, seulement dans la même section
      clearMarks();
      tab.classList.add(lowerHalf(event, tab) ? "drop-after" : "drop-before");
    });
    tab.addEventListener("drop", (event) => {
      if (!dragged || !sameGroup(dragged, tab)) return;
      event.preventDefault();
      if (place(dragged, tab, lowerHalf(event, tab))) save();
      clearMarks();
    });
    // --- clavier : Alt + flèche haut/bas déplace l'onglet d'un cran dans sa section
    tab.addEventListener("keydown", (event) => {
      if (!(toolsMenu ? event.ctrlKey : event.altKey) || (event.key !== "ArrowUp" && event.key !== "ArrowDown")) return;
      event.preventDefault();
      const down = event.key === "ArrowDown";
      const neighbour = down ? tab.nextElementSibling : tab.previousElementSibling;
      if (neighbour && !isGroup(neighbour) && place(tab, neighbour, down)) { tab.focus(); save(); }
    });
  });

  if (toolsMenu) {
    try {
      const order = JSON.parse(localStorage.getItem(storageKey));
      if (Array.isArray(order)) applyOrder(order);
    } catch { /* Ordre par défaut si les préférences sont illisibles. */ }
    return;
  }
  fetch("/api/preferences").then((r) => r.json()).then(({ preferences }) => {
    if (Array.isArray(preferences.menu_order)) applyOrder(preferences.menu_order);
  }).catch(() => { /* le bot redémarre : ordre d'origine */ });
})();
