(() => {
  const { el, table } = window.ui;
  const scan = document.getElementById("fleet-scan");
  const status = document.getElementById("fleet-status");
  const summary = document.getElementById("fleet-summary");
  const models = document.getElementById("fleet-models");
  const parts = document.getElementById("fleet-parts");
  const format = new Intl.NumberFormat("fr").format;
  const labels = ["Fer", "Cristal", "Éther"];
  let report;
  let rows = [];

  function duration(ms) {
    const values = [Math.floor(ms / 86400000), Math.floor(ms / 3600000) % 24,
      Math.floor(ms / 60000) % 60, (ms % 60000) / 1000];
    return values.map((value, i) => value ? format(value) + [" j", " h", " min", " s"][i] : "")
      .filter(Boolean).join(" ") || "0 s";
  }

  function checked(value) {
    if (!Number.isSafeInteger(value)) throw new RangeError();
    return value;
  }

  // Comme au chantier, le jeu arrondit chaque lot après chacune des deux remises.
  function cost(item, count) {
    return item.cost.map(unit => {
      const base = checked(unit * count);
      const reduced = Math.floor(base * (1 - report.globalPct / 100));
      return Math.floor(reduced * (1 - report.localPct / 100));
    });
  }

  function calculate() {
    const counts = new Map();
    const total = [0, 0, 0];
    let time = 0;
    for (const { model, input } of rows) {
      const count = checked(Number(input.value));
      if (!count) continue;
      time = checked(time + model.timeMs * count);
      cost(model, count).forEach((amount, i) => { total[i] = checked(total[i] + amount); });
      for (const [id, quantity] of Object.entries(model.parts)) {
        counts.set(id, checked((counts.get(id) ?? 0) + count * quantity));
      }
    }
    const detail = [];
    for (const part of report.components) {
      const count = counts.get(part.id);
      if (count) detail.push([part.name, format(count), ...cost(part, count).map(format)]);
    }
    return { total, time, detail };
  }

  function update() {
    parts.replaceChildren();
    for (const { input } of rows) {
      input.setAttribute("aria-invalid", String(!input.validity.valid || !/^\d*$/.test(input.value)));
    }
    if (models.querySelector('[aria-invalid="true"]')) {
      summary.textContent = "Saisissez un nombre entier positif ou nul pour chaque modèle.";
      return;
    }
    try {
      const { total, time, detail } = calculate();
      const values = [...total.map(format), duration(time)];
      const list = el("dl", { className: "fleet-values" });
      [...labels, "Durée totale"].forEach((label, i) => {
        list.append(el("div", {}, el("dt", { textContent: label }), el("dd", { textContent: values[i] })));
      });
      summary.replaceChildren(el("h3", { textContent: "Construction directe · " + report.planet }), list);
      if (!detail.length) return;
      const grid = table(["Composant", "Quantité", ...labels], detail);
      grid.className = "inv";
      for (const row of Array.from(grid.rows).slice(1)) {
        labels.forEach((label, index) => { row.cells[index + 2].dataset.resource = label; });
      }
      parts.append(el("h3", { textContent: "Composants nécessaires" }),
        el("p", { className: "hint", textContent: "Coûts par lot, hors stock. Ne les ajoutez pas au coût de construction directe." }),
        el("div", { className: "cons-wrap" }, grid));
    } catch (error) {
      if (!(error instanceof RangeError)) throw error;
      summary.textContent = "Quantité trop grande pour un calcul précis.";
    }
  }

  function show(data) {
    const previous = new Map(rows.map(({ model, input }) => [model.id, input.value]));
    const grid = table(["Modèle", "Durée unitaire", "Quantité"], []);
    grid.className = "inv cons-levels crew-grid";
    report = data;
    rows = data.models.map(model => {
      const input = el("input", { type: "number", min: "0", step: "1", value: previous.get(model.id) ?? "0" });
      input.setAttribute("aria-label", "À construire pour " + model.name);
      input.addEventListener("input", update);
      grid.append(el("tr", {}, el("th", { scope: "row", textContent: model.name }),
        el("td", { textContent: duration(model.timeMs) }), el("td", {}, input)));
      return { model, input };
    });
    models.replaceChildren();
    if (rows.length) models.append(el("div", { className: "cons-wrap" }, grid));
    update();
  }

  async function load(refresh) {
    scan.disabled = true;
    if (refresh) status.textContent = "Lecture du chantier…";
    try {
      const response = await fetch(refresh ? "/api/tools/fleet/scan" : "/api/tools/fleet",
        { method: refresh ? "POST" : "GET" });
      const data = await response.json();
      if (!response.ok) throw new Error(data.detail || "Lecture impossible.");
      if (!data) return;
      show(data);
      status.textContent = !rows.length ? "Aucun modèle trouvé." :
        refresh ? "Chantier actualisé." : "Dernier relevé chargé.";
    } catch (error) {
      const message = error instanceof TypeError || error instanceof SyntaxError ? "Lecture impossible." : error.message;
      status.textContent = message + (report ? " Le dernier relevé reste affiché." : "");
    } finally {
      scan.disabled = false;
    }
  }

  scan.addEventListener("click", () => load(true));
  load(false);
})();
