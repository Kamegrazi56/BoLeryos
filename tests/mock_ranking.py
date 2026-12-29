"""Classement du faux jeu, avec une page initiale qui dépend du rang du compte."""

RANKING = """
<template id="ranking">
  <div class="ranking-players">
    <div class="ranking-toolbar">
      <button role="tab" aria-selected="true">Joueurs</button>
      <button role="tab" aria-selected="true" id="category">Général</button>
    </div>
    <table>
      <thead><tr><th>Rang</th><th>Pseudo</th><th>Puissance</th><th>Variation</th></tr></thead>
      <tbody><tr><td class="ranking-rank"></td><td>Joueur</td><td class="power"></td><td>123</td></tr></tbody>
    </table>
    <nav aria-label="Pagination du classement">
      <button aria-label="Page 1">1</button><button aria-label="Page 2">2</button>
    </nav>
  </div>
</template>
<script>
function renderRanking(account) {
  const main = document.querySelector('main');
  main.replaceChildren(document.getElementById('ranking').content.cloneNode(true));
  const [first, second] = main.querySelectorAll('nav button');
  const rank = main.querySelector('.ranking-rank');
  main.querySelector('#category').textContent = account.category || 'Général';
  function show(onFirst) {
    (onFirst ? first : second).setAttribute('aria-current', 'page');
    (onFirst ? second : first).removeAttribute('aria-current');
    rank.dataset.rank = onFirst ? account.first_rank ?? 1 : 51;
    rank.textContent = '#' + rank.dataset.rank;
    const points = onFirst ? account.leader_points : 3000000;
    main.querySelector('.power').textContent = points?.toLocaleString('fr-FR') ?? '—';
  }
  first.onclick = () => show(true);
  second.onclick = () => show(false);
  show(account.rank <= 50);
}
</script>
"""
