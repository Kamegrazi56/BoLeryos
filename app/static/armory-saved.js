// Seuls le nom et les six emplacements sont conservés. Les bonus suivent toujours le barème du bot.
import { bonusRows, format, origin, simulate, validOutfit } from "./armory.js";

const { el } = window.ui;
const node = (name) => document.getElementById("armor-" + name);
const idFor = (name) => "saved:" + name.trim().normalize().toLocaleLowerCase("fr");
const field = node("name");
const feedback = node("save-message");
const status = node("manage-message");
const skipped = new Set();
let outfits = [];
let storageKey;
let stored;

function readOutfits(raw) {
  const items = raw === null ? [] : JSON.parse(raw);
  const ids = new Set();
  if (!Array.isArray(items)) throw new Error("Liste de tenues invalide");
  return items.map(({ name, parts }) => {
    if (typeof name !== "string" || !name.trim() || name.length > field.maxLength
        || ids.has(idFor(name)) || !validOutfit(parts)) throw new Error("Tenue invalide");
    ids.add(idFor(name));
    return { name, parts };
  });
}

function message(target, text, error = false) {
  target.className = error ? "ic ic-alert" : "ic ic-check";
  target.textContent = text;
}

function store(items, target) {
  try {
    // Ne jamais écraser une sauvegarde plus récente réalisée dans un autre onglet.
    if (localStorage.getItem(storageKey) !== stored) {
      message(target, "Vos tenues ont changé dans un autre onglet. Rechargez la page avant de continuer.", true);
      return false;
    }
    const raw = JSON.stringify(items);
    localStorage.setItem(storageKey, raw);
    stored = raw;
    outfits = items;
    return true;
  } catch {
    message(target, "Modification impossible. Vérifiez l’espace libre et les autorisations de ce navigateur.", true);
    return false;
  }
}

function restore(refresh) {
  const instance = window.Instance.current();
  // Sans choix explicite, l’instance par défaut arrive avec la première actualisation du bandeau.
  if (!instance && !window.Instance.summary()) return;
  const key = "boleryos.armurerie.v1." + (instance || "hors-instance");
  if (storageKey === key) return;
  storageKey = key;
  skipped.clear();
  outfits = [];
  node("save").disabled = true;
  try {
    stored = localStorage.getItem(key);
    outfits = readOutfits(stored);
    node("save").disabled = false;
  } catch {
    message(feedback, "Tenues locales illisibles. L’enregistrement est désactivé pour protéger vos données.", true);
  }
  refresh();
}

function save(parts, refresh) {
  if (node("save").disabled) return;
  const name = field.value.trim();
  if (!name) {
    message(feedback, "Donnez un nom à cette tenue.", true);
    field.focus();
    return;
  }
  if (!parts.some(([id]) => id >= 0)) {
    message(feedback, "Ajoutez au moins une pièce avant d’enregistrer.", true);
    return;
  }
  const id = idFor(name);
  const index = outfits.findIndex((item) => idFor(item.name) === id);
  if (index >= 0 && !window.confirm("Remplacer la tenue « " + outfits[index].name + " » par cet essai ?")) return;
  const next = outfits.slice();
  next[index < 0 ? next.length : index] = { name, parts };
  if (!store(next, feedback)) return;
  skipped.delete(id);
  refresh(id);
  field.value = name;
  message(feedback, "Tenue « " + name + " » enregistrée dans ce navigateur.");
}

function compareRow({ effect, set, i, amounts, same }, selected) {
  const label = el("th", { scope: "row" }, effect.label, el("small", {}, set.short + " · " + origin(i)));
  // Les réductions de durée ou de coût sont d’autant plus utiles que leur valeur absolue est grande.
  const best = Math.max(...amounts.map(Math.abs));
  const cells = amounts.map((value, index) => {
    const cell = el("td", {}, format(effect.key, value));
    cell.dataset.name = selected[index].name;
    if (!same && Math.abs(value) === best) {
      cell.className = "armor-gain";
      cell.append(el("small", {}, "Meilleur"));
    }
    return cell;
  });
  return el("tr", {}, label, ...cells);
}

