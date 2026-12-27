// Présentation du Journal. Les mesures d'un transport sont celles du passage, jamais les stocks actuels.
(() => {
  const { el } = window.ui;
  const number = new Intl.NumberFormat("fr-FR");
  const fmt = n => number.format(n).replaceAll("\u202f", "\u00a0");
  const readable = text => text.replace(/\b\d{4,15}(?= (?:Fer|Cristal|Éther|unités?\b))|(?<=disponible |manque |réserve locale )\d{4,15}\b/g, n => fmt(Number(n)));
  const sum = values => Object.values(values).reduce((total, n) => total + n, 0);
  const quantities = values => Object.entries(values).map(([name, n]) => fmt(n) + " " + name).join(", ");
  const span = (cls, text) => el("span", { className: cls, textContent: text });
  const short = text => text.length > 110 ? text.slice(0, 107).trimEnd() + "…" : text;
  const day = new Intl.DateTimeFormat("fr-FR", { dateStyle: "long", timeZone: "Europe/Paris" });
  const date = e => day.format(e.t * 1000);

  function transport(t) {
    const title = [t.target, t.purpose?.replace(/ niveau [0-9]+$/, "")].filter(Boolean).join(" · ");
    const required = t.need ? sum(t.need) : 0;
    const capacity = (t.donors || []).reduce((total, d) => total + d.capacity, 0);
    const gap = required - capacity;
    const totals = { required, capacity, gap };
    if (t.state === "sent") {
      const byFleet = t.method === "FLEET";
      const purpose = t.purpose ? " pour " + t.purpose : "";
      return { ...totals, title, tone: "ok", badge: byFleet ? "En route" : "Envoyé",
        text: "Transport lancé depuis " + t.origin + purpose + "." };
    }
    if (t.state === "uncertain") return { ...totals, title, tone: "warn", badge: "Départ incertain",
      text: "Débit non confirmé. Vérifier les missions avant un nouvel envoi." };
    if (t.state === "partial") return { ...totals, title, tone: "warn", badge: "Transport partiel",
      text: "Reste à livrer — " + quantities(t.remaining) };
    let text = t.reasons?.[0] || t.reason || "Aucun envoi possible.";
    if (t.slots > 0 && gap > 0) text = "Il manque " + fmt(gap) + " unités de soute pour cette livraison.";
    else if (text.startsWith("répartition incompatible")) text = "Les stocks et les soutes disponibles ne permettent pas de réunir la cargaison.";
    return { ...totals, title, tone: "warn", badge: "Transport bloqué", text: short(readable(text)) };
  }

  function describe(e, label) {
    if (e.transport) return transport(e.transport);
    const title = label || e.feature || "Général";
    const text = short(readable(e.msg));
    if (e.level === "error") return { title, text, tone: "err", badge: "Erreur" };
    if (e.kind === "failure") return { title, text, tone: "err", badge: "Échec" };
    if (e.level === "warn" || e.kind === "attention") return { title, text, tone: "warn", badge: "À vérifier" };
    if (e.kind === "launch") return { title, text, tone: "ok", badge: "Action" };
    return { title, text, tone: "info", badge: e.event ? "Info" : "Technique" };
  }

  function metrics(t, summary) {
    const list = el("dl", { className: "journal-stats" });
    function add(label, value, highlight = false) {
      list.append(el("div", {}, el("dt", { textContent: label }),
        el("dd", { className: highlight ? "shortage" : "", textContent: value })));
    }
    add("Volume à livrer", fmt(summary.required));
    add("Capacité des soutes", fmt(summary.capacity));
    if (summary.gap > 0) add("Capacité manquante", fmt(summary.gap), true);
    add("Missions libres", fmt(t.slots) + (t.maximum ? " sur " + fmt(t.maximum) : ""));
    return list;
  }

  function donors(t) {
    const list = el("ul", { className: "journal-donors" });
    function add(name, tone, state, reason) {
      const item = el("li", {}, el("strong", { textContent: name }), span("donor-state " + tone, state), reason);
      list.append(item);
    }
    for (const donor of t.donors || []) {
      const title = el("summary", { textContent: fmt(donor.capacity) + " unités de soute" });
      const stocks = el("details", { className: "donor-stocks" }, title,
        span("journal-cargo", "Disponible — " + (quantities(donor.available) || "0")),
        span("journal-cargo", "Réservé — " + (quantities(donor.reserved) || "0")));
      add(donor.name, "ok", "Disponible", stocks);
    }
    for (const [name, reason] of Object.entries(t.excluded || {})) {
      const unreadable = /introuvable|illisible/.test(reason);
      const state = unreadable ? "Lecture impossible" : /occupée|en cours/.test(reason) ? "Occupée" : "Indisponible";
      add(name, unreadable ? "err" : "", state, span("", readable(reason)));
    }
    return list;
  }

  function content(e, summary) {
    const box = el("div", { className: "journal-body" });
    const t = e.transport;
    if (t?.need) {
      box.append(metrics(t, summary), span("journal-cargo", "À livrer — " + quantities(t.need)));
      for (const reason of t.reasons || []) {
        if (reason.startsWith("soute totale ") || readable(reason) === summary.text) continue;
        box.append(span("journal-cargo", readable(reason)));
      }
    }
    if (t?.cargo) box.append(span("journal-cargo", "Cargaison — " + quantities(t.cargo)));
    if (t?.donors?.length || Object.keys(t?.excluded || {}).length) {
      box.append(el("h3", { textContent: "Planètes donneuses" }), donors(t));
    }
    const original = el("div", { className: "journal-original", textContent: e.msg });
    if (box.childElementCount) {
      box.append(el("details", { className: "journal-source" }, el("summary", { textContent: "Message complet" }), original));
    } else {
      box.append(span("journal-cargo", date(e) + " à " + e.ts), original);
    }
    return box;
  }

  function row(e, label) {
    const s = describe(e, label);
    const title = span("journal-name", s.title);
    const status = span("journal-badge", s.badge);
    const description = el("span", { className: "log-text" },
      el("span", { className: "journal-label" }, title, status), span("journal-preview", s.text));
    const time = el("time", { className: "ts", textContent: e.ts, title: date(e) });
    const toggle = el("span", { className: "journal-toggle" }, span("closed", "Voir les détails"), span("opened", "Masquer les détails"));
    const head = el("summary", {}, time, description, toggle);
    const details = el("details", { className: "journal-entry " + s.tone }, head, content(e, s));
    return el("div", { className: "log-line " + e.level }, details);
  }
  window.Journal = { row, date };
})();
