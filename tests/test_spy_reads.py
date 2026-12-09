"""Lecture des montants d'un rapport de drone (partagée par le sondage des Errants)."""

import pytest

from app.spy import read_amount


@pytest.mark.parametrize("raw,value", [("2 147 794", 2147794.0), ("3,4 M", 3.4e6), ("?", None), (None, None)])
def test_report_amounts_are_read_like_the_rest_of_the_game(raw, value):
    assert read_amount(raw) == value
