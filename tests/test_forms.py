"""Winlink forms: templates, the message and its attached form file, the browser's side, and
forms made here. The made-up form below is laid out like Winlink's own; the last tests use the
real standard forms when the folder is beside the program."""

import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

import pytest

from hertzmes import forms
from hertzmes.winlink import new_message

TEMPLATE = ("Form: Drill_Initial.html,Drill Viewer.html\r\n"
            "ReplyTemplate: Drill_Reply.0\r\n"
            "Def: Kind=exercise\r\n"
            "To: <var MsgTo>\r\n"
            "Subject: DRILL <SeqNum>: <var Subjectline>   - <var Unknown>\r\n"
            "SeqInc:\r\n"
            "Readonly:True\r\n"
            "Msg:\r\n"
            "1. Incident: <var  inc_name >\r\n"
            "2. Kind: <var kind>\r\n"
            "3. Message:\r\n"
            "<var Message>\r\n"
            "Sent by <MsgSender> (<callsign>) from <GridSquare> with <ProgramVersion>\r\n")
INITIAL = ("<html><body><script>if (ok) {var n = 1;} var call = '{MsgSender}';</script>"
           "<form method=\"post\" enctype=\"multipart/form-data\" action=\"http://{FormServer}:{FormPort}\">"
           "<input name=\"MsgTo\"><input name=\"inc_name\" value=\"{var inc_name}\">"
           "<textarea name=\"Message\"></textarea><input type=\"submit\" name=\"Submit\"></form></body></html>")
VIEWER = "<html><body><b>{var inc_name}</b><pre>{Var  Message }</pre><i>{var nobody}</i>{MsgSender}</body></html>"
REPLY = "Form: Drill_Reply.html,Drill Reply Viewer.html\r\nTo: <MsgOriginalSender>\r\nMsg:\r\nReply: <var Reply>\r\n"
STATION = forms.Station("N0ABC", "EM77", 37.5, -84.25, "GPS", True)
NOW = datetime(2026, 12, 5, 20, 30, 15, tzinfo=timezone.utc)


@pytest.fixture
def tree(tmp_path, monkeypatch):
    monkeypatch.setenv("HERTZMES_HOME", str(tmp_path / "home"))
    std = tmp_path / "Standard_Forms"
    (std / "Drill Forms").mkdir(parents=True)
    (std / "Standard_Forms_Version.dat").write_text("1.2.3.4\r\n")
    (std / "Changelog.txt").write_text("1.2.3.4\tsomething: with a colon\r\n")
    d = std / "Drill Forms"
    (d / "Drill.txt").write_bytes(TEMPLATE.encode())
    (d / "Drill_Initial.html").write_bytes(b"\xef\xbb\xbf" + INITIAL.encode())
    (d / "Drill Viewer.html").write_text(VIEWER)
    (d / "Drill_Reply.0").write_bytes(REPLY.encode())
    (d / "Drill_Reply.html").write_text("<html>{var inc_name} {MsgOriginalBody}</html>")
    (d / "Drill Reply Viewer.html").write_text("<html>{var reply}</html>")
    (d / "Plain.txt").write_text("To: K1ABC\nSubject: Plain\nMsg:\nHello <var who>\n")
    (d / "notes.txt").write_text("just a text file\n")
    return forms.Library(std, tmp_path / "home" / "forms" / "My Forms")


def test_the_tree_is_read(tree):
    assert [t.name for t in tree.templates] == ["Drill", "Plain"]       # not the changelog, not the notes
    t = tree.templates[0]
    assert (t.input_form, t.display_form, t.reply_template) == ("Drill_Initial.html", "Drill Viewer.html",
                                                                "Drill_Reply.0")
    assert t.folder == "Drill Forms" and not t.mine and tree.group_of(t) == "Drill Forms"
    assert tree.version() == "1.2.3.4" and tree.folders() == ["Drill Forms"]
    assert tree.input_path(t).name == "Drill_Initial.html" and tree.display_path(t).name == "Drill Viewer.html"
    assert t.header("subject").startswith("DRILL") and t.body().startswith("1. Incident")
    assert tree.by_key(t.key) is t
    assert tree.resolve("drill viewer") is not None                    # found by name alone, .html added
    assert tree.resolve("..\\..\\secret.txt") is None
    with pytest.raises(forms.FormError):
        forms.read_template(tree.standard / "Drill Forms" / "notes.txt")


