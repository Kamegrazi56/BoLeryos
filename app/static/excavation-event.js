// Évènement de Fouilles (GRAZI-289) : bouton « Rechercher l'évènement » (manuel), évènement suivi (nom, ouverture, fin,
// objectifs) et réglages (prise en compte, Fouilles de 24 h la veille, marge avant la fin). Chaque réglage s'enregistre dès
// qu'on le change.
(() => {
  const $ = (id) => document.getElementById(id);
  const api = "/api/excavations/event";
  const DEFAULT_NAME = "Évènement Fouilles";
  const GOAL_NAMES = { duration_3h: "3 h", duration_6h: "6 h", duration_12h: "12 h", duration_24h: "24 h", mira: "avec Mira" };
  let saving = false;

  const say = (text, kind) => { $("dig-msg").textContent = text; $("dig-msg").className = "msg " + (kind || ""); };
  const when = (ts) => new Date(ts * 1000).toLocaleString("fr-FR", { weekday: "short", day: "numeric", month: "numeric", hour: "2-digit", minute: "2-digit", timeZone: "Europe/Paris" });

  // Le titre garde sa bulle d'aide (dernier enfant) : seul le texte du nom change.
  function showName(name) {
    const title = $("dig-title");
    if (title.firstChild && title.firstChild.nodeType === Node.TEXT_NODE) title.firstChild.textContent = `${name} `;
    $("tab-digevent").textContent = name;
  }

  function statusText(ev, enabled) {
    if (!ev || !ev.id) return "Aucun évènement suivi : cliquez sur « Rechercher l'évènement » quand un évènement de Fouilles est annoncé.";
    const now = Date.now() / 1000;
    const span = `ouverture ${when(ev.starts_at)}, fin ${when(ev.ends_at)}`;
    if (ev.ends_at && ev.ends_at <= now) return `Évènement terminé (${span}). Recherchez le suivant quand il sera annoncé.`;
    const off = enabled ? "" : " Pris en compte : non (les Fouilles partent comme réglées).";
    if (ev.starts_at && ev.starts_at > now) return `Évènement à venir : ${span}.${off}`;
    const goals = (ev.goals || []).map((g) => `${GOAL_NAMES[g.family] || g.family} : ${g.progress}/${g.goal}`).join(" · ");
    return `Évènement en cours : ${span}.${goals ? ` Fouilles réussies — ${goals}.` : ""}${off}`;
  }

  // ------------------------------------------------------------------ plan prévu (une ligne par Fouille)
  const DAY = 86400;
  const PHASE_NAMES = { veille: "veille", objectifs: "objectifs", heures: "heures", "réglages": "durée réglée" };
  const short = (ts) => new Date(ts * 1000).toLocaleString("fr-FR", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit", timeZone: "Europe/Paris" });
  const el = (tag, props) => Object.assign(document.createElement(tag), props || {});

  // Fenêtre affichée : de maintenant (ou de la veille, si l'ouverture est loin) jusqu'à la fin de l'évènement.
  function viewOf(plan, ev) {
    const from = Math.max(plan.now, (ev.starts_at || plan.now) - DAY - 3600);
    return { from, to: ev.ends_at, pct: (t) => Math.max(0, Math.min(100, ((t - from) / (ev.ends_at - from)) * 100)) };
  }

  function axis(view, ev) {
    const ticks = [];
    const first = new Date(view.from * 1000);
    first.setHours(24, 0, 0, 0); // minuit suivant (heure du navigateur)
    const opening = ev.starts_at > view.from ? view.pct(ev.starts_at) : null;
    for (let t = first.getTime() / 1000; t < view.to; t += DAY) {
      if (opening !== null && Math.abs(view.pct(t) - opening) < 6) continue; // « ouverture » prend la place du jour voisin
      const edge = view.pct(t) > 94 ? ";transform:translateX(-100%)" : ""; // au bord droit : le texte reste dans la frise
      ticks.push(el("span", { textContent: new Date(t * 1000).toLocaleDateString("fr-FR", { weekday: "short", day: "numeric" }), style: `left:${view.pct(t)}%${edge}` }));
    }
    if (ev.starts_at > view.from) ticks.push(el("span", { className: "open", textContent: "ouverture", style: `left:${view.pct(ev.starts_at)}%` }));
    $("dig-plan-axis").replaceChildren(...ticks);
  }

  let moving = false;
  function setAdding(active) {
    $("dig-add-tools").hidden = !active;
    $("dig-add").setAttribute("aria-expanded", String(active));
    $("dig-add").textContent = active ? "Annuler l’ajout" : "Ajouter une fouille";
  }
  $("dig-add").onclick = () => setAdding($("dig-add-tools").hidden);

  let current = null;
  let draft = null;
  let operations = [];
  let copiedLane = null;
  let selectedLane = 0;
  let generation = 0;
  let submitting = false;

  function editorControls() {
    $("dig-edit").hidden = !!draft || current?.plan?.source !== "strategy";
    for (const id of ["dig-edit-save", "dig-edit-cancel", "dig-edit-help", "dig-add", "dig-copy", "dig-paste"]) $(id).hidden = !draft;
    for (const id of ["dig-strategy", "dig-strategy-clear", "dig-sched-save", "dig-sched-compute"]) $(id).disabled = !!draft;
  }
  $("dig-edit").onclick = () => {
    generation++;
    draft = current;
    selectedLane = 0;
    operations = [];
    $("dig-move-msg").textContent = "";
    editorControls();
    renderPlan(draft.plan, draft.event, draft.arrival_at);
  };
  function closeEditor() {
    generation++;
    draft = null;
    copiedLane = null;
    operations = [];
    setAdding(false);
    render(current);
  }
  $("dig-edit-cancel").onclick = () => {
    if (submitting) return;
    closeEditor();
    $("dig-move-msg").textContent = "";
  };
  async function updateDraft(op) {
    if (!draft || submitting) return;
    submitting = true;
    $("dig-edit-save").disabled = true;
    $("dig-edit-cancel").disabled = true;
    const pending = op ? operations.concat(op) : operations;
    const {computed_at, revision} = draft.plan;
    try {
      const res = await fetch(api + "/strategy/draft", {method: "POST",
        headers: {"Content-Type": "application/json"}, body: JSON.stringify({event_id: draft.event.id,
          computed_at, revision, operations: pending, specific: $("dig-sched-on").checked, commit: !op})});
      const body = await res.json();
      if (!res.ok) throw new Error(Array.isArray(body.detail) ? body.detail.join(" · ") : "Modification refusée.");
      if (op) {
        operations = pending;
        draft = {...draft, plan: body.plan};
        setAdding(false);
        renderPlan(draft.plan, draft.event, draft.arrival_at);
        done("dig-move-msg", "Modification en attente d’enregistrement.");
      } else {
        current = body;
        schedDirty = false;
        closeEditor();
        done("dig-move-msg", body.message);
        done("dig-sched-msg", body.message);
        $("dig-sched-msg").scrollIntoView({block: "center"});
      }
    } catch (err) {
      $("dig-move-msg").textContent = err.message;
    } finally {
      submitting = false;
      $("dig-edit-save").disabled = false;
      $("dig-edit-cancel").disabled = false;
    }
  }
  $("dig-edit-save").onclick = () => updateDraft(null);
  function changeItem(action, key, start, hours) {
    return updateDraft({action, planet: key.planet, index: key.index, start, hours});
  }

  function enableAdd(track, items, view, ev, key, plan, arrival) {
    track.onclick = e => {
      if ($("dig-add-tools").hidden || moving || e.target !== track) return;
      const rect = track.getBoundingClientRect();
      const t = view.from + (e.clientX - rect.left) / rect.width * (view.to - view.from);
      const hours = Number($("dig-add-hours").value);
      const duration = hours * 3600 * (key.mira ? 1 - (plan.cut ?? 0.1) : 1);
      const prev = items.filter(it => it.end <= t).at(-1);
      const next = items.find(it => it.start > t);
      const earliest = Math.max(Math.ceil(plan.now + 121), prev ? Math.round(prev.end + plan.delay_s) : 0);
      const latest = next ? Math.round(next.start - duration - plan.delay_s) : view.to;
      let start = Math.max(earliest, Math.min(latest, Math.round(t / 900) * 900));
      if (t < ev.starts_at && hours === 24 && arrival) start = Math.round(arrival - duration);
      if (Math.abs(t - start) > 900) {
        $("dig-move-msg").textContent = "Choisissez un créneau assez long à l’heure voulue.";
        return;
      }
      changeItem("add", key, start, hours);
    };
  }
  function enableMove(block, it, items, track, view, key) {
    const msg = $("dig-move-msg");
    let origin = null;
    block.classList.add("movable");
    block.tabIndex = 0;
    block.setAttribute("role", "button");
    block.setAttribute("aria-label", block.title);
    function save(target, reorder) {
      return updateDraft({action: "move", planet: key.planet, index: key.index, start: it.start, target, reorder});
    }
    function destination(x) {
      const rect = track.getBoundingClientRect();
      const seconds = (view.to - view.from) / rect.width;
      const time = view.from + (x - rect.left) * seconds;
      const other = items.find(item => item !== it && time >= item.start && time < item.end);
      if (other) return { target: other.start, reorder: true };
      return { target: Math.round((it.start + (x - origin) * seconds) / 900) * 900, reorder: false };
    }
    block.onpointerdown = e => {
      if (submitting || moving || !$("dig-add-tools").hidden || e.button !== 0) return;
      origin = e.clientX;
      moving = true;
      block.setPointerCapture(e.pointerId);
    };
    block.onpointermove = e => {
      if (origin === null) return;
      const dest = destination(e.clientX);
      block.style.transform = `translateX(${e.clientX - origin}px)`;
      msg.textContent = (dest.reorder ? "Placer après la fouille du " : "Départ le ") + short(dest.target);
    };
    function reset() { origin = null; moving = false; block.style.transform = ""; msg.textContent = ""; }
    block.onpointercancel = reset;
    block.onpointerup = e => {
      if (origin === null) return;
      const rect = track.getBoundingClientRect();
      const valid = Math.abs(e.clientX - origin) >= 3 && e.clientX >= rect.left && e.clientX < rect.right
        && e.clientY >= rect.top && e.clientY <= rect.bottom;
      const dest = destination(e.clientX);
      reset();
      if (valid) save(dest.target, dest.reorder);
    };
    block.onkeydown = e => {
      if (moving || !["ArrowLeft", "ArrowRight"].includes(e.key)) return;
      e.preventDefault();
      const dir = e.key === "ArrowLeft" ? -1 : 1;
      const adjacent = items[items.indexOf(it) + dir];
      if (!e.shiftKey) save(it.start + dir * 900, false);
      else if (adjacent && dir > 0) save(adjacent.start, true);
      else if (adjacent) updateDraft({action: "move", planet: key.planet, index: key.index,
        start: adjacent.start, target: it.start, reorder: true});
    };
  }

  function futureItems() {
    return draft.plan.lanes[selectedLane].filter(it => !it.launched && it.start > draft.plan.now + 120);
  }

  function selectLane(index) {
    selectedLane = index;
    [...$("dig-plan-lanes").children].forEach((row, k) => {
      row.classList.toggle("selected", k === index);
      row.querySelector(".lane-select")?.setAttribute("aria-pressed", String(k === index));
    });
    $("dig-paste").disabled = !copiedLane || copiedLane.index === index;
  }

  $("dig-copy").onclick = () => {
    copiedLane = {index: selectedLane, items: futureItems().map(it => ({start: it.start, hours: it.hours}))};
    $("dig-paste").disabled = true;
    done("dig-move-msg", `Fouille ${selectedLane + 1} copiée. Sélectionnez une autre ligne puis cliquez sur Coller.`);
  };
  $("dig-paste").onclick = () => {
    const {plan, event: ev, arrival_at: arrival} = draft;
    const key = plan.keys[selectedLane];
    const future = futureItems();
    const changes = future.map(it => ({...key, action: "remove", start: it.start}));
    const share = key.mira ? 1 - (plan.cut ?? 0.1) : 1;
    let free = 0;
    for (const it of copiedLane.items) {
      const duration = it.hours * 3600 * share;
      const proposed = it.start < ev.starts_at && arrival ? Math.round(arrival - duration) : it.start;
      const start = Math.max(proposed, free);
      changes.push({...key, action: "add", start, hours: it.hours});
      free = Math.round(start + duration + plan.delay_s);
    }
    updateDraft(changes);
  };

  function lane(items, k, view, ev, plan, arrival) {
    const track = el("div", { className: "plan-track" });
    if (draft && plan.source === "strategy") enableAdd(track, items, view, ev, plan.keys[k], plan, arrival);
    for (const it of items.filter((x) => x.end > view.from)) {
      const left = view.pct(Math.max(it.start, view.from));
      const block = el("div", { className: `plan-block duration-${it.hours}`,
        style: `left:${left}%;width:${Math.max(0.3, view.pct(it.end) - left)}%`,
        textContent: `${it.hours} h`, title: `${it.hours} h${it.mira ? " avec Mira" : ""} — ${PHASE_NAMES[it.phase] || it.phase} — ${short(it.start)} → ${short(it.end)}` });
      block.dataset.start = it.start;
      if (draft && plan.source === "strategy" && !it.launched && it.start > plan.now && it.start >= ev.starts_at) {
        enableMove(block, it, items, track, view, plan.keys[k]);
      }
      if (draft && plan.source === "strategy" && !it.launched && it.start > plan.now + 120) {
        block.tabIndex = 0;
        const remove = e => {
          e.preventDefault();
          changeItem("remove", plan.keys[k], it.start);
        };
        block.oncontextmenu = remove;
        block.addEventListener("keydown", e => { if (e.key === "Delete") remove(e); });
      }
      track.append(block);
    }
    if (ev.starts_at > view.from) track.append(el("div", { className: "plan-line", style: `left:${view.pct(ev.starts_at)}%` }));
    const row = el("div", { className: "plan-lane" });
    row.setAttribute("role", "listitem");
    const label = el(draft ? "button" : "span", { textContent: `Fouille ${k + 1}${k === 0 && items.some((x) => x.mira) ? " · Mira" : ""}` });
    if (draft) {
      label.type = "button";
      label.className = "lane-select";
      row.onclick = () => selectLane(k);
    }
    row.append(label, track);
    return row;
  }

  // Une ligne par objectif : ses paliers (nombre de Fouilles), combien seront atteints, et quand le dernier le sera.
  function goalRow(g) {
    const tiers = g.tiers || [];
    const reached = tiers.filter((at) => at !== null);
    const last = reached.length ? Math.max(...reached) : null;
    const tr = el("tr");
    tr.append(el("td", { textContent: GOAL_NAMES[g.family] || g.family }),
      el("td", { textContent: (g.targets || [g.goal]).join(" · ") }),
      el("td", { textContent: `${reached.length}/${tiers.length || 1}` }),
      el("td", { textContent: g.reached ? short(g.reached) : (last ? `pas tous (dernier atteint ${short(last)})` : "aucun avant la fin") }));
    return tr;
  }

  function renderPlan(plan, ev, arrival) {
    if (moving) return;
    const empty = !plan || !ev || !ev.ends_at || !plan.lanes.length;
    $("dig-plan").hidden = empty;
    $("dig-plan-empty").textContent = empty ? "Pas de plan : aucun évènement suivi en cours ou à venir, ou évènement non pris en compte." : "";
    $("dig-add").disabled = plan?.source !== "strategy";
    if ($("dig-add").disabled) setAdding(false);
    if (empty) return;
    const view = viewOf(plan, ev);
    axis(view, ev);
    $("dig-plan-lanes").replaceChildren(...plan.lanes.map((items, k) => lane(items, k, view, ev, plan, arrival)));
    if (draft) selectLane(selectedLane);
    $("dig-plan-goals").replaceChildren(...(plan.goals.length ? plan.goals.map(goalRow)
      : [(() => { const tr = el("tr"); tr.append(el("td", { colSpan: 4, textContent: "Objectifs pas encore lus dans le jeu : pendant l'évènement, les durées tourneront (3, 6, 12, 24 h)." })); return tr; })()]));
    $("dig-plan-hours").textContent = `Heures de Fouilles réussies prévues pendant l'évènement : environ ${plan.hours} h.`;
  }

  // ------------------------------------------------------------------ planning de l'évènement (Fouilles seulement)
  const grid = window.weekGrid.create({ name: "Planning de l'évènement", onChange: () => { schedDirty = true; } });
  $("dig-sched-grid").append(grid.element);
  let schedDirty = false; // grille modifiée pas encore enregistrée : la relecture périodique ne l'écrase pas
  ["dig-sched-offmin", "dig-sched-offmax"].forEach((id) => $(id).addEventListener("input", () => { schedDirty = true; }));
  $("dig-sched-on").addEventListener("change", () => { schedDirty = true; $("dig-sched-details").hidden = !$("dig-sched-on").checked; });

  function renderSchedule(data) {
    if (schedDirty || !data.schedule) return;
    $("dig-sched-on").checked = !!data.schedule.enabled;
    $("dig-sched-details").hidden = !data.schedule.enabled && !Object.values(data.schedule.days || {}).some(day => day.length);
    $("dig-sched-offmin").value = data.schedule.offset_min;
    $("dig-sched-offmax").value = data.schedule.offset_max;
    grid.set(data.schedule.days, null);
  }

  function planSentence(plan) {
    if (!plan || !plan.lanes.length) return "aucun plan (pas d'évènement suivi ou évènement non pris en compte).";
    const tiers = plan.goals.reduce((n, g) => n + (g.tiers || []).filter((at) => at !== null).length, 0);
    const total = plan.goals.reduce((n, g) => n + (g.tiers || []).length, 0);
    return `environ ${plan.hours} h de Fouilles réussies` + (total ? `, ${tiers} paliers sur ${total}.` : ".");
  }

  // Appel au bot avec un message sous le bouton : renvoie la réponse (et redessine l'onglet), ou null en cas de refus.
  async function call(method, path, payload, msgId, busyText) {
    const msg = $(msgId);
    msg.textContent = busyText; msg.className = "msg";
    try {
      const res = await fetch(api + path, { method, headers: { "Content-Type": "application/json" }, body: payload ? JSON.stringify(payload) : undefined });
      const body = await res.json();
      if (!res.ok) throw new Error(Array.isArray(body.detail) ? body.detail.join(" · ") : "Refusé.");
      render(body);
      return body;
    } catch (err) {
      msg.textContent = err.message && err.message !== "Failed to fetch" ? err.message : "Le bot ne répond pas : rien n'est enregistré.";
      msg.className = "msg error";
      return null;
    }
  }
  const done = (msgId, text) => { $(msgId).textContent = text; $(msgId).className = "msg ok"; };

  // ------------------------------------------------------------------ 1. arrivée de la première vague
  let arrivalDirty = false;
  $("dig-arrival").addEventListener("input", () => { arrivalDirty = true; });
  $("dig-arrival").addEventListener("change", async () => {
    const body = await call("PUT", "", { arrival: $("dig-arrival").value || "" }, "dig-arrival-msg", "Enregistrement…");
    arrivalDirty = false;
    if (body) done("dig-arrival-msg", `Enregistré : arrivée ${body.arrival_at ? when(body.arrival_at) : "15 min après l'ouverture"}. Recalculez la stratégie pour en tenir compte.`);
  });
  function renderArrival(data) {
    if (arrivalDirty || document.activeElement === $("dig-arrival")) return;
    $("dig-arrival").value = data.arrival || "";
    if (!$("dig-arrival-msg").classList.contains("ok") && !$("dig-arrival-msg").classList.contains("error")) {
      $("dig-arrival-msg").textContent = data.arrival_at ? `Arrivée prévue : ${when(data.arrival_at)}.` : "";
    }
  }

  // ------------------------------------------------------------------ 2. stratégie : calcul et état
  $("dig-strategy").addEventListener("click", async () => {
    $("dig-strategy").disabled = true;
    const body = await call("POST", "/strategy", null, "dig-strategy-msg", "Calcul…");
    if (body) { done("dig-strategy-msg", `Stratégie calculée et enregistrée : ${planSentence(body.plan)}`); }
    $("dig-strategy").disabled = false;
  });
  $("dig-strategy-clear").addEventListener("click", async () => {
    const body = await call("DELETE", "/strategy", null, "dig-strategy-msg", "Effacement…");
    if (body) { done("dig-strategy-msg", body.message); }
  });

  function renderStrategyState(plan) {
    const state = $("dig-strategy-state");
    if (!plan) { state.textContent = ""; return; }
    if (plan.needs_recalculation) {
      state.textContent = "Cette stratégie contient des départs pendant le repos nocturne. Recalculez la stratégie, puis le planning de l’évènement pour actualiser les horaires.";
      return;
    }
    state.textContent = plan.source === "strategy"
      ? `Stratégie enregistrée (calculée le ${when(plan.computed_at)}${plan.edited ? ", modifiée par vous" : ""}) : le bot la suit — ${planSentence(plan)}`
      : `Aperçu (pas encore de stratégie enregistrée) : cliquez « Calculer la stratégie » pour que le bot la suive — ${planSentence(plan)}`;
  }

  // ------------------------------------------------------------------ 3. planning de l'évènement : calcul ou retouche
  $("dig-sched-compute").addEventListener("click", async () => {
    schedDirty = false;
    const body = await call("POST", "/schedule", null, "dig-sched-msg", "Calcul…");
    if (body) done("dig-sched-msg", "Planning calculé à partir des départs de la stratégie et enregistré (coché).");
  });
  $("dig-sched-save").addEventListener("click", async () => {
    const problems = grid.errors();
    if (problems.length) { $("dig-sched-save-msg").textContent = `À corriger : ${problems.join(" · ")}`; $("dig-sched-save-msg").className = "msg error"; return; }
    const schedule = { enabled: $("dig-sched-on").checked, days: grid.get(),
      offset_min: Number($("dig-sched-offmin").value) || 0, offset_max: Number($("dig-sched-offmax").value) || 0 };
    const body = await call("PUT", "", { schedule }, "dig-sched-save-msg", "Enregistrement…");
    if (body) { schedDirty = false; renderSchedule(body); done("dig-sched-save-msg", "Planning enregistré."); }
  });

  function render(data) {
    current = data;
    editorControls();
    if (draft) return;
    const ev = data.event;
    renderPlan(data.plan, ev, data.arrival_at);
    renderStrategyState(data.plan);
    renderArrival(data);
    renderSchedule(data);
    showName((ev && ev.title) || DEFAULT_NAME);
    $("dig-status").textContent = statusText(ev, data.enabled);
    $("dig-search-msg").textContent = ev && ev.search_note ? `Dernière recherche (${when(ev.searched_at)}) : ${ev.search_note}` : "";
    $("dig-search").disabled = !!data.searching;
    $("dig-search").textContent = data.searching ? "Recherche en cours…" : "Rechercher l'évènement";
    if (saving) return;
    $("dig-enabled").checked = !!data.enabled;
    $("dig-pre").checked = !!data.pre;
    if (document.activeElement !== $("dig-margin")) $("dig-margin").value = data.margin_min;
  }

  async function save(patch) {
    saving = true;
    say("Enregistrement…");
    try {
      const res = await fetch(api, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(patch) });
      const body = await res.json();
      if (!res.ok) throw new Error(Array.isArray(body.detail) ? body.detail.join(" · ") : "Refusé.");
      saving = false;
      render(body);
      say("Enregistré.", "ok");
    } catch (err) {
      saving = false;
      say(err.message && err.message !== "Failed to fetch" ? err.message : "Le bot ne répond pas : rien n'est enregistré.", "error");
    }
  }

  $("dig-enabled").addEventListener("change", () => save({ enabled: $("dig-enabled").checked }));
  $("dig-pre").addEventListener("change", () => save({ pre: $("dig-pre").checked }));
  $("dig-margin").addEventListener("change", () => {
    const n = Number($("dig-margin").value);
    if (!Number.isInteger(n) || n < 0 || n > 720) { say("Marge : un nombre entier de 0 à 720 minutes.", "error"); return; }
    save({ margin_min: n });
  });
  $("dig-search").addEventListener("click", async () => {
    $("dig-search").disabled = true;
    $("dig-search").textContent = "Recherche en cours…";
    try {
      render(await (await fetch(api + "/search", { method: "POST" })).json());
    } catch {
      $("dig-search-msg").textContent = "Le bot ne répond pas.";
      $("dig-search").disabled = false;
    }
  });

  async function refresh() {
    try {
      const version = generation;
      const data = await (await fetch(api)).json();
      if (version === generation) render(data);
    } catch { /* le bot redémarre : on réessaie */ }
  }
  refresh();
  setInterval(refresh, 5000);
})();
