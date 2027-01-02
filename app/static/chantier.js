// Une commande appartient à une seule planète. La file enregistrée par le bot fait foi.
(() => {
  const $ = id => document.getElementById("shp-" + id);
  const api = "/api/shipbuilding";
  const fmt = new Intl.NumberFormat("fr-FR").format;
  const number = n => n == null ? "—" : fmt(n);
  const resources = ["Fer", "Cristal", "Éther"];
  const occupations = new Map([
    ["pilote", "Pilotes"], ["technicien", "Techniciens"], ["informaticien", "Informaticiens"],
    ["soldat", "Soldats"], ["scientifique", "Scientifiques"], ["ingenieur", "Ingénieurs"], ["mineur", "Mineurs"],
  ]);
  let state, report, models, pieces, current, selection, editing, lastAdded;
  let saving = false, reading = false, version = 0;
  const currentDraft = () => editing?.line ?? selection;
  const selected = () => report.planets.find(p => p.name === current);
  const orders = name => state.queue.filter(row => row.planet === name);
  const visible = rows => $("all").checked ? rows : rows.filter(row => row.planet === current);
  const ready = row => !row.pending && !row.stale;
  const partial = row => Object.keys(row.remaining).length > 0;
  const sum = values => values.reduce((a, b) => a + b, 0n);
  const totals = lines => resources.map((_, j) => sum(lines.map(line => line[j])));
  const qtyLeft = row => row.remaining?.[row.model] ?? row.qty;
  const jobName = key => occupations.get(key) ?? key;
  const { el } = window.ui;

  function node(tag, className = "", text = "") {
    return el(tag, { className, textContent: text });
  }

  function icon(name) {
    const ns = "http://www.w3.org/2000/svg";
    const svg = document.createElementNS(ns, "svg");
    svg.setAttribute("class", "yard-icon");
    svg.setAttribute("aria-hidden", "true");
    svg.setAttribute("viewBox", "0 0 24 24");
    const use = document.createElementNS(ns, "use");
    use.setAttribute("href", "#shp-i-" + name);
    svg.append(use);
    return svg;
  }

  function orb(name) {
    const planet = node("span", "orb");
    planet.dataset.world = report.planets.findIndex(p => p.name === name) % 4;
    planet.setAttribute("aria-hidden", "true");
    return planet;
  }

  function rowOf(name, values, labels = [], code = "") {
    const row = node("tr");
    const heading = node("th");
    heading.scope = "row";
    const label = node("span", "rowLabel");
    if (code) label.append(icon(code));
    label.append(name);
    heading.append(label);
    row.append(heading);
    values.forEach((value, i) => {
      const cell = node("td", "", typeof value === "string" ? value : number(value));
      if (labels[i]) cell.dataset.title = labels[i];
      row.append(cell);
    });
    return row;
  }

  // Comme dans le calculateur de flotte, le jeu arrondit après chaque remise sur le lot.
  function price(item, count, planet) {
    return item.cost.map(unit => {
      const base = unit * count;
      if (!Number.isSafeInteger(base)) throw new RangeError();
      const reduced = Math.floor(base * (1 - report.globalPct / 100));
      return BigInt(Math.floor(reduced * (1 - planet.localPct / 100)));
    });
  }

  function partsFor(row, planet) {
    const model = models.get(row.model);
    const rest = row.remaining && partial(row);
    const codes = {infra: "frame", weapon: "target", shield: "guard", hull: "shield", engine: "engine"};
    return Object.entries(rest ? row.remaining : model.parts).map(([id, units]) => {
      const part = pieces.get(id);
      const count = rest ? units : units * row.qty;
      if (count > 1e9) throw new RangeError();
      const code = codes[id.split("_")[0]] || "boxes";
      return {code, name: part.name, count, cost: price(part, count, planet)};
    });
  }

  function amount(row, planet) {
    if (row.mode === "ship") return price(models.get(row.model), qtyLeft(row), planet);
    return totals(partsFor(row, planet).map(part => part.cost));
  }

  function showPrices(draft, n, parts) {
    const planet = selected();
    const one = amount({...draft, qty: 1}, planet);
    const batch = n ? amount(draft, planet) : null;
    $("unitPrice").textContent = parts ? "Pour 1 vaisseau" : "Par vaisseau";
    $("lotPrice").textContent = n ? "Lot de " + fmt(n) : "Lot";
    $("priceTitle").textContent = parts ? "Coût des pièces" : "Coût de construction";
    $("resourceRows").replaceChildren(...resources.map((r, j) =>
      rowOf(r, [one[j], batch?.[j]], [], ["iron", "crystal", "ether"][j])));
    $("resourceFoot").replaceChildren(rowOf("Total", [sum(one), batch && sum(batch)]));
    $("pieces").hidden = !parts;
    $("partRows").replaceChildren();
    if (!parts) return;
    for (const p of partsFor({...draft, qty: n || 1}, planet)) {
      const values = n ? [p.count, ...p.cost] : [null, null, null, null];
      $("partRows").append(rowOf(p.name, values, ["Quantité", ...resources], p.code));
    }
  }

  function outcome(draft, n, parts) {
    const target = $("outcome");
    target.classList.toggle("piecesOnly", parts);
    if (parts) {
      target.replaceChildren(icon("boxes"), node("span", "", "Les pièces restent en stock. Aucun assemblage ni équipage réservé."));
      return;
    }
    const ships = selected().dock[draft.model] ?? 0;
    const planned = orders(current).filter(row => row.mode === "ship" && row.model === draft.model &&
      !row.stale && !row.pending && row.id !== editing?.id);
    const count = sum(planned.map(row => BigInt(qtyLeft(row))));
    const stored = planned.some(row => row.id === lastAdded);
    const result = n ? BigInt(ships) + count + (stored ? 0n : BigInt(n)) : null;
    const labels = [["À quai", ships], [editing ? "Autres lots" : "Déjà en file", count], ["Total prévu", result]];
    target.replaceChildren(...labels.map(([key, value]) => {
      const item = node("span", "subtotal");
      item.append(node("small", "", key), node("b", "", number(value)));
      return item;
    }));
  }

  // On ne compte ni les composants seuls ni les vaisseaux en vol comme des équipages à quai.
  function staffing(planet, ships) {
    const dock = Object.entries(planet.dock).filter(([, qty]) => qty > 0)
      .map(([id, qty]) => ({model: models.get(id), qty}));
    const demand = ships.map(row => ({model: models.get(row.model), qty: qtyLeft(row)}));
    const known = [...dock, ...demand].every(row => row.model?.crew != null);
    // Même si une fiche manque, les équipages connus peuvent déjà établir une pénurie minimale.
    const needed = (row, key) => BigInt(row.model?.crew?.[key] ?? 0) * BigInt(row.qty);
    const used = new Set([...dock, ...demand].flatMap(row =>
      Object.keys(row.model?.crew ?? {}).filter(key => row.model.crew[key] > 0)));
    const keys = [...new Set([...occupations.keys(), ...used])].filter(key => used.has(key));
    const jobs = keys.map(key => {
      const present = planet.staff[key];
      const reserved = sum(dock.map(row => needed(row, key)));
      const free = present == null ? null : BigInt(present) - reserved;
      const required = sum(demand.map(row => needed(row, key)));
      const available = free == null ? null : free > 0n ? free : 0n;
      const balance = available == null ? null : available - required;
      return {key, name: jobName(key), present, reserved, available, required, balance};
    });
    const missing = jobs.filter(j => j.balance != null && j.balance < 0n).map(j => {
      const label = j.name.toLowerCase();
      return fmt(-j.balance) + " " + (j.balance === -1n && label.endsWith("s") ? label.slice(0, -1) : label);
    });
    const unknown = !known || jobs.some(j => j.balance == null && j.required > 0n);
    let message = unknown ? "Équipage à vérifier" : "Équipage suffisant";
    if (missing.length) {
      message = (known ? "Il manque " : "Il manque au moins ") + new Intl.ListFormat("fr").format(missing);
      if (unknown) message += " · Équipage à vérifier";
    }
    return {jobs, dock, known, needed, message, warn: unknown || missing.length > 0};
  }

  function showDock({dock, jobs, known, needed}) {
    $("dock").hidden = !dock.length || !known;
    if ($("dock").hidden) return;
    const total = sum(dock.map(m => BigInt(m.qty)));
    $("dockLabel").textContent = total === 1n ? "Équipage du vaisseau à quai" :
      "Répartition des équipages des " + fmt(total) + " vaisseaux à quai";
    const labels = ["À quai", ...jobs.map(job => job.name)];
    const head = node("tr");
    for (const title of ["Modèle", ...labels]) head.append(el("th", {scope: "col", textContent: title}));
    $("dockHead").replaceChildren(head);
    $("dockRows").replaceChildren(...dock.map(m =>
      rowOf(m.model.name, [m.qty, ...jobs.map(job => needed(m, job.key))], labels)));
    $("dockFoot").replaceChildren(rowOf("Total réservé", [total, ...jobs.map(j => j.reserved)], labels));
  }

  function balanceRow(job, model, n) {
    const delta = n ? job.balance : null;
    const status = delta == null ? "—" : delta < 0n ? "Manque " + fmt(-delta) :
      delta === 0n ? "Juste assez" : "Reste " + fmt(delta);
    const labels = ["Présents", "À quai", "Libres", "Par unité", n ? "Pour " + fmt(n) : "Lot", "Bilan"];
    const row = rowOf(job.name, [job.present, job.reserved, job.available,
      model.crew?.[job.key] ?? 0, n ? job.required : null, status], labels);
    if (delta != null) row.className = delta < 0n ? "lack" : "enough";
    return row;
  }

  function showCrew(draft, n, parts) {
    const model = models.get(draft.model);
    const status = staffing(selected(), [{...draft, qty: n || 1}]);
    $("crewTitle").textContent = parts ? "Équipage après assemblage" : "Équipage sur " + current;
    $("crewFor").textContent = n ? "Pour " + fmt(n) : "Lot";
    const verdict = $("verdict");
    verdict.className = "verdict";
    verdict.replaceChildren();
    if (n) {
      verdict.classList.add(status.warn ? "lack" : "enough");
      verdict.append(icon(status.warn ? "triangle-alert" : "check"), node("span", "", status.message));
    }
    const perShip = sum(Object.values(model.crew ?? {}).map(BigInt));
    const total = perShip * BigInt(n || 1);
    const text = fmt(total) + (total === 1n ? " personne" : " personnes");
    let note = parts ? "Après assemblage sur " + current + ", il faudrait " + text + ". Produire les pièces ne mobilise personne." :
      text + (n > 1 ? " pour le lot, soit " + fmt(perShip) + " par vaisseau." : " pour ce vaisseau.") +
      " Les équipages à quai sont déduits. La file est évaluée séparément.";
    if (!status.known) note = "Un équipage ou un modèle à quai est inconnu. Relancez le scan.";
    else if (status.jobs.some(j => j.present == null)) note += " Les tirets signalent un effectif inconnu.";
    $("crewScope").textContent = n ? note : "Indiquez une quantité pour calculer les besoins du lot.";
    $("crewList").hidden = !status.known || !status.jobs.length;
    $("staffRows").replaceChildren(...status.jobs.map(job => balanceRow(job, model, n)));
    showDock(status);
    $("actionHint").textContent = parts ? "Seules les pièces seront ajoutées à la file." :
      status.warn ? "Le bilan de personnel ne bloque pas la construction." : "La demande concerne uniquement cette planète.";
  }

  function queueTotals(rows, name) {
    const planet = report.planets.find(p => p.name === name);
    const block = node("div", "queueTotals");
    if (!planet || rows.some(row => row.stale || row.pending)) {
      block.append(node("span", "warn", "Total indisponible. Vérifiez les demandes en attente."));
      return block;
    }
    const priceLine = node("div", "priceLine");
    priceLine.append(node("strong", "", rows.some(partial) ? "Coût restant" : "Coût de la file"));
    try {
      const costs = totals(rows.map(row => amount(row, planet)));
      for (const [j, key] of [...resources, "Total"].entries()) {
        const area = node("span");
        area.append(node("small", "", key), node("b", "", fmt(j === 3 ? sum(costs) : costs[j])));
        priceLine.append(area);
      }
    } catch (error) {
      if (!(error instanceof RangeError)) throw error;
      priceLine.append("Montant trop élevé pour un calcul exact.");
    }
    const ships = rows.filter(row => row.mode === "ship");
    const {message, warn} = staffing(planet, ships);
    const alert = ships.length && warn;
    const staff = node("div", "queueCrew " + (alert ? "lack" : "enough"));
    const label = ships.length ? message : "Pièces seules, aucun équipage requis";
    staff.append(icon(alert ? "triangle-alert" : "check"), node("span", "", label));
    block.append(priceLine, staff);
    return block;
  }

  function progress(row) {
    if (row.pending) return (state.running ? "Vérification en cours · " : "À vérifier dans le jeu · ") + row.pending;
    if (row.stale) return "En attente · modèle ou planète modifiés";
    if (!partial(row)) return "";
    const items = Object.entries(row.remaining).map(([id, count]) =>
      fmt(count) + " × " + (row.mode === "ship" ? row.name : pieces.get(id).name));
    return "Reste à lancer · " + items.join(", ");
  }

  function rowButton(row, code, label, action) {
    const button = node("button", "plain " + code);
    button.type = "button";
    button.title = label;
    button.setAttribute("aria-label", label + " · " + row.name + " sur " + row.planet);
    button.disabled = saving || state.running;
    button.append(icon(code));
    button.onclick = () => action(row);
    return button;
  }

  function queueRow(row) {
    const parts = row.mode === "parts";
    const line = node("div", "qRow" + (row.id === editing?.id ? " editing" : ""));
    const title = node("b", "", row.name);
    const note = progress(row);
    if (note) title.append(node("small", "", note));
    const type = node("span", "mode" + (parts ? " compo" : ""));
    type.append(icon(parts ? "boxes" : "rocket"), parts ? "Composants seuls" : "Construction directe");
    const qty = node("span", "qty", fmt(row.qty));
    const tools = node("div", "rowActions");
    const pencil = rowButton(row, "pencil", "Modifier la demande", edit);
    if (note) pencil.disabled = true;
    tools.append(pencil, rowButton(row, "trash", "Supprimer la demande", remove));
    line.append(title, type, qty, tools);
    return line;
  }

  function launchControl() {
    const button = $("run");
    const all = $("all").checked;
    const rows = visible(state.queue);
    const busy = saving || state.running;
    button.disabled = busy || !!editing || !rows.some(ready);
    button.replaceChildren(icon(busy ? "loader-circle" : "rocket"),
      busy ? "Lancement en cours…" : all ? "Lancer toutes les files" : "Lancer la file");
    const where = all ? "des planètes affichées" : "de " + current;
    let hint = "Un seul passage avec les ressources " + where + ". Le solde attendra un nouveau clic.";
    if (!rows.length) hint = "Ajouter une demande ne lance aucune production.";
    else if (editing) hint = "Enregistrez ou annulez la modification avant de lancer la file.";
    else if (!rows.some(ready)) hint = "Vérifiez les demandes en attente avant de continuer.";
    else if (!rows.every(ready)) hint += " Les demandes à vérifier restent en attente.";
    $("runHint").textContent = hint;
  }

  function renderQueues() {
    const all = $("all").checked;
    const target = $("queue");
    let count = 0;
    target.replaceChildren();
    const groups = all ? new Set(state.queue.map(row => row.planet)) : [current];
    for (const name of groups) {
      const rows = orders(name);
      if (!rows.length) continue;
      count += rows.length;
      const group = node("div", "queueGroup");
      if (all) group.append(el("div", {className: "planetTitle"}, orb(name), name));
      const header = node("div", "qHead");
      for (const text of ["Modèle", "Production", "Quantité", ""]) header.append(node("span", "", text));
      group.append(header, ...rows.map(queueRow), queueTotals(rows, name));
      target.append(group);
    }
    $("queueTitle").textContent = all ? "Files de production" : "File de " + current;
    $("count").textContent = count;
    if (!count) target.append(node("p", "empty", all ? "Aucune demande sur vos planètes." :
      "Aucune demande sur " + current + ". Choisissez un modèle et ajoutez un lot."));
    launchControl();
    renderAssemblies();
  }

  function renderAssemblies() {
    const target = $("assemblies");
    const rows = visible(state.assemblies);
    const total = sum(rows.map(row => BigInt(row.qty)));
    $("assemblyCount").textContent = total ? fmt(total) + (total === 1n ? " vaisseau" : " vaisseaux") : "";
    target.replaceChildren();
    if (!rows.length) {
      const where = $("all").checked ? "" : " sur " + current;
      target.append(node("p", "empty", "Aucun vaisseau à assembler" + where + "."));
      return;
    }
    for (const name of new Set(rows.map(row => row.planet))) {
      const group = node("div", "queueGroup");
      group.append(el("div", {className: "planetTitle"}, orb(name), name));
      for (const row of rows.filter(row => row.planet === name)) group.append(assemblyRow(row));
      target.append(group);
    }
  }

  function assemblyRow(row) {
    const line = node("div", "assemblyRow");
    const title = node("b", "", row.name);
    if (row.stale) title.append(node("small", "", "Modèle ou planète modifiés · " + row.coords));
    const qty = node("span", "qty", fmt(row.qty));
    const tools = node("div", "rowActions");
    tools.append(rowButton(row, "pencil", "Modifier la quantité à assembler", () => editAssembly(line, row)),
      rowButton(row, "trash", "Supprimer du suivi", removeAssembly));
    line.append(title, qty, tools);
    return line;
  }

  function editAssembly(line, row) {
    $("assemblyMsg").textContent = "";
    const input = el("input", {type: "number", min: "1", max: "1000000000", step: "1", value: row.qty,
      required: true, inputMode: "numeric", ariaLabel: "Reste à assembler · " + row.name + " sur " + row.planet});
    const cancel = () => {
      const original = assemblyRow(row);
      line.replaceWith(original);
      original.querySelector(".pencil").focus();
    };
    const submit = () => {
      if (input.reportValidity()) saveAssembly(row, input.valueAsNumber);
    };
    input.onkeydown = event => {
      if (event.key === "Escape") cancel();
      if (event.key === "Enter") submit();
    };
    line.querySelector(".qty").replaceWith(input);
    line.querySelector(".rowActions").replaceChildren(
      rowButton(row, "check", "Enregistrer la quantité", submit), rowButton(row, "cancel", "Annuler", cancel));
    input.focus();
    input.select();
  }

  function renderWorlds() {
    const focused = document.activeElement?.dataset?.planet;
    const tabs = report.planets.map(({name}) => {
      const button = node("button", "world");
      button.type = "button";
      button.dataset.planet = name;
      button.setAttribute("aria-pressed", String(current === name));
      const total = orders(name).length;
      button.setAttribute("aria-label", name + " · " + total + (total > 1 ? " demandes" : " demande"));
      button.append(orb(name), node("span", "", name));
      if (total) button.append(node("sup", "", total));
      button.onclick = () => choose(name);
      return button;
    });
    $("worlds").replaceChildren(...tabs);
    tabs.find(button => button.dataset.planet === focused)?.focus({preventScroll: true});
    $("worldIcon").replaceChildren(orb(current));
    $("mobileWorld").replaceChildren(...report.planets.map(p => new Option(p.name, p.name)));
    $("mobileWorld").value = current;
  }

  function shape(model) {
    if (model.hull === "infra_transporteur" || model.role.toLowerCase().startsWith("civ")) return 2;
    if (["infra_chasseur", "infra_intercepteur"].includes(model.hull)) return 3;
    if (["infra_fregate", "infra_corvette", "infra_navette"].includes(model.hull)) return 4;
    return model.hull.startsWith("infra_croiseur") ? 1 : 0;
  }

  function showShip(model) {
    const art = $("visual");
    art.dataset.shape = shape(model);
    const previous = art.querySelector("img");
    if (previous && previous.src === model.imageUrl) return;
    previous?.remove();
    if (!model.imageUrl) return;

    // Chaque chargement ne peut révéler que sa propre image, même après un changement rapide de modèle.
    const image = new Image();
    image.alt = "";
    image.hidden = true;
    image.referrerPolicy = "no-referrer";
    image.onload = () => { image.hidden = false; };
    image.onerror = () => { image.hidden = true; };
    art.prepend(image);
    image.src = model.imageUrl;
  }

  function preview() {
    if ($("form").hidden) return;
    const draft = currentDraft();
    const model = models.get(draft.model);
    let n = Number.isSafeInteger(draft.qty) && draft.qty >= 1 && draft.qty <= 1e9 ? draft.qty : null;
    const parts = draft.mode === "parts";
    $("error").textContent = "Indiquez un nombre entier de 1 à 1 000 000 000.";
    try {
      showPrices(draft, n, parts);
    } catch (error) {
      if (!(error instanceof RangeError)) throw error;
      $("error").textContent = "Quantité trop grande pour ce modèle. Réduisez le lot.";
      n = null;
      showPrices(draft, n, parts);
    }
    $("preview").classList.toggle("direct", !parts);
    $("className").textContent = pieces.get(model.hull).name;
    showShip(model);
    $("vQty").textContent = "× " + number(n);
    $("qty").setAttribute("aria-invalid", String(!n));
    $("minus").disabled = !n || n === 1;
    $("plus").disabled = n === 1e9;
    $("error").hidden = !!n;
    $("add").disabled = !n || saving || state.running;
    $("add").title = editing ? "Modifier cette demande" : "Ajouter à la file de " + current;
    const justAdded = state.queue.some(row => row.id === lastAdded);
    const text = editing ? "Enregistrer" : justAdded ? "Ajouter le même lot" : "Ajouter à la file";
    $("add").replaceChildren(icon(editing ? "check" : "plus"), node("span", "", text));
    outcome(draft, n, parts);
    showCrew(draft, n, parts);
  }

  function showDraft() {
    if ($("form").hidden) return;
    if (!models.has(selection?.model)) {
      selection = {model: report.models[0].id, mode: "ship", qty: 1};
    }
    const draft = currentDraft();
    $("model").value = draft.model;
    $(draft.mode === "parts" ? "parts" : "direct").checked = true;
    $("qty").valueAsNumber = draft.qty;
    $("cancel").hidden = !editing;
    preview();
  }

  function read() {
    lastAdded = null;
    const line = {model: $("model").value, mode: $("parts").checked ? "parts" : "ship", qty: $("qty").valueAsNumber};
    if (editing) editing.line = line;
    else selection = line;
    $("formMsg").hidden = true;
    preview();
  }

  function choose(name, row = null) {
    // Sur une autre planète, la saisie devient un nouveau lot sans modifier la demande d'origine.
    if (editing && !row && name !== current) selection = editing.line;
    current = name;
    editing = null;
    lastAdded = null;
    if (row) {
      const {id, model, mode, qty} = row;
      editing = {id, original: JSON.stringify(row), line: {model, mode, qty}};
    }
    $("formMsg").hidden = true;
    clearResults();
    renderWorlds();
    showDraft();
    renderQueues();
  }

  function edit(row) {
    choose(row.planet, row);
    $("model").focus({preventScroll: true});
    $("planets").scrollIntoView({block: "start"});
  }

  function display(data) {
    state = data;
    // Un nouveau scan permet de retenter une image indisponible sans la redemander à chaque saisie.
    if (report?.scanned_at !== data.report?.scanned_at) $("visual").querySelector("img[hidden]")?.remove();
    report = data.report;
    const any = report?.models.length;
    $("start").hidden = !!any;
    $("start").textContent = report ? "Aucun modèle trouvé. Créez un modèle dans le jeu puis relancez le scan." :
      "Scannez les modèles pour consulter les coûts et les équipages de chaque planète.";
    $("form").hidden = !any;
    const empty = !report || (!any && !state.queue.length && !state.assemblies.length);
    for (const section of ["list", "planets", "assembly"]) $(section).hidden = empty;
    $("scanState").textContent = "Aucun relevé du chantier.";
    if (!report) return;
    const when = new Date(report.scanned_at * 1000).toLocaleString("fr-FR", {dateStyle: "short", timeStyle: "short"});
    const count = report.models.length;
    $("scanState").textContent = fmt(count) + (count > 1 ? " modèles" : " modèle") + " · " + when +
      (data.persistent ? "" : " · En mémoire uniquement") + (data.running ? " · Passage en cours" : "");
    models = new Map(report.models.map(m => [m.id, m]));
    pieces = new Map(report.components.map(c => [c.id, c]));
    if (!selected()) current = report.active;
    if (editing && (!models.has(editing.line.model) || !state.queue.some(row => row.id === editing.id &&
        JSON.stringify(row) === editing.original && !progress(row)))) {
      editing = null;
      tell("Le modèle ou la demande a changé. Modification annulée. Vérifiez la file.", true);
    }
    $("model").replaceChildren(...report.models.map(m => new Option(m.name, m.id)));
    renderWorlds();
    showDraft();
    renderQueues();
  }

  function tell(message, failed = false, target = "msg") {
    $(target).textContent = message;
    $(target).className = failed ? "error" : "ok";
  }

  function clearResults() {
    $("assemblyMsg").textContent = "";
    $("runMsg").textContent = "";
  }

  async function request(url, options = {}) {
    const response = await fetch(url, options);
    const data = await response.json();
    if (!response.ok) throw new Error(typeof data.detail === "string" ? data.detail : "Vérifiez la demande.");
    return data;
  }

  async function refresh() {
    if (saving || reading || document.getElementById("panel-ships").hidden) return;
    const at = version;
    reading = true;
    try {
      const data = await request(api);
      if (at !== version || (data.revision === state?.revision && data.running === state?.running &&
          data.report?.scanned_at === state?.report?.scanned_at)) return;
      display(data);
    } catch (error) {
      tell(error.message, true);
    } finally {
      reading = false;
    }
  }

  function lock(value) {
    saving = value;
    $("scan").disabled = value;
    $("form").inert = value;
    $("list").inert = value;
    $("assembly").inert = value;
    $("planets").inert = value;
  }

  async function scan() {
    version++;
    lock(true);
    tell("");
    clearResults();
    $("scan").replaceChildren(icon("loader-circle"), "Scan en cours…");
    try {
      const data = await request(api + "/scan", {method: "POST"});
      lock(false);
      display(data);
    } catch (error) {
      tell(error.message + (report ? " Dernier relevé conservé." : ""), true);
    } finally {
      lock(false);
      $("scan").replaceChildren(icon("scan"), "Scanner les modèles");
    }
  }

  async function save(change, success, path = "") {
    if (saving || state.running) return;
    version++;
    lock(true);
    $("formMsg").hidden = true;
    clearResults();
    tell("");
    const run = path === "/run";
    const target = run ? "runMsg" : path ? "assemblyMsg" : "msg";
    if (run) launchControl();
    try {
      const data = await request(api + path, {method: run ? "POST" : "PUT", headers: {"Content-Type": "application/json"},
        body: JSON.stringify({revision: state.revision, ...change})});
      if (!path && editing && change.id === editing.id) {
        if (change.line) selection = editing.line;
        editing = null;
      }
      if (path !== "/assembly") lastAdded = change.line ? change.id ?? data.queue.at(-1)?.id : null;
      lock(false);
      display(data);
      tell(data.result || success, false, target);
      if (run && data.queue.some(row => change.ids.includes(row.id))) $(target).className = "warn";
    } catch (error) {
      const message = error instanceof TypeError || error instanceof SyntaxError ?
        "Réponse indisponible. Vérifiez le chantier avant de réessayer." : error.message;
      tell(message, true, target);
      if (!path) {
        $("formMsg").textContent = message;
        $("formMsg").hidden = false;
      }
      lock(false);
      await refresh();
      if (run) launchControl();
    }
  }

  function launch() {
    if ($("run").disabled || editing) return;
    const ids = visible(state.queue).filter(ready).map(row => row.id);
    if (ids.length) save({ids}, "", "/run");
  }

  function saveAssembly(row, qty) {
    const message = qty === null ? "Ligne retirée du suivi." : "Quantité à assembler mise à jour sur " + row.planet + ".";
    save({id: row.id, qty}, message, "/assembly");
  }

  function removeAssembly(row) {
    if (confirm("Retirer « " + row.name + " » du suivi sur " + row.planet +
        " ? La file et les pièces dans le jeu resteront intactes.")) saveAssembly(row, null);
  }

  function remove(row) {
    if (confirm("Retirer la demande « " + row.name + " » sur " + row.planet +
      " ? Les productions déjà lancées dans le jeu seront conservées.")) {
      save({id: row.id}, "Demande retirée de la file de " + row.planet + ".");
    }
  }

  $("form").onsubmit = event => {
    event.preventDefault();
    if ($("add").disabled || saving) return;
    const line = {...currentDraft(), planet: current};
    save({id: editing?.id, line}, "Demande " + (editing ? "modifiée" : "ajoutée") + " sur " + current + ".");
  };
  $("plus").onclick = () => { $("qty").value = Number($("qty").value) + 1; read(); };
  $("minus").onclick = () => { $("qty").value = Math.max(1, Number($("qty").value) - 1); read(); };
  $("form").oninput = read;
  $("scan").onclick = scan;
  $("mobileWorld").onchange = () => choose($("mobileWorld").value);
  $("cancel").onclick = () => choose(current);
  $("all").onchange = () => { clearResults(); renderQueues(); };
  $("run").onclick = launch;
  document.getElementById("tab-ships").addEventListener("outil-selectionne", refresh);
  refresh();
  setInterval(refresh, 5000);
})();
