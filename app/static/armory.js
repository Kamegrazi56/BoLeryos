// Barème de Kael relevé le 31 décembre 2026 (docs/armurerie-kael.md).
// Les deux premiers effets sont les paliers, les six autres suivent l’ordre des emplacements.
export const slots = ["Visière", "Plastron", "Gantelet", "Balise", "Console", "Sceau"];
export const ranks = ["Commun", "Peu commun", "Rare", "Épique", "Légendaire"];
export const collections = [
  {
    name: "Garde de l’Aube", short: "Garde",
    note: "La balise accélère seulement le trajet aller en attaque. Le sceau réduit la durée des réparations lourdes.",
    effects: [
      { key: "flightEther", label: "Éther consommé en vol", values: [-4, -8, -12, -16, -20] },
      { key: "shipTime", label: "Temps de construction des vaisseaux et composants", values: [-5, -10, -15, -20, -25] },
      { key: "shipAttack", label: "Attaque des vaisseaux", values: [5, 10, 15, 20, 25] },
      { key: "shipHull", label: "Coque des vaisseaux", values: [5, 10, 15, 20, 25] },
      { key: "shipShield", label: "Bouclier des vaisseaux", values: [5, 10, 15, 20, 25] },
      { key: "attackSpeed", label: "Vitesse à l’aller des attaques spatiales en PvP et PvE", values: [3, 6, 9, 12, 15] },
      { key: "spaceLoot", label: "Taux de pillage spatial en solo contre un Errant", values: [1, 2, 3, 4, 5] },
      { key: "repairTime", label: "Temps de réparation des vaisseaux gravement endommagés", values: [-8, -16, -24, -32, -40] },
    ],
  },
  {
    name: "Cohorte de Fer", short: "Cohorte",
    note: "Le bonus de quatre pièces couvre aussi le coût de la distance en RT.",
    effects: [
      { key: "recruitTime", label: "Temps de recrutement de la population", values: [-4, -8, -12, -16, -20] },
      { key: "pillarRt", label: "Consommation totale de RT en mission Piliers", values: [-5, -10, -15, -20, -25] },
      { key: "groundAttack", label: "Attaque terrestre", values: [5, 10, 15, 20, 25] },
      { key: "groundDefense", label: "Défense terrestre", values: [5, 10, 15, 20, 25] },
      { key: "groundShield", label: "Bouclier terrestre", values: [5, 10, 15, 20, 25] },
      { key: "groundLoot", label: "Taux de pillage terrestre en PvP et contre les Errants en PvE", values: [1, 2, 3, 4, 5] },
      { key: "recruitCost", label: "Coût du recrutement de population", values: [-2, -4, -6, -8, -10] },
      { key: "healTime", label: "Temps de soin des blessés graves", values: [-8, -16, -24, -32, -40] },
    ],
  },
  {
    name: "Maîtres de la Fournaise", short: "Fournaise",
    note: "Le premier palier augmente la production de base de chaque ressource sur la planète.",
    effects: [
      { key: "resources", label: "Fer, Cristal et Éther sur la base planétaire", values: [6, 12, 18, 24, 30] },
      { key: "buildingTime", label: "Temps de construction des bâtiments", values: [-4, -8, -12, -16, -20] },
      { key: "miningRate", label: "Débit du forage orbital", values: [8, 16, 24, 32, 40] },
      { key: "defenseResistance", label: "Coque et bouclier des défenses fixes", values: [3, 6, 9, 12, 15] },
      { key: "defenseTime", label: "Temps de fabrication des défenses", values: [-5, -10, -15, -20, -25] },
      { key: "miningCapacity", label: "Soute des appareils de forage", values: [6, 12, 18, 24, 30] },
      { key: "defenseCost", label: "Coût des défenses", values: [-2, -4, -6, -8, -10] },
      { key: "energy", label: "Production énergétique des centrales", values: [4, 8, 12, 16, 20] },
    ],
  },
  {
    name: "Prisme des Archives", short: "Prisme",
    note: "Chaque fouille occupe une place de fouille et une place de mission.",
    effects: [
      { key: "researchTime", label: "Durée des recherches", values: [-4, -8, -12, -16, -20] },
      { key: "researchCost", label: "Coût des recherches", values: [-3, -6, -9, -12, -15] },
      { key: "missions", label: "Missions simultanées, toutes activités confondues", values: [1, 1, 2, 3, 4] },
      { key: "excavations", label: "Fouilles simultanées", values: [1, 1, 1, 2, 3] },
      { key: "rt", label: "Production de RT", values: [5, 10, 15, 20, 25] },
      { key: "excavationFind", label: "Chance de trouver un fragment ou une ressource rare par tirage de Fouille", values: [6, 12, 18, 24, 30] },
      { key: "hackingPrecision", label: "Largeur des intervalles du rapport de piratage de Naël", values: [-12, -24, -36, -48, -60] },
      { key: "excavationTime", label: "Durée des Fouilles", values: [-6, -12, -18, -24, -30] },
    ],
  },
  {
    name: "Veilleurs de la Brèche", short: "Veilleurs",
    note: "Les chances sont relatives. Une console légendaire fait passer une probabilité de 5,5 % à 6,875 %.",
    effects: [
      { key: "explorationTime", label: "Durée de la phase d’exploration", values: [-4, -8, -12, -16, -20] },
      { key: "explorationBudget", label: "Budget et plafond du butin économique", values: [6, 12, 18, 24, 30] },
      { key: "delay", label: "Durée des retards de retour d’exploration", values: [-10, -20, -30, -40, -50] },
      { key: "crash", label: "Risque de crash total en exploration", values: [-10, -20, -30, -40, -50] },
      { key: "modeLoot", label: "Chance de trouver des vaisseaux ou composants en spatial, de la population par les Piliers", values: [6, 12, 18, 24, 30] },
      { key: "explorations", label: "Explorations simultanées, Flotte et Piliers réunis", values: [1, 1, 2, 2, 3] },
      { key: "rareLoot", label: "Chance d’obtenir un objet rare en exploration", values: [5, 10, 15, 20, 25] },
      { key: "explorationQuota", label: "Quota quotidien d’explorations", values: [2, 4, 6, 8, 10] },
    ],
  },
];

