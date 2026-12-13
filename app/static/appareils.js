// Production d'appareils spécialisés : même fonctionnement que l'onglet Composants (voir line-table.js). L'effectif de chaque appareil
// sur chaque planète vient de la page « Appareils spécialisés » du jeu (le bot le lit à chaque passage, ou à la demande en visitant
// chaque planète). Deux usages : produire une quantité (une fois ou à chaque passage) ou garder un minimum sur la planète.
window.lineTable({
  prefix: "dev",
  api: "/api/devices",
  refreshUrl: "/api/devices/inventory/refresh",
  key: "item",
  storageKey: "boleryos.devices",
  verb: "Lancer",
  keepTargets: true, // le nombre à atteindre reste réglé et le bot complète ce qui manque à chaque passage (GRAZI-269)
  minField: true, // un champ « minimum » sous l'effectif de chaque case (demande GRAZI-241)
  catalogOf: (data) => data.devices.map((d) => ({ id: d.id, label: d.label, group: d.group })),
  emptyInventory: { counts: {} },
  // une colonne par planète connue (scan des planètes) ; une planète jamais relevée montre « — » partout
  columnsOf: (inventory, planets) => planets.map((name) => ({ name, coords: "", counts: (inventory.counts || {})[name] || {} })),
  planetsOf: (inventory, planets) => planets,
  text: {
    queueEmpty: "Aucune ligne : choisissez l'action des boutons, puis cliquez sur une case du tableau ci-dessous.",
    noColumns: "Aucune planète connue : lancez un scan des planètes (Réglages › Compte et univers).",
    noReading: "Pas encore de relevé : il se fait au prochain passage de la production, ou avec le bouton.",
    onPass: "au passage de la production",
    column: "Appareil",
  },
});
