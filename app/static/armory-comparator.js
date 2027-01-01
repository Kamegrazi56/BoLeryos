// L’essai, la référence et la réserve importée restent en mémoire.
import { bonusRows, collections, empty, format, origin, ranks, readSnapshot, simulate, slots, thresholds } from "./armory.js";
import { initLibrary } from "./armory-saved.js";

const { el } = window.ui;
const node = (name) => document.getElementById("armor-" + name);
const trial = node("trial");
const reference = node("reference");
const series = node("series");
const models = new Map();
let snapshot = null;
let parts = empty();
let saved = [];
let pinned = null;

function addModels(label, entries) {
  if (!entries.length) return;
  const group = el("optgroup", { label });
  for (const [id, name, outfit] of entries) {
    models.set(id, outfit);
    group.append(new Option(name, id));
  }
  trial.append(group);
  reference.append(group.cloneNode(true));
}

function buildModels() {
  models.clear();
  const custom = new Option("Essai personnalisé", "custom");
  custom.disabled = true;
  trial.replaceChildren(custom);
  reference.replaceChildren();
  addModels("Mes tenues enregistrées", saved);
  if (snapshot) {
    const plans = snapshot.plans.map((p, i) => ["plan" + i, p.name, p.parts]);
    addModels("En réserve", plans.filter(([, , outfit]) => !missing(outfit)));
    addModels("Pièces à viser", plans.filter(([, , outfit]) => missing(outfit)));
  }
  addModels("Combinaisons", [
    ["mixed", "4 Fournaise + 2 Prisme", [[2, 5], [3, 3], [2, 2], [2, 3], [3, 3], [2, 2]]],
    ["pairs", "2 Prisme + 2 Fournaise + 2 Veilleurs", [[3, 3], [3, 3], [2, 3], [4, 3], [4, 3], [2, 3]]],
    ["none", "Aucune pièce", empty()],
  ]);
  for (const rank of [3, 5]) {
    addModels("Collection complète · " + ranks[rank - 1], collections.map((set, i) =>
      ["set" + i + "-" + rank, set.name + " · " + ranks[rank - 1], slots.map(() => [i, rank])]));
  }
  if (pinned) addPinned();
}

function reset() {
  pinned = null;
  buildModels();
  trial.value = snapshot ? "plan" + Math.max(0, snapshot.plans.findIndex((p) => missing(p.parts))) : "mixed";
  reference.value = snapshot ? "plan0" : "set2-3";
  node("same").checked = false;
  node("adapt").hidden = !snapshot;
  node("message").textContent = "";
  series.value = "2";
  showCatalog();
  loadTrial();
}

function loadTrial() {
  parts = models.get(trial.value);
  node("name").value = trial.value.startsWith("saved:") ? trial.selectedOptions[0].textContent : "";
  render();
}

function updateSaved(entries, { trialId, referenceId } = {}) {
  const active = trial.value;
  const base = reference.value;
  saved = entries;
  buildModels();
  // Une suppression ne doit ni effacer les retouches ni déplacer la sélection vers une autre tenue.
  trial.value = trialId || (models.has(active) ? active : "custom");
  reference.value = referenceId || (models.has(base) ? base : "none");
  // Si « Actuel » est aussi l’essai affiché, ses pièces doivent suivre le nouveau relevé.
  if (referenceId && active === referenceId) parts = models.get(referenceId);
  render();
}

// Les remplacements sont immuables pour laisser intacts les modèles et la référence.
function customize(outfit) {
  parts = outfit;
  trial.value = "custom";
  render();
}

function addPinned() {
  if (!models.has("pinned")) reference.add(new Option("Essai mémorisé", "pinned"), 0);
  models.set("pinned", pinned);
}

function pinTrial() {
  pinned = parts;
  addPinned();
  reference.value = "pinned";
  showChanges();
}

function missing(outfit) {
  return outfit.filter(([id, rank], i) => id >= 0 && !snapshot.stock[id][i].includes(rank)).length;
}

function adapt() {
  customize(parts.map(([id], i) => {
    const owned = snapshot.stock[id]?.[i];
    return owned?.length ? [id, owned.reduce((a, b) => Math.max(a, b))] : [-1, 0];
  }));
  node("stock").textContent = "Meilleur rang disponible pour chaque pièce. Les emplacements sans exemplaire restent libres.";
}

