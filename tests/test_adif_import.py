"""ADIF import: files in the styles of several logging programs, compared with a log, and stored.

The sample files are made up here in the layouts those programs write (their field choice and
letter case FROM MEMORY); no real log is used.
"""

import calendar
import time

import pytest

from hertzmes import adif_import as ai
from hertzmes import logbook, logsync
from hertzmes.geo import band_for
from hertzmes.logbook import Logbook, Qso

NOW = calendar.timegm((2026, 12, 8, 12, 0, 0))


def ts(y, mo, d, h=0, mi=0, s=0):
    return calendar.timegm((y, mo, d, h, mi, s))


def f(tag, value, kind=""):
    value = str(value)
    return f"<{tag}:{len(value.encode('utf-8'))}{':' + kind if kind else ''}>{value} "


HRD = ("ADIF export from Ham Radio Deluxe Logbook\nfor N0ABC, 3 records <and a stray bracket>\n"
       "<ADIF_VER:5>3.1.0 <PROGRAMID:14>HamRadioDeluxe <PROGRAMVERSION:9>6.8.0.123 <EOH>\n"
       + f("CALL", "K1ABC") + f("QSO_DATE", "20240102", "D") + f("TIME_ON", "153000") + f("BAND", "20M")
       + f("FREQ", "14.250000") + f("MODE", "SSB") + f("SUBMODE", "USB") + f("RST_SENT", "59") + f("RST_RCVD", "57")
       + f("GRIDSQUARE", "FN42aa") + f("NAME", "Joe Smith") + f("QTH", "Boston") + f("STATE", "ma")
       + f("COUNTRY", "United States") + f("CQZ", "05") + f("ITUZ", "08") + f("DXCC", "291") + f("CONT", "NA")
       + f("COMMENT", "nice signal") + f("STATION_CALLSIGN", "N0ABC") + f("APP_HAMRADIODELUXE_HEADING", "45")
       + f("LOTW_QSL_RCVD", "Y") + f("LOTW_QSLRDATE", "20240110") + f("EQSL_QSL_RCVD", "N") + "<EOR>\n"
       "this line is not part of any record\n"
       + f("CALL", "DL1BBB/P") + f("QSO_DATE", "20240103") + f("TIME_ON", "0710") + f("BAND", "40M")
       + f("MODE", "CW") + f("RST_SENT", "599") + f("RST_RCVD", "579") + f("QSL_RCVD", "Y")
       + f("QSLRDATE", "20240301") + f("EQSL_QSL_RCVD", "Y") + "<EOR>\n"
       + f("CALL", "JA1XYZ") + f("QSO_DATE", "20240104") + f("TIME_ON", "220000") + f("BAND", "2M")
       + f("MODE", "FM") + f("NOTES", "repeater") + "<EOR>\n")

WSJTX = ("WSJT-X ADIF Export<eoh>\n"
         "<call:5>W9XYZ <gridsquare:4>EN37 <mode:3>FT8 <rst_sent:3>-07 <rst_rcvd:3>-12 <qso_date:8>20250214 "
         "<time_on:6>010203 <qso_date_off:8>20250214 <time_off:6>010303 <band:3>20m <freq:9>14.075500 "
         "<station_callsign:5>N0ABC <my_gridsquare:6>FN31pr <tx_pwr:2>50 <eor>\n"
         "<call:5>G4AAA <gridsquare:4>IO91 <mode:4>MFSK <submode:3>FT4 <rst_sent:3>+01 <rst_rcvd:3>-03 "
         "<qso_date:8>20250214 <time_on:6>011500 <band:3>20m <freq:9>14.081200 <station_callsign:5>N0ABC <eor>\n"
         "<call:6>KN4CRD <mode:4>MFSK <submode:3>JS8 <qso_date:8>20250215 <time_on:4>1200 <band:3>40m "
         "<freq:8>7.078000 <eor>\n"
         "<call:5>VK2DX <mode:4>MFSK <submode:4>FST4 <qso_date:8>20250216 <time_on:6>090000 <band:4>630m <eor>\n")


