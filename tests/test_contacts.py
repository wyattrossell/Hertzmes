"""The address book (hertzmes/contacts.py) and the older Phones front in aprs_sms. Numbers and addresses are made up."""

import json

import pytest

from hertzmes import aprs_sms, config, contacts


def make(tmp_path, **kw):
    return contacts.Book(tmp_path / "contacts.json", **kw)


def test_a_new_book_has_the_starter_groups_and_is_written(tmp_path):
    b = make(tmp_path)
    assert b.groups() == ["FAMILY", "TAC GROUP", "EMERGENCY"] and len(b) == 0
    assert json.loads((tmp_path / "contacts.json").read_text())["groups"] == b.groups()


def test_what_is_kept_is_checked_and_tidied(tmp_path):
    b = make(tmp_path)
    c = b.add("  Dana   Smith ", callsign=" k1abc-9 ", phone="1 (606) 555-0123", email="dana@example.org")
    assert (c.name, c.callsign, c.phone) == ("Dana Smith", "K1ABC-9", "6065550123")
    for bad in (dict(name=""), dict(name="X", phone="12345"), dict(name="X", email="not an address"),
                dict(name="X", callsign="K1 ABC!"), dict(name="X", phone="abc")):
        with pytest.raises(contacts.ContactError):
            b.add(**bad)
    with pytest.raises(contacts.ContactError, match="already belongs to Dana Smith"):
        b.add("Other", phone="606-555-0123")
    assert len(b) == 1


def test_it_is_kept_between_runs_and_changes_and_removals_stick(tmp_path):
    b = make(tmp_path)
    c = b.add("Dana", phone="606-555-0123", groups=["FAMILY"])
    b.update(c.id, email="dana@example.org", notes="  neighbour ")
    again = make(tmp_path)
    got = again.get(c.id)
    assert (got.email, got.notes, got.groups, got.phone) == ("dana@example.org", "neighbour", ["FAMILY"], "6065550123")
    with pytest.raises(contacts.ContactError):
        again.update(c.id, email="nope")
    assert again.get(c.id).email == "dana@example.org"              # a refused change changes nothing
    again.remove(c.id)
    assert len(make(tmp_path)) == 0


def test_the_list_is_in_name_order_and_found_by_name_number_and_search(tmp_path):
    b = make(tmp_path)
    z = b.add("zed", phone="606-555-0199")
    a = b.add("Ann", callsign="W1AW", email="ann@example.org", groups=["TAC GROUP"])
    assert [c.name for c in b.all()] == ["Ann", "zed"]
    assert b.find("ANN").id == a.id and b.find("an") is None
    assert b.by_phone("6065550199").id == z.id and b.by_phone("") is None
    assert [c.name for c in b.search("w1aw")] == ["Ann"]
    assert [c.name for c in b.search("555 0199")] == ["zed"]
    assert [c.name for c in b.search("tac group")] == ["Ann"]
    assert [c.name for c in b.search("example")] == ["Ann"] and len(b.search("")) == 2


def test_groups_can_be_made_renamed_and_deleted_and_the_people_follow(tmp_path):
    b = make(tmp_path)
    dana = b.add("Dana", groups=["family"])
    lee = b.add("Lee", groups=["FAMILY", "Bridge Club"])         # an unknown group is made
    assert "BRIDGE CLUB" in b.groups() and [c.name for c in b.members("family")] == ["Dana", "Lee"]
    assert b.add_group("  empty  one ") == "EMPTY ONE" and "EMPTY ONE" in make(tmp_path).groups()   # an empty group lives
    with pytest.raises(contacts.ContactError):
        b.add_group("family")
    with pytest.raises(contacts.ContactError):
        b.add_group("x" * 21)
    with pytest.raises(contacts.ContactError):
        b.add_group("  ")
    b.rename_group("FAMILY", "Kin")
    assert b.get(dana.id).groups == ["KIN"] and "FAMILY" not in b.groups() and b.groups()[0] == "KIN"
    with pytest.raises(contacts.ContactError):
        b.rename_group("KIN", "TAC GROUP")
    b.remove_group("KIN")
    assert b.get(dana.id).groups == [] and b.get(lee.id).groups == ["BRIDGE CLUB"] and len(b) == 2
    assert "KIN" not in make(tmp_path).groups()