def test_a_form_becomes_a_message_the_winlink_way(tree):
    seq = forms.Sequence()
    b = forms.build(tree.templates[0], {"MsgTo": "K1ABC", "Subjectline": " Flood ", "inc_name": "River & <rain>",
                                        " Message ": "Line 1\nLine 2  \n"}, STATION, tree, NOW, sequence=seq)
    assert b.to == "K1ABC" and b.subject == "DRILL 000: Flood -" and b.form == "Drill"
    assert b.body == ("1. Incident: River & <rain>\n2. Kind: exercise\n3. Message:\nLine 1\nLine 2  \n\n"
                      "Sent by N0ABC (N0ABC) from EM77 with " + forms.PROGRAM + "\n")
    assert seq.get() == 1                                               # SeqInc: counted after the subject was made
    (name, data), = b.files
    assert name == "RMS_Express_Form_Drill Viewer.xml"
    text = data.decode("utf-8")
    assert text.startswith('<?xml version="1.0" encoding="UTF-8"?>\n<RMS_Express_Form>\n    <form_parameters>\n'
                           "        <xml_file_version>1.0</xml_file_version>\n"
                           f"        <rms_express_version>{forms.PROGRAM}</rms_express_version>\n"
                           "        <submission_datetime>20261205203015</submission_datetime>\n"
                           "        <senders_callsign>N0ABC</senders_callsign>\n"
                           "        <grid_square>EM77</grid_square>\n"
                           "        <display_form>Drill Viewer.html</display_form>\n"
                           "        <reply_template>Drill_Reply.0</reply_template>\n"
                           "    </form_parameters>\n    <variables>\n")
    assert "        <inc_name>River &amp; &lt;rain&gt;</inc_name>\n" in text
    assert "        <message>Line 1\nLine 2</message>\n" in text            # trimmed, as Winlink Express does
    assert "<kind>exercise</kind>" in text and "<msgisreply>False</msgisreply>" in text
    names = [ln.strip().split(">")[0][1:] for ln in text.split("<variables>")[1].split("</variables>")[0].splitlines()
             if ln.strip().startswith("<") and not ln.startswith("L")]
    assert names == sorted(names) and "msgsender" in names and "msgseqnum" in names
    got = forms.parse_xml(data)
    assert got.display_form == "Drill Viewer.html" and got.reply_template == "Drill_Reply.0"
    assert got.values["inc_name"] == "River & <rain>" and got.values["message"] == "Line 1\nLine 2"


def test_a_template_without_a_viewer_sends_text_only(tree):
    b = forms.build(tree.templates[1], {"who": "world"}, STATION, tree, NOW)
    assert (b.to, b.subject, b.body, b.files) == ("K1ABC", "Plain", "Hello world\n", [])


def test_tags(tree):
    t = forms.tags(STATION, NOW, seq=7)
    assert t["UDateTime"] == "2026-12-05 20:30:15Z" and t["UDTG"] == "052030Z DEC 2026" and t["UDay"] == "Saturday"
    assert t["GPS"] == "37-30.00N 084-15.00W" and t["GPS_DECIMAL"] == "37.5000N 84.2500W"
    assert t["GPS_SIGNED_DECIMAL"] == "37.5000 -84.2500" and t["GPSValid"] == "YES" and t["SeqNum"] == "007"
    assert t["Latitude"] == "37.5000" and t["Longitude"] == "-84.2500" and t["Location_Source"] == "GPS"
    nowhere = forms.tags(forms.Station("N0ABC", "EM77"), NOW)
    assert nowhere["GPS"] == forms.NOT_AVAILABLE and nowhere["GPSValid"] == "NO" and nowhere["Latitude"] == ""
    assert forms.substitute("a < callsign > b <UNKNOWN> <var x><var  Y >", t, {"y": "1"}) == "a N0ABC b <UNKNOWN> 1"
    # a value is never searched for tags itself
    assert forms.substitute("<var a>", t, {"a": "<Callsign> <var b>", "b": "no"}) == "<Callsign> <var b>"


