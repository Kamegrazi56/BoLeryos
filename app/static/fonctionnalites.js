// Fonctionnalités : interrupteur, minuteur (minimum / maximum en heures + minutes) et priorité de chaque fonctionnalité.
// Rendu à trois endroits : la liste « Fonctionnalités » (vue d'ensemble), l'en-tête de la page de chaque fonctionnalité
// (même interrupteur, même minuteur) et la pastille d'état du menu latéral.
(() => {
  const { el, dur, ago } = window.ui;
  const $ = (id) => document.getElementById(id);

  /** Page de réglages de chaque fonctionnalité (id de fonctionnalité → onglet). */
  const FEATURE_TAB = {
    constructions: "constructions", researches: "researches", populations: "populations", ships: "ships", components: "components", devices: "devices",
    explorations: "explorations", excavations: "excavations", hackings: "hackings", minings: "minings", pillars: "pillars", fleets: "fleets", fleet_save: "fleet-save", alliance_tokens: "alliance", quests: "quests", ruins: "ruins", foundry: "foundry", combat_recycle: "combat",
  };
  // « Test (ne fait rien) » ne sert qu'aux essais : masquée sauf si localStorage « boleryos.showTest » vaut « 1 ».
  const HIDDEN = new Set(["test"]);
  const visibleFeatures = (state) => state.features.filter((f) => !HIDDEN.has(f.id) || localStorage.getItem("boleryos.showTest") === "1");

  const detailText = (data, fallback) => (Array.isArray(data.detail) ? data.detail.join(" · ") : data.detail || fallback);
  function say(text, kind) {
    for (const msg of [$("feat-msg"), ...document.querySelectorAll(".fhead-msg")]) {
      msg.textContent = text;
      msg.className = (msg.id === "feat-msg" ? "save-state " : "fhead-msg ") + (kind || "");
    }
  }
  const send = (url, body) => fetch(url, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });

  let current = null; // dernier état reçu
  const timers = {};

  async function push(id, patch) {
    try {
      const res = await send(`/api/features/${id}`, patch);
      if (res.ok) {
        say("Enregistré.", "ok");
        render(await res.json(), true);
        if ("enabled" in patch) document.dispatchEvent(new Event("fonction-modifiee"));
      }
      else { say(detailText(await res.json().catch(() => ({})), "Refusé."), "error"); await refresh(true); }
    } catch {
      if (current) render(current, true);
      say("Enregistrement impossible. Vérifiez la connexion au bot.", "error");
    }
  }
  function schedulePush(id, readPatch) {
    clearTimeout(timers[id]);
    say("Enregistrement…");
    timers[id] = setTimeout(() => push(id, readPatch()), 600);
  }
  async function move(id, delta) {
    const order = current.features.map((f) => f.id);
    const shown = visibleFeatures(current).map((f) => f.id);
    const neighbour = shown[shown.indexOf(id) + delta];
    if (!neighbour) return;
    const i = order.indexOf(id), j = order.indexOf(neighbour);
    [order[i], order[j]] = [order[j], order[i]];
    const res = await send("/api/features/order", { order });
    if (res.ok) { say("Priorités enregistrées.", "ok"); render(await res.json(), true); }
    else say(detailText(await res.json().catch(() => ({})), "Refusé."), "error");
  }

  /** État résumé : run (passage en cours), err (dernier passage en échec), on (activée), off. */
  function stateOf(f) {
    if (!f.enabled) return "off";
    if (f.running) return "run";
    return f.last_ok === false && !f.last_optimised ? "err" : "on";
  }
  const STATE_LABEL = { run: "En cours", err: "À vérifier", on: "Activée", off: "Désactivée" };

  /** `compact` (tuile de la liste) : sans « Prochain passage » ni « Désactivée » — la page de la fonctionnalité les garde. */
  function statusText(f, waiting, compact = false) {
    const parts = [];
    if (f.optimised) {
      if (!f.effective) return "Pilotage suspendu · vérifier Optimisation";
      parts.push(compact ? "Gérée par Optimisation" : "Gérée par Optimisation. Activez ici pour reprendre votre liste.");
      f = { ...f, enabled: true };
    }
    if (f.running) return [...parts, "Passage en cours…"].join(" · ");
    if (compact) {
      if (f.enabled && f.paused) parts.push(`En pause : ${f.paused}`);
      else if (f.enabled && waiting && f.next_in_s === 0) parts.push(`En attente : ${waiting}`);
    } else if (f.enabled) {
      if (f.paused) parts.push(`En pause : ${f.paused}`);  // hors de ses horaires propres (Piratage, Exploration)
      else if (f.next_in_s === null) parts.push("Prochain passage : au démarrage du bot (ON)");
      else if (waiting && f.next_in_s === 0) parts.push(`En attente : ${waiting}`);
      else parts.push(f.next_in_s === 0 ? "Prochain passage : maintenant" : `Prochain passage dans ${dur(f.next_in_s)}`);
    } else parts.push("Désactivée");
    if (f.last_at) parts.push(`Dernier passage : ${ago(f.last_at).toLowerCase()} — ${f.last_result}`);
    return parts.join(" · ");
  }

  /** Une borne du minuteur en heures + minutes (enregistrée en minutes par le bot). */
  function duration(total, which, f, suffix) {
    const known = total !== null && total !== undefined;
    const h = known ? Math.floor(total / 60) : "";
    const m = known ? +(total - h * 60).toFixed(2) : "";
    const hours = el("input", { type: "number", min: "0", max: "24", step: "1", value: h, className: "t-h", ariaLabel: `Minuteur ${which}, heures, de ${f.label}${suffix}` });
    const minutes = el("input", { type: "number", min: "0", step: "0.5", value: m, className: "t-m", ariaLabel: `Minuteur ${which}, minutes, de ${f.label}${suffix}` });
    const read = () => (hours.value === "" && minutes.value === "" ? undefined : Number(hours.value || 0) * 60 + Number(minutes.value || 0));
    return { node: el("span", { className: "t-dur" }, hours, " h ", minutes, " min"), read, inputs: [hours, minutes] };
  }

  /** Interrupteur + minuteur d'une fonctionnalité ; `suffix` distingue les libellés de l'en-tête de page, `compact` allège la tuile de la liste. */
  function controls(f, suffix = "", compact = false) {
    const min = duration(f.min_minutes, "minimum", f, suffix);
    const max = duration(f.max_minutes, "maximum", f, suffix);
    const timer = () => ({ min_minutes: min.read(), max_minutes: max.read() });
    [...min.inputs, ...max.inputs].forEach((input) => input.addEventListener("input", () => schedulePush(f.id, timer)));
    const toggle = el("input", { type: "checkbox", checked: f.enabled, ariaLabel: `Activer ${f.label}${suffix}` });
    toggle.addEventListener("change", () => {
      clearTimeout(timers[f.id]);
      push(f.id, f.self_timed ? { enabled: toggle.checked } : { enabled: toggle.checked, ...timer() });
    });
    // Le texte « Activée » n'est affiché que dans l'en-tête de page ; dans la liste, l'interrupteur vert suffit (libellé gardé pour les lecteurs d'écran).
    const switchBox = el("label", { className: "toggle" }, toggle, ...(compact ? [] : [el("span", { textContent: "Activée" })]));
    // Relance automatique (Fouilles, Piratage, Forages) : pas de minuteur, le bot repasse à la fin de chaque mission + le délai choisi.
    const timing = f.self_timed
      ? el("span", { className: "timing auto", title: "À la fin de chaque mission, plus le délai choisi dans sa page (vérification de secours toutes les 30 minutes).", textContent: "Relance automatique" })
      : el("span", { className: "timing" }, `${f.timer_label} `, min.node, " à ", max.node);
    return { switchBox, timing };
  }

  /** Case « Fonctionner hors planning » : la fonctionnalité ignore le planning général (pas ses horaires propres). */
  function offPlanning(f, suffix = "") {
    const box = el("input", { type: "checkbox", checked: f.ignore_planning, ariaLabel: `Fonctionner hors planning : ${f.label}${suffix}` });
    box.addEventListener("change", () => push(f.id, { ignore_planning: box.checked }));
    return el("label", {
      className: "off-planning",
      title: "Cochée : cette fonctionnalité continue de travailler en dehors des plages du planning général (la page du jeu reste alors ouverte). Ses horaires propres, s'il y en a, restent respectés.",
    }, box, el("span", { textContent: "Fonctionner hors planning" }));
  }

  function card(f, index, total, waiting) {
    const { switchBox, timing } = controls(f, "", true);
    const up = el("button", { type: "button", className: "secondary small icon ic ic-only ic-arrow-up", title: "Plus prioritaire", ariaLabel: `Monter ${f.label}`, disabled: index === 0 });
    const down = el("button", { type: "button", className: "secondary small icon ic ic-only ic-arrow-down", title: "Moins prioritaire", ariaLabel: `Descendre ${f.label}`, disabled: index === total - 1 });
    up.addEventListener("click", () => move(f.id, -1));
    down.addEventListener("click", () => move(f.id, 1));
    const tab = FEATURE_TAB[f.id];
    const name = tab ? el("a", { href: "#" + tab, className: "feature-name", textContent: f.label, title: f.description }) : el("strong", { className: "feature-name", textContent: f.label, title: f.description });
    const state = stateOf(f);
    const statusLine = el("p", { className: "status-line feature-status", textContent: statusText(f, waiting, true) });
    const li = el("li", { className: `feature state-${state}` + (f.enabled ? " enabled" : "") },
      el("span", { className: "rank", textContent: String(index + 1) }),
      el("div", { className: "feature-main" },
        el("div", { className: "feature-head" }, name, ...(state === "run" || state === "err" ? [el("span", { className: `pill ${state}`, textContent: STATE_LABEL[state] })] : [])),
        statusLine),
      el("div", { className: "feature-controls" }, switchBox, timing),
      el("div", { className: "feature-order" }, up, down));
    li.dataset.feature = f.id;
    return li;
  }

  /** En-tête de la page d'une fonctionnalité : même interrupteur et même minuteur que la liste. */
  function head(f, waiting) {
    const { switchBox, timing } = controls(f, " (page)");
    const state = stateOf(f);
    return el("div", { className: `fhead state-${state}` },
      el("div", { className: "fhead-row" }, switchBox, el("span", { className: `pill ${state}`, textContent: STATE_LABEL[state] })),
      ...(f.optimised ? [] : [el("div", { className: "fhead-row" }, offPlanning(f, " (page)"))]),
      el("div", { className: "fhead-row" }, timing),
      el("p", { className: "status-line fhead-status", textContent: statusText(f, waiting) }),
      el("span", { className: "fhead-msg", role: "status", ariaLive: "polite" }));
  }

  const editingIn = (node) => node && document.activeElement && node.contains(document.activeElement) && document.activeElement.tagName === "INPUT";

  function renderPilot(features) {
    const pilot = document.querySelector('[data-dot="optimisation"]');
    const active = features.filter(f => f.optimised && f.effective);
    const failed = active.filter(f => f.last_optimised && f.last_ok === false);
    if (pilot) {
      const state = failed.length ? "err" : active.length ? "on" : "off";
      pilot.className = "dot " + state;
      pilot.title = STATE_LABEL[state];
    }
    const notice = $("op-pass-error");
    if (notice) {
      const message = failed.map(f => `${f.label} · ${f.last_result}`).join(" — ");
      if (notice.textContent !== message) notice.textContent = message;
      notice.hidden = !message;
    }
  }

  function renderHeads(state, force) {
    renderPilot(state.features);
    for (const f of state.features) {
      const tab = FEATURE_TAB[f.id];
      const slot = document.querySelector(`[data-feature-head="${f.id}"]`);
      const dot = tab && document.querySelector(`[data-dot="${tab}"]`);
      if (dot) { dot.className = `dot ${stateOf(f)}`; dot.title = STATE_LABEL[stateOf(f)]; }
      if (!slot) continue;
      if (editingIn(slot) && !force) { slot.querySelector(".fhead-status").textContent = statusText(f, state.waiting); continue; }
      slot.replaceChildren(head(f, state.waiting));
    }
  }

  function render(state, force = false) {
    current = state;
    $("bot-line").replaceChildren(
      "Bot : ", el("strong", { textContent: state.bot_on ? "ON" : (state.stopping ? "OFF (passage en cours…)" : "OFF") }),
      state.waiting ? ` — en attente : ${state.waiting}` : "",
      state.persistent ? "" : " — aucun volume /data : les réglages seront perdus au redémarrage",
    );
    renderHeads(state, force);
    const shown = visibleFeatures(state);
    if (editingIn($("features")) && !force) { // pas de redessin pendant la saisie : on ne met à jour que les lignes d'état
      shown.forEach((f) => {
        const line = document.querySelector(`[data-feature="${f.id}"] .feature-status`);
        if (line) line.textContent = statusText(f, state.waiting, true);
      });
      return;
    }
    $("features").replaceChildren(...shown.map((f, i) => card(f, i, shown.length, state.waiting)));
  }

  async function refresh(force = false) {
    try { render(await (await fetch("/api/features")).json(), force); } catch { /* le bot redémarre : on réessaie */ }
  }
  document.addEventListener("optimisation-modifiee", () => refresh(true));
  refresh(true);
  setInterval(refresh, 2000);
})();
