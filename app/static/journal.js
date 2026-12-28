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

  // Le journal conserve aussi les anciens avertissements, enregistrés uniquement en texte.
  function storage(message) {
    const match = /^Construction non lancée, aucun transport : (.+?) sur (.+?) — (.+)\.$/.exec(message);
    if (!match) return null;
    const limits = [];
    for (const part of match[3].split(" ; ")) {
      const row = /^(Fer|Cristal|Éther) : capacité ([\d ]+) pour un coût de ([\d ]+) \((.+) à améliorer\)$/.exec(part);
      if (!row) return null;
      const capacity = Number(row[2].replaceAll(" ", ""));
      const cost = Number(row[3].replaceAll(" ", ""));
      if (!Number.isSafeInteger(capacity) || !Number.isSafeInteger(cost) || capacity >= cost) return null;
      limits.push({ resource: row[1], capacity, cost, gap: cost - capacity, building: row[4] });
    }
    const gaps = limits.map(l => l.resource + " +" + fmt(l.gap)).join(" · ");
    return { title: match[2] + " · " + match[1], badge: "Stockage insuffisant", limits,
      text: "Capacité à ajouter — " + gaps, notes: ["Améliorer : " + limits.map(l => l.building).join(", ")] };
  }

  function alertSummary(e, title, badge, tone) {
    const limit = storage(e.msg);
    if (limit) return { ...limit, tone };
    const parts = e.msg.split(/\s*;\s+|\n+|(?<=[.!?])\s+(?=[A-ZÉÀ])/).map(s => s.trim()).filter(Boolean);
    const first = parts[0] || "Aucun détail communiqué.";
    const context = /^(.{1,90}?) (?:—|:) (.+)$/.exec(first);
    const reason = context ? context[2] : first;
    const notes = [reason, ...parts.slice(1)].map(readable);
    return { title: context ? context[1] : title, badge, tone, notes, text: short(notes[0]) };
  }

  // Un échec ou une intervention peut être enregistré au niveau « info » par le bot.
  function severity(e) {
    if (e.level === "error" || e.kind === "failure") return "error";
    if (e.level === "warn" || e.kind === "attention" ||
        ["blocked", "partial", "uncertain"].includes(e.transport?.state)) return "warn";
    return "info";
  }

  function describe(e, label) {
    if (e.transport) return transport(e.transport);
    const title = label || e.feature || "Général";
    const level = severity(e);
    if (level === "error") return alertSummary(e, title, e.kind === "failure" ? "Échec" : "Erreur", "err");
    if (level === "warn") return alertSummary(e, title, "À vérifier", "warn");
    const text = short(readable(e.msg));
    if (e.kind === "launch") return { title, text, tone: "ok", badge: "Action" };
    return { title, text, tone: "info", badge: e.event ? "Info" : "Technique" };
  }

  function storageTable(limits) {
    const table = el("table", { className: "journal-limits" });
    const head = el("tr");
    for (const textContent of ["Type", "Capacité", "Coût", "Manque"]) {
      head.append(el("th", { scope: "col", textContent }));
    }
    table.append(el("thead", {}, head));
    const body = el("tbody");
    for (const l of limits) {
      body.append(el("tr", {}, el("th", { scope: "row", textContent: l.resource }),
        ...[l.capacity, l.cost, l.gap].map(n => el("td", { textContent: fmt(n) }))));
    }
    table.append(body);
    return table;
  }

  function alertDetails(box, e, summary, label) {
    box.append(span("journal-cargo", [label || e.feature || "Général", date(e), e.ts].join(" · ")));
    if (summary.limits) box.append(storageTable(summary.limits));
    const list = el("ul", { className: "journal-notes" });
    for (const textContent of summary.notes) list.append(el("li", { textContent }));
    box.append(list);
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

  function content(e, summary, label) {
    const box = el("div", { className: "journal-body" });
    if (summary.notes) alertDetails(box, e, summary, label);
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
    const toggle = el("span", { className: "journal-toggle", title: "Afficher ou masquer les détails" });
    const head = el("summary", {}, time, description, toggle);
    const details = el("details", { className: "journal-entry " + s.tone }, head, content(e, s, label));
    return el("div", { className: "log-line " + severity(e) }, details);
  }
  window.Journal = { row, date, severity };
})();