def test_a_reply_carries_the_original(tree):
    first = new_message("K1ABC", ["N0ABC"], "DRILL 001: Flood", "1. Incident: River\n")
    first.add_file("RMS_Express_Form_Drill Viewer.xml", b"<RMS_Express_Form/>")
    reply = tree.reply_for("Drill_Reply")
    assert reply is not None and reply.input_form == "Drill_Reply.html"
    b = forms.build(reply, {"Reply": "Understood"}, STATION, tree, NOW, reply=first)
    assert b.to == "K1ABC" and b.body.startswith("Reply: Understood\n--- ")
    assert b.body.rstrip().endswith(">1. Incident: River")
    xml = forms.parse_xml(b.files[0][1])
    assert xml.values["msgisreply"] == "True" and xml.values["msgoriginalbody"].startswith("1. Incident")
    assert forms.tags(STATION, NOW, first)["MsgOriginalXML"] == "<RMS_Express_Form/>"
    assert tree.reply_for("nothing here") is None


def test_form_files_that_are_not_plain_are_refused():
    for bad in (b"<!DOCTYPE x [<!ENTITY a 'b'>]><RMS_Express_Form/>", b"<html/>", b"not xml", b"x" * 3_000_000):
        with pytest.raises(forms.FormError):
            forms.parse_xml(bad)


def test_a_received_form_is_shown_without_letting_its_text_into_the_page(tree):
    got = forms.Received({"display_form": "Drill Viewer"},
                         {"inc_name": "<script>alert(1)</script>", "Message": 'a "quoted" & b'})
    page = forms.view_page(got, tree, STATION)
    assert "<b>&lt;script&gt;alert(1)&lt;/script&gt;</b>" in page and "<script>" not in page
    assert "<pre>a &quot;quoted&quot; &amp; b</pre>" in page and "<i></i>N0ABC" in page
    plain = forms.view_page(forms.Received({"display_form": "Gone.html"}, {"a": "<x>", "b": " "}), tree, STATION)
    assert "not on this computer" in plain and "&lt;x&gt;" in plain and "<th>b</th>" not in plain


def test_a_page_keeps_its_script_and_gets_its_address(tree):
    page = forms.fill_page(INITIAL, forms.tags(STATION, NOW), {"inc_name": "A&B"}, "http://127.0.0.1:9/s/tok",
                           "127.0.0.1", "9")
    assert "{var n = 1;}" in page and "var call = 'N0ABC'" in page
    assert 'action="http://127.0.0.1:9/s/tok"' in page and 'value="A&amp;B"' in page
    other = forms.fill_page('<form action="http://localhost:{FormPort}">{formserver}', {}, {}, "X", "h", "1")
    assert other == '<form action="X">h'


def _post(url, fields, origin=None, boundary="----x"):
    body = b"".join(f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n'.encode() + v.encode("utf-8")
                    + b"\r\n" for k, v in fields.items()) + f"--{boundary}--\r\n".encode()
    req = urllib.request.Request(url, body, {"Content-Type": f"multipart/form-data; boundary={boundary}"})
    if origin:
        req.add_header("Origin", origin)
    with urllib.request.urlopen(req, timeout=5) as r:
        return r.status, r.read().decode()


