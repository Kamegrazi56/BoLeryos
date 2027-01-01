// Les formulaires changent le pilotage de cette instance. Seul l’ordonnanceur peut dépenser.
window.createOptimisationControls = (get, refresh, cancel) => {
  const { el } = window.ui;
  const labels = { constructions: "Constructions", populations: "Population", researches: "Recherches" };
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

  function active(fid) {
    return state.enabled && !state.error && state.domains.includes(fid) && !state.suspended.includes(fid);
  }

  function modeLabels() {
    const managed = domains.filter(active);
    const suspended = state.enabled && state.suspended.length > 0;
    get("enabled").checked = managed.length > 0;
    get("global-label").textContent = managed.length
      ? "Pilotage automatique · " + managed.length + " sur " + domains.length : "Activer les trois";
    get("resume").hidden = !managed.length || managed.length === domains.length;
    get("mode-state").textContent = state.error ? "Réglages illisibles"
      : !managed.length ? suspended ? "Pilotage suspendu" : "Conseils seuls"
      : !state.bot_on ? "Bot arrêté" : state.paused || "Planning général";
    get("mode-help").textContent = suspended
      ? "Vérifiez chaque fonction suspendue avant de la réactiver avec son interrupteur."
      : "Choisissez les fonctions à automatiser. Leurs listes séparées restent en pause.";
    for (const fid of domains) {
      const on = active(fid);
      const note = get(fid);
      get("enabled-" + fid).checked = on;
      get("enabled-" + fid).disabled = state.error;
      note.textContent = on ? "Activée" : state.features[fid] ? "Fonction séparée"
        : state.enabled && state.suspended.includes(fid) ? "Suspendue" : "Désactivée";
      note.classList.toggle("op-live", on);
    }
    get("priority").hidden = !managed.length || !rows.length;
    get("options-state").textContent = state.interval_minutes + " min · transport " + (state.fleet ? "autorisé" : "désactivé");
  }

  function resetOptions() {
    dirty = false;
    get("interval").value = state.interval_minutes;
    get("fleet").checked = state.fleet;
    get("trips").value = state.max_trips;
    get("trips").disabled = !state.fleet;
    get("save-options").disabled = true;
  }

  function populateItems() {
    const fid = get("domain").value;
    const fixed = fid === "researches" && state.research_planet;
    get("world").disabled = !!fixed;
    if (fixed) get("world").value = fixed;
    const row = rows.find(p => p.name === get("world").value);
    const army = fid === "populations";
    const levels = army ? row?.units : fid === "researches" ? technologies : row?.levels;
    const pairs = Object.entries(state.catalog[fid] || {}).flatMap(([key, name]) => {
      const n = levels?.[key];
      if (!row || !Number.isInteger(n) || (!army && n >= 500)) return [];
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
      const enabled = active(order.domain);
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
      if (dirty) feedback("Les réglages ont changé. Vérifiez vos choix.", true);
      else if (!get("feedback").classList.contains("op-warning")) feedback("");
      resetOptions();
    }
    const planets = rows.map(row => [row.name, row.name]);
    choices(get("world"), planets);
    const site = state.research_planet || "";
    const missing = site && !rows.some(row => row.name === site);
    const select = get("lab-planet");
    const sites = [["", "Choix automatique"], ...planets];
    if (missing) sites.push([site, site + " (introuvable)"]);
    choices(select, sites);
    select.value = site;
    select.disabled = state.error || (!rows.length && !site);
    get("lab-help").textContent = missing ? "Planète absente. La recherche attendra une nouvelle sélection ou un relevé."
      : site ? "Si elles sont activées, les recherches partiront uniquement de cette planète."
      : "Si les recherches sont activées, le bot choisit un laboratoire disponible.";
    choices(get("domain"), domains.filter(active).map(fid => [fid, labels[fid]]));
    modeLabels();
    showOrders();
    populateItems();
  }

  async function save(path, values, message, method = "POST") {
    if (saving || !state) return;
    cancel();
    saving = true;
    const panel = get("pilot");
    const domainSwitch = panel.querySelector("#op-domains input:focus, #op-lab-planet:focus");
    panel.inert = true;
    feedback("Enregistrement…");
    try {
      const response = await fetch("/api/optimisation/" + path, {
        method, headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ...values, revision: state.revision }),
      });
      const result = await response.json();
      if (!response.ok) {
        feedback(typeof result.detail === "string" ? result.detail : "Vérifiez les valeurs saisies.", true);
        return;
      }
      state = result;
      if (path === "settings" && !("research_planet" in values)) resetOptions();
      if (path === "settings" || path.startsWith("domains/")) {
        document.dispatchEvent(new Event("optimisation-modifiee"));
      }
      get("priority").open = false;
      get("count").value = "";
      feedback(message);
    } catch {
      feedback("Enregistrement non confirmé. Vérifiez les réglages.", true);
    } finally {
      saving = panel.inert = false;
      update({ control: state, planets: rows, technologies });
      if (domainSwitch && document.activeElement === document.body) domainSwitch.focus({ preventScroll: true });
      await refresh();
    }
  }

  function options() {
    return { interval_minutes: get("interval").valueAsNumber, fleet: get("fleet").checked,
      max_trips: get("trips").disabled ? state.max_trips : get("trips").valueAsNumber };
  }

  function toggle(enabled) {
    if (enabled && dirty && !get("modes").reportValidity()) {
      modeLabels();
      return;
    }
    save("settings", { enabled, ...(enabled && dirty ? options() : {}) }, "", "PUT");
  }

  get("enabled").addEventListener("change", () => toggle(get("enabled").checked));
  get("resume").addEventListener("click", () => toggle(true));
  get("lab-planet").addEventListener("change", event => {
    save("settings", { research_planet: event.target.value }, "Planète de recherche enregistrée.", "PATCH");
  });
  for (const fid of domains) {
    const input = get("enabled-" + fid);
    input.addEventListener("change", () => save("domains/" + fid, { enabled: input.checked }, "", "PUT"));
  }
  get("modes").addEventListener("input", () => {
    dirty = true;
    get("save-options").disabled = false;
    get("trips").disabled = !get("fleet").checked;
    feedback("");
  });
  get("modes").addEventListener("submit", event => {
    event.preventDefault();
    save("settings", options(), "Réglages enregistrés.", "PATCH");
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
    if (!row || !item || !active(domain)) return;
    const levels = domain === "researches" ? technologies : row.levels;
    const target = domain === "populations" ? get("count").valueAsNumber : levels[item] + 1;
    save("orders", { order: { planet, domain, item, target } }, "Priorité enregistrée.");
  });
  return { update, busy: () => saving };
};

