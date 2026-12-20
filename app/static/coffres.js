(() => {
  const form = document.getElementById("chest-form");
  const result = document.getElementById("chest-result");
  form.addEventListener("input", () => { result.textContent = ""; });
  form.addEventListener("submit", async event => {
    event.preventDefault();
    const resources = [...form.querySelectorAll("input")].map(input => input.valueAsNumber);
    const controls = [...form.elements];
    controls.forEach(control => { control.disabled = true; });
    result.textContent = "Lecture de l’inventaire et des offres de la Fédération…";
    try {
      const response = await fetch("/api/tools/chests/scan", {
        method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({resources}),
      });
      const data = await response.json();
      if (!response.ok) throw Error(typeof data.detail === "string" ? data.detail : "Scan impossible.");
      let verdict = data.possible ? "Objectif atteignable" : "Ressources insuffisantes";
      if (data.possible === null) verdict = "Objectif au-delà du stockage. Faisabilité indéterminée";
      result.textContent = verdict + " sur " + data.planet + " · Solde de " + data.echoes.toLocaleString("fr-FR") + " Échos.";
    } catch (error) {
      result.textContent = error.message;
    } finally {
      controls.forEach(control => { control.disabled = false; });
    }
  });
})();