export const thresholds = [2, 4];
export const empty = () => slots.map(() => [-1, 0]);

export function simulate(parts) {
  const values = {};
  const groups = collections.map((set) => ({ set, levels: [] }));
  parts.forEach(([collection, rank], slot) => {
    if (collection < 0) return;
    const { set, levels } = groups[collection];
    levels.push(rank);
    const effect = set.effects[slot + 2];
    values[effect.key] = effect.values[rank - 1];
  });

  // Chaque palier a sa propre moyenne. Même la sixième pièce peut changer les meilleurs rangs.
  const equipped = groups.filter(({ levels }) => levels.length);
  for (const { set, levels } of equipped) {
    levels.sort((a, b) => b - a);
    thresholds.forEach((count, i) => {
      if (levels.length < count) return;
      const best = levels.slice(0, count).reduce((sum, rank) => sum + rank, 0);
      const effect = set.effects[i];
      values[effect.key] = effect.values.at(-1) * best / (ranks.length * count);
    });
  }
  return { values, groups: equipped.sort((a, b) => b.levels.length - a.levels.length) };
}

const number = new Intl.NumberFormat("fr-FR", { maximumFractionDigits: 2 });

export function format(key, value) {
  if (!value) return "—";
  const n = Math.abs(value);
  let unit = " %";
  if (key === "explorationQuota") unit = "/j";
  if (["missions", "excavations", "explorations"].includes(key)) unit = n === 1 ? " place" : " places";
  return (value < 0 ? "−" : "+") + number.format(n) + unit;
}

export function origin(i) {
  return i < 2 ? thresholds[i] + " pièces" : slots[i - 2];
}

// Un bonus absent vaut zéro, même quand les tenues n’ont aucune collection en commun.
export function bonusRows(columns) {
  return collections.flatMap((set) => set.effects.map((effect, i) => {
    const amounts = columns.map((values) => values[effect.key] || 0);
    return { set, effect, i, amounts, same: amounts.every((v) => v === amounts[0]) };
  })).filter(({ amounts }) => amounts.some(Boolean));
}

const matches = (items, model, check) => Array.isArray(items) && items.length === model.length && items.every(check);
const isRank = (rank) => Number.isInteger(rank) && rank >= 1 && rank <= ranks.length;

function validPart(part) {
  if (!Array.isArray(part) || part.length !== 2) return false;
  const [id, rank] = part;
  return id === -1 ? rank === 0 : Number.isInteger(id) && id >= 0 && id < collections.length && isRank(rank);
}

export const validOutfit = (parts) => matches(parts, slots, validPart);

// Le comparateur autonome embarque ses données sur une ligne. Ne jamais ouvrir son HTML
// ou exécuter son script. Les calculs utilisent exclusivement le barème de BoLeryos.
export function readSnapshot(text) {
  const match = text.match(/^const donnees = (\{.*\});\s*$/m);
  if (!match) throw new Error("Données introuvables");
  const data = JSON.parse(match[1]);
  const { stock, plans } = data;
  if (!matches(data.slots, slots, (name, i) => name === slots[i])
      || !matches(data.ranks, ranks, (name, i) => name === ranks[i])
      || !matches(data.sets, collections, (set, i) => set?.name === collections[i].name)
      || !matches(stock, collections, (set) => matches(set, slots, (levels) =>
        Array.isArray(levels) && levels.every(isRank)))
      || !Array.isArray(plans) || !plans.length || !plans.every((p) =>
        typeof p?.name === "string" && p.name.trim() && validOutfit(p.parts))) {
    throw new Error("Relevé incompatible");
  }
  return { stock, plans: plans.map(({ name, parts, hint }) =>
    ({ name, parts, hint: typeof hint === "string" ? hint : "" })) };
}