// Un raccourci depuis Constructions vers le même ordre unique, sans toucher à la liste.
(() => {
  const get = id => document.getElementById("cons-" + id);
  const box = get("once"), form = get("priority"), message = get("priority-note");
  if (!box) return;
  const world = get("world"), item = get("building");
  let plan, instance;

  function populate() {
    const row = plan.planets.find(p => p.name === world.value);
    const options = Object.entries(plan.control.catalog.constructions).flatMap(([key, name]) => {
      const current = row?.levels[key];
      return Number.isInteger(current) && current < 500 ? [new Option(name + " · niv. " + (current + 1), key)] : [];
    });
    item.replaceChildren(...options);
    const reserved = plan.control.orders.some(o => o.planet === world.value);
    form.querySelector("button").disabled = reserved || !options.length;
    message.textContent = reserved ? "Une priorité existe déjà sur cette planète."
      : options.length ? "" : "Relisez le jeu dans Optimisation pour vérifier les niveaux.";
  }

  box.addEventListener("toggle", async () => {
    form.hidden = true;
    if (!box.open) return;
    message.textContent = "Lecture des niveaux…";
    instance = window.Instance.current();
    try {
      const response = await fetch("/api/optimisation", { cache: "no-store" });
      if (!response.ok) throw new Error();
      plan = await response.json();
      if (instance !== window.Instance.current() || !box.open) return;
      const pilot = plan.control;
      if (!pilot.enabled || !pilot.domains.includes("constructions") || pilot.suspended.includes("constructions")) {
        message.textContent = "Activez le pilotage des constructions dans Optimisation.";
        return;
      }
      world.replaceChildren(...plan.planets.map(p => new Option(p.name, p.name)));
      populate();
      form.hidden = false;
    } catch {
      message.textContent = "Lecture des priorités impossible. Rouvrez ce panneau.";
    }
  });
  world.addEventListener("change", populate);
  form.addEventListener("submit", async event => {
    event.preventDefault();
    const row = plan.planets.find(p => p.name === world.value);
    if (!row || !item.value || instance !== window.Instance.current() || form.hidden) return;
    const order = { planet: row.name, domain: "constructions", item: item.value, target: row.levels[item.value] + 1 };
    form.hidden = true;
    try {
      const response = await fetch("/api/optimisation/orders", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ order, revision: plan.control.revision }),
      });
      const data = await response.json();
      message.textContent = response.ok ? "Priorité enregistrée sur " + row.name + "."
        : typeof data.detail === "string" ? data.detail : "Vérifiez les niveaux dans Optimisation.";
    } catch {
      message.textContent = "Vérifiez les priorités dans Optimisation avant de réessayer.";
    }
  });
})();
