// Exécuté dans l’onglet du jeu. Les noms d’exports changent à chaque version.
// On reconnaît les calculs du chantier déjà chargés par leurs champs métier.
async (mode = "calculator") => {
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
  if (!Array.isArray(state?.planets)) return null;
  const planet = state.planets.find(p => p.id === state.activePlanetId) ?? state.planets[0];
  if (mode === "queue") {
    if (!planet?.id || planet.id !== state.activePlanetId) return null;
    if (!("activeShipyard" in planet || "constructionQueue" in planet)) return null;
    const {id, name, spatialLocation, constructionQueue, activeShipyard} = planet;
    return {id, name, coords: spatialLocation?.address, constructionQueue, activeShipyard};
  }
  const workshop = mode === "workshop";
  const catalogue = exports.find(items => Array.isArray(items) && items.some(item => item?.id === "infra_chasseur" && item.cost));
  const formula = (...keys) => exports.find(fn => typeof fn === "function" &&
    keys.every(key => Function.prototype.toString.call(fn).includes(key)));
  const duration = formula("chantierSpatial", "matriceCoalescence", "ignoreArmoryProductionTime");
  const reduction = formula("costReductionPct", "reductions.shipyard", "maxBuildingCostReductionPct");
  const discount = formula(".percent/100", "fer:Math.floor", "ether:Math.floor");
  if (!planet || !catalogue || (!workshop && !duration) || !reduction || !discount) return null;

  if (!state.planets.some(p => Array.isArray(p.shipModels))) return null;
  const now = Date.now();
  // Deux remises successives, chacune arrondie sur le lot entier par le jeu.
  const globalPct = reduction(state, "shipyard");
  const localReduction = p => 100 - Math.round(discount({fer: 10000}, p, "shipyard", now).fer / 100);
  const prices = cost => [cost.fer ?? 0, cost.cristal ?? 0, cost.ether ?? 0];
  // Comme dans le calculateur d’équipage, un métier à zéro peut être omis d’une copie.
  const crew = req => {
    if (req == null) return null;
    if (typeof req !== "object" || Array.isArray(req)) return req;
    return Object.fromEntries(Object.entries(req).filter(([, count]) => count !== 0));
  };
  // Le jeu répète les modèles sur plusieurs planètes. L’ordre des métiers ou des pièces peut varier.
  const sameCounts = (a, b) => a === b || (a != null && b != null &&
    typeof a === "object" && typeof b === "object" && Array.isArray(a) === Array.isArray(b) &&
    Object.keys(a).length === Object.keys(b).length &&
    Object.keys(a).every(key => Object.hasOwn(b, key) && a[key] === b[key]));
  const models = new Map(), components = new Map();
  for (const p of state.planets) {
    for (const model of p.shipModels ?? []) {
      const previous = models.get(model.id);
      if (previous && !workshop) continue;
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
      if (workshop) {
        // Une fiche répétée peut omettre l'image. Une différence visuelle ne change pas la recette.
        const image = typeof model.imageUrl === "string" ? model.imageUrl.trim().split(/[?#]/, 1)[0] : "";
        const design = {
          id: model.id, name: model.name, cost: prices(cost), parts: Object.fromEntries(counts),
          crew: crew(model.stats.crewReq), hull: parts.infra, role: model.role ?? "",
          imageUrl: (p === planet && image) || previous?.imageUrl || image || null,
        };
        if (previous && (previous.name !== design.name || previous.hull !== design.hull ||
            !sameCounts(previous.parts, design.parts) || !sameCounts(previous.crew, design.crew) ||
            !sameCounts(previous.cost, design.cost))) return {error: "conflicting_model"};
        models.set(model.id, design);
        continue;
      }
      const ms = duration(cost, planet, now, "ship", undefined, 0, state, baseTime);
      models.set(model.id, {
        id: model.id, name: model.name, cost: prices(cost), parts: Object.fromEntries(counts),
        timeMs: Math.max(1000, Math.round(ms / 10) * 10),
      });
    }
  }
  const result = {globalPct, models: [...models.values()], components: [...components.values()]};
  if (!workshop) return {...result, planet: planet.name, localPct: localReduction(planet)};
  // Les effectifs et les vaisseaux doivent provenir du même instant, sans les flottes en vol.
  const jobs = new Set([...models.values()].flatMap(m => Object.keys(m.crew ?? {})));
  const planets = state.planets.map(p => ({
    name: p.name, coords: p.spatialLocation?.address, localPct: localReduction(p),
    dock: p.ships, staff: Object.fromEntries([...jobs].map(key => [key, p.groundUnits?.[key] ?? null])),
  }));
  return {...result, planets, active: planet.name};
}
