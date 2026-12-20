// Accueil : courbe des points du compte, un point par jour (relevés faits par le bot sur la page « Vue d'ensemble » du jeu).
(() => {
  const { el } = window.ui;
  const $ = (id) => document.getElementById(id);
  const SVG = "http://www.w3.org/2000/svg";
  const H = 154, LEFT = 84, RIGHT = 16, TOP = 14, BOTTOM = 30, MIN_WIDTH = 320; // cadre du dessin (unités du viewBox = pixels)
  const DAY_MS = 86400000;
  const nombre = (n) => Number(n).toLocaleString("fr-FR");
  const signe = (n) => (n > 0 ? "+" : n < 0 ? "−" : "") + nombre(Math.abs(n));
  const svg = (tag, attrs = {}) => {
    const node = document.createElementNS(SVG, tag);
    for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, String(v));
    return node;
  };
  /** « 2026-12-13 » → Date locale à midi (évite tout décalage de fuseau). */
  const jour = (iso) => { const [y, m, d] = iso.split("-").map(Number); return new Date(y, m - 1, d, 12); };
  const court = (iso) => jour(iso).toLocaleDateString("fr-FR", { day: "numeric", month: "short" });
  const long = (iso) => jour(iso).toLocaleDateString("fr-FR", { weekday: "long", day: "numeric", month: "long", year: "numeric" });

  /** Dessin : abscisse = vrai écart en jours (un jour sans relevé laisse un vide), ordonnée = points. */
  function draw(days, W) {
    const t0 = jour(days[0].date).getTime();
    const xs = days.map((d) => Math.round((jour(d.date).getTime() - t0) / DAY_MS));
    const span = Math.max(1, xs[xs.length - 1]);
    let lo = Math.min(...days.map((d) => d.points)), hi = Math.max(...days.map((d) => d.points));
    if (lo === hi) { lo -= 1; hi += 1; } // un seul niveau : la ligne reste au milieu
    const pad = (hi - lo) * 0.08;
    lo = Math.max(0, lo - pad); hi += pad;
    const px = (x) => LEFT + (days.length === 1 ? (W - LEFT - RIGHT) / 2 : (x / span) * (W - LEFT - RIGHT));
    const py = (v) => TOP + (1 - (v - lo) / (hi - lo)) * (H - TOP - BOTTOM);
    const root = svg("svg", { viewBox: `0 0 ${W} ${H}`, role: "img", class: "points-svg", width: W, height: H });
    root.append(svg("title"), svg("desc"));
    root.firstChild.textContent = "Points du compte, jour par jour";
    root.lastChild.textContent = days.map((d) => `${long(d.date)} : ${nombre(d.points)} points`).join(". ");
    for (let i = 0; i < 4; i++) { // repères horizontaux : la valeur est écrite à gauche
      const v = lo + ((hi - lo) * i) / 3, y = py(v);
      root.append(svg("line", { x1: LEFT, x2: W - RIGHT, y1: y, y2: y, class: "points-grid" }));
      const label = svg("text", { x: LEFT - 8, y: y + 4, class: "points-axis", "text-anchor": "end" });
      label.textContent = nombre(Math.round(v));
      root.append(label);
    }
    const ticks = days.length === 1 ? [0] : [...new Set([0, Math.round(span / 2), span])];
    ticks.forEach((x, i) => { // dates sous la courbe : début, milieu, fin
      const label = svg("text", { x: px(x), y: H - 8, class: "points-axis", "text-anchor": ticks.length === 1 ? "middle" : i === 0 ? "start" : i === ticks.length - 1 ? "end" : "middle" });
      label.textContent = court(new Date(t0 + x * DAY_MS).toISOString().slice(0, 10));
      root.append(label);
    });
    if (days.length > 1) root.append(svg("polyline", { class: "points-line", points: days.map((d, i) => `${px(xs[i]).toFixed(1)},${py(d.points).toFixed(1)}`).join(" ") }));
    days.forEach((d, i) => {
      const dot = svg("circle", { cx: px(xs[i]).toFixed(1), cy: py(d.points).toFixed(1), r: i === days.length - 1 ? 5 : 3.5, class: "points-dot" });
      const tip = svg("title");
      tip.textContent = `${long(d.date)} : ${nombre(d.points)} points` + (d.rank ? ` · classement ${nombre(d.rank)}` + (d.players ? ` / ${nombre(d.players)}` : "") : "");
      dot.append(tip);
      root.append(dot);
    });
    return root;
  }

  /** Chiffres sous le titre : dernier relevé, écart avec le relevé précédent, classement. */
  function summary(days) {
    const last = days[days.length - 1], before = days[days.length - 2];
    const parts = [el("strong", { className: "points-now", textContent: `${nombre(last.points)} points` })];
    if (before) {
      const gap = last.points - before.points;
      parts.push(el("span", { className: gap > 0 ? "points-up" : gap < 0 ? "points-down" : "", textContent: `${signe(gap)} depuis le ${court(before.date)}` }));
    }
    if (last.rank) parts.push(el("span", { textContent: `Classement : ${nombre(last.rank)}` + (last.players ? ` / ${nombre(last.players)}` : "") }));
    parts.push(el("span", { textContent: `Relevé du ${court(last.date)}` }));
    return parts;
  }

  let shown = null; // dernières données affichées : la courbe est redessinée quand la fenêtre change de largeur
  function render(data) {
    shown = data;
    const all = data.days || [];
    const period = Number($("points-period").value);
    // Fenêtre calendaire finissant au dernier relevé, même si des journées manquent.
    const end = all.length && Date.parse(all.at(-1).date);
    const days = period ? all.filter((d) => end - Date.parse(d.date) < period * DAY_MS) : all;
    $("points-summary").replaceChildren(...(days.length ? summary(days) : []));
    if (!days.length) {
      $("points-chart").replaceChildren(el("p", { className: "empty-state", textContent: data.error || "Aucun relevé pour l'instant : le bot lit les points au démarrage, dès qu'il est dans le jeu." }));
    } else {
      $("points-chart").replaceChildren(draw(days, Math.max(MIN_WIDTH, $("points-chart").clientWidth)));
    }
    $("points-hint").textContent = days.length === 1 && all.length > 1
      ? "Un seul relevé sur la période choisie."
      : days.length === 1 ? "Un seul jour relevé : la courbe se dessine dès le lendemain (un relevé au démarrage du bot, puis un par jour)."
      : days.length ? `${days.length} jours relevés · ${signe(days.at(-1).points - days[0].points)} points sur la période.` : "";
    $("points-msg").className = data.error && days.length ? "msg error" : "msg";
    $("points-msg").textContent = data.error && days.length ? data.error : "";
    $("points-read").disabled = !!data.reading;
  }

  const get = (url, init) => fetch(url, init).then((r) => { if (!r.ok) throw new Error(String(r.status)); return r.json(); });
  async function load() {
    try { render(await get("/api/points")); } catch { /* instance arrêtée ou application qui redémarre : la carte est masquée avec la vue */ }
  }
  $("points-read").addEventListener("click", async () => {
    $("points-read").disabled = true;
    $("points-msg").className = "msg";
    $("points-msg").textContent = "Lecture en cours…";
    try { render(await get("/api/points/refresh", { method: "POST" })); } catch { $("points-msg").className = "msg error"; $("points-msg").textContent = "Lecture impossible : l'instance n'est pas démarrée."; $("points-read").disabled = false; }
  });
  $("points-period").addEventListener("change", () => shown && render(shown));
  let width = 0;
  new ResizeObserver(([entry]) => {
    if (entry.contentRect.width === width) return;
    width = entry.contentRect.width;
    if (shown && width) render(shown);
  }).observe($("points-chart"));
  load();
  window.addEventListener("boleryos:instance-started", load);
  setInterval(load, 60000);
})();
