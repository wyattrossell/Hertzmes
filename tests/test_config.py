"""The data folder, and carrying it over from the program's old name (FieldDeck)."""

from hertzmes import config, secure


def test_old_data_folder_is_adopted_once_and_left_in_place(tmp_path, monkeypatch):
    monkeypatch.delenv("HERTZMES_HOME", raising=False)
    monkeypatch.setenv("APPDATA", str(tmp_path))
    old = tmp_path / "FieldDeck"
    (old / "winlink").mkdir(parents=True)
    (old / "settings.json").write_text('{"callsign": "N0ABC"}', encoding="utf-8")
    (old / "winlink" / "inbox.txt").write_text("mail", encoding="utf-8")

    home = config.data_dir()
    assert home == tmp_path / "Hertzmes"
    assert config.Settings().get("callsign") == "N0ABC"                 # the old settings came across
    assert (home / "winlink" / "inbox.txt").read_text(encoding="utf-8") == "mail"
    assert (old / "settings.json").exists()                              # copied, not moved

    # from then on the new folder is the only one used: later changes to the old one are ignored
    config.Settings().set("callsign", "K1ABC")
    (old / "settings.json").write_text('{"callsign": "W1AW"}', encoding="utf-8")
    assert config.data_dir() == home and config.Settings().get("callsign") == "K1ABC"


def test_fresh_install_and_test_folders_do_not_look_for_old_data(tmp_path, monkeypatch):
    monkeypatch.delenv("HERTZMES_HOME", raising=False)
    monkeypatch.setenv("APPDATA", str(tmp_path))
    assert config.data_dir() == tmp_path / "Hertzmes" and not (tmp_path / "FieldDeck").exists()
    assert list((tmp_path / "Hertzmes").iterdir()) == []
    # a scratch folder named by HERTZMES_HOME never pulls in the operator's real data
    (tmp_path / "FieldDeck2").mkdir()
    monkeypatch.setenv("APPDATA", str(tmp_path / "elsewhere"))
    (tmp_path / "elsewhere" / "FieldDeck").mkdir(parents=True)
    (tmp_path / "elsewhere" / "FieldDeck" / "settings.json").write_text('{"callsign": "N0ABC"}', encoding="utf-8")
    monkeypatch.setenv("HERTZMES_HOME", str(tmp_path / "scratch"))
    assert config.data_dir() == tmp_path / "scratch" and config.Settings().get("callsign") == ""


def test_renaming_the_program_did_not_change_any_key():
    """Keys, key numbers and fingerprints are derived with labels fixed under the old name.
    These values were produced before the rename; they must never change."""
    key = bytes(range(32))
    assert secure.key_id(key).hex() == KEY_ID and secure.fingerprint(key) == FINGERPRINT
    assert secure.derive_key("correct horse battery", "net one").hex() == DERIVED


KEY_ID = "8069"
FINGERPRINT = "BCDE4C9E"
DERIVED = "51a3242c2bf3eb745bea083a4bcc4af038ee4eaba329caadd3a1bbfb2f7fa0f4"
