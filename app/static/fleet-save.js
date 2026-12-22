// Fleet Save partage la grille hebdomadaire et le relevé des vaisseaux de Transport.
(() => {
  const { el } = window.ui;
  const field = id => document.getElementById("fs-" + id);
  const api = "/api/fleet-save";
  const grid = window.weekGrid.create({ name: "Disponibilité de la flotte", onChange: changed });
  field("grid").append(grid.element);
  const automatic = () => field("mode").value === "auto";
  function displayMode() {
    field("pair").hidden = automatic();
    field("manual").hidden = !automatic();
    field("info").hidden = !automatic();
    field("back").hidden = automatic();
    field("go").textContent = automatic() ? "Choisir le trajet et partir" : "Départ manuel A → B";
  }
  field("mode").onchange = () => { displayMode(); changed(); };
  const planets = () => automatic() ? [] : [field("a").value, field("b").value];
  const roles = new Map();
  let busy = false;

  function message(text, error = false) {
    field("status").textContent = text;
    field("status").className = error ? "msg error" : "msg";
  }

  function changed() {
    message("Enregistrez vos modifications avant un départ manuel.");
  }

  function ships(names) {
    const box = field("ships");
    box.replaceChildren();
    for (const name of new Set([...names, ...roles.keys()])) {
      const choice = el("select", { ariaLabel: "Rôle de " + name });
      choice.append(new Option("À quai", ""), new Option("Combat", "combat"), new Option("Transport de ressources", "carriers"));
      choice.value = roles.get(name) || "";
      choice.onchange = () => { roles.set(name, choice.value); changed(); };
      box.append(el("label", { className: "row" }, choice, name));
    }
    if (!box.childElementCount) box.textContent = "Scannez les vaisseaux pour choisir leur rôle.";
  }

  async function request(url, method = "GET", data) {
    const res = await fetch(url, { method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(data) });
    const body = await res.json();
    if (!res.ok || (body.error && url !== api)) throw new Error(body.error || (typeof body.detail === "string" ? body.detail :
      body.detail?.[0]?.msg?.replace("Value error, ", "") || "Vérifiez les réglages."));
    return body;
  }

  async function perform(action) {
    if (busy) return;
    busy = true;
    const buttons = ["save", "scan", "go", "back"].map(field);
    buttons.forEach(b => b.disabled = true);
    message("Opération en cours…");
    try { message(await action()); }
    catch (e) { message(e.message, true); }
    finally { busy = false; buttons.forEach(b => b.disabled = false); }
  }

  function settings() {
    const selected = role => [...roles.keys()].filter(name => roles.get(name) === role);
    const errors = grid.errors();
    if (errors.length) throw new Error(errors.join(" · "));
    if (!field("min").value || !field("min").checkValidity()) throw new Error("Indiquez un délai de 0 à 10 080 minutes.");
    return { planets: planets(), combat: selected("combat"), carriers: selected("carriers"),
      minutes: Number(field("min").value), play: { days: grid.get() } };
  }

  async function load() {
    const data = await request(api);
    const s = data.settings;
    field("mode").value = s?.planets.length ? "fixed" : "auto";
    field("origin").replaceChildren(...data.planets.map(name => new Option(name, name)));
    displayMode();
    ["a", "b"].forEach((id, i) => {
      field(id).replaceChildren(...data.planets.map(name => new Option(name, name)));
      field(id).value = s?.planets[i] ?? data.planets[i] ?? "";
      field(id).onchange = changed;
    });
    for (const role of ["combat", "carriers"]) for (const name of s?.[role] || []) roles.set(name, role);
    ships(data.ships);
    grid.set(s?.play.days || {});
    field("min").value = s?.minutes ?? 120;
    return data.error || (data.planets.length < 2 ? "Scannez les planètes dans Compte et univers." : "");
  }

  field("min").oninput = changed;
  field("scan").onclick = () => perform(async () => {
    const data = await request("/api/transport/scan", "POST", { planets: automatic() ? Array.from(field("origin").options, o => o.value) : planets() });
    ships(data.ships.names);
    return "Relevé effectué. Choisissez les rôles puis enregistrez.";
  });
  field("save").onclick = () => perform(async () => (await request(api, "PUT", settings())).message);
  ["go", "back"].forEach((id, i) => {
    field(id).onclick = () => perform(async () => {
      const config = settings();
      const origin = automatic() ? field("origin").value : config.planets[i];
      const arrival = automatic() ? field("arrival").value : "";
      const single = automatic() && field("single").checked;
      const units = single ? "un seul vaisseau" : "tous les vaisseaux sélectionnés";
      const route = automatic() ? " avec destination automatique" : " vers " + config.planets[1-i];
      const time = arrival ? " pour une arrivée vers " + arrival.replace("T", " ") + " (Paris)" : "";
      if (!confirm("Envoyer en mission Déploiement " + units + " depuis " + origin + route + time + " ?")) return "Départ annulé.";
      return (await request(api + "/departure", "POST", { origin, settings: config, arrival, single })).message;
    });
  });
  document.getElementById("tab-fleet-save").addEventListener("outil-selectionne", () => {
    if (field("a").options.length < 2) perform(load);
  });
  perform(load);
})();
