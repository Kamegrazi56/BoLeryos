// Navigation commune aux menus latéraux de Réglages et d’Outils.
(() => {
  const menu = document.querySelector(".side-nav[role=tablist]");
  const shownTabs = () => [...menu.querySelectorAll("[role=tab][data-tab]")];
  const tabs = shownTabs();

  function selectTab(selected) {
    for (const tab of tabs) {
      const active = tab === selected;
      tab.setAttribute("aria-selected", String(active));
      tab.tabIndex = active ? 0 : -1;
      document.getElementById(tab.getAttribute("aria-controls")).hidden = !active;
    }
    selected.dispatchEvent(new Event("outil-selectionne", { bubbles: true }));
    const hash = "#" + selected.dataset.tab;
    if (location.hash !== hash) history.replaceState(null, "", hash);
  }

  for (const tab of tabs) {
    tab.addEventListener("click", () => selectTab(tab));
    tab.addEventListener("keydown", (event) => {
      if (event.altKey || (menu.dataset.order === "outils" && event.ctrlKey)) return; // Réglages utilise Alt + flèche pour réordonner les entrées.
      const offset = { ArrowDown: 1, ArrowRight: 1, ArrowUp: -1, ArrowLeft: -1 }[event.key];
      if (!offset) return;
      const order = shownTabs();
      const next = order[(order.indexOf(tab) + offset + order.length) % order.length];
      event.preventDefault();
      selectTab(next);
      next.focus();
    });
  }

  const tabFromHash = () => tabs.find((tab) => "#" + tab.dataset.tab === location.hash);
  window.addEventListener("hashchange", () => {
    const tab = tabFromHash();
    if (tab) selectTab(tab);
  });
  selectTab(tabFromHash() ?? tabs[0]);
})();
