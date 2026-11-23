"""Nicknames for callsigns."""

import json

import pytest

from hertzmes.nicknames import NicknameError, Nicknames, base_call, looks_like_callsign


def test_base_call():
    assert base_call("k1abc") == "K1ABC"
    assert base_call("<K1ABC>") == "K1ABC"
    assert base_call("K1ABC/P") == "K1ABC"
    assert base_call("VE3/K1ABC") == "K1ABC"
    assert base_call("K1ABC/MM") == "K1ABC"
    assert base_call("") == ""


def test_looks_like_callsign():
    for call in ("K1ABC", "kn4vff", "G4AAA", "9A1A", "VE3/K1ABC", "K1ABC/P", "3DA0RU"):
        assert looks_like_callsign(call), call
    for name in ("Bob", "Big Mike", "Net control", "Dad", "Bob2", "W", "Ana 2"):
        assert not looks_like_callsign(name), name


def test_set_get_resolve_and_keep(tmp_path):
    path = tmp_path / "nicknames.json"
    n = Nicknames(path)
    calls = []
    n.listeners.append(lambda: calls.append(1))
    n.set("k1abc", "  Bob  ")
    n.set("G4AAA", "Big  Mike")
    assert n.get("K1ABC") == "Bob" and n.get("K1ABC/P") == "Bob" and n.get("<K1ABC>") == "Bob"
    assert n.get("W9XYZ") == ""
    assert n.named("K1ABC") == "K1ABC (Bob)" and n.named("W9XYZ") == "W9XYZ"
    assert n.tag("K1ABC") == "  [Bob]" and n.tag("W9XYZ") == ""
    assert n.resolve("bob") == "K1ABC" and n.resolve(" BIG mike ") == "G4AAA"
    assert n.resolve("W9XYZ") == "W9XYZ" and n.resolve("someone") == "someone"
    assert n.items() == [("G4AAA", "Big Mike"), ("K1ABC", "Bob")] and len(n) == 2
    assert len(calls) == 2
    assert json.loads(path.read_text(encoding="utf-8")) == {"G4AAA": "Big Mike", "K1ABC": "Bob"}

    again = Nicknames(path)                              # kept between runs
    assert again.get("K1ABC") == "Bob" and again.resolve("Bob") == "K1ABC"

    n.set("K1ABC", "Robert")                             # renamed: the old name is free again
    assert n.resolve("bob") == "bob" and n.resolve("robert") == "K1ABC"
    n.set("W9XYZ", "Bob")
    assert n.resolve("Bob") == "W9XYZ"
    n.set("K1ABC", "")                                   # an empty nickname removes it
    assert n.get("K1ABC") == "" and "K1ABC" not in json.loads(path.read_text(encoding="utf-8"))
    n.remove("NOBODY1")                                  # nothing to remove: no change, no error
    assert len(calls) == 5


def test_refusals(tmp_path):
    n = Nicknames(tmp_path / "n.json")
    n.set("K1ABC", "Bob")
    with pytest.raises(NicknameError, match="already the nickname of K1ABC"):
        n.set("G4AAA", "bob")
    with pytest.raises(NicknameError, match="looks like a callsign"):
        n.set("G4AAA", "W9XYZ")
    with pytest.raises(NicknameError, match="callsign the nickname is for"):
        n.set("", "Mike")
    with pytest.raises(NicknameError, match="callsign the nickname is for"):
        n.set("MIKE", "Mike")                            # no digit: not a callsign
    with pytest.raises(NicknameError, match="16 characters"):
        n.set("G4AAA", "x" * 17)
    with pytest.raises(NicknameError, match="cannot contain"):
        n.set("G4AAA", "Mike; Bob")
    n.set("K1ABC", "Bob")                                # the same again is not a clash
    assert n.items() == [("K1ABC", "Bob")]


def test_a_damaged_file_is_survived(tmp_path):
    path = tmp_path / "n.json"
    path.write_text("{not json", encoding="utf-8")
    assert len(Nicknames(path)) == 0
    path.write_text(json.dumps({"K1ABC": "Bob", "G4AAA": "bob", "": "x", "W9XYZ": ""}), encoding="utf-8")
    n = Nicknames(path)                                  # a second "bob" by hand: the first one wins
    assert n.items() == [("K1ABC", "Bob")]