async function importFile() {
  const file = node("file").files[0];
  if (!file) return;
  const message = node("message");
  node("file").value = "";
  try {
    if (file.size > 1024 * 1024) throw new Error("Fichier trop volumineux");
    snapshot = readSnapshot(await file.text());
  } catch {
    message.className = "ic ic-alert";
    message.textContent = "Import impossible. Choisissez le fichier Kael-Comparateur.html d’origine. Votre essai est conservé.";
    return;
  }
  reset();
  message.className = "ic ic-check";
  message.textContent = "Réserve et tenues importées pour cette page. Les objets portés sont inclus dans la réserve.";
}

function createSlot(name, index) {
  const collection = el("select", { ariaLabel: "Collection pour " + name });
  collection.add(new Option("Emplacement libre", -1));
  collections.forEach((set, i) => collection.add(new Option(set.name, i)));
  const rank = el("select", { ariaLabel: "Rareté pour " + name });
  const status = el("span");
  const effect = el("div", { className: "armor-effect" });
  node("slots").append(el("div", { className: "armor-slot" },
    el("div", { className: "armor-slot-title" }, el("strong", {}, name), status),
    el("div", { className: "armor-pickers" }, collection, rank), effect));

  collection.addEventListener("change", () => {
    const id = Number(collection.value);
    customize(parts.with(index, [id, id < 0 ? 0 : parts[index][1] || 3]));
  });
  rank.addEventListener("change", () => customize(parts.with(index, [parts[index][0], Number(rank.value)])));

  return (values) => {
    const [id, level] = parts[index];
    collection.value = id;
    rank.disabled = id < 0;
    status.className = "";
    status.textContent = "";
    if (id < 0) {
      rank.replaceChildren(new Option("Sans objet", 0));
      effect.textContent = "Aucun bonus individuel";
      return;
    }
    const owned = snapshot?.stock[id][index];
    rank.replaceChildren(...ranks.map((label, i) =>
      new Option((i + 1) + " · " + label + (level !== i + 1 && owned?.includes(i + 1) ? " (en réserve)" : ""), i + 1)));
    rank.value = level;
    if (owned) {
      const have = owned.includes(level);
      status.className = have ? "armor-gain" : "armor-missing";
      status.textContent = have ? "En réserve" : "À obtenir";
    }
    const { key, label } = collections[id].effects[index + 2];
    effect.replaceChildren(el("b", {}, format(key, values[key])), el("span", {}, label));
  };
}

function showGroup({ set, levels }, values) {
  const count = levels.length;
  const meter = el("span", { className: "armor-meter", ariaHidden: "true" },
    ...slots.map((_, i) => el("span", { className: i < count ? "filled" : "" })));
  const group = el("div", { className: "armor-group" },
    el("div", { className: "armor-group-title" }, el("strong", {}, set.name), meter,
      el("span", { className: "armor-total" }, count + "/6")));
  thresholds.forEach((n, i) => {
    const { key, label } = set.effects[i];
    const active = count >= n;
    group.append(el("div", { className: "armor-threshold" },
      el("span", {}, n + " pièces"), el("span", {}, label),
      active ? el("b", { className: "armor-gain" }, format(key, values[key])) : el("span", {}, "Inactif")));
  });
  return group;
}

function render() {
  const { values, groups } = simulate(parts);
  if (!node("save").disabled) node("save-message").textContent = "";
  node("advice").textContent = trial.value.startsWith("plan") ? snapshot.plans[Number(trial.value.slice(4))].hint : "";
  const count = parts.filter(([id]) => id >= 0).length;
  updateSlots.forEach((update) => update(values));
  node("clear").disabled = node("uniform").disabled = node("adapt").disabled = !count;
  node("count").textContent = count + " / 6 pièces";
  node("sets").replaceChildren(...groups.map((group) => showGroup(group, values)));
  if (!count) node("sets").append(el("p", { className: "hint" }, "Associez deux pièces de la même collection pour activer un palier."));
  const stock = node("stock");
  stock.textContent = "";
  stock.classList.remove("armor-missing");
  if (count && snapshot) {
    const n = missing(parts);
    stock.classList.toggle("armor-missing", n > 0);
    stock.textContent = n ? n + (n === 1 ? " pièce à obtenir." : " pièces à obtenir.") : "Toutes les pièces sont en réserve.";
  }
  showChanges(values);
}