def test_two_programs_styles_are_read(tmp_path):
    p = ai.parse(HRD.encode(), "hrd.adi", now=NOW)
    assert (p.program, p.records, len(p.items), p.skipped) == ("HamRadioDeluxe", 3, 3, [])
    k1, dl, ja = (i.qso for i in p.items)
    assert (k1.call, k1.freq, k1.mode, k1.ts) == ("K1ABC", 14_250_000, "SSB", ts(2024, 1, 2, 15, 30))
    assert (k1.rst_sent, k1.rst_rcvd, k1.grid, k1.name, k1.notes) == ("59", "57", "FN42AA", "Joe Smith", "nice signal")
    assert k1.extra == {"qth": "Boston", "state": "MA", "country": "United States", "cqz": "5", "ituz": "8",
                        "dxcc": "291", "cont": "NA"}
    assert p.items[0].confirmed == {"lotw": "2024-01-10"}
    # a band and no frequency: the band's lower edge, which every table puts on the right band
    assert (dl.call, dl.freq, dl.mode, dl.ts) == ("DL1BBB/P", 7_000_000, "CW", ts(2024, 1, 3, 7, 10))
    assert band_for(dl.freq) == "40m" and band_for(ja.freq) == "2m" and ja.freq == 144_000_000
    assert p.items[1].confirmed == {"card": "2024-03-01", "eqsl": "2026-12-08"}     # no date given: the day read
    assert ja.notes == "repeater"
    assert p.stations == {"N0ABC": 1}

    w = ai.parse(WSJTX.encode(), "wsjtx_log.adi", now=NOW)
    assert (w.program, w.records, len(w.items)) == ("", 4, 4)
    assert [(i.qso.call, i.qso.mode, i.qso.freq, i.band) for i in w.items] == [
        ("W9XYZ", "FT8", 14_075_500, "20m"), ("G4AAA", "FT4", 14_081_200, "20m"),
        ("KN4CRD", "JS8", 7_078_000, "40m"), ("VK2DX", "FST4", 472_000, "630m")]
    assert w.items[0].qso.grid == "EN37" and w.items[0].qso.rst_sent == "-07"
    assert w.items[2].qso.ts == ts(2025, 2, 15, 12, 0)
    # the same through a file on disk
    path = tmp_path / "wsjtx_log.adi"
    path.write_bytes(WSJTX.encode())
    assert len(ai.read(path, now=NOW).items) == 4


def test_no_header_and_a_last_record_without_eor():
    text = f("call", "K1ABC") + f("qso_date", "20240102") + f("band", "10m") + f("mode", "AM") + "<eor>" \
        + f("call", "W1AW") + f("qso_date", "20240102") + f("time_on", "1010") + f("freq", "28,400") + f("mode", "LSB")
    p = ai.parse(text.encode(), now=NOW)
    assert [(i.qso.call, i.qso.mode, i.qso.freq) for i in p.items] == [("K1ABC", "AM", 28_000_000),
                                                                      ("W1AW", "SSB", 28_400_000)]
    assert p.items[0].qso.ts == ts(2024, 1, 2)           # no time in the file: midnight UTC


@pytest.mark.parametrize("mode, sub, want, note", [
    ("SSB", "LSB", "SSB", ""), ("USB", "", "SSB", ""), ("ssb", "", "SSB", ""), ("CW", "", "CW", ""),
    ("MFSK", "FT4", "FT4", ""), ("FT4", "", "FT4", ""), ("MFSK", "JS8", "JS8", ""), ("JS8", "", "JS8", ""),
    ("PSK", "PSK31", "PSK31", ""), ("PSK31", "", "PSK31", ""), ("PSK", "PSK63", "PSK63", ""),
    ("MFSK", "FST4", "FST4", ""), ("MFSK", "", "MFSK", ""), ("RTTY", "", "RTTY", ""), ("PKT", "", "PKT", ""),
    ("PACKET", "", "PKT", ""), ("OLIVIA", "OLIVIA 8/500", "OLIVIA", "OLIVIA 8/500"), ("JT65", "JT65B", "JT65", "JT65B"),
    ("DIGITALVOICE", "DSTAR", "DSTAR", ""), ("FT8", "", "FT8", ""), ("MSK144", "", "MSK144", ""),
])
def test_modes_become_the_logs_own_and_nothing_is_lost(mode, sub, want, note):
    assert ai.log_mode(mode, sub) == (want, note)
    text = f("CALL", "K1ABC") + f("QSO_DATE", "20240102") + f("BAND", "20M") + f("MODE", mode) + f("SUBMODE", sub) \
        + f("COMMENT", "hello") + "<EOR>"
    q = ai.parse(text.encode(), now=NOW).items[0].qso
    assert q.mode == want and q.notes == ("hello" + (f" [mode {note}]" if note else ""))


