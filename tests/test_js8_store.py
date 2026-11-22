"""JS8 relay, stored messages and heartbeat acknowledgements, following JS8Call's conventions.

Stations here exchange real frames (built, then decoded) but no audio.
"""
import pytest

from hertzmes.js8 import codec
from hertzmes.js8 import inbox as box
from hertzmes.js8.station import Js8Station


class Net:
    """A few stations that all hear each other. Replies are sent until the channel is quiet."""

    def __init__(self, tmp_path, *calls):
        self.stations = {}
        for call in calls:
            s = Js8Station(call, "FN31")
            s.inbox = box.Inbox(tmp_path / f"{call}.json")
            self.stations[call] = s
        self.t = 1000.0
        self.log = []                     # (sender, text as received)

    def __getitem__(self, call):
        return self.stations[call]

    def send(self, sender, text, snr=-9, auto=True, lose_first=False):
        pending = [(sender, text, None)]
        while pending:
            who, what, done = pending.pop(0)
            frames, shown = self.stations[who].frames_for(what)
            assert frames, what
            self.log.append((who, f"{who}: {what}"))      # what was typed or generated, before framing
            for other, st in self.stations.items():
                if other == who:
                    continue
                msg = None
                for i, (f, flags) in enumerate(frames[1:] if lose_first else frames):
                    _, m = st.on_frame(codec.Decoded(f, flags, snr, 0.1, 1000.0, codec.NORMAL), self.t + 15 * i)
                    msg = m or msg
                if msg is None:
                    continue
                st.receive(msg)
                if auto:
                    reply = st.reply_for(msg, self.t)
                    if reply:
                        pending.append((other, reply, st.after_sent))
            self.t += 15 * len(frames) + 15
            if done:
                done()                    # the reply has now been transmitted
        return [text for _, text in self.log]


def test_direct_message_goes_to_the_inbox_and_is_acknowledged(tmp_path):
    net = Net(tmp_path, "K1ABC", "N0ABC")
    said = net.send("K1ABC", "N0ABC MSG MEET AT THE BRIDGE AT 0600Z")
    assert said[1].strip() == "N0ABC: K1ABC ACK"
    (e,) = net["N0ABC"].inbox.entries
    assert (e.type, e.sender, e.to, e.text, e.path) == (box.UNREAD, "K1ABC", "N0ABC", "MEET AT THE BRIDGE AT 0600Z", "")
    assert e.snr == -9 and e.when > 0
    assert net["K1ABC"].inbox.entries == []                # the ACK is not a message
    # with automatic replies off the message is still kept; it is just not acknowledged
    net2 = Net(tmp_path / "x", "K1ABC", "N0ABC") if (tmp_path / "x").mkdir() is None else None
    said = net2.send("K1ABC", "N0ABC MSG SECOND ONE", auto=False)
    assert len(said) == 1 and net2["N0ABC"].inbox.entries[0].text == "SECOND ONE"
    # the inbox survives a restart, and ids keep counting
    again = box.Inbox(tmp_path / "N0ABC.json")
    assert [(x.id, x.text) for x in again.entries] == [(1, "MEET AT THE BRIDGE AT 0600Z")]
    assert again.append(box.UNREAD, "N0ABC", "W1AW", "HI").id == 2
    again.mark_all_read()
    assert box.Inbox(tmp_path / "N0ABC.json").unread() == []


def test_message_relayed_through_another_station(tmp_path):
    net = Net(tmp_path, "K1ABC", "W1AW", "N0ABC")
    said = [s.strip() for s in net.send("K1ABC", "W1AW>N0ABC MSG HELLO THERE")]
    assert said == ["K1ABC: W1AW>N0ABC MSG HELLO THERE",
                    "W1AW: N0ABC>MSG HELLO THERE *DE* K1ABC",       # passed on, saying who it is from
                    "N0ABC: W1AW>K1ABC ACK",                        # acknowledged back along the path
                    "W1AW: K1ABC>ACK *DE* N0ABC"]
    (e,) = net["N0ABC"].inbox.entries
    assert (e.sender, e.text, e.path) == ("K1ABC", "HELLO THERE", "W1AW>K1ABC")
    assert net["W1AW"].inbox.entries == [] and net["K1ABC"].inbox.entries == []