def test_listeners_hear_every_change(tmp_path):
    b = make(tmp_path)
    heard = []
    b.listeners.append(lambda: heard.append(1))
    c = b.add("Dana")
    b.update(c.id, notes="x")
    b.add_group("NEW")
    b.remove(c.id)
    assert len(heard) == 4


def test_the_names_kept_for_numbers_before_become_contacts_once(tmp_path):
    legacy = {"6065550123": "Dana", "123": "bad number", "6065550124": "Lee"}
    b = make(tmp_path, legacy=legacy)
    assert sorted((c.name, c.phone) for c in b.all()) == [("Dana", "6065550123"), ("Lee", "6065550124")]
    b.remove(b.find("Lee").id)
    assert [c.name for c in make(tmp_path, legacy=legacy).all()] == ["Dana"]     # the book exists now: not again


def test_a_book_is_shared_by_folder_and_reads_the_old_setting_there(tmp_path):
    one, two = tmp_path / "one", tmp_path / "two"
    one.mkdir(), two.mkdir()
    (one / "settings.json").write_text(json.dumps({"aprs_phones": {"6065550123": "Dana"}}), encoding="utf-8")
    a = contacts.shared(one)
    assert contacts.shared(one) is a and contacts.shared(two) is not a
    assert [c.name for c in a.all()] == ["Dana"] and len(contacts.shared(two)) == 0
    assert contacts.for_settings(config.Settings(one / "settings.json")) is a


def test_a_damaged_or_hand_edited_file_does_not_stop_the_book(tmp_path):
    p = tmp_path / "contacts.json"
    p.write_text(json.dumps({"groups": ["FAMILY", 5], "contacts": [
        {"id": "a1", "name": "Dana", "phone": "6065550123", "groups": ["FAMILY", "NEW ONE"]},
        {"id": "a2", "name": ""}, {"name": "no id"}, "junk"]}), encoding="utf-8")
    b = contacts.Book(p)
    assert [c.name for c in b.all()] == ["Dana"] and "NEW ONE" in b.groups()
    p.write_text("{ not json", encoding="utf-8")
    assert len(contacts.Book(p)) == 0


class Store(dict):
    def set(self, k, v):
        self[k] = v


def test_phones_is_a_front_for_the_book(tmp_path):
    st = config.Settings(tmp_path / "settings.json")
    book = contacts.for_settings(st)
    book.add("Dana", phone="606-555-0123", email="dana@example.org", groups=["FAMILY"])
    ph = aprs_sms.Phones(st)
    assert ph.all() == {"6065550123": "Dana"} and ph.name("6065550123") == "Dana"
    assert ph.named("6065550123") == "Dana (606-555-0123)" and ph.find("DANA") == "6065550123"
    ph.keep("6065550123", "Dana S")                              # renames the contact, nothing else lost
    assert book.by_phone("6065550123").email == "dana@example.org" and book.by_phone("6065550123").name == "Dana S"
    ph.keep("6065550123", "")                                    # other details: the contact stays, number gone
    assert len(book) == 1 and book.all()[0].phone == "" and ph.all() == {}
    with pytest.raises(ValueError, match="no telephone number"):
        ph.find("Dana S")
    ph.keep("6065550199", "Lee")                                 # a new name makes a new contact
    ph.keep("6065550199", "")                                    # only a name and number: removed
    assert book.find("Lee") is None
    book.add("Max")
    ph.keep("6065550177", "max")                                 # a contact of that name without a number gets it
    assert book.find("Max").phone == "6065550177" and len(book) == 2


def test_the_plain_settings_dict_still_works_and_touches_no_folder(tmp_path, monkeypatch):
    monkeypatch.setenv("HERTZMES_HOME", str(tmp_path / "never"))
    st = Store(aprs_phones={"6065550123": "Dana"})
    ph = aprs_sms.Phones(st)
    assert ph.all() == {"6065550123": "Dana"}
    ph.keep("6065550124", "Lee")
    assert aprs_sms.Phones(st).name("6065550124") in ("Lee", "")      # a plain dict cannot hold the book: ph does
    assert ph.name("6065550124") == "Lee" and not (tmp_path / "never").exists()
