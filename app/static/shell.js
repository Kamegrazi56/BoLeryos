// Éléments communs à toutes les pages : navigation, pastille d'état de connexion, petits outils d'affichage.
(() => {
  const el = (tag, props = {}, ...children) => {
    const node = Object.assign(document.createElement(tag), props);
    node.append(...children);
    return node;
  };
  const fmt = (v) => {
    if (v === null || v === undefined) return "?";
    const a = Math.abs(v);
    if (a >= 1e9) return (v / 1e9).toFixed(3) + " G";
    if (a >= 1e6) return (v / 1e6).toFixed(3) + " M";
    if (a >= 1e3) return (v / 1e3).toFixed(1) + " k";
    return String(Math.round(v));
  };
  const dur = (s) => {
    if (s === null || s === undefined) return "";
    const d = Math.floor(s / 86400), h = Math.floor((s % 86400) / 3600), m = Math.floor((s % 3600) / 60);
    return d ? `${d}j ${h}h` : h ? `${h}h ${m}m` : m ? `${m}m ${Math.round(s % 60)}s` : `${s.toFixed(0)}s`;
  };
  /** « il y a 5 min » à partir d'un horodatage Unix (secondes). */
  const ago = (t) => {
    const s = Math.max(0, Date.now() / 1000 - t);
    return s < 60 ? "À l'instant" : s < 3600 ? `Il y a ${Math.round(s / 60)} min` : s < 86400 ? `Il y a ${Math.round(s / 3600)} h` : `Il y a ${Math.round(s / 86400)} j`;
  };
  const table = (headers, rows) => {
    const t = el("table", {}, el("tr", {}, ...headers.map((h) => el("th", { textContent: h }))));
    rows.forEach((r) => t.append(el("tr", {}, ...r.map((c) => el("td", { textContent: c })))));
    return t;
  };
  /** Pastille d'aide « ? » (texte au survol ou au focus). */
  const help = (text) => {
    const node = el("span", { className: "help", tabIndex: 0, textContent: "?" });
    node.dataset.help = text;
    node.setAttribute("role", "note");
    node.setAttribute("aria-label", text);
    return node;
  };
  /** Flèches des boutons Monter / Descendre : le symbole reçu donne la classe d'icône (icons.css). */
  const arrow = { "↑": "ic-arrow-up", "▲": "ic-arrow-up", "↓": "ic-arrow-down", "▼": "ic-arrow-down" };
  window.ui = { el, fmt, dur, ago, table, help, arrow };

  // Bouton « Enregistrer » : il passe en état « chargement » (aria-busy : icône qui tourne, plus de clic) tant que les requêtes
  // lancées par son clic sont en vol. Le clic est repéré en phase de capture, avant le gestionnaire propre au bouton.
  let clicked = null;
  const inFlight = new WeakMap();
  document.addEventListener("click", (ev) => {
    const b = ev.target.closest && ev.target.closest('button[id$="-save"]');
    if (!b || b.disabled) return;
    clicked = b;
    setTimeout(() => { if (clicked === b) clicked = null; }, 0);
  }, true);
  const nativeFetch = window.fetch.bind(window);
  window.fetch = (...args) => {
    const b = clicked, request = nativeFetch(...args);
    if (b) {
      inFlight.set(b, (inFlight.get(b) || 0) + 1);
      b.setAttribute("aria-busy", "true");
      request.catch(() => {}).finally(() => {
        const left = inFlight.get(b) - 1;
        inFlight.set(b, left);
        if (left <= 0) b.removeAttribute("aria-busy");
      });
    }
    return request;
  };
  const LABELS = { idle: "Non connecté", logging_in: "Connexion…", logged_in: "Connecté", error: "Échec" };

  // ------------------------------------------------------------------------- navigation
  const here = location.pathname === "/" ? "/" : location.pathname.replace(/\/$/, "");
  document.querySelectorAll("header.top nav a").forEach((a) => {
    a.title = a.textContent.trim();
    a.setAttribute("aria-label", a.title);
    if (a.getAttribute("href") === here) a.classList.add("active");
  });

  // ------------------------------------------------------------------- état de connexion
  const power = () => document.getElementById("power");
  let botOn = false;
  let toggling = false;
  function paintPower(on, waiting) {
    botOn = on;
    const b = power();
    if (!b) return;
    b.classList.toggle("on", on);
    b.classList.toggle("off", !on);
    b.textContent = on ? "Bot : ON" : "Bot : OFF";
    b.setAttribute("aria-pressed", String(on));
    b.title = on
      ? (waiting ? `En attente : ${waiting}` : "Les fonctionnalités activées tournent. Cliquer pour arrêter (le passage en cours se termine).")
      : "Le bot est sur OFF : aucune fonctionnalité ne tourne. Cliquer pour démarrer (annule aussi une pause en cours).";
  }
  // ---------------------------------------------- activité du bot (à côté du bouton ON/OFF)
  let activity = { state: "off" };
  let nextAt = null; // heure (s, horloge du navigateur) du prochain passage : le compte à rebours avance entre deux sondages
  /** Texte et style de l'activité. */
  function describe(act, now) {
    switch (act.state) {
      case "running": return { cls: "running", text: `En cours : ${act.feature.label}` };
      case "stopping": return { cls: "running", text: `Termine : ${act.feature.label}` };
      case "blocked": return { cls: "blocked", text: `En attente : ${act.reason}` };
      case "paused": return { cls: "idle", text: `En pause · reprise à ${act.until} (dans ${window.ui.dur(Math.max(0, nextAt - now))})` };
      case "idle": {
        if (!act.next) return { cls: "idle", text: "Au repos · aucun passage prévu" };
        const left = Math.max(0, nextAt - now);
        if (act.next.paused) return { cls: "idle", text: `Au repos · ${act.next.label} : ${act.next.paused}` };
        const when = left < 1 ? "imminent" : `dans ${window.ui.dur(left)}`;
        return { cls: "idle", text: `Au repos · prochain : ${act.next.label} (${when})` };
      }
      default: return { cls: "off", text: "À l'arrêt" };
    }
  }
  // Défilement continu du texte trop long : deux copies bout à bout, décalées image par image.
  const SCROLL_PX_PER_S = 40;
  const reduceMotion = window.matchMedia ? window.matchMedia("(prefers-reduced-motion: reduce)") : { matches: false };
  const marquee = { track: null, copy: null, offset: 0, last: 0, cycle: 0, frame: 0 };
  /** Crée une fois la piste (texte + copie cachée) dans la pastille d'activité. */
  function ensureTrack(node) {
    if (marquee.track && node.contains(marquee.track)) return;
    const first = window.ui.el("span", { className: "activity-text" });
    const copy = window.ui.el("span", { className: "activity-text", hidden: true });
    copy.setAttribute("aria-hidden", "true"); // le lecteur d'écran ne lit pas deux fois
    marquee.track = window.ui.el("span", { className: "activity-track" }, first, copy);
    marquee.copy = copy;
    marquee.offset = 0;
    node.textContent = "";
    node.append(marquee.track);
  }
  function stepMarquee(now) {
    marquee.frame = 0;
    if (!marquee.track || marquee.copy.hidden || marquee.cycle <= 0) return;
    marquee.offset = (marquee.offset + (Math.min(now - marquee.last, 100) / 1000) * SCROLL_PX_PER_S) % marquee.cycle;
    marquee.last = now;
    marquee.track.style.transform = `translateX(${-marquee.offset}px)`;
    marquee.frame = requestAnimationFrame(stepMarquee);
  }
  /** Fait défiler le texte seulement s'il dépasse la longueur fixe de la pastille. */
  function updateMarquee(node) {
    const [first] = marquee.track.children;
    const style = getComputedStyle(node);
    const room = node.clientWidth - parseFloat(style.paddingLeft) - parseFloat(style.paddingRight);
    marquee.copy.hidden = true; // on mesure le texte seul
    const scrolling = !reduceMotion.matches && first.offsetWidth > room;
    node.classList.toggle("scrolling", scrolling);
    marquee.copy.hidden = !scrolling;
    if (!scrolling) {
      marquee.offset = 0;
      marquee.track.style.transform = "";
      marquee.cycle = 0;
      return;
    }
    marquee.cycle = marquee.copy.offsetLeft; // largeur du texte + l'espace avant la copie
    if (!marquee.frame) { marquee.last = performance.now(); marquee.frame = requestAnimationFrame(stepMarquee); }
  }
  function paintActivity() {
    const node = document.getElementById("activity");
    if (!node) return;
    const d = describe(activity, Date.now() / 1000);
    ensureTrack(node);
    node.classList.remove("running", "blocked", "idle", "off");
    node.classList.add("activity", d.cls);
    node.title = d.text;
    const [first, copy] = marquee.track.children;
    if (first.textContent !== d.text) { first.textContent = d.text; copy.textContent = d.text; }
    updateMarquee(node);
  }
  function setActivity(act) {
    activity = act || { state: "off" };
    nextAt = activity.state === "idle" && activity.next ? Date.now() / 1000 + activity.next.in_s
      : activity.state === "paused" ? Date.now() / 1000 + activity.left_s : null;
    paintActivity();
  }
  setInterval(paintActivity, 1000);

  document.addEventListener("click", async (event) => {
    if (!event.target.closest("#power") || toggling) return;
    toggling = true;
    power().disabled = true;
    try {
      const res = await fetch(botOn ? "/api/bot/stop" : "/api/bot/start", { method: "POST" });
      if (res.ok) paintPower((await res.json()).bot_on, "");
    } finally {
      toggling = false;
      power().disabled = false;
      poll();
    }
  });
  // --------------------------------------------- pause : OFF pendant X minutes, puis ON tout seul
  const pauseBtn = () => document.getElementById("pause-btn");
  const pauseForm = () => document.getElementById("pause-form");
  const pauseMsg = () => document.getElementById("pause-msg");
  function buildPause() {
    const anchor = power();
    if (!anchor) return;
    const minutes = el("input", { id: "pause-minutes", type: "number", min: 1, max: 720, step: 1, value: 30, className: "inline" });
    minutes.setAttribute("aria-label", "Durée de la pause en minutes");
    const form = el("form", { id: "pause-form", className: "pause-form", hidden: true, noValidate: true },
      "Pause de ", minutes, " min ", el("button", { type: "submit", textContent: "Lancer" }), el("span", { id: "pause-msg", className: "hint", role: "status" }));
    const btn = el("button", { id: "pause-btn", type: "button", className: "pause-btn", textContent: "Pause", title: "Met le bot sur OFF pendant une durée choisie, puis le remet sur ON tout seul." });
    btn.setAttribute("aria-expanded", "false");
    btn.addEventListener("click", () => { form.hidden = !form.hidden; btn.setAttribute("aria-expanded", String(!form.hidden)); pauseMsg().textContent = ""; });
    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      const value = Number(minutes.value);
      if (!Number.isInteger(value) || value < 1 || value > 720) { pauseMsg().textContent = "De 1 à 720 minutes."; return; }
      const res = await fetch("/api/bot/pause", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ minutes: value }) });
      if (res.ok) { form.hidden = true; btn.setAttribute("aria-expanded", "false"); poll(); return; }
      const body = await res.json().catch(() => ({}));
      pauseMsg().textContent = typeof body.detail === "string" ? body.detail : "Pause refusée.";
    });
    anchor.after(btn, form);
  }
  buildPause();
  function paintPause(on) {
    const btn = pauseBtn();
    if (!btn) return;
    btn.disabled = !on; // une pause n'a de sens que bot sur ON
    if (!on && !pauseForm().hidden) { pauseForm().hidden = true; btn.setAttribute("aria-expanded", "false"); }
  }
  function paint(status) {
    if (status.scheduler && !toggling) { paintPower(status.scheduler.on, status.scheduler.waiting); paintPause(status.scheduler.on); }
    if (status.scheduler) setActivity(status.scheduler.activity);
    const badge = document.getElementById("badge");
    if (badge && !document.getElementById("screen")) { // la page Écran met le badge à jour en direct
      badge.className = "badge " + status.state;
      badge.textContent = LABELS[status.state] || status.state;
    }
    window.dispatchEvent(new CustomEvent("boleryos:status", { detail: status }));
  }
  async function poll() {
    try {
      const res = await fetch("/api/status?limit=1");
      if (res.ok) paint(await res.json()); // instance arrêtée (409) : la bannière de instance.js l'indique, rien à afficher
    } catch { /* le bot redémarre */ }
  }
  poll();
  setInterval(poll, 2000);
})();