def test_the_browser_gets_the_page_and_gives_the_fields_back_once(tree):
    server = forms.Server(tree)
    try:
        got = []
        url = server.offer_fill(tree.templates[0], STATION, got.append)
        assert url.startswith("http://127.0.0.1:")
        with urllib.request.urlopen(url, timeout=5) as r:
            page = r.read().decode()
        action = page.split('action="')[1].split('"')[0]
        assert action.startswith(server.base + "/s/") and "var call = 'N0ABC'" in page
        status, text = _post(action, {"MsgTo": "K1ABC", " Inc_Name ": "Río", "Message": "one\r\ntwo", "Submit": "Submit"})
        assert status == 200 and "back in Hertzmes" in text
        assert got == [{"msgto": "K1ABC", "inc_name": "Río", "message": "one\ntwo", "submit": "Submit"}]
        with pytest.raises(urllib.error.HTTPError):                    # taken once
            _post(action, {"MsgTo": "X"})
        with pytest.raises(urllib.error.HTTPError):
            urllib.request.urlopen(url, timeout=5)
        assert len(got) == 1

        # a page that builds the address itself posts to the bare server: only one of ours may
        url = server.offer_fill(tree.templates[0], STATION, got.append)
        with pytest.raises(urllib.error.HTTPError):
            _post(server.base + "/", {"a": "1"})
        with pytest.raises(urllib.error.HTTPError):
            _post(server.base + "/", {"a": "1"}, origin="http://evil.example")
        assert _post(server.base + "/", {"a": "1"}, origin=server.base)[0] == 200 and got[-1] == {"a": "1"}

        url = server.offer_fill(tree.templates[0], STATION, got.append)
        server.forget_fill(url)
        with pytest.raises(urllib.error.HTTPError):
            urllib.request.urlopen(url, timeout=5)

        view = server.offer_view("<html>seen</html>")
        with urllib.request.urlopen(view, timeout=5) as r:
            assert r.read() == b"<html>seen</html>"
        with pytest.raises(urllib.error.HTTPError):
            urllib.request.urlopen(server.base + "/files/..%2F..%2Fhome%2Fsettings.json", timeout=5)
        with pytest.raises(forms.FormError):
            server.offer_fill(tree.templates[1], STATION, got.append)  # a template with no page
    finally:
        server.close()


def test_url_encoded_fields_too():
    assert forms.parse_post("application/x-www-form-urlencoded; charset=UTF-8", b"A=1&b=x+y&A=2&c=") == {
        "a": "1", "b": "x y", "c": ""}
    with pytest.raises(forms.FormError):
        forms.parse_post("text/plain", b"a=1")


# ---- forms made here ------------------------------------------------------------------------

def _spec():
    return forms.Spec("Checkpoint Report", "K1ABC", [
        forms.Field("heading", "Where"),
        forms.Field("line", "Checkpoint", in_subject=True),
        forms.Field("choice", "Status", ["Open", "Closed", " "]),
        forms.Field("check", "Need help?"),
        forms.Field("number", "Runners through"),
        forms.Field("datetime", "Date / time"),
        forms.Field("text", "Notes"),
        forms.Field("line", "Checkpoint"),               # the same words twice
        forms.Field("line", "MsgTo"),                    # a name Winlink keeps for itself
        forms.Field("line", "9 lives")])


def test_field_names_are_safe_and_never_alike():
    assert _spec().names() == ["", "checkpoint", "status", "need_help", "runners_through", "date_time", "notes",
                               "checkpoint_2", "msgto_2", "f_9_lives"]


def test_what_stops_a_form_being_saved():
    assert "name" in forms.Spec("  ", "", [forms.Field("line", "A")]).problems()
    assert "at least one" in forms.Spec("X", "", [forms.Field("heading", "A")]).problems()
    assert "needs its words" in forms.Spec("X", "", [forms.Field("line", " ")]).problems()
    assert "two choices" in forms.Spec("X", "", [forms.Field("choice", "A", ["one"])]).problems()
    assert _spec().problems() == ""