def test_mode_groups():
    assert [ai.group(m) for m in ("CW", "SSB", "FM", "AM", "DSTAR", "FT8", "RTTY", "FST4")] == \
        ["CW", "PHONE", "PHONE", "PHONE", "PHONE", "DATA", "DATA", "DATA"]
    assert ai.base_call("k1abc/p") == "K1ABC" and ai.base_call("VP9/K1ABC") == "K1ABC" and ai.base_call("W1AW") == "W1AW"


def test_character_sets_and_lengths_counted_either_way():
    record = lambda name, n: (f"<CALL:5>EA1XX <QSO_DATE:8>20240102 <BAND:3>20M <MODE:2>CW <NAME:{n}>{name} "
                              "<QTH:6>Málaga <COMMENT:2>ok <EOR>")
    # Windows-1252 bytes (a length there is bytes and characters alike)
    p = ai.parse(record("José", 4).encode("cp1252"), now=NOW)
    assert p.encoding == "cp1252" and (p.items[0].qso.name, p.items[0].qso.extra["qth"]) == ("José", "Málaga")
    # UTF-8 with the length in characters (as many programs write it) ...
    p = ai.parse(record("José", 4).encode("utf-8"), now=NOW)
    assert p.encoding == "utf-8" and (p.items[0].qso.name, p.items[0].qso.notes) == ("José", "ok")
    # ... and in bytes (as the specification says, and as Hertzmes itself exports)
    text = "<CALL:5>EA1XX <QSO_DATE:8>20240102 <BAND:3>20M <MODE:2>CW <NAME:5>José <QTH:7>Málaga <COMMENT:2>ok <EOR>"
    q = ai.parse(text.encode("utf-8"), now=NOW).items[0].qso
    assert (q.name, q.extra["qth"], q.notes) == ("José", "Málaga", "ok")
    # a byte-order mark in front
    assert ai.parse(b"\xef\xbb\xbf" + text.encode("utf-8"), now=NOW).items[0].qso.name == "José"
    # Hertzmes' own export comes back as it went out
    mine = Qso("EA1XX", 14_074_000, "JS8", "-10", "-05", "IM76", "José", "über", ts(2024, 1, 2, 3, 4, 5),
               extra={"qth": "Málaga", "cqz": "14"}).cleaned()
    back = ai.parse((logbook.adif_header() + logbook.adif_record(mine, "N0ABC", "FN31")).encode("utf-8"), now=NOW)
    q = back.items[0].qso
    assert (q.call, q.freq, q.mode, q.rst_sent, q.rst_rcvd, q.grid, q.name, q.notes, q.ts, q.extra) == \
        (mine.call, mine.freq, mine.mode, mine.rst_sent, mine.rst_rcvd, mine.grid, mine.name, mine.notes, mine.ts,
         mine.extra)
    assert back.program == "Hertzmes"


def test_every_detail_the_log_knows_is_taken():
    text = f("CALL", "K1ABC") + f("QSO_DATE", "20240102") + f("BAND", "20M") + f("MODE", "CW") \
        + "".join(f(tag, "7" if key in ("cqz", "ituz", "dxcc") else f"x{n}") for n, (key, tag) in
                  enumerate(logbook.EXTRA.items())) + "<EOR>"
    extra = ai.parse(text.encode(), now=NOW).items[0].qso.extra
    assert set(extra) == set(logbook.EXTRA)


