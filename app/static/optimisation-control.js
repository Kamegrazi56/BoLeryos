// Les formulaires changent le pilotage de cette instance. Seul l’ordonnanceur peut dépenser.
window.createOptimisationControls = (get, refresh, cancel) => {
  const { el } = window.ui;
  const labels = { constructions: "Constructions", researches: "Recherches", populations: "Population" };
  const domains = Object.keys(labels);
  let state = null;
  let rows = [];
  let technologies = {};
  let saving = false;
  let dirty = false;

  function feedback(message, error = false) {
    const node = get("feedback");
    node.textContent = message;
    node.hidden = !message;
    node.classList.toggle("op-warning", error);
  }

  function choices(select, pairs) {
    const previous = select.value;
    select.replaceChildren(...pairs.map(([value, name]) => new Option(name, value)));
    if (pairs.some(([value]) => value === previous)) select.value = previous;
  }

  function selection() {
    return domains.filter(fid => get(fid).value === "auto");
  }

  function modeLabels() {
    const enabled = get("enabled").checked;
    const ready = !enabled || selection().length > 0;
    get("apply").disabled = saving || !ready || !dirty;
    const active = selection().some(fid => state.features[fid]);
    get("mode-state").textContent = !ready ? "Choisir un domaine" : dirty ? "Modifications à enregistrer"
      : !enabled ? "Conseils seuls" : !state.bot_on ? "Bot arrêté" : !active ? "Fonctions arrêtées" : "Pilotage activé";
    for (const fid of domains) {
      const auto = enabled && get(fid).value === "auto";
      const note = get(fid).nextElementSibling;
      note.textContent = !state.features[fid] ? "Fonction arrêtée" : auto ? "Choix du bot" : "Liste habituelle";
      note.classList.toggle("op-live", state.features[fid] && auto && !dirty && state.bot_on);
    }
    get("priority").hidden = !state.enabled || dirty || !rows.length;
  }

  function populateItems() {
    const row = rows.find(p => p.name === get("world").value);
    const fid = get("domain").value;
    const army = fid === "populations";
    const levels = army ? row?.units : fid === "researches" ? technologies : row?.levels;
    const pairs = Object.entries(state.catalog[fid] || {}).flatMap(([key, name]) => {
      const n = levels?.[key];
      if (!Number.isInteger(n) || (!army && n >= 500)) return [];
      return [[key, name + (army ? " · " + n.toLocaleString("fr-FR") + " sur place" : " · niv. " + (n + 1))]];
    });
    choices(get("item"), pairs);
    get("count-label").hidden = !army;
    get("count").disabled = !army;
    get("count").required = army;
    get("add").disabled = !pairs.length;
    get("add").textContent = pairs.length ? "Donner la priorité" : "Relevé nécessaire";
  }

  function showOrders() {
    const orders = state.orders.map(order => {
      const enabled = state.enabled && state.domains.includes(order.domain) && state.features[order.domain];
      const caption = state.catalog[order.domain][order.item];
      const target = order.domain === "populations" ? " · effectif " : " · niv. ";
      const title = caption + target + order.target.toLocaleString("fr-FR");
      const remove = el("button", { type: "button", className: "secondary", textContent: "Retirer" });
      remove.setAttribute("aria-label", "Retirer la priorité sur " + order.planet);
      remove.addEventListener("click", () => save("orders/cancel", { planet: order.planet }, "Priorité retirée."));
      return el("div", { className: "op-pilot-line" }, el("strong", { textContent: order.planet }),
        el("span", { textContent: title + (enabled ? "" : " · en pause") }), remove);
    });
    get("orders").replaceChildren(...orders);
  }

  function update(data) {
    if (!data.control || saving) return;
    const changed = !state || state.revision !== data.control.revision;
    state = data.control;
    rows = data.planets;
    technologies = data.technologies;
    get("pilot").hidden = false;
    if (changed) {
      if (dirty) feedback("Les priorités ont changé. Vérifiez vos choix.", true);
      dirty = state.error;
      get("enabled").checked = state.enabled;
      for (const fid of domains) get(fid).value = state.domains.includes(fid) ? "auto" : "list";
      if (state.error) feedback("Réglages illisibles. Enregistrez vos choix pour reprendre.", true);
    }
    choices(get("world"), rows.map(row => [row.name, row.name]));
    choices(get("domain"), state.domains.map(fid => [fid, labels[fid]]));
    modeLabels();
    showOrders();
    populateItems();
  }

  async function save(path, values, message) {
    if (saving || !state) return;
    cancel();
    saving = true;
    const panel = get("pilot");
    panel.inert = true;
    feedback("Enregistrement…");
    try {
      const response = await fetch("/api/optimisation/" + path, {
        method: path === "settings" ? "PUT" : "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ...values, revision: state.revision }),
      });
      const result = await response.json();
      if (!response.ok) {
        feedback(typeof result.detail === "string" ? result.detail : "Vérifiez les valeurs saisies.", true);
        return;
      }
      dirty = false;
      state = result;
      get("priority").open = false;
      get("count").value = "";
      feedback(message);
    } catch {
      feedback("Enregistrement non confirmé. Vérifiez les réglages.", true);
    } finally {
      saving = panel.inert = false;
      await refresh();
    }
  }

  for (const fid of domains) choices(get(fid), [["list", "Ma liste"], ["auto", "Optimisation"]]);
  get("modes").addEventListener("change", () => {
    dirty = true;
    feedback("");
    modeLabels();
  });
  get("modes").addEventListener("submit", event => {
    event.preventDefault();
    save("settings", { enabled: get("enabled").checked, domains: selection() }, "Pilotage enregistré.");
  });
  for (const id of ["world", "domain", "item"]) get(id).addEventListener("change", () => {
    get("count").value = "";
    populateItems();
  });
  get("order").addEventListener("submit", event => {
    event.preventDefault();
    const planet = get("world").value;
    const domain = get("domain").value;
    const item = get("item").value;
    const row = rows.find(p => p.name === planet);
    if (!row || !item || dirty) return;
    const levels = domain === "researches" ? technologies : row.levels;
    const target = domain === "populations" ? get("count").valueAsNumber : levels[item] + 1;
    save("orders", { order: { planet, domain, item, target } }, "Priorité enregistrée.");
  });
  return { update, busy: () => saving };
};
