"""Lecture du compteur sur la copie du jeu et refus explicites des valeurs incertaines."""

import pytest

from app.transporter import TRANSPORT_COUNT_JS
from tests.test_transport import MINE_CONCORDE, TESTO, _bot, _scan, _set, _transports


def test_transport_counter_shapes(game_client) -> None:
    page = _bot(game_client)._page
    examples = [
        ('<span><svg></svg>MISSIONS ACTIVES : 5 / 24</span>', [5, 24]),
        ('<div><span>Missions actives</span><strong>5</strong> / <span>24</span></div>', [5, 24]),
        ('<div>Missions actives : 0 / 24</div><div hidden>Missions actives : 8 / 12</div>', [0, 24]),
        ('<div>Missions actives : —</div><div>Fouilles 2 / 10</div>', None),
        ('<div>Missions actives : 3 / 24</div><div>Missions actives : 2 / 24</div>', None),
        ('<div>Missions actives : 25 / 24</div>', None),
        ('<div>Missions actives : 0 / 0</div>', None),
    ]
    for html, expected in examples:
        game_client.portal.call(page.set_content, html)
        assert game_client.portal.call(page.evaluate, TRANSPORT_COUNT_JS) == expected, html


# La copie réaffiche le formulaire à chaque saisie. Modifier seulement le rendu du compteur.
COUNTER_SCRIPT = """
const mode = 'MODE';
const observer = new MutationObserver(() => {
  const box = document.querySelector('.ops-count:not([data-tested])');
  if (!box) return;
  box.dataset.tested = 'yes';
  const label = box.firstElementChild;
  label.prepend(document.createElementNS('http://www.w3.org/2000/svg', 'svg'));
  const loaded = document.querySelector('[aria-label="Cargaison : Fer"]')?.value;
  if (mode === 'absent' || (mode === 'disappears' && loaded)) box.hidden = true;
  if (mode === 'late') {
    box.hidden = true;
    setTimeout(() => { box.hidden = false; }, 750);
  }
});
observer.observe(document, {subtree:true, childList:true});
"""


@pytest.mark.parametrize("mode", ["late", "absent", "disappears"])
def test_counter_before_planning_and_before_click(game_client, game, mode: str) -> None:
    _scan(game_client)
    bot = _bot(game_client)
    _set(game_client, method="FLEET", ships=[TESTO])
    assert game_client.put("/api/constructions", json={"planets": [], "queue": [MINE_CONCORDE]}).is_success
    game_client.portal.call(bot._page.add_init_script, COUNTER_SCRIPT.replace("MODE", mode))
    bot.slots.set_seen(1, 24)  # une valeur passée ne doit jamais autoriser le départ
    timer = {"enabled": True, "min_minutes": 1, "max_minutes": 2}
    assert game_client.put("/api/features/constructions", json=timer).is_success
    feature = bot.scheduler._features["constructions"]
    game_client.portal.call(bot.scheduler._run, feature)
    result = bot.scheduler._runtime["constructions"]
    if mode == "late":
        assert result.last_ok and len(_transports(game)) == 1, result.last_result
        assert bot.slots.seen()["max"] == 29
    else:
        assert not result.last_ok and not _transports(game), result.last_result
        assert "compteur de missions illisible" in result.last_result
        assert MINE_CONCORDE["planet"] in result.last_result
        assert not bot.transporter.bookings
