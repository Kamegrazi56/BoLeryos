document.addEventListener("outil-selectionne", async ({ target }) => {
  if (!target.dataset.atelier) return;
  const panel = document.getElementById(target.getAttribute("aria-controls"));
  try {
    const { afficher } = await import("/static/atelier-aleryos/outils.js");
    if (!panel.hidden) afficher(panel, target.dataset.atelier);
  } catch {
    panel.querySelector("h2").textContent = target.textContent + " · Chargement impossible";
  }
});
