"""Towns and borders for the maps, kept in the program so that the maps need no internet:
Natural Earth's populated places, country borders and state / province borders (public
domain, naturalearthdata.com), in `places.json` beside this file."""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

PATH = Path(__file__).with_name("places.json")


@lru_cache(maxsize=1)
def _data() -> dict:
    try:
        with open(PATH, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {"places": [], "borders": [], "states": []}


def places() -> list:
    """[name, lat, lon, rank, population], most important first (rank 0 = capitals and the largest cities)."""
    return _data()["places"]


def borders() -> list:
    """Country borders on land: each a flat list lon, lat, lon, lat, ..."""
    return _data()["borders"]


def states() -> list:
    """State and province borders, the same way."""
    return _data()["states"]


def rank_for(pixels_per_degree: float) -> int:
    """How minor a town may be and still be named, at a given zoom (-1: none at all)."""
    for limit, rank in ((3.0, -1), (6.0, 1), (12.0, 3), (30.0, 5), (70.0, 7)):
        if pixels_per_degree < limit:
            return rank
    return 10
