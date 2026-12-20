(() => {
  const { el, table } = window.ui;
  const scan = document.getElementById("crew-scan");
  const status = document.getElementById("crew-status");
  const modelList = document.getElementById("crew-models");
  const totalsTitle = document.getElementById("crew-totals-title");
  const totals = document.getElementById("crew-totals");
  const numbers = new Intl.NumberFormat("fr");
  const unitLabels = new Map([
    ["soldat", "Soldat"], ["pilote", "Pilote"], ["technicien", "Technicien"],
    ["informaticien", "Informaticien"], ["scientifique", "Scientifique"],
    ["ingenieur", "Ingénieur"], ["mineur", "Mineur"],
  ]);
  const unitName = (id) => unitLabels.get(id) ?? id;
  let rows = [];

  function updateTotals() {
    const counts = new Map();
    let invalid = false;
    for (const { model, input } of rows) {
      const valid = input.validity.valid && /^\d*$/.test(input.value);
      input.setAttribute("aria-invalid", String(!valid));
      if (!valid) {
        invalid = true;
        continue;
      }
      const quantity = BigInt(input.value || "0");
      for (const [unit, count] of Object.entries(model.crew)) {
        counts.set(unit, (counts.get(unit) ?? 0n) + quantity * BigInt(count));
      }
    }
    totalsTitle.hidden = !rows.length;
    if (invalid) {
      totals.textContent = "Saisissez un nombre entier positif ou nul pour chaque modèle.";
    } else if (counts.size) {
      const result = Array.from(counts, ([unit, count]) => [unitName(unit), numbers.format(count)]);
      result.sort(([a], [b]) => a.localeCompare(b, "fr"));
      totals.replaceChildren(table(["Type d’équipage", "Total requis"], result));
    } else {
      totals.textContent = rows.length ? "Aucun équipage requis pour ces modèles." : "";
    }
  }

  function showModels(models) {
    const previous = new Map(rows.map(({ model, input }) => [model.id, input.value]));
    const grid = table(["Modèle", "Équipage par vaisseau", "Vaisseaux souhaités"], []);
    grid.className = "inv cons-levels crew-grid";
    rows = models.map((model) => {
      const input = el("input", { type: "number", min: "0", step: "1", value: previous.get(model.id) ?? "0" });
      input.setAttribute("aria-label", `Vaisseaux souhaités pour ${model.name}`);
      input.addEventListener("input", updateTotals);
      const crew = Object.entries(model.crew).map(([unit, count]) => `${unitName(unit)} × ${numbers.format(count)}`);
      const name = el("th", { scope: "row", textContent: model.name });
      grid.append(el("tr", {}, name, el("td", { textContent: crew.join(" · ") || "Aucun" }), el("td", {}, input)));
      return { model, input };
    });
    modelList.replaceChildren();
    if (rows.length) modelList.append(el("div", { className: "cons-wrap" }, grid));
    updateTotals();
  }

  async function restoreReport() {
    scan.disabled = true;
    try {
      const response = await fetch("/api/tools/crew");
      if (!response.ok) throw new Error();
      const { models } = await response.json();
      if (models !== null) {
        showModels(models);
        status.textContent = models.length ? "Dernier relevé chargé." : "Dernier relevé vide.";
      }
    } catch {
      status.textContent = "Impossible de charger le dernier relevé.";
    } finally {
      scan.disabled = false;
    }
  }

  restoreReport();
  scan.addEventListener("click", async () => {
    scan.disabled = true;
    scan.setAttribute("aria-busy", "true");
    status.textContent = "Scan en cours…";
    try {
      const response = await fetch("/api/tools/crew/scan", { method: "POST" });
      const data = await response.json();
      if (!response.ok) throw new Error(typeof data.detail === "string" ? data.detail : "Le scan a échoué.");
      showModels(data.models);
      const count = data.models.length;
      status.textContent = count ? `${count} modèle${count > 1 ? "s" : ""} relevé${count > 1 ? "s" : ""}.` : "Aucun modèle trouvé.";
    } catch (error) {
      const reason = error instanceof TypeError || error instanceof SyntaxError
        ? "BoLeryos n’a pas pu récupérer les modèles." : error.message;
      status.textContent = rows.length ? `${reason} Le dernier relevé reste affiché.` : reason;
    } finally {
      scan.disabled = false;
      scan.removeAttribute("aria-busy");
    }
  });
})();
