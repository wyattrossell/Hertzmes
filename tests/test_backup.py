"""Backup and restore: scratch data folders, and a pretend Windows login in place of the real
protection of secrets.json (so that "another computer" really cannot read the old file)."""

import hashlib
import json
import os
import platform
import zipfile

import pytest

from hertzmes import backup, config, secretstore
from hertzmes.logbook import Logbook, Qso
from hertzmes.secretstore import SecretStore

PASS = "correct horse battery"
MADE = 1_796_774_400                                     # 9 December 2026, 00:00 UTC


@pytest.fixture
def login(monkeypatch):
    """Windows' protection, pretended: what one login locks, another cannot open."""
    who = {"name": "old-laptop"}

    def protect(data: bytes) -> bytes:
        return who["name"].encode() + b"|" + data[::-1]

    def unprotect(data: bytes) -> bytes:
        name, _, rest = data.partition(b"|")
        if name != who["name"].encode():
            raise OSError("not this login's")
        return rest[::-1]

    monkeypatch.setattr(secretstore, "_protect", protect)
    monkeypatch.setattr(secretstore, "_unprotect", unprotect)
    monkeypatch.setattr(platform, "node", lambda: who["name"])
    return who


def fill(home, contacts=3, radios=2):
    """A data folder as a station that has been in use leaves it."""
    home.mkdir(parents=True, exist_ok=True)
    config.save_json(home / "settings.json", {"callsign": "N0ABC", "grid": "FN31", "last_preset": "QMX",
                                              "rotor": {"type": "gs232", "port": "COM7", "baud": 9600},
                                              "time_source": "gps", "gps_port": "COM5"})
    config.save_json(home / "presets.json", [{"name": f"RADIO {n}", "model_id": "sim", "port": f"COM{n}"}
                                             for n in range(radios)])
    log = Logbook(home / "log.db")
    for n in range(contacts):
        log.save(Qso(f"K{n}ABC", 14_074_000, "FT8", ts=1_700_000_000 + n * 600))
    log.db.close()
    config.save_json(home / "keystore.json", {"v": 1, "salt": "c2FsdA==", "check": "x", "keys": {"NET": "y"}})
    config.save_json(home / "nicknames.json", {"K1ABC": "Joe", "W1AW": "Hiram"})
    for rel, text in (("winlink/inbox/ABC123.b2f", "mail"), ("winlink/sent/DEF456.b2f", "mail 2"),
                      ("direct/keys.json", '{"W1AW": {"key": "k"}}'), ("forms/My Forms/Check In.txt", "Form: a.html"),
                      ("js8_inbox.json", "{}"), ("commplan.json", "{}"), ("nets.json", "{}"),
                      ("sounds/dx.wav", "RIFF"), ("tle_amateur.txt", "ISS"),
                      # downloads, media and working files
                      ("sigid/index.json", "[1, 2, 3]"), ("terrain/N37W085.hgt", "x" * 5000),
                      ("streets/kentucky.bin", "y" * 3000), ("lotw_users.csv", "K1ABC,2026-01-01,00:00:00"),
                      ("recordings/pass.wav", "RIFFrecording"), ("pictures/fax.png", "PNG"), ("clips/clip.wav", "RIFF"),
                      ("settings.json.tmp", "half"), ("presets.json.corrupt", "broken")):
        path = home / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    store = SecretStore(home / "secrets.json")
    store.set("log.qrz.key", "QRZ-API-KEY-1234")
    store.set("gateway_mail_password", "app pässword")
    store.set("direct_private", "PRIVATEKEYB32")
    return home


def tree(home):
    """Every file under a folder with its bytes."""
    return {p.relative_to(home).as_posix(): p.read_bytes() for p in sorted(home.rglob("*")) if p.is_file()}