def test_broken_records_are_left_out_with_the_reason():
    good = f("CALL", "K1ABC") + f("QSO_DATE", "20240102") + f("TIME_ON", "1200") + f("BAND", "20M") + f("MODE", "CW")
    text = ("header <EOH>"
            + good + "<EOR>"
            + f("QSO_DATE", "20240102") + f("BAND", "20M") + f("MODE", "CW") + "<EOR>"                 # no callsign
            + f("CALL", "W1AW") + f("QSO_DATE", "20241345") + f("BAND", "20M") + f("MODE", "CW") + "<EOR>"
            + f("CALL", "W1AW") + f("BAND", "20M") + f("MODE", "CW") + "<EOR>"                         # no date
            + f("CALL", "W1AW") + f("QSO_DATE", "20240102") + f("MODE", "CW") + "<EOR>"                # no band
            + f("CALL", "W1AW") + f("QSO_DATE", "20240102") + f("BAND", "11M") + f("MODE", "CW") + "<EOR>"
            + f("CALL", "W1AW") + f("QSO_DATE", "20240102") + f("BAND", "20M") + "<EOR>"               # no mode
            + f("CALL", "W1AW") + f("QSO_DATE", "20270101") + f("BAND", "20M") + f("MODE", "CW") + "<EOR>"
            + f("CALL", "W1AW") + f("QSO_DATE", "19650101") + f("BAND", "20M") + f("MODE", "CW") + "<EOR>"
            + f("CALL", "NOT A CALL!") + f("QSO_DATE", "20240102") + f("BAND", "20M") + f("MODE", "CW") + "<EOR>"
            + f("CALL", "W1AW") + f("QSO_DATE", "20240102") + f("TIME_ON", "25:99") + f("BAND", "20M")
            + f("MODE", "CW") + "<EOR>"
            # a length that runs into the next field: the value stops at the tag, the record survives
            + "<CALL:5>W2XYZ <QSO_DATE:8>20240105 <NAME:40>Al <BAND:3>20M <MODE:2>CW <GRIDSQUARE:4>ZZ99 <EOR>")
    p = ai.parse(text.encode(), now=NOW)
    assert p.records == 12 and [i.qso.call for i in p.items] == ["K1ABC", "W2XYZ"]
    w2 = p.items[1].qso
    assert (w2.name, w2.freq, w2.mode, w2.grid) == ("Al", 14_000_000, "CW", "")     # the bad locator is dropped
    why = [s.why for s in p.skipped]
    assert why[0] == "it has no callsign" and why[2] == "it has no date"
    assert why[1] == "its date and time are not real ones (2024-13-45 00:00)"
    assert why[3] == "it has no frequency and no band" and why[5] == "it has no mode"
    assert why[4] == "neither its frequency nor its band can be used (11m)"
    assert "future" in why[6] and "before 1970" in why[7]
    assert why[8] == "its callsign does not look like one (NOTACALL!)"
    assert why[9] == "its date and time are not real ones (2024-01-02 25:99)"
    assert [s.number for s in p.skipped] == [2, 3, 4, 5, 6, 7, 8, 9, 10, 11] and p.skipped[1].what == "W1AW 20241345"
    lines = ai.why_skipped(p.skipped)
    assert lines[0].startswith("10 records could not be read and will be left out: 2 where its date and time "
                               "are not real ones; 1 where it has no callsign; ")
    assert lines[1] == "   record 2 (20240102): it has no callsign"
    assert lines[-1].strip() == "... and 7 more"


def test_files_that_are_not_adi_logs():
    with pytest.raises(ai.AdifError, match="ADX"):
        ai.parse(b'<?xml version="1.0"?><ADX><RECORDS><RECORD><CALL>K1ABC</CALL></RECORD></RECORDS></ADX>')
    with pytest.raises(ai.AdifError, match="empty"):
        ai.parse(b"  \r\n")
    with pytest.raises(ai.AdifError, match="No contacts"):
        ai.parse(b"Dear diary, today I worked nobody.")
    with pytest.raises(ai.AdifError, match="could not be read"):
        ai.read("Z:/no/such/folder/log.adi")