def test_a_form_made_here_is_a_winlink_form(tree):
    path = forms.write_spec(_spec(), tree.mine)
    tree.scan()
    t = tree.templates[0]
    assert t.path == path and t.mine and t.made_here and tree.folders()[0] == forms.MINE
    assert t.input_form == "Checkpoint Report Initial.html" and t.display_form == "Checkpoint Report Viewer.html"
    spec = forms.load_spec(t)
    assert spec == _spec() and forms.load_spec(tree.templates[1]) is None
    values = dict(forms.spec_defaults(spec, NOW), msgto="K1ABC", checkpoint="CP 4", status="Open", need_help="NO",
                  runners_through="112", notes="All well.\nWater low.")
    assert values["date_time"] == NOW.astimezone().strftime("%Y-%m-%d %H:%M")
    b = forms.build(t, values, STATION, tree, NOW)
    assert b.to == "K1ABC" and b.subject == "Checkpoint Report - CP 4"
    assert b.body.startswith("CHECKPOINT REPORT\n\nWHERE\n--------\nCheckpoint: CP 4\nStatus: Open\nNeed help?: NO\n")
    assert "Notes:\nAll well.\nWater low.\n" in b.body and "Sending station: N0ABC" in b.body
    assert b.files[0][0] == "RMS_Express_Form_Checkpoint Report Viewer.xml"
    shown = forms.view_page(forms.parse_xml(b.files[0][1]), tree, STATION)
    assert '<div class="v">CP 4</div>' in shown and "All well.\nWater low." in shown and "From N0ABC" in shown

    # the same form filled in from its page, as another Winlink program would do it
    server = forms.Server(tree)
    try:
        got = []
        with urllib.request.urlopen(server.offer_fill(t, STATION, got.append), timeout=5) as r:
            page = r.read().decode()
        assert 'name="status"' in page and '<option value="Open">Open</option>' in page and 'value="K1ABC"' in page
        _post(page.split('action="')[1].split('"')[0], {"msgto": "W1AW", "checkpoint": "CP 9", "Submit": "Submit"})
        b2 = forms.build(t, got[0], STATION, tree, NOW)
        assert b2.to == "W1AW" and b2.subject == "Checkpoint Report - CP 9"
    finally:
        server.close()


def test_changing_and_deleting_a_form_made_here(tree):
    forms.write_spec(_spec(), tree.mine)
    with pytest.raises(forms.FormError, match="already a form"):
        forms.write_spec(_spec(), tree.mine)
    tree.scan()
    old = tree.templates[0]
    spec = _spec()
    spec.title = "Aid Station: Report?"                                 # characters a file name cannot hold
    new = forms.write_spec(spec, tree.mine, replacing=old)
    assert new.name == "Aid Station Report.txt" and not old.path.exists() and not old.spec_path.exists()
    assert sorted(p.name for p in tree.mine.iterdir()) == [
        "Aid Station Report Initial.html", "Aid Station Report Viewer.html", "Aid Station Report.form.json",
        "Aid Station Report.txt"]
    tree.scan()
    forms.write_spec(spec, tree.mine, replacing=tree.templates[0])       # saved again under its own name
    tree.scan()
    tree.delete(tree.templates[0])
    assert list(tree.mine.iterdir()) == [] and [t.name for t in tree.templates] == ["Drill", "Plain"]
    with pytest.raises(forms.FormError):
        tree.delete(tree.templates[0])                                  # a standard form is never deleted


