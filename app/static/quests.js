// Quêtes quotidiennes : liste en lecture seule de tous les types de quêtes du jeu, par catégorie, avec la fonctionnalité du bot liée.
(() => {
  const { el } = window.ui;
  const $ = (id) => document.getElementById(id);
  const METHODS = { PILLARS: "exploration par les Piliers", FLEET: "exploration par la Flotte" };

  function linked(type) {
    if (!type.features.length) return el("span", { className: "quest-none", textContent: "Pas gérée par le bot" });
    const names = type.features.map((f) => f.label).join(" ou ");
    return el("span", { textContent: names + (type.method ? ` (${METHODS[type.method]})` : "") });
  }

  function render(types) {
    const groups = new Map();
    types.forEach((t) => groups.set(t.category, [...(groups.get(t.category) || []), t]));
    const sections = [...groups].map(([name, items]) => el("section", {},
      el("h3", { textContent: `${name} (${items.length})` }),
      el("ul", { className: "quest-types" }, ...items.map((t) => el("li", {},
        el("strong", { textContent: t.title }), document.createTextNode(" — "), linked(t))))));
    $("quests-list").replaceChildren(...sections);
    const handled = types.filter((t) => t.features.length).length;
    $("quests-status").textContent = `${types.length} types de quêtes dans le jeu ; le bot sait en remplir ${handled}.`;
  }

  async function load() {
    try {
      const res = await fetch("/api/quests");
      if (!res.ok) throw new Error(String(res.status));
      render((await res.json()).types);
    } catch { $("quests-status").textContent = "Liste indisponible : le bot ne répond pas."; }
  }

  load();
})();