LOTW = ("ARRL Logbook of the World Status Report\nGenerated at 2026-12-01 10:00:00\nfor n0abc\n"
        "<PROGRAMID:4>LoTW\n<APP_LoTW_LASTQSL:19>2026-11-30 01:02:03\n<APP_LoTW_NUMREC:1>2\n<eoh>\n"
        "<APP_LoTW_OWNCALL:5>N0ABC\n<STATION_CALLSIGN:5>N0ABC\n<CALL:5>K1ABC\n<BAND:3>20M\n<FREQ:8>14.25000\n"
        "<MODE:3>SSB\n<APP_LoTW_MODEGROUP:5>PHONE\n<QSO_DATE:8>20240102\n<TIME_ON:6>154500\n<QSL_RCVD:1>Y\n"
        "<QSLRDATE:8>20240111\n<DXCC:3>291\n<COUNTRY:24>UNITED STATES OF AMERICA\n<STATE:2>MA // Massachusetts\n"
        "<CQZ:2>05\n<GRIDSQUARE:6>FN42ab\n<eor>\n"
        "<APP_LoTW_OWNCALL:5>N0ABC\n<CALL:5>ZL1AA\n<BAND:3>15M\n<MODE:3>FT8\n<QSO_DATE:8>20240601\n"
        "<TIME_ON:6>030000\n<QSL_RCVD:1>N\n<eor>\n")


def log_with(tmp_path, *qsos):
    log = Logbook(tmp_path / "log.db")
    return log, [log.save(q) for q in qsos]


def test_contacts_already_in_the_log_gain_details_and_are_not_added_again(tmp_path):
    log, (a, b) = log_with(
        tmp_path,
        # logged by hand as K1ABC/P, 15 minutes before the time the other program has, name already there
        Qso("K1ABC/P", 14_255_000, "SSB", "59", "59", "", "Joseph", "", ts(2024, 1, 2, 15, 15), extra={"qth": "Salem"}),
        Qso("JA1XYZ", 145_500_000, "FM", ts=ts(2024, 1, 4, 22, 20)))
    log.set_upload(a, "qrz", True, "logged")
    plan = ai.plan_import(ai.parse(HRD.encode(), "hrd.adi", now=NOW), log.entries(), log.confirmations())
    assert (len(plan.new), plan.already, plan.repeats, plan.filled, plan.confirmations) == (1, 2, 0, 1, 3)
    assert plan.new[0].qso.call == "DL1BBB/P" and plan.bands() == [("40m", 1)]
    assert plan.span() == (ts(2024, 1, 3, 7, 10),) * 2
    done = ai.store(log, plan)
    assert (done.added, done.filled, done.confirmations, done.offered) == (1, 1, 3, False)
    assert log.count() == 3
    k1 = log.get(a)
    # the gap (locator, state, zones) is filled; what was there (the name, the QTH, the report) stays
    assert (k1.call, k1.grid, k1.name, k1.rst_rcvd, k1.freq) == ("K1ABC/P", "FN42AA", "Joseph", "59", 14_255_000)
    assert k1.extra["qth"] == "Salem" and k1.extra["state"] == "MA" and k1.extra["cqz"] == "5"
    assert log.get(b).notes == ""                        # notes are the operator's own: not filled in
    dl = next(q for q in log.entries() if q.call == "DL1BBB/P")
    assert log.confirmations() == {a: {"lotw": "2024-01-10"}, dl.id: {"card": "2024-03-01", "eqsl": "2026-12-08"}}
    assert log.upload_marks()[a] == {"qrz": True}        # an upload mark of the contact that was there is untouched
    # a second import of the same file: nothing to add, nothing to change
    again = ai.plan_import(ai.parse(HRD.encode(), now=NOW), log.entries(), log.confirmations())
    assert (len(again.new), again.already, again.filled, again.confirmations, again.updates) == (0, 3, 0, 0, {})
    assert ai.store(log, again).added == 0 and log.count() == 3