def test_a_form_is_brought_in_with_its_pages(tree, tmp_path):
    away = tmp_path / "usb"
    away.mkdir()
    for name in ("Drill.txt", "Drill_Initial.html", "Drill Viewer.html", "Drill_Reply.0", "Drill_Reply.html",
                 "Drill Reply Viewer.html"):
        (away / name).write_bytes((tree.standard / "Drill Forms" / name).read_bytes())
    (away / "Drill.txt").rename(away / "Field Drill.txt")
    t = tree.add(away / "Field Drill.txt")
    assert t.mine and t.name == "Field Drill" and tree.templates[0].name == "Field Drill"
    assert sorted(p.name for p in tree.mine.iterdir()) == [
        "Drill Reply Viewer.html", "Drill Viewer.html", "Drill_Initial.html", "Drill_Reply.0", "Drill_Reply.html",
        "Field Drill.txt"]
    (away / "Lonely.txt").write_text("Form: Nowhere.html\nMsg:\nx\n")
    with pytest.raises(forms.FormError, match="Nowhere.html"):
        tree.add(away / "Lonely.txt")
    with pytest.raises(forms.FormError):
        tree.add(tree.standard / "Drill Forms" / "notes.txt")
    tree.delete(tree.templates[0])
    assert list(tree.mine.iterdir()) == []


def test_changing_a_standard_form_by_hand_makes_a_copy(tree):
    t = tree.templates[0]
    mine = tree.save_text(t, "W1AW", "DRILL: <var Subjectline>", "Short: <var inc_name>\n")
    assert mine.mine and mine.path.parent == tree.mine and t.path.read_bytes() == TEMPLATE.encode()
    assert mine.header("to") == "W1AW" and mine.body().strip() == "Short: <var inc_name>"
    assert mine.input_form == "Drill_Initial.html" and tree.input_path(mine) is not None    # the standard page
    b = forms.build(mine, {"Subjectline": "x", "inc_name": "y"}, STATION, tree, NOW)
    assert (b.to, b.subject, b.body) == ("W1AW", "DRILL: x", "Short: y\n")
    again = tree.save_text(mine, "K1ABC", "S", "B")
    assert again.path == mine.path and again.header("to") == "K1ABC"
    assert tree.files_of(again) == [again.path]                         # the pages are not its own
    tree.delete(again)
    assert (tree.standard / "Drill Forms" / "Drill_Initial.html").exists()


# ---- the real standard forms, when they are here --------------------------------------------

REAL = Path(__file__).resolve().parent.parent / forms.STANDARD


@pytest.mark.skipif(not REAL.is_dir(), reason="the standard forms are not beside the program")
def test_every_standard_form_is_found_with_its_pages(tmp_path, monkeypatch):
    monkeypatch.setenv("HERTZMES_HOME", str(tmp_path))
    lib = forms.Library(REAL, tmp_path / "mine")
    assert len(lib.templates) > 100 and lib.version()
    for t in lib.templates:
        assert not t.input_form or lib.input_path(t) is not None, t.key
        assert not t.display_form or lib.display_path(t) is not None, t.key
        b = forms.build(t, {"subjectline": "x"}, STATION, lib, NOW)
        assert (not t.display_form) or b.files[0][0].startswith(forms.XML_PREFIX), t.key
        for name, data in b.files[:1]:
            forms.parse_xml(data)
    ics = next(t for t in lib.templates if t.name == "ICS213 General Message" and t.folder == "ICS USA Forms")
    b = forms.build(ics, {"Subjectline": "Test", "Mdate": "2026-12-05", "mtime": "20:30", "Message": "Hello"},
                    STATION, lib, NOW)
    assert b.subject == "ICS-213: Test - 2026-12-05 20:30" and "7. Message: \n\nHello\n" in b.body
    assert b.files[0][0] == "RMS_Express_Form_ICS213_Initial_Viewer.xml"
    got = forms.parse_xml(b.files[0][1])
    assert got.reply_template == "ICS213_SendReply.0" and lib.reply_for(got.reply_template) is not None
    page = forms.view_page(got, lib, STATION)
    assert "Hello" in page and "{var message}" not in page.lower()
    server = forms.Server(lib)
    try:
        with urllib.request.urlopen(server.offer_fill(ics, STATION, lambda f: None), timeout=5) as r:
            page = r.read().decode()
        assert f'action="{server.base}/s/' in page and "{FormServer}" not in page and "{MsgSender}" not in page
    finally:
        server.close()
