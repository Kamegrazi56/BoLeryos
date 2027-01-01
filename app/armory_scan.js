// La tenue portée est celle du joueur. Les missions gardent les pièces du départ.
async () => {
  const files = new Set([
    ...performance.getEntriesByType("resource").map(entry => entry.name),
    ...Array.from(document.querySelectorAll('link[rel="modulepreload"]'), link => link.href),
  ]);
  const modules = [...files].filter(file => {
    const url = new URL(file);
    return url.origin === location.origin && /^\/assets\/useGameStore-[\w-]+\.js$/.test(url.pathname);
  });
  if (modules.length !== 1) return null;

  // Le nom de l’export change à chaque version du jeu.
  const values = Object.values(await import(modules[0]));
  const store = values.find(value => typeof value?.getState === "function" && value.getState()?.playerState);
  const equipped = store?.getState().playerState?.armory;
  if (!Array.isArray(equipped) || equipped.length > 6) return null;
  return equipped.map(piece => [piece?.model, piece?.rank]);
}