def test_relayed_query_and_plain_relayed_text(tmp_path):
    net = Net(tmp_path, "K1ABC", "W1AW", "N0ABC")
    said = [s.strip() for s in net.send("K1ABC", "W1AW>N0ABC SNR?", snr=-12)]
    assert said[:4] == ["K1ABC: W1AW>N0ABC SNR?", "W1AW: N0ABC>SNR? *DE* K1ABC",
                        "N0ABC: W1AW>K1ABC SNR -12", "W1AW: K1ABC>SNR -12 *DE* N0ABC"]
    assert said[4:] == ["K1ABC: W1AW>N0ABC ACK", "W1AW: N0ABC>ACK *DE* K1ABC"]      # and nothing after
    net.log.clear()
    said = [s.strip() for s in net.send("K1ABC", "W1AW>N0ABC ROAD IS CLOSED")]
    assert said == ["K1ABC: W1AW>N0ABC ROAD IS CLOSED", "W1AW: N0ABC>ROAD IS CLOSED *DE* K1ABC",
                    "N0ABC: W1AW>K1ABC ACK", "W1AW: K1ABC>ACK *DE* N0ABC"]
    # a station that has relaying switched off stays silent
    net.log.clear()
    net["W1AW"].relay = False
    assert len(net.send("K1ABC", "W1AW>N0ABC MSG ANYONE")) == 1


def test_store_and_forward(tmp_path):
    net = Net(tmp_path, "K1ABC", "W1AW", "N0ABC")
    said = [s.strip() for s in net.send("K1ABC", "W1AW MSG TO:N0ABC BRING THE GENERATOR")]
    assert said == ["K1ABC: W1AW MSG TO:N0ABC BRING THE GENERATOR", "W1AW: K1ABC ACK"]
    (held,) = net["W1AW"].inbox.entries
    assert (held.type, held.to, held.sender, held.text) == (box.STORE, "N0ABC", "K1ABC", "BRING THE GENERATOR")
    assert net["N0ABC"].inbox.entries == []                 # overheard, but not addressed to it yet

    # a heartbeat from the addressee is answered with the waiting message's number
    net["W1AW"].hb_ack = True
    net.log.clear()
    said = [s.strip() for s in net.send("N0ABC", "HB FN31", snr=-4)]
    assert said == ["N0ABC: HB FN31", f"W1AW: N0ABC HEARTBEAT SNR -04 MSG ID {held.id}"]

    # someone else may not collect it
    net.log.clear()
    assert [s.strip() for s in net.send("K1ABC", f"W1AW QUERY MSG {held.id}")] == [f"K1ABC: W1AW QUERY MSG {held.id}"]
    net.log.clear()
    assert [s.strip() for s in net.send("K1ABC", "W1AW QUERY MSGS")][1] == "W1AW: K1ABC NO"

    net.log.clear()
    assert [s.strip() for s in net.send("N0ABC", "W1AW QUERY MSGS")][1] == f"W1AW: N0ABC YES MSG ID {held.id}"
    net.log.clear()
    said = [s.strip() for s in net.send("N0ABC", f"W1AW QUERY MSG {held.id}")]
    assert said[1:] == ["W1AW: N0ABC MSG BRING THE GENERATOR FROM K1ABC", "N0ABC: W1AW ACK"]
    (got,) = net["N0ABC"].inbox.entries
    assert (got.type, got.sender, got.text) == (box.UNREAD, "K1ABC", "BRING THE GENERATOR")
    assert net["W1AW"].inbox.get(held.id).type == box.DELIVERED
    net.log.clear()
    assert [s.strip() for s in net.send("N0ABC", "W1AW QUERY MSGS")][1] == "W1AW: N0ABC NO"

    # a query to everyone gets an answer only from a station that is holding something
    net.send("K1ABC", "W1AW MSG TO:N0ABC/P SECOND MESSAGE")
    net.log.clear()
    said = [s.strip() for s in net.send("N0ABC/P" if False else "N0ABC", "@ALLCALL QUERY MSGS")]
    assert said[1:] == [f"W1AW: N0ABC YES MSG ID {held.id + 1}"]


def test_heartbeat_acknowledgements_are_optional_and_rate_limited(tmp_path):
    net = Net(tmp_path, "K1ABC", "N0ABC")
    assert len(net.send("K1ABC", "HB FN42")) == 1            # off by default
    net["N0ABC"].hb_ack = True
    net.log.clear()
    assert [s.strip() for s in net.send("K1ABC", "HB FN42", snr=-17)][1] == "N0ABC: K1ABC HEARTBEAT SNR -17"
    net.log.clear()
    assert len(net.send("K1ABC", "HB FN42")) == 1            # again within 15 minutes: not answered
    net.t += 16 * 60
    net.log.clear()
    assert len(net.send("K1ABC", "HB FN42")) == 2
    # nobody answers an acknowledgement
    assert net["K1ABC"].inbox.entries == []


