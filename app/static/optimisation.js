// L’affichage recalcule les conseils sans lancer de dépense.
(() => {
  const { el, ago } = window.ui;
  const get = id => document.getElementById("op-" + id);
  const panel = document.getElementById("panel-optimisation");
  const filter = get("filter");
  const scan = get("scan");
  const run = get("run");
  const follow = get("follow");
  const format = new Intl.NumberFormat("fr-FR", { maximumFractionDigits: 0 });
  const resources = { fer: "Fer", cristal: "Cristal", ether: "Éther" };
  const plurals = {
    "rempart-de-fer": "Remparts de Fer", "spectre-du-rift": "Spectres du Rift",
    "surchargeur-plasmique": "Surchargeurs Plasmiques", "faucheur-cinetique": "Faucheurs Cinétiques",
  };
  let latest = null;
  let signature = "";
  let pending = null;
  let reading = false;
  let nextRead = 0;
  const visible = () => !panel.hidden && !document.hidden;
  const controls = window.createOptimisationControls(get, update, cancel);
  const text = (tag, content, className = "") => el(tag, { textContent: content, className });

  function displayMessage(id, message) {
    const node = get(id);
    if (node.textContent !== message) node.textContent = message;
    node.hidden = !message;
  }

  function amounts(values) {
    const list = el("dl", { className: "op-amounts" });
    for (const [key, name] of Object.entries(resources)) {
      if (key in values) list.append(text("dt", name), text("dd", format.format(values[key])));
    }
    return list;
  }

  function breakdown(advice, id) {
    const title = advice.measured ? "Coût relevé" : "Coût estimé";
    const details = el("details", { id }, text("summary", title), amounts(advice.cost));
    if (Object.keys(advice.lacks).length) {
      details.append(text("p", "Manque après réserves"), amounts(advice.lacks));
    }
    return details;
  }

  function decision(advice, type, id) {
    const node = el("div", { className: "op-choice" });
    if (type !== "research") {
      node.append(text("span", type === "army" ? "Armée à produire" : "Construction", "op-kind"));
    }
    const head = el("div", { className: "op-title" });
    if (advice.id) {
      const target = format.format(advice.target);
      const troops = advice.target > 1 ? plurals[advice.id] || advice.label + "s" : advice.label;
      const name = type === "army" ? target + " " + troops : advice.label + " · niv. " + target;
      head.append(text("strong", name));
      if (advice.planet) head.append(text("span", "sur " + advice.planet, "op-site"));
    }
    const status = text("span", advice.status, advice.id ? "op-state" : "op-hold");
    if (advice.status === "Finançable") status.classList.add("op-ok");
    if (advice.until) {
      const when = new Date(advice.until * 1000);
      status.append(" jusqu’au " + when.toLocaleString("fr-FR", { dateStyle: "short", timeStyle: "short" }));
    }
    head.append(status);
    node.append(head, text("p", advice.reason));
    if (advice.cost) node.append(breakdown(advice, id));
    return node;
  }

  function planetRow(row, index) {
    const name = el("div", { className: "op-name" }, text("h4", row.name));
    if (Object.keys(row.stock).length) {
      name.append(el("details", { id: "op-stocks-" + index }, text("summary", "Stocks"), amounts(row.stock)));
    }
    const building = decision(row.building, "building", "op-building-" + index);
    if (row.delivery) {
      building.append(text("p", row.delivery.message));
      const { shipments, planned } = row.delivery;
      for (const flight of [...shipments, ...planned]) {
        const time = new Date(flight.arrival * 1000).toLocaleTimeString("fr-FR", {
          timeZone: "Europe/Paris", hour: "2-digit", minute: "2-digit",
        });
        const cargo = Object.entries(flight.cargo).map(([k, v]) => format.format(v) + " " + k).join(", ");
        const status = planned.includes(flight) ? "Prévu depuis " : "Parti de ";
        building.append(text("p", status + flight.donor + " · " + cargo + " · arrivée prévue à " + time + " (Paris)"));
      }
    }
    return el("article", { className: "op-grid" }, name, building, decision(row.army, "army", "op-army-" + index));
  }

  function render() {
    const rows = latest.planets;
    const previous = filter.value;
    const open = [...panel.querySelectorAll("details[id][open]")].map(d => d.id);
    const focus = document.activeElement.closest("#op-content details")?.id;
    filter.replaceChildren(new Option("Toutes les planètes (" + rows.length + ")", ""),
      ...rows.map(p => new Option(p.name, p.name)));
    filter.value = rows.some(p => p.name === previous) ? previous : "";
    get("research").replaceChildren(decision(latest.research, "research", "op-study"));
    get("planets").replaceChildren(...rows.flatMap((row, i) =>
      !filter.value || filter.value === row.name ? [planetRow(row, i)] : []));
    get("empty").hidden = !!rows.length;
    get("content").hidden = !rows.length;
    for (const id of open) {
      const details = document.getElementById(id);
      if (details) details.open = true;
    }
    if (focus) document.getElementById(focus)?.querySelector("summary")?.focus({ preventScroll: true });
  }

  async function request(url, options = {}) {
    const response = await fetch(url, { cache: "no-store", ...options });
    if (!response.ok) throw new Error("Lecture impossible");
    return response.json();
  }

  const age = value => value ? ago(value).toLocaleLowerCase("fr") : "indisponibles";
  function actions(data) {
    scan.disabled = data.reading || Boolean(data.read_blocked);
    scan.title = data.read_blocked || "Actualiser les stocks, l’inventaire, les files et les prix sans dépenser";
    run.disabled = data.reading || Boolean(data.run_blocked);
    const help = data.run_blocked || "Un passage peut dépenser des ressources pour les fonctions activées dans Optimisation.";
    run.title = help;
    displayMessage("run-help", data.read_blocked || help);
  }

  async function update() {
    if (!visible() || pending || controls.busy()) return;
    const controller = new AbortController();
    pending = controller;
    const timer = setTimeout(() => controller.abort(), 10000);
    try {
      const data = await request("/api/optimisation", { signal: controller.signal });
      if (!visible() || pending !== controller) return;
      if (reading || data.progress) {
        scan.disabled = run.disabled = true;
        if (data.progress) displayMessage("run-help", data.progress);
        return;
      }
      const key = JSON.stringify(data);
      if (key !== signature) {
        latest = data;
        controls.update(data);
        render();
        signature = key;
      }
      displayMessage("error", "");
      const estimate = data.estimates ? "Certains coûts restent estimés. Consultez le détail des prix." : "";
      displayMessage("warning", [...data.warnings, estimate].join(" ").trim());
      displayMessage("time", data.reading ? "Relevé en cours…" :
        "Stocks " + age(data.stocks_at) + " · Inventaire " + (data.inventory_at ? age(data.inventory_at) : "indisponible")
        + " · Prix des mines " + age(data.prices_at) + " · Autres prix " + age(data.cards_at));
      actions(data);
    } catch {
      if (pending !== controller) return;
      displayMessage("error", "Calcul indisponible. Nouvelle tentative dans 5 secondes.");
      displayMessage("time", latest ? "Derniers conseils conservés" : "En attente du bot");
      run.disabled = true;
      scan.disabled = reading;
    } finally {
      clearTimeout(timer);
      if (pending === controller) pending = null;
    }
  }

  function cancel() {
    pending?.abort();
    pending = null;
  }

  const labels = { constructions: "Constructions", researches: "Recherches", populations: "Population" };
  function confirmRun(control) {
    const domains = control.domains.filter(id => !control.suspended.includes(id)).map(id => labels[id]);
    return window.confirm("Forcer un passage pour " + domains.join(", ") + " ? Le bot pourra dépenser des ressources.");
  }

  async function readGame(force = false) {
    if (reading || !visible() || (force ? run : scan).disabled || controls.busy()) return;
    if (force && (!latest || !confirmRun(latest.control))) return;
    cancel();
    reading = scan.disabled = run.disabled = true;
    const instance = window.Instance.current();
    displayMessage("run-help", force ? "Préparation du passage…" : "Lecture du jeu et des prix…");
    displayMessage("action", "");
    let message = "";
    let failed = false;
    try {
      const options = { method: "POST" };
      if (force) {
        options.headers = { "Content-Type": "application/json" };
        options.body = JSON.stringify({ revision: latest.control.revision });
      }
      const response = await fetch("/api/optimisation/" + (force ? "run" : "refresh"), options);
      const data = await response.json();
      failed = !response.ok;
      if (failed) message = typeof data.detail === "string" ? data.detail : "Demande refusée. Vérifiez le pilotage.";
      else if (force) message = "Passage demandé pour " + data.requested.map(id => labels[id]).join(", ")
        + ". Le journal confirmera les ordres lancés.";
      else message = "Relevé actualisé pour " + data.planets + (data.planets > 1 ? " planètes." : " planète.");
    } catch {
      failed = true;
      message = force ? "Demande non confirmée. Consultez le journal avant de réessayer." : "Lecture impossible. Vérifiez la connexion.";
    } finally {
      cancel();
      reading = false;
      nextRead = Date.now() + 300000;
      if (instance === window.Instance.current()) {
        get("action").classList.toggle("op-warning", failed);
        displayMessage("action", message);
        await update();
      }
    }
  }

  scan.addEventListener("click", () => readGame());
  run.addEventListener("click", () => readGame(true));
  follow.addEventListener("change", () => {
    if (follow.checked) readGame();
  });
  filter.addEventListener("change", render);
  function onVisibility() {
    if (panel.hidden) follow.checked = false;
    if (visible()) update();
    else cancel();
  }
  document.addEventListener("outil-selectionne", onVisibility);
  document.addEventListener("fonction-modifiee", () => {
    cancel();
    update();
  });
  document.addEventListener("visibilitychange", onVisibility);
  setInterval(() => {
    if (visible() && follow.checked && !scan.disabled && Date.now() >= nextRead) readGame();
    else update();
  }, 5000);
  update();
})();