def test_what_makes_two_contacts_the_same(tmp_path):
    log, _ = log_with(tmp_path, Qso("K1ABC", 14_250_000, "SSB", ts=ts(2024, 1, 2, 15, 0)))

    def added(**change):
        r = {"CALL": "K1ABC", "QSO_DATE": "20240102", "TIME_ON": "1525", "BAND": "20M", "MODE": "USB", **change}
        text = "".join(f(k, v) for k, v in r.items()) + "<EOR>"
        return len(ai.plan_import(ai.parse(text.encode(), now=NOW), log.entries()).new)

    assert added() == 0                                  # 25 minutes later, same band, speech: the same contact
    assert added(CALL="K1ABC/M") == 0 and added(MODE="FM") == 0
    assert added(TIME_ON="1531") == 1                    # more than 30 minutes apart
    assert added(BAND="40M") == 1 and added(MODE="CW") == 1 and added(MODE="FT8") == 1 and added(CALL="K1ABD") == 1


def test_a_contact_twice_in_the_file_is_taken_once(tmp_path):
    one = f("CALL", "K1ABC") + f("QSO_DATE", "20240102") + f("TIME_ON", "1200") + f("BAND", "20M") + f("MODE", "FT8")
    text = one + "<EOR>" + one.replace("1200", "1201") + f("GRIDSQUARE", "FN42") + f("LOTW_QSL_RCVD", "Y") + "<EOR>"
    log = Logbook(tmp_path / "log.db")
    plan = ai.plan_import(ai.parse(text.encode(), now=NOW), log.entries())
    assert (len(plan.new), plan.repeats, plan.confirmations) == (1, 1, 1)
    ai.store(log, plan)
    q = log.entries()[0]
    assert q.grid == "FN42" and log.confirmations() == {q.id: {"lotw": "2026-12-08"}}


def test_a_lotw_report_confirms(tmp_path):
    log, (a,) = log_with(tmp_path, Qso("K1ABC", 14_250_000, "SSB", ts=ts(2024, 1, 2, 15, 30)))
    p = ai.parse(LOTW.encode(), "lotwreport.adi", now=NOW)
    assert p.program == "LoTW" and p.items[0].confirmed == {"lotw": "2024-01-11"} and p.items[1].confirmed == {}
    plan = ai.plan_import(p, log.entries(), log.confirmations())
    assert (len(plan.new), plan.already, plan.confirmations) == (1, 1, 1)
    ai.store(log, plan)
    assert log.confirmations() == {a: {"lotw": "2024-01-11"}} and log.get(a).extra["dxcc"] == "291"
    assert "1 confirmation" in " ".join(ai.summary(plan))


def test_imported_contacts_are_not_offered_to_the_online_logbooks_unless_asked(tmp_path):
    log, (a,) = log_with(tmp_path, Qso("W1AW", 7_030_000, "CW", ts=ts(2023, 5, 5)))
    plan = ai.plan_import(ai.parse(WSJTX.encode(), now=NOW), log.entries())
    ai.store(log, plan)
    assert log.count() == 5
    for service in logsync.SERVICES:
        assert [q.id for q in log.pending(service)] == [a], service      # only the contact made here still waits
    marks = log.upload_marks()
    assert all(set(marks[q.id]) == set(logsync.SERVICES) for q in log.entries() if q.id != a)
    assert log.db.execute("SELECT DISTINCT detail FROM upload").fetchall() == [(ai.IMPORTED,)]
    # OFFER THESE FOR UPLOAD: they wait like any other contact
    other = Logbook(tmp_path / "other.db")
    done = ai.store(other, ai.plan_import(ai.parse(WSJTX.encode(), now=NOW), other.entries()), offer_upload=True)
    assert done.offered and len(other.pending("qrz")) == 4 and other.upload_marks() == {}


