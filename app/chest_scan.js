// Lecteurs utilisés par les écrans Inventaire et Fédération du client Aleryos.
async (mode) => {
  const files = performance.getEntriesByType("resource").map(entry => entry.name);
  async function loaded(file) {
    const url = new URL("/assets/" + file, location.origin).href;
    if (!files.includes(url)) throw Error("Version du jeu non reconnue.");
    return import(url);
  }
  const store = (await loaded("useGameStore-kxbyTCPg.js")).n;
  const state = store.getState().playerState;
  const planets = state.planets.map(p => ({id: String(p.id), name: p.name}));
  if (mode === "planets") return planets;
  const rules = await loaded("src-BmnnFR_r.js");
  const economy = await loaded("src-DGkA_acb.js");
  const planet = state.planets.find(item => item.id === state.activePlanetId);
  const resources = ["fer", "cristal", "ether"];
  const buildings = ["hangarFer", "hangarCristal", "cuveEther"];
  const daily = rules.Ir().resourceChest.effective24h;
  const gains = {1: rules.Pr(daily), 6: rules.Fr(daily), 24: daily};
  const day = Math.floor(Date.now() / 86400000) * 86400000;
  function remaining(usage, limit) {
    if (usage == null || usage.dayStart < day) return limit;
    if (usage.dayStart !== day || !Number.isSafeInteger(usage.opened)) throw Error("Quota illisible.");
    return Math.max(0, limit - usage.opened);
  }
  const snapshot = {
    planet: planet.name, inventory: state.inventory ?? [],
    stocks: resources.map(key => Math.floor(economy.qt(planet)[key])),
    capacities: resources.map((key, i) => economy.an(planet.buildings[buildings[i]] || 0, key, state)),
    gains: Object.fromEntries(Object.entries(gains).map(([h, g]) => [h, resources.map(key => g[key])])),
    limits: {24: remaining(state.resourceChest24hDailyUsage, 5), 6: remaining(state.resourceChest6hDailyUsage, 20)},
  };
  const old = store.getState().federationEchoShopCatalog;
  await store.getState().loadFederationEchoShop();
  const next = store.getState();
  if (next.federationError || !next.federationEchoShopCatalog || next.federationEchoShopCatalog === old ||
      next.playerState.id !== state.id || next.playerState.activePlanetId !== planet.id) throw Error("Relevé incomplet.");
  snapshot.echoes = next.federationEchoShopEchoBalance;
  snapshot.offers = next.federationEchoShopCatalog.resources.map(({hours, echoCost}) => ({
    hours, cost: echoCost, gains: resources.map(key => Math.floor(daily[key] * hours / 24)),
  }));
  if (mode === "atelier") {
    snapshot.planets = planets.map((p, index) => {
      const stocks = economy.qt(state.planets[index]);
      const capacities = resources.map((key, i) => economy.an(state.planets[index].buildings?.[buildings[i]] || 0, key, state));
      return {...p, capacities, stocks: resources.map(key => Math.floor(stocks[key]))};
    });
    snapshot.active = String(state.activePlanetId);
  }
  return snapshot;
}
