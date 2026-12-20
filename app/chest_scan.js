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
  const rules = await loaded("src-BmnnFR_r.js");
  const resources = ["fer", "cristal", "ether"];
  const daily = rules.Ir().resourceChest.effective24h;
  const gains = {1: rules.Pr(daily), 6: rules.Fr(daily), 24: daily};
  const day = Math.floor(Date.now() / 86400000) * 86400000;
  function remaining(usage, limit) {
    if (usage == null || usage.dayStart < day) return limit;
    if (usage.dayStart !== day || !Number.isSafeInteger(usage.opened)) throw Error("Quota illisible.");
    return Math.max(0, limit - usage.opened);
  }
  const snapshot = {
    inventory: state.inventory ?? [],
    limits: {24: remaining(state.resourceChest24hDailyUsage, 5), 6: remaining(state.resourceChest6hDailyUsage, 20)},
  };
  const old = store.getState().federationEchoShopCatalog;
  await store.getState().loadFederationEchoShop();
  const next = store.getState();
  if (next.federationError || !next.federationEchoShopCatalog || next.federationEchoShopCatalog === old ||
      next.playerState.id !== state.id || next.playerState.activePlanetId !== state.activePlanetId) throw Error("Relevé incomplet.");
  snapshot.echoes = next.federationEchoShopEchoBalance;
  snapshot.offers = next.federationEchoShopCatalog.resources.map(({hours, echoCost}) => ({
    hours, cost: echoCost, gains: resources.map(key => Math.floor(daily[key] * hours / 24)),
  }));
  if (mode === "atelier") return snapshot;

  const economy = await loaded("src-DGkA_acb.js");
  const planet = state.planets.find(item => item.id === state.activePlanetId);
  const buildings = ["hangarFer", "hangarCristal", "cuveEther"];
  snapshot.planet = planet.name;
  snapshot.stocks = resources.map(key => Math.floor(economy.qt(planet)[key]));
  snapshot.capacities = resources.map((key, i) => economy.an(planet.buildings[buildings[i]] || 0, key, state));
  snapshot.gains = Object.fromEntries(Object.entries(gains).map(([h, g]) => [h, resources.map(key => g[key])]));
  return snapshot;
}