def test_the_summary_says_what_would_happen(tmp_path):
    log, _ = log_with(tmp_path, Qso("JA1XYZ", 145_500_000, "FM", ts=ts(2024, 1, 4, 22, 20)))
    text = HRD + f("CALL", "W1AW") + f("BAND", "20M") + f("MODE", "CW") + "<EOR>"
    plan = ai.plan_import(ai.parse(text.encode(), "old log.adi", now=NOW), log.entries())
    words = "\n".join(ai.summary(plan, "KN4VFF"))
    assert "old log.adi: 4 records, written by HamRadioDeluxe." in words
    assert "2 contacts to add." in words and "1 is already in the log" in words
    assert "From 02 Jan 2024 to 03 Jan 2024." in words and "Bands: 40m 1, 20m 1." in words
    assert "1 record could not be read" in words and "record 4 (W1AW): it has no date" in words
    assert "1 contact in this file were made as N0ABC, not as KN4VFF" in words
    assert "NOTE" not in "\n".join(ai.summary(plan, "n0abc/p"))


def test_all_or_nothing(tmp_path):
    log, _ = log_with(tmp_path, Qso("W1AW", 7_030_000, "CW", ts=ts(2023, 5, 5)))
    with pytest.raises(ValueError):
        log.add_many([Qso("K1ABC", 14_074_000, "FT8", ts=1), Qso("K1ABD", 0, "FT8", ts=2)], ("qrz",))
    assert log.count() == 1 and log.upload_marks() == {}
    with pytest.raises(Exception):                       # a failure half way undoes the contacts already written
        log.add_many([Qso("K1ABC", 14_074_000, "FT8", ts=1)], ("qrz",), {0: {"lotw": None}})
    assert log.count() == 1 and log.upload_marks() == {} and log.confirmations() == {}
    ids = log.add_many([Qso("k1abc", 14_074_000, "ft8", ts=1, id=1), Qso("K1ABD", 7_074_000, "FT8", ts=2)],
                       ("qrz", "lotw"), {1: {"eqsl": "2024-01-01"}})
    assert ids == [2, 3] and log.get(2).call == "K1ABC" and log.get(2).mode == "FT8"
    assert log.confirmations() == {3: {"eqsl": "2024-01-01"}}
    assert log.save(Qso("K1ABE", 7_074_000, "FT8", ts=3)) == 4


def test_twenty_thousand_contacts_in_a_few_seconds(tmp_path):
    bands = [("20M", "14.074"), ("40M", "7.074"), ("15M", ""), ("2M", "145.500")]
    parts = ["made-up log <EOH>\n"]
    for n in range(20_000):
        band, freq = bands[n % 4]
        day = time.strftime("%Y%m%d", time.gmtime(ts(2015, 1, 1) + n * 3 * 3600))
        parts.append(f("CALL", f"K{n % 10}{chr(65 + n % 26)}{chr(65 + n // 26 % 26)}{chr(65 + n // 676 % 26)}")
                     + f("QSO_DATE", day) + f("TIME_ON", "%02d%02d" % (n % 24, n % 60)) + f("BAND", band)
                     + (f("FREQ", freq) if freq else "") + f("MODE", "FT8" if n % 3 else "SSB")
                     + f("RST_SENT", "59") + f("RST_RCVD", "59") + f("GRIDSQUARE", "FN42") + f("STATE", "MA")
                     + f("APP_N1MM_POINTS", "1") + "<EOR>\n")
    path = tmp_path / "big.adi"
    path.write_text("".join(parts), encoding="utf-8")
    log = Logbook(tmp_path / "log.db")
    seen = []
    t0 = time.perf_counter()
    parsed = ai.read(path, progress=lambda done, total: seen.append((done, total)), now=NOW)
    plan = ai.plan_import(parsed, log.entries(), log.confirmations())
    done = ai.store(log, plan)
    took = time.perf_counter() - t0
    assert done.added == 20_000 and log.count() == 20_000 and not parsed.skipped
    assert seen[-1] == (20_000, 20_000) and len(seen) >= 40 and seen[0] == (500, 20_000)
    assert not log.pending("qrz") and not log.pending("lotw")
    assert took < 15, f"{took:.1f} s"                    # a few seconds on an idle computer; the limit allows a busy one
    # and the same file again adds nothing
    t0 = time.perf_counter()
    again = ai.plan_import(ai.read(path, now=NOW), log.entries(), log.confirmations())
    assert not again.new and again.already == 20_000 and not again.updates
    assert time.perf_counter() - t0 < 15