def rezip(src, dst, change=None, extra=None, manifest=None):
    """A copy of an archive with members changed (change(name, data) -> data or None to drop it),
    members added, or its manifest edited by manifest(dict)."""
    with zipfile.ZipFile(src) as a, zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED) as b:
        for name in a.namelist():
            data = a.read(name)
            if name == backup.MANIFEST and manifest is not None:
                m = json.loads(data)
                manifest(m)
                data = json.dumps(m).encode()
            elif change is not None:
                data = change(name, data)
            if data is not None:
                b.writestr(name, data)
        for name, data in (extra or {}).items():
            b.writestr(name, data)
    return dst


def test_round_trip_to_another_computer(tmp_path, login):
    old = fill(tmp_path / "old")
    seen = []
    made = backup.make(tmp_path / "usb" / "backup.zip", PASS, home=old, now=MADE,
                       progress=lambda n, total: seen.append((n, total)))
    assert made.path.is_file() and not list((tmp_path / "usb").glob("*.part")) and seen[-1][0] == seen[-1][1]
    with zipfile.ZipFile(made.path) as z:
        names = set(z.namelist())
    assert {"manifest.json", "secrets.locked", "data/log.db", "data/settings.json", "data/presets.json",
            "data/keystore.json", "data/nicknames.json", "data/winlink/inbox/ABC123.b2f", "data/direct/keys.json",
            "data/forms/My Forms/Check In.txt", "data/commplan.json", "data/sounds/dx.wav",
            "data/tle_amateur.txt"} <= names
    # downloads, recordings and pictures, half-written files and the Windows-locked secrets stay out
    assert not [n for n in names if n.split("/")[1:2] and n.split("/")[1] in (
        "sigid", "terrain", "streets", "lotw_users.csv", "recordings", "pictures", "clips", "secrets.json",
        "settings.json.tmp", "presets.json.corrupt")]
    raw = made.path.read_bytes()
    assert b"QRZ-API-KEY" not in raw and b"PRIVATEKEY" not in raw
    m = made.manifest
    assert (m["version"], m["counts"]["contacts"], m["counts"]["radios"], m["media"]) == (backup.__version__, 3, 2, False)
    assert m["counts"] == {"contacts": 3, "radios": 2, "nicknames": 2, "secure_keys": 1, "station_keys": 1,
                           "messages": 2, "forms": 1}
    assert m["secrets"]["included"] and m["secrets"]["names"] == ["direct_private", "gateway_mail_password", "log.qrz.key"]
    assert {e["name"] for e in m["left_out"]} == {"sigid", "terrain", "streets", "lotw_users.csv", "recordings",
                                                  "pictures", "clips"}
    assert "old-laptop" not in json.dumps(m)             # the computer's name is not in the file

    # ---- the other computer: another Windows login, a data folder of its own already in use ----
    login["name"] = "new-laptop"
    new = fill(tmp_path / "new", contacts=1, radios=1)
    (new / "sigid" / "index.json").write_text("this computer's own download")
    (new / "pictures" / "mine.png").write_text("this computer's own picture")
    before = tree(new)
    info = backup.inspect(made.path)
    assert info.has_secrets and not info.same_computer
    words = "\n".join(backup.contents(info))
    assert "on another computer" in words and "3 contacts in the log, 2 radios" in words
    assert "Passwords: 3, locked with the passphrase" in words and "QRZ.com Logbook: logbook api key" in words
    assert "Recordings and pictures are not in it" in words
    assert backup.replaced_words(new).startswith("1 contact in the log, 1 radio,")

    backup.restore(made.path, PASS, home=new)
    staged = backup.pending(new)
    assert staged["passwords"] and staged["other_computer"] and staged["manifest"]["counts"]["contacts"] == 3
    # nothing in use was touched: only the waiting folder is new
    assert {k: v for k, v in tree(new).items() if not k.startswith(backup.STAGING)} == before
    assert b"QRZ-API-KEY" not in b"".join(tree(new / backup.STAGING).values())      # never on disk unlocked

    done = backup.apply_pending(new, now=MADE + 3600)
    assert done.ok and done.other_computer and done.aside == new / "before-restore-20261209-010000"
    assert done.aside.is_dir() and done.made == MADE and "Restored from the backup of 09 Dec 2026" in done.text
    log = Logbook(new / "log.db")
    assert log.count() == 3 and [q.call for q in log.entries()] == ["K0ABC", "K1ABC", "K2ABC"]
    log.db.close()
    assert len(json.loads((new / "presets.json").read_text())) == 2
    store = SecretStore(new / "secrets.json")
    assert store.get("log.qrz.key") == "QRZ-API-KEY-1234" and store.get("gateway_mail_password") == "app pässword"
    assert store.get("direct_private") == "PRIVATEKEYB32"
    assert SecretStore(old / "secrets.json").get("log.qrz.key") == ""      # the old file is useless here, as ever
    assert (new / "winlink" / "inbox" / "ABC123.b2f").read_text() == "mail"
    # what was here is kept aside, whole
    kept = tree(done.aside)
    assert kept["settings.json"] == before["settings.json"] and kept["log.db"] == before["log.db"]
    assert kept["secrets.json"] == before["secrets.json"] and "winlink/inbox/ABC123.b2f" in kept
    # downloads stay where they are, and so do recordings and pictures (the backup holds none)
    assert (new / "sigid" / "index.json").read_text() == "this computer's own download"
    assert (new / "pictures" / "mine.png").is_file() and (new / "terrain" / "N37W085.hgt").is_file()
    assert (new / "recordings" / "pass.wav").is_file() and "pictures/mine.png" not in kept
    # from another computer: nothing opens a serial port by its old number at the next start
    s = json.loads((new / "settings.json").read_text())
    assert (s["callsign"], s["last_preset"], s["rotor"]["type"], s["rotor"]["port"], s["time_source"], s["gps_port"]) \
        == ("N0ABC", "", "none", "COM7", "system", "COM5")
    assert len(done.notes) == 3 and "No radio is connected by itself" in done.text and "SETUP > ROTATOR" in done.text
    assert not (new / backup.STAGING).exists() and backup.pending(new) is None
    assert backup.last_restore(new)["aside"] == done.aside.name

    # a second start does nothing
    after = tree(new)
    assert backup.apply_pending(new) is None and tree(new) == after