def test_nothing_is_done_with_damaged_or_partial_messages(tmp_path):
    net = Net(tmp_path, "K1ABC", "N0ABC")
    assert len(net.send("K1ABC", "N0ABC MSG THIS ONE LOST ITS FIRST FRAME", lose_first=True)) == 1
    assert net["N0ABC"].inbox.entries == []
    st = net["N0ABC"]
    frames, _ = net["K1ABC"].frames_for("N0ABC MSG CHECKSUM WILL NOT MATCH THIS")
    other, _ = net["K1ABC"].frames_for("N0ABC MSG SOMETHING ELSE ENTIRELY HERE")
    mixed = frames[:-1] + [other[-1]]                        # the last frame carries the checksum
    msg = None
    for i, (f, flags) in enumerate(mixed):
        _, m = st.on_frame(codec.Decoded(f, flags, -5, 0.0, 1500.0, codec.NORMAL), 9000.0 + 15 * i)
        msg = m or msg
    if msg is not None and msg.cmd == " MSG":
        assert msg.checksum_ok is False
        assert st.receive(msg) is None and st.reply_for(msg, 9100.0) is None
    assert st.inbox.entries == []


def test_query_call(tmp_path):
    """ "Can you hear W1AW?" Behaviour taken from JS8Call's processCommandActivity."""
    net = Net(tmp_path, "K1ABC", "W1AW", "N0ABC")
    net.send("W1AW", "HB FN31", snr=-14)                    # everyone has now heard W1AW
    net.t += 5 * 60
    net.log.clear()
    said = [s.strip() for s in net.send("K1ABC", "N0ABC QUERY CALL W1AW?")]
    assert said == ["K1ABC: N0ABC QUERY CALL W1AW?", "N0ABC: K1ABC YES -14 (5M)"]
    # a station it has not heard: no answer at all, not a NO
    net.log.clear()
    assert len(net.send("K1ABC", "N0ABC QUERY CALL JA1XYZ?")) == 1
    # asked of everyone: whoever has heard it answers, once per quarter of an hour
    net.log.clear()
    said = [s.strip() for s in net.send("K1ABC", "@ALLCALL QUERY CALL W1AW?")]
    assert said[0] == "K1ABC: @ALLCALL QUERY CALL W1AW?" and len(said) == 2
    assert said[1].startswith("N0ABC: K1ABC YES -14 (") and said[1].endswith("M)")
    net.log.clear()
    assert len(net.send("K1ABC", "@ALLCALL QUERY CALL W1AW?")) == 1
    net.log.clear()
    assert len(net.send("K1ABC", "N0ABC QUERY CALL W1AW?")) == 2          # asked directly: still answered
    # a portable suffix on the station heard still counts
    net["N0ABC"].heard.clear()
    net.send("W1AW", "HB FN31", auto=False)
    net["N0ABC"].heard["W1AW/P"] = net["N0ABC"].heard.pop("W1AW")
    net["N0ABC"].heard["W1AW/P"].call = "W1AW/P"
    net.log.clear()
    assert len(net.send("K1ABC", "N0ABC QUERY CALL W1AW?")) == 2
    # heard too long ago: silence
    net.t += 121 * 60
    net.log.clear()
    assert len(net.send("K1ABC", "N0ABC QUERY CALL W1AW?")) == 1
    # and through a relay the answer goes back along the path
    net.send("W1AW", "HB FN31", snr=-3, auto=False)
    net.log.clear()
    said = [s.strip() for s in net.send("K1ABC", "W1AW>N0ABC QUERY CALL W1AW?")]
    assert said[:3] == ["K1ABC: W1AW>N0ABC QUERY CALL W1AW?", "W1AW: N0ABC>QUERY CALL W1AW? *DE* K1ABC",
                        "N0ABC: W1AW>K1ABC YES -09 (NOW)"]


def test_how_long_ago_is_worded_as_js8call_does():
    from hertzmes.js8.station import since

    assert [since(s) for s in (0, 14, 15, 44, 59, 60, 3599, 3600, 86399, 86400 * 3)] == \
        ["NOW", "NOW", "15S", "30S", "45S", "1M", "59M", "1H", "23H", "3D"]


def test_groups_setting():
    from hertzmes.js8.station import parse_groups

    assert parse_groups("@net1, ares  @GROUP42;") == {"@NET1", "@ARES", "@GROUP42"}
    assert parse_groups("") == set() and parse_groups(None) == set()
    assert parse_groups("@ALLCALL @HB @TOOLONGNAME @BAD!") == set()     # everyone is in the first two anyway