function compare() {
  const selected = outfits.filter(({ name }) => !skipped.has(idFor(name)));
  const info = node("comparison-info");
  const table = node("comparison");
  const wrap = node("comparison-wrap");
  const count = selected.length;
  node("compare-options").hidden = outfits.length < 2;
  node("toggle-all").textContent = count === outfits.length ? "Tout décocher" : "Tout cocher";
  table.replaceChildren();
  wrap.hidden = true;
  if (outfits.length < 2) {
    info.textContent = outfits.length ? "Enregistrez une deuxième tenue pour comparer les bonus."
      : "Donnez un nom à votre essai et enregistrez-le pour le retrouver ici.";
    return;
  }
  if (count < 2) {
    info.textContent = "Cochez au moins deux tenues pour comparer leurs bonus.";
    return;
  }
  const columns = selected.map(({ parts }) => simulate(parts).values);
  const rows = bonusRows(columns).filter((row) => !row.same || !node("differences").checked);
  if (!rows.length) {
    info.textContent = "Les tenues sélectionnées donnent les mêmes bonus.";
    return;
  }
  rows.sort((a, b) => Number(a.i >= 2) - Number(b.i >= 2));
  info.textContent = count + " tenues comparées. Un tiret indique un effet absent.";
  table.createTHead().append(el("tr", {}, el("th", { scope: "col" }, "Bonus"),
    ...selected.map(({ name }) => el("th", { scope: "col" }, name))));
  table.createTBody().append(...rows.map((row) => compareRow(row, selected)));
  wrap.hidden = false;
}

function toggleAll() {
  const clear = skipped.size === 0;
  skipped.clear();
  if (clear) outfits.forEach(({ name }) => skipped.add(idFor(name)));
  for (const box of node("saved").querySelectorAll("input")) box.checked = !clear;
  compare();
}

function savedRow({ name, parts }, load, remove) {
  const id = idFor(name);
  const checkbox = el("input", { type: "checkbox", checked: !skipped.has(id), ariaLabel: "Comparer " + name });
  checkbox.addEventListener("change", () => {
    if (checkbox.checked) skipped.delete(id);
    else skipped.add(id);
    compare();
  });
  const groups = simulate(parts).groups.map(({ set, levels }) => levels.length + " " + set.short);
  const label = el("label", { className: "switch" }, checkbox, el("strong", {}, name));
  const open = el("button", { type: "button", className: "secondary small", ariaLabel: "Charger " + name }, "Charger");
  const del = el("button", { type: "button", className: "small armor-delete", ariaLabel: "Supprimer " + name }, "Supprimer");
  open.addEventListener("click", () => load(id));
  del.addEventListener("click", () => remove(name));
  return el("li", {}, label, el("span", {}, groups.join(" · ")), el("div", { className: "armor-actions" }, open, del));
}

export function initLibrary({ getTrial, updateSaved, load }) {
  function refresh(id) {
    updateSaved(outfits.map(({ name, parts }) => [idFor(name), name, parts]), id);
    node("saved-count").textContent = outfits.length;
    node("saved").replaceChildren(...outfits.map((item) => savedRow(item, load, remove)));
    status.textContent = "";
    compare();
  }

  function remove(name) {
    if (!window.confirm("Supprimer la tenue « " + name + " » de ce navigateur ?")) return;
    if (!store(outfits.filter((item) => item.name !== name), status)) return;
    skipped.delete(idFor(name));
    refresh();
    message(status, "Tenue « " + name + " » supprimée.");
    node("saved-title").focus();
  }

  field.addEventListener("input", () => {
    if (!node("save").disabled) feedback.textContent = "";
  });
  node("save-form").addEventListener("submit", (event) => {
    event.preventDefault();
    save(getTrial(), refresh);
  });
  node("differences").addEventListener("change", compare);
  node("toggle-all").addEventListener("click", toggleAll);
  window.addEventListener("boleryos:instances", () => restore(refresh));
  restore(refresh);
}
