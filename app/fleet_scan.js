// Exécuté dans l’onglet du jeu. Les noms d’exports changent à chaque version.
// On reconnaît les calculs du chantier déjà chargés par leurs champs métier.
async () => {
  const urls = new Set([
    ...performance.getEntriesByType("resource").map(entry => entry.name),
    ...Array.from(document.querySelectorAll('link[rel=modulepreload]'), link => link.href),
  ]);
  const assets = [...urls].filter(url => {
    const path = new URL(url);
    return path.origin === location.origin && /^\/assets\/(useGameStore|src)-[\w-]+\.js$/.test(path.pathname);
  });
  const exports = (await Promise.all(assets.map(url => import(url)))).flatMap(Object.values);
  const state = exports.find(item => typeof item?.getState === "function" && item.getState()?.playerState)
    ?.getState().playerState;
  const planet = state?.planets.find(p => p.id === state.activePlanetId) ?? state?.planets[0];
  const catalogue = exports.find(items => Array.isArray(items) && items.some(item => item?.id === "infra_chasseur" && item.cost));
  const formula = (...keys) => exports.find(fn => typeof fn === "function" &&
    keys.every(key => Function.prototype.toString.call(fn).includes(key)));
  const duration = formula("chantierSpatial", "matriceCoalescence", "ignoreArmoryProductionTime");
  const reduction = formula("costReductionPct", "reductions.shipyard", "maxBuildingCostReductionPct");
  const discount = formula(".percent/100", "fer:Math.floor", "ether:Math.floor");
  if (!planet || !catalogue || !duration || !reduction || !discount) return null;

  if (!state.planets.some(p => Array.isArray(p.shipModels))) return null;
  const now = Date.now();
  // Deux remises successives, chacune arrondie sur le lot entier par le jeu.
  const globalPct = reduction(state, "shipyard");
  const localPct = 100 - Math.round(discount({fer: 10000}, planet, "shipyard", now).fer / 100);
  const prices = cost => [cost.fer ?? 0, cost.cristal ?? 0, cost.ether ?? 0];
  const models = new Map(), components = new Map();
  for (const p of state.planets) {
    for (const model of p.shipModels ?? []) {
      if (models.has(model.id)) continue;
      const parts = model.components;
      const counts = new Map();
      function add(id, count) {
        const part = catalogue.find(c => c.id === id);
        if (!part || !Number.isSafeInteger(count) || count <= 0) throw new Error("Composant illisible");
        components.set(id, {id, name: part.name, cost: prices(part.cost)});
        counts.set(id, (counts.get(id) ?? 0) + count);
      }
      add(parts.infra, 1);
      for (const part of [parts.hull, parts.reactor, parts.weapon, parts.shield, ...(parts.hangars ?? [])]) {
        if (part && part.count !== 0) add(part.id, part.count);
      }
      const {cost, baseTime} = model.stats;
      const ms = duration(cost, planet, now, "ship", undefined, 0, state, baseTime);
      models.set(model.id, {
        id: model.id, name: model.name, cost: prices(cost), parts: Object.fromEntries(counts),
        timeMs: Math.max(1000, Math.round(ms / 10) * 10),
      });
    }
  }
  return {planet: planet.name, globalPct, localPct, models: [...models.values()], components: [...components.values()]};
}