function changeRow({ set, effect, i, amounts: [before, after] }) {
  const name = el("th", { scope: "row" }, effect.label, el("small", {}, set.short + " · " + origin(i)));
  const result = el("td", {}, format(effect.key, after));
  if (before !== after) {
    // Réduire davantage une durée ou un coût est aussi un gain.
    const better = Math.abs(after) > Math.abs(before);
    result.className = better ? "armor-gain" : "armor-loss";
    const state = !before ? "Ajout" : !after ? "Perte" : better ? "Renforcé" : "Réduit";
    result.append(el("small", {}, state));
  }
  return el("tr", {}, name, el("td", {}, format(effect.key, before)), result);
}

function showChanges(values = simulate(parts).values) {
  const base = models.get(reference.value);
  const old = simulate(base).values;
  node("baseline").replaceChildren(...base.map(([id, rank], i) => el("li", {},
    slots[i] + " · " + (id < 0 ? "Libre" : collections[id].name + " · " + ranks[rank - 1]))));
  const rows = bonusRows([old, values]);
  const changed = rows.filter((row) => !row.same).length;
  node("result").textContent = changed
    ? changed + (changed === 1 ? " effet modifié." : " effets modifiés.") + " Un tiret indique un effet absent."
    : "Les deux tenues donnent les mêmes bonus.";
  const priority = (row) => (row.same ? 2 : 0) + (row.i < 2 ? 0 : 1);
  const visible = rows.filter((row) => node("same").checked || !row.same);
  visible.sort((a, b) => priority(a) - priority(b));
  const table = node("delta");
  table.tBodies[0].replaceChildren(...visible.map(changeRow));
  table.hidden = !visible.length;
}

function showCatalog() {
  const id = Number(series.value);
  const set = collections[id];
  const table = node("ranks");
  node("note").textContent = set.note;
  table.replaceChildren();
  const header = ["Pièce ou palier", ...ranks];
  table.createTHead().append(el("tr", {}, ...header.map((name) => el("th", { scope: "col" }, name))));
  const body = table.createTBody();
  for (const i of [2, 3, 4, 5, 6, 7, 0, 1]) {
    const { key, label, values } = set.effects[i];
    const row = el("tr", { className: i < 2 ? "armor-tier" : "" },
      el("th", { scope: "row" }, origin(i), el("small", {}, label)));
    values.forEach((v, k) => {
      const owned = i >= 2 && snapshot?.stock[id][i - 2].includes(k + 1);
      const cell = el("td", {}, format(key, v));
      cell.dataset.rank = ranks[k];
      cell.dataset.level = "Rang " + (k + 1);
      if (owned) {
        cell.className = "armor-gain";
        cell.append(el("small", {}, "En réserve"));
      }
      row.append(cell);
    });
    body.append(row);
  }
}

const updateSlots = slots.map(createSlot);
node("legend").textContent = ranks.map((name, i) => (i + 1) + " · " + name).join("  /  ");
collections.forEach((set, i) => series.add(new Option(set.name, i)));
ranks.forEach((name, i) => node("uniform").add(new Option((i + 1) + " · " + name, i + 1)));
node("uniform").addEventListener("change", ({ target }) => {
  if (target.value) customize(parts.map(([id, level]) => [id, id < 0 ? level : Number(target.value)]));
  target.value = "";
});
trial.addEventListener("change", loadTrial);
reference.addEventListener("change", () => showChanges());
node("same").addEventListener("change", () => showChanges());
node("pin").addEventListener("click", pinTrial);
node("clear").addEventListener("click", () => {
  node("name").value = "";
  customize(empty());
});
node("adapt").addEventListener("click", adapt);
node("reset").addEventListener("click", reset);
node("import").addEventListener("click", () => node("file").click());
node("file").addEventListener("change", importFile);
series.addEventListener("change", showCatalog);
for (const button of document.querySelectorAll(".armor-jump")) {
  button.addEventListener("click", () => {
    const target = document.getElementById(button.dataset.target);
    target.focus({ preventScroll: true });
    target.scrollIntoView({ block: "start" });
  });
}
reset();
initLibrary({
  getTrial: () => parts,
  updateSaved,
  load(id) {
    trial.value = id;
    loadTrial();
    trial.focus({ preventScroll: true });
    node("title").scrollIntoView({ block: "start" });
  },
});