def test_restored_on_the_same_computer_the_connections_are_left_alone(tmp_path, login):
    home = fill(tmp_path / "home")
    made = backup.make(tmp_path / "b.zip", PASS, home=home)
    assert backup.inspect(made.path).same_computer
    (home / "nicknames.json").write_text("{}")
    backup.restore(made.path, PASS, home=home)
    done = backup.apply_pending(home)
    s = json.loads((home / "settings.json").read_text())
    assert done.ok and not done.other_computer and done.notes == []
    assert (s["last_preset"], s["rotor"]["type"], s["time_source"]) == ("QMX", "gs232", "gps")
    assert json.loads((home / "nicknames.json").read_text()) == {"K1ABC": "Joe", "W1AW": "Hiram"}
    assert SecretStore(home / "secrets.json").get("log.qrz.key") == "QRZ-API-KEY-1234"


def test_a_wrong_passphrase_is_not_a_damaged_file(tmp_path, login):
    old, new = fill(tmp_path / "old"), fill(tmp_path / "new", contacts=1)
    made = backup.make(tmp_path / "b.zip", PASS, home=old)
    before = tree(new)
    with pytest.raises(backup.WrongPassphrase, match="not the passphrase"):
        backup.restore(made.path, "correct horse battery!", home=new)
    assert tree(new) == before and backup.pending(new) is None           # nothing staged, nothing touched
    with pytest.raises(backup.NeedPassphrase):
        backup.restore(made.path, "", home=new)
    # the locked passwords changed after the backup was made: damaged, whatever the passphrase
    def flip(name, data):
        if name == backup.LOCKED:
            d = json.loads(data)
            d["data"] = d["data"][:-6] + ("AAAA" if d["data"][-6:-2] != "AAAA" else "BBBB") + d["data"][-2:]
            return json.dumps(d).encode()
        return data
    bad = rezip(made.path, tmp_path / "flipped.zip", flip)
    with pytest.raises(backup.Damaged, match="changed since it was made"):
        backup.restore(bad, PASS, home=new)
    assert tree(new) == before
    # ... and the two are told apart by the locked passwords themselves, too
    blob = backup.lock({"a": "b"}, PASS)
    assert backup.unlock(blob, PASS) == {"a": "b"}
    with pytest.raises(backup.WrongPassphrase):
        backup.unlock(blob, PASS.upper())
    with pytest.raises(backup.Damaged, match="passphrase is right"):
        backup.unlock(flip(backup.LOCKED, blob), PASS)
    with pytest.raises(backup.Damaged):
        backup.unlock(b"not json at all", PASS)
    assert PASS.encode() not in blob and b'"a"' not in blob