def test_message_to_a_group_reaches_its_members(tmp_path):
    net = Net(tmp_path, "K1ABC", "W1AW", "N0ABC", "KD2XYZ")
    net["W1AW"].groups = net["N0ABC"].groups = {"@NET1"}
    said = [s.strip() for s in net.send("K1ABC", "@NET1 MSG NET AT 1900Z ON 7078")]
    assert sorted(said[1:]) == ["N0ABC: K1ABC ACK", "W1AW: K1ABC ACK"]
    for call in ("W1AW", "N0ABC"):
        (e,) = net[call].inbox.entries
        assert (e.type, e.to, e.sender, e.text) == (box.UNREAD, "@NET1", "K1ABC", "NET AT 1900Z ON 7078")
    assert net["KD2XYZ"].inbox.entries == [] and net["K1ABC"].inbox.entries == []      # not a member; the sender
    # members also answer a question put to the group
    net.log.clear()
    said = [s.strip() for s in net.send("K1ABC", "@NET1 SNR?", snr=-7)]
    assert sorted(said[1:]) == ["N0ABC: K1ABC SNR -07", "W1AW: K1ABC SNR -07"]
    # a group nobody here belongs to is left alone
    net.log.clear()
    assert len(net.send("K1ABC", "@ARES MSG NOT FOR US")) == 1
    assert len(net["W1AW"].inbox.entries) == 1


def test_mail_held_for_a_group(tmp_path):
    """MSG TO:@GROUP, collected by QUERY MSGS put to the group. Follows JS8Call: the message stays
    held, each station that collects it is noted, and it is offered for 48 hours."""
    net = Net(tmp_path, "K1ABC", "W1AW", "N0ABC", "KD2XYZ")
    for call in ("W1AW", "N0ABC", "KD2XYZ"):
        net[call].groups = {"@NET1"}
    said = [s.strip() for s in net.send("K1ABC", "W1AW MSG TO:@NET1 FUEL AT THE DEPOT")]
    assert said[1:] == ["W1AW: K1ABC ACK"]
    (held,) = net["W1AW"].inbox.entries
    assert (held.type, held.to, held.sender, held.text) == (box.STORE, "@NET1", "K1ABC", "FUEL AT THE DEPOT")

    # asked directly, W1AW has nothing for N0ABC in person...
    net.log.clear()
    assert [s.strip() for s in net.send("N0ABC", "W1AW QUERY MSGS")][1:] == ["W1AW: N0ABC NO"]
    # ...asked as the group, it has; the member holding nothing says so
    net.log.clear()
    said = [s.strip() for s in net.send("N0ABC", "@NET1 QUERY MSGS")]
    assert sorted(said[1:]) == ["KD2XYZ: N0ABC NO", f"W1AW: N0ABC YES MSG ID {held.id}"]
    net.log.clear()
    said = [s.strip() for s in net.send("N0ABC", f"W1AW QUERY MSG {held.id}")]
    assert said[1:] == ["W1AW: N0ABC MSG FUEL AT THE DEPOT FROM K1ABC", "N0ABC: W1AW ACK"]
    (got,) = net["N0ABC"].inbox.entries
    assert (got.type, got.sender, got.text) == (box.UNREAD, "K1ABC", "FUEL AT THE DEPOT")

    # still held for the others, but not offered to N0ABC a second time
    kept = net["W1AW"].inbox.get(held.id)
    assert kept.type == box.STORE and kept.delivered_to == ["N0ABC"]
    assert box.Inbox(tmp_path / "W1AW.json").get(held.id).delivered_to == ["N0ABC"]      # survives a restart
    net.log.clear()
    assert f"W1AW: N0ABC NO" in [s.strip() for s in net.send("N0ABC", "@NET1 QUERY MSGS")]
    net.log.clear()
    said = [s.strip() for s in net.send("KD2XYZ", "@NET1 QUERY MSGS")]
    assert f"W1AW: KD2XYZ YES MSG ID {held.id}" in said
    # anyone may collect a group message, a member or not
    net.log.clear()
    said = [s.strip() for s in net.send("K1ABC", f"W1AW QUERY MSG {held.id}")]
    assert said[1] == "W1AW: K1ABC MSG FUEL AT THE DEPOT FROM K1ABC"
    assert net["W1AW"].inbox.get(held.id).delivered_to == ["N0ABC", "K1ABC"]
    # after two days it is no longer offered
    net.t += 49 * 3600
    net.log.clear()
    assert "W1AW: KD2XYZ NO" in [s.strip() for s in net.send("KD2XYZ", "@NET1 QUERY MSGS")]
    # an inbox file written before group mail existed still loads
    import json
    old = tmp_path / "old.json"
    old.write_text(json.dumps({"next": 5, "entries": [{"id": 4, "type": "STORE", "to": "N0ABC", "sender": "K1ABC",
                                                      "text": "HI", "path": "", "when": 1.0, "snr": 0, "freq": 0}]}))
    assert box.Inbox(old).entries[0].delivered_to == []


def test_base_callsign():
    assert box.base_callsign("K1ABC/P") == "K1ABC" and box.base_callsign("VE3/K1ABC") == "K1ABC"
    assert box.base_callsign("n0abc") == "N0ABC" and box.base_callsign("@ALLCALL") == "@ALLCALL"
