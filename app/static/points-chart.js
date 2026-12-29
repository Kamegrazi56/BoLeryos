// Accueil : les points du compte et ceux du premier du classement général, relevés ensemble.
(() => {
  const { el } = window.ui;
  const $ = (id) => document.getElementById(id);
  const SVG = "http://www.w3.org/2000/svg";
  const H = 154, RIGHT = 16, TOP = 14, BOTTOM = 30, MIN_WIDTH = 320; // cadre du dessin (unités du viewBox = pixels)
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
  const paired = (d) => Number.isSafeInteger(d.leader_points) && d.leader_points >= d.points;
  const gap = (d) => d.leader_points - d.points;
  const description = (d) => `${long(d.date)} · ${nombre(d.points)} points`
    + (d.rank ? ` · classement ${nombre(d.rank)}` + (d.players ? ` / ${nombre(d.players)}` : "") : "")
    + (paired(d) ? ` · 1er du général à ${nombre(d.leader_points)} points · écart de ${nombre(gap(d))} points` : "");

  /** Une journée manquante interrompt le trait, y compris si seul le classement est indisponible. */
  function series(root, days, xs, px, py, leader) {
    const group = svg("g", { class: leader ? "points-leader" : "points-account" });
    let segment = [];
    function finish() {
      if (segment.length > 1) group.prepend(svg("polyline", { class: "points-line", points: segment.join(" ") }));
      segment = [];
    }
    days.forEach((d, i) => {
      if (i && xs[i] !== xs[i - 1] + 1) finish();
      if (leader && !paired(d)) return finish();
      const x = px(xs[i]).toFixed(1), y = py(leader ? d.leader_points : d.points).toFixed(1);
      segment.push(`${x},${y}`);
      const r = i === days.length - 1 ? 5 : 3.5;
      const dot = svg("circle", { cx: x, cy: y, r: leader && !gap(d) ? r + 3 : r, class: "points-dot" });
      const tip = svg("title");
      tip.textContent = description(d);
      dot.append(tip);
      group.append(dot);
    });
    finish();
    root.append(group);
  }

  /** Dessin : abscisse = vrai écart en jours (un jour sans relevé laisse un vide), ordonnée = points. */
  function draw(days, W) {
    const t0 = jour(days[0].date).getTime();
    const xs = days.map((d) => Math.round((jour(d.date).getTime() - t0) / DAY_MS));
    const span = Math.max(1, xs[xs.length - 1]);
    let lo = Math.min(...days.map((d) => d.points)), hi = Math.max(...days.map((d) => paired(d) ? d.leader_points : d.points));
    if (lo === hi) { lo -= 1; hi += 1; } // un seul niveau : la ligne reste au milieu
    const pad = (hi - lo) * 0.08;
    lo = Math.max(0, lo - pad); hi += pad;
    const left = Math.max(60, nombre(Math.round(hi)).length * 7 + 12);
    const px = (x) => left + (days.length === 1 ? (W - left - RIGHT) / 2 : (x / span) * (W - left - RIGHT));
    const py = (v) => TOP + (1 - (v - lo) / (hi - lo)) * (H - TOP - BOTTOM);
    const root = svg("svg", { viewBox: `0 0 ${W} ${H}`, role: "img", class: "points-svg", width: W, height: H });
    root.append(svg("title"), svg("desc"));
    const compare = days.some(paired);
    root.firstChild.textContent = compare ? "Points du compte et du premier du classement général" : "Points du compte, jour par jour";
    root.lastChild.textContent = days.map(description).join(". ");
    for (let i = 0; i < 4; i++) { // repères horizontaux : la valeur est écrite à gauche
      const v = lo + ((hi - lo) * i) / 3, y = py(v);
      root.append(svg("line", { x1: left, x2: W - RIGHT, y1: y, y2: y, class: "points-grid" }));
      const label = svg("text", { x: left - 8, y: y + 4, class: "points-axis", "text-anchor": "end" });
      label.textContent = nombre(Math.round(v));
      root.append(label);
    }
    const ticks = days.length === 1 ? [0] : [...new Set([0, Math.round(span / 2), span])];
    ticks.forEach((x, i) => { // dates sous la courbe : début, milieu, fin
      const label = svg("text", { x: px(x), y: H - 8, class: "points-axis", "text-anchor": ticks.length === 1 ? "middle" : i === 0 ? "start" : i === ticks.length - 1 ? "end" : "middle" });
      label.textContent = court(new Date(t0 + x * DAY_MS).toISOString().slice(0, 10));
      root.append(label);
    });
    if (compare) series(root, days, xs, px, py, true);
    series(root, days, xs, px, py, false);
    return root;
  }

  function comparison(days) {
    const last = days.at(-1), previous = days.slice(0, -1).findLast(paired);
    const line = el("div", { className: "points-gap" }, `Écart de ${nombre(gap(last))} points`);
    if (previous) {
      const change = gap(last) - gap(previous);
      const trend = change ? `${change < 0 ? "réduit" : "creusé"} de ${nombre(Math.abs(change))}` : "inchangé";
      line.append(" · ", el("span", { className: change < 0 ? "points-up" : change > 0 ? "points-down" : "",
        textContent: `${trend} depuis le ${court(previous.date)}` }));
    }
    return line;
  }

  function summary(days) {
    const last = days[days.length - 1], before = days[days.length - 2];
    const account = el("div", { className: "points-account" },
      el("span", { className: "points-key", textContent: "Votre compte" }),
      el("strong", { className: "points-now", textContent: nombre(last.points) }));
    if (before) {
      const delta = last.points - before.points;
      account.append(el("span", { className: delta > 0 ? "points-up" : delta < 0 ? "points-down" : "", textContent: `${signe(delta)} depuis le ${court(before.date)}` }));
    }
    if (last.rank) account.append(el("span", { textContent: `Classement : ${nombre(last.rank)}` + (last.players ? ` / ${nombre(last.players)}` : "") }));
    const leader = el("div", { className: "points-leader" },
      el("span", { className: "points-key", textContent: "1er du général" }),
      el("strong", { className: "points-now", textContent: paired(last) ? nombre(last.leader_points) : "Indisponible" }),
      el("span", { textContent: `Relevé du ${court(last.date)}` }));
    const parts = [account, leader];
    if (paired(last)) parts.push(comparison(days));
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