def test_without_a_passphrase_the_passwords_are_left_out_and_named(tmp_path, login):
    old = fill(tmp_path / "old")
    made = backup.make(tmp_path / "b.zip", "", home=old)
    with zipfile.ZipFile(made.path) as z:
        assert backup.LOCKED not in z.namelist()
    info = backup.inspect(made.path)
    assert not info.has_secrets and info.secret_names == ["direct_private", "gateway_mail_password", "log.qrz.key"]
    words = "\n".join(backup.contents(info))
    assert "NO PASSWORDS are in it" in words and "QRZ.com Logbook: logbook api key" in words
    assert "mail gateway: the mail account's password" in words and "must FORGET the old one" in words
    login["name"] = "new-laptop"
    new = tmp_path / "new"
    new.mkdir()
    backup.restore(made.path, home=new)
    done = backup.apply_pending(new)
    assert done.ok and not (new / "secrets.json").exists() and "type these in again" in done.text
    assert Logbook(new / "log.db").count() == 3
    # a backup with passwords can be restored without them when the passphrase is lost
    locked = backup.make(tmp_path / "c.zip", PASS, home=old)
    newer = tmp_path / "newer"
    newer.mkdir()
    backup.restore(locked.path, home=newer, without_passwords=True)
    assert backup.apply_pending(newer).ok and not (newer / "secrets.json").exists()


def test_a_passphrase_must_be_worth_having(tmp_path, login):
    home = fill(tmp_path / "home")
    assert "at least 8" in backup.check_passphrase("short") and backup.check_passphrase(PASS, PASS) == ""
    assert "not the same" in backup.check_passphrase(PASS, PASS + " ") and backup.check_passphrase("") == ""
    with pytest.raises(backup.BackupError, match="at least 8"):
        backup.make(tmp_path / "b.zip", "short", home=home)
    assert not (tmp_path / "b.zip").exists()


