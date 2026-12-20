(() => {
  const form = document.getElementById("chest-form");
  const element = name => document.getElementById("chest-" + name);
  const names = ["Fer", "Cristal", "Éther"];
  const number = value => value.toLocaleString("fr-FR");
  let scanned = false;

  function table(parent, title, headers, rows) {
    const heading = document.createElement("h3");
    heading.textContent = title;
    const wrap = document.createElement("div");
    wrap.className = "cons-wrap";
    const grid = document.createElement("table");
    grid.className = "inv";
    const head = grid.createTHead().insertRow();
    for (const header of headers) {
      const cell = document.createElement("th");
      cell.textContent = header;
      head.append(cell);
    }
    const body = grid.createTBody();
    for (const values of rows) {
      const row = body.insertRow();
      for (const value of values) row.insertCell().textContent = number(value);
    }
    wrap.append(grid);
    parent.append(heading, wrap);
  }

  function show(data, goals) {
    for (const id of ["rates", "planet", "plan"]) element(id).replaceChildren();
    table(element("rates"), "Rendements", ["Origine", ...names, "Prix en Échos"], [
      ...data.groups.slice(0, 3).map(g => ["Coffre " + g.label, ...g.gains, "—"]),
      ...data.offers.map(o => [o.hours + " h · Fédération", ...o.gains, o.cost]),
    ]);
    table(element("planet"), data.planet + " · " + number(data.echoes) + " Échos",
      ["Ressource", "À quai", "Capacité"], names.map((name, i) => [name, data.stocks[i], data.capacities[i]]));
    table(element("planet"), "Inventaire", ["Coffre", "Possédés", "Utilisables"],
      data.groups.map(g => [g.label, g.owned, g.usable]));
    const actions = (rows, labels, i) => rows.flatMap((row, j) =>
      row[i] ? [number(row[i]) + " × " + labels[j]] : []).join(", ") || "—";
    const rows = names.flatMap((name, i) => goals[i] ? [[name, goals[i], Math.min(goals[i], data.stocks[i]),
      actions(data.uses, data.groups.map(g => g.label), i),
      actions(data.buys, data.offers.map(o => o.hours + " h"), i),
      data.buys.reduce((sum, row, j) => sum + row[i] * data.offers[j].cost, 0), data.missing[i]]] : []);
    if (!rows.length) {
      element("result").textContent = "Relevé disponible. Renseignez un objectif pour obtenir un plan.";
      return;
    }
    table(element("plan"), "Plan avec le solde disponible",
      ["Ressource", "Objectif", "Pris à quai", "Coffres à ouvrir", "Achats", "Échos", "Manque"], rows);
    const verdict = data.possible === null ? "Objectif au-delà du stockage" :
      (data.possible ? "Objectif atteignable" : "Ressources insuffisantes");
    element("result").textContent = verdict + " · Dépense prévue de " + number(data.cost) + " Échos." +
      (data.additional ? " Il manque " + number(data.additional) + " Échos pour atteindre l’objectif." : "");
  }

  form.addEventListener("input", () => {
    element("result").textContent = "";
    element("plan").replaceChildren();
  });
  form.addEventListener("submit", async event => {
    event.preventDefault();
    const action = event.submitter?.value || (scanned ? "calculate" : "scan");
    const resources = [...form.querySelectorAll("input")].map(input => Number(input.value));
    const controls = [...form.elements];
    controls.forEach(control => { control.disabled = true; });
    element("plan").replaceChildren();
    element("result").textContent = action === "scan" ? "Lecture de la planète…" : "Calcul du plan…";
    try {
      const response = await fetch("/api/tools/chests/" + action, {
        method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({resources}),
      });
      const data = await response.json();
      if (!response.ok) throw Error(typeof data.detail === "string" ? data.detail : "Calcul impossible.");
      scanned = true;
      show(data, resources);
    } catch (error) {
      element("result").textContent = error.message;
    } finally {
      controls.forEach(control => { control.disabled = false; });
      form.querySelector('[value="calculate"]').disabled = !scanned;
    }
  });
})();