def test_damaged_files_and_files_that_are_no_backup(tmp_path, login):
    old, new = fill(tmp_path / "old"), fill(tmp_path / "new", contacts=1)
    made = backup.make(tmp_path / "b.zip", PASS, home=old)
    before = tree(new)
    raw = made.path.read_bytes()
    cut = tmp_path / "cut.zip"
    cut.write_bytes(raw[:len(raw) // 2])                 # a copy that stopped half way
    junk = tmp_path / "junk.zip"
    junk.write_bytes(b"this is a holiday picture, not a backup" * 50)
    for path in (cut, junk):
        with pytest.raises(backup.Damaged, match="cannot be opened"):
            backup.inspect(path)
    plain = tmp_path / "plain.zip"
    with zipfile.ZipFile(plain, "w") as z:
        z.writestr("holiday.txt", "sun")
    with pytest.raises(backup.BackupError, match="not a Hertzmes backup"):
        backup.inspect(plain)
    with pytest.raises(backup.BackupError, match="not there"):
        backup.inspect(tmp_path / "nowhere.zip")
    # one file inside is not what it was: found while unpacking, and nothing is left staged
    changed = rezip(made.path, tmp_path / "changed.zip",
                    lambda name, data: b"[]" if name == "data/presets.json" else data)
    backup.inspect(changed)                              # its list of contents is still fine
    with pytest.raises(backup.Damaged, match="presets.json is not as it was"):
        backup.restore(changed, PASS, home=new)
    missing = rezip(made.path, tmp_path / "missing.zip", lambda name, data: None if name == "data/log.db" else data)
    with pytest.raises(backup.Damaged, match="log.db is missing"):
        backup.restore(missing, PASS, home=new)
    no_locked = rezip(made.path, tmp_path / "nolocked.zip", lambda name, data: None if name == backup.LOCKED else data)
    with pytest.raises(backup.Damaged, match="passwords it should hold are missing"):
        backup.inspect(no_locked)
    assert tree(new) == before and backup.pending(new) is None and backup.apply_pending(new) is None


@pytest.mark.parametrize("path", ["../evil.txt", "../../evil.txt", "/evil.txt", "C:/evil.txt", "a\\..\\..\\evil.txt",
                                  "winlink/../../evil.txt", "secrets.json", "restore-pending/ready.json",
                                  "before-restore-1/x", "x/./y", "trailing./x", ""])
def test_a_path_that_tries_to_leave_the_data_folder_is_refused(tmp_path, login, path):
    old = fill(tmp_path / "old")
    new = tmp_path / "deep" / "deeper" / "new"
    new.mkdir(parents=True)
    made = backup.make(tmp_path / "b.zip", "", home=old)
    payload = b"gotcha"

    def add(m):
        m["files"].append({"path": path, "size": len(payload), "sha256": hashlib.sha256(payload).hexdigest()})

    bad = rezip(made.path, tmp_path / "bad.zip", extra={"data/" + path: payload} if path else None, manifest=add)
    with pytest.raises(backup.Damaged):
        backup.inspect(bad)
    with pytest.raises(backup.Damaged):
        backup.restore(bad, home=new)
    assert backup.apply_pending(new) is None
    assert not [p for p in tmp_path.rglob("*") if p.is_file() and p.read_bytes() == payload]
    assert list(new.iterdir()) == []
    # a member that is not in the list of contents is refused as well
    sneaky = rezip(made.path, tmp_path / "sneaky.zip", extra={"../evil.txt": payload})
    with pytest.raises(backup.Damaged):
        backup.restore(sneaky, home=new)
    assert not (tmp_path / "deep" / "deeper" / "evil.txt").exists() and list(new.iterdir()) == []


def test_a_backup_from_a_newer_hertzmes_is_refused(tmp_path, login):
    old = fill(tmp_path / "old")
    new = tmp_path / "new"
    new.mkdir()
    made = backup.make(tmp_path / "b.zip", PASS, home=old)
    for change, said in ((lambda m: m.update(version="9.4.0"), "Hertzmes 9.4.0, which is newer"),
                         (lambda m: m.update(format=backup.FORMAT + 1), "newer than the Hertzmes on this computer")):
        newer = rezip(made.path, tmp_path / "newer.zip", manifest=change)
        with pytest.raises(backup.TooNew, match=said):
            backup.restore(newer, PASS, home=new)
    assert list(new.iterdir()) == []
    assert backup.version_tuple("0.10.0") > backup.version_tuple("0.9.3") > backup.version_tuple("0.9")
    older = rezip(made.path, tmp_path / "older.zip", manifest=lambda m: m.update(version="0.0.9"))
    backup.restore(older, PASS, home=new)                # an older one is fine
    assert backup.cancel_pending(new) and backup.apply_pending(new) is None and not backup.cancel_pending(new)


def test_recordings_and_pictures_when_asked_for(tmp_path, login):
    old = fill(tmp_path / "old")
    made = backup.make(tmp_path / "b.zip", PASS, include_media=True, home=old)
    with zipfile.ZipFile(made.path) as z:
        names = set(z.namelist())
    assert {"data/recordings/pass.wav", "data/pictures/fax.png", "data/clips/clip.wav"} <= names
    assert "data/terrain/N37W085.hgt" not in names and "data/sigid/index.json" not in names
    assert "Recordings and pictures are in it" in "\n".join(backup.contents(backup.inspect(made.path)))
    new = fill(tmp_path / "new", contacts=1)
    (new / "pictures" / "mine.png").write_text("mine")
    backup.restore(made.path, PASS, home=new)
    done = backup.apply_pending(new)
    assert done.ok and not (new / "pictures" / "mine.png").exists() and (new / "pictures" / "fax.png").is_file()
    assert (done.aside / "pictures" / "mine.png").read_text() == "mine"      # set aside, not deleted
    assert (new / "terrain" / "N37W085.hgt").is_file() and not (done.aside / "terrain").exists()


def test_a_restore_that_cannot_be_finished_changes_nothing(tmp_path, login, monkeypatch):
    old, new = fill(tmp_path / "old"), fill(tmp_path / "new", contacts=1)
    made = backup.make(tmp_path / "b.zip", PASS, home=old)
    backup.restore(made.path, PASS, home=new)
    before = tree(new)
    real, calls = os.replace, {"n": 0}

    def stubborn(src, dst):
        calls["n"] += 1
        if calls["n"] == 9:                              # some way in: things have been set aside already
            raise PermissionError(13, "The process cannot access the file because it is being used")
        return real(src, dst)

    monkeypatch.setattr(backup.os, "replace", stubborn)
    done = backup.apply_pending(new)
    assert done is not None and not done.ok and "another copy of Hertzmes" in done.problem
    assert "NOT restored" in done.text and tree(new) == before          # as it was, the restore still waiting
    assert not list(new.glob(backup.ASIDE + "*"))
    monkeypatch.setattr(backup.os, "replace", real)
    again = backup.apply_pending(new)
    assert again.ok and Logbook(new / "log.db").count() == 3
    # a restore staged but never marked ready (the program died while unpacking) is not applied
    backup.restore(made.path, PASS, home=new)
    (new / backup.STAGING / backup.READY).unlink()
    assert backup.apply_pending(new) is None and Logbook(new / "log.db").count() == 3


def test_a_log_in_use_is_copied_whole(tmp_path, login):
    home = fill(tmp_path / "home")
    log = Logbook(home / "log.db")                       # the running program has the log open
    log.save(Qso("W1AW", 7_030_000, "CW", ts=1_700_100_000))
    made = backup.make(tmp_path / "b.zip", "", home=home)
    assert made.manifest["counts"]["contacts"] == 4 and made.manifest["not_read"] == []
    with zipfile.ZipFile(made.path) as z:
        (tmp_path / "copy.db").write_bytes(z.read("data/log.db"))
    assert Logbook(tmp_path / "copy.db").count() == 4
    assert not list(tmp_path.glob("*.db-copy")) and log.count() == 4


def test_words_for_the_window():
    assert backup.secret_words("log.lotw.web_password") == "LoTW (via TQSL): lotw website password"
    assert backup.secret_words("something_new") == "something_new"
    assert backup.counts_text({"contacts": 1, "radios": 0}) == "1 contact in the log, 0 radios"
    assert backup.default_name(MADE).startswith("hertzmes-backup-2026-12-") and backup.default_name(MADE).endswith(".zip")
    assert backup.size_text(2_500_000_000) == "2.5 GB" and backup.size_text(3_400_000) == "3.4 MB"
