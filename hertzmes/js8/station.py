"""JS8 station logic: joins received frames into messages, tracks who has been
heard, and works out automatic replies. No audio or GUI here.

(Message handling follows JS8Call's conventions; see the package notice.)
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field

from . import inbox as box
from . import varicode as v
from .codec import Decoded

QUERY_REPLIES = (" SNR?", "?", " GRID?", " INFO?", " STATUS?", " HEARING?")
HB_ACK_INTERVAL = 15 * 60.0          # at most one heartbeat acknowledgement per station in this time
ALLCALL_INTERVAL = 15 * 60.0         # and one answer to the same station's question to everyone
CALL_AGE_S = 120 * 60.0              # a station heard longer ago than this no longer counts as heard
_GROUP = re.compile(r"@[A-Z0-9/]{1,8}")
_CALL =r"(?:[A-Z0-9]{1,4}/)?[0-9A-Z]?[0-9A-Z][0-9][A-Z]?[A-Z]?[A-Z]?(?:/[A-Z0-9]{1,4})?"
_RELAY_NEXT = re.compile(r"^(" + _CALL + r")([> ])\b")          # "K1ABC>..." or "K1ABC ...": another hop
_RELAY_FROM = re.compile(r"\s(?:[*]DE[*]|VIA)\s(" + _CALL + r")\b")
_SENDER = re.compile(r"^([A-Z0-9/]+): ?(.*)$", re.S)
_FIRST_WORD = re.compile(r"^(@?[A-Z0-9/]+)(.*)$", re.S)
_ANY_CALL = re.compile(r"(?<![A-Z0-9/])" + _CALL + r"(?![A-Z0-9/])")


def parse_groups(text: str) -> set[str]:
    """The groups in a setting such as "@NET1, ares" (the @ may be left off)."""
    out = set()
    for word in re.split(r"[\s,;]+", (text or "").upper()):
        word = word if word.startswith("@") else "@" + word
        if _GROUP.fullmatch(word) and word not in ("@ALLCALL", "@HB"):
            out.add(word)
    return out


def since(seconds: float) -> str:
    """How long ago, the way JS8Call words it: NOW, 45S, 12M, 3H, 2D."""
    s = int(max(0.0, seconds))
    if s >= 86400:
        return f"{s // 86400}D"
    if s >= 3600:
        return f"{s // 3600}H"
    if s >= 60:
        return f"{s // 60}M"
    return f"{s - s % 15}S" if s >= 15 else "NOW"


@dataclass
class Message:
    """A complete transmission of one or more frames."""
    sender: str = ""
    to: str = ""                 # callsign, @GROUP, or "" for undirected text
    cmd: str = ""                # directed command as JS8Call spells it, e.g. " SNR?"
    num: str = ""
    body: str = ""               # free text after any directed header
    text: str = ""               # everything, as shown on screen
    grid: str = ""
    snr: int = 0
    freq: float = 0.0
    mode: str = "NORMAL"
    when: float = 0.0
    heartbeat: bool = False
    cq: bool = False
    checksum_ok: bool | None = None      # for commands that carry one (MSG, relay, ...)
    complete: bool = True                # False if the first frame was never heard
    frames: int = 1
    relay_path: str = ""                 # way back to the originator of a relayed message, "B>A"

    def is_for(self, mycall: str, groups=("@ALLCALL",)) -> bool:
        return bool(mycall) and (self.to == mycall or self.to in groups)


@dataclass
class Heard:
    call: str
    when: float
    snr: int
    freq: float
    grid: str = ""
    mode: str = "NORMAL"


@dataclass
class _Buffer:
    frames: list = field(default_factory=list)
    decodes: list = field(default_factory=list)
    last: float = 0.0
    started: bool = False        # saw the frame flagged "first"


class Js8Station:
    def __init__(self, mycall: str = "", mygrid: str = ""):
        self.mycall, self.mygrid = mycall.upper(), mygrid
        self.info = ""
        self.status = ""
        self.heard: dict[str, Heard] = {}
        self._buffers: dict[tuple[str, int], _Buffer] = {}
        self.inbox: box.Inbox | None = None      # set by the owner; None = nothing is stored
        self.relay = True                # forward ">" messages and hold "MSG TO:" messages
        self.hb_ack = False              # acknowledge heartbeats
        self.groups: set[str] = set()    # groups this station belongs to, e.g. {"@NET1"}
        self.after_sent = None           # set by reply_for: call once that reply has gone out
        self._hb_acked: dict[str, float] = {}
        self._allcall_answered: dict[str, float] = {}

    # ---- receive -------------------------------------------------------------
    def _key(self, d: Decoded) -> tuple[str, int]:
        """Frames of one transmission share a speed and an audio frequency."""
        for (mode, f), _ in self._buffers.items():
            if mode == d.mode.name and abs(f - d.freq) <= 12:
                return mode, f
        return d.mode.name, int(round(d.freq))

    def on_frame(self, d: Decoded, when: float | None = None):
        """Feed one decoded frame. Returns (frame, message or None): the frame as
        interpreted on its own, and the whole message if this frame completed one."""
        when = time.time() if when is None else when
        frame = v.decode_frame(d.frame, d.flags)
        for key in [k for k, b in self._buffers.items() if when - b.last > 4 * d.mode.slot + 5]:
            del self._buffers[key]                       # sender went quiet mid-message
        key = self._key(d)
        buf = self._buffers.get(key)
        if frame.first or buf is None:
            buf = self._buffers[key] = _Buffer(started=frame.first)
        buf.frames.append(frame)
        buf.decodes.append(d)
        buf.last = when
        msg = None
        if frame.last:
            del self._buffers[key]
            msg = self._assemble(buf, when)
            if msg.sender and msg.sender != self.mycall and v.is_valid_callsign(msg.sender)[0]:
                old = self.heard.get(msg.sender)
                self.heard[msg.sender] = Heard(msg.sender, when, msg.snr, msg.freq,
                                               msg.grid or (old.grid if old else ""), msg.mode)
        return frame, msg

    def _assemble(self, buf: _Buffer, when: float) -> Message:
        frames = buf.frames
        d0 = buf.decodes[0]
        m = Message(text="".join(f.message for f in frames).strip(), freq=d0.freq,
                    mode=d0.mode.name, when=when, complete=buf.started, frames=len(frames),
                    snr=int(round(sum(d.snr for d in buf.decodes) / len(buf.decodes))))
        rest = frames
        f0 = frames[0]
        if f0.kind == v.HEARTBEAT:
            m.sender, m.grid = f0.compound, f0.extra
            m.heartbeat, m.cq = not f0.is_alt, f0.is_alt
            m.to = "@ALLCALL" if f0.is_alt else "@HB"
            rest = frames[1:]
        elif f0.kind == v.DIRECTED:
            m.sender, m.to, m.cmd = f0.directed[0], f0.directed[1], f0.directed[2]
            m.num = f0.directed[3] if len(f0.directed) > 3 else ""
            rest = frames[1:]
        elif f0.kind == v.COMPOUND:
            m.sender, m.grid = f0.compound, f0.extra.strip()
            rest = frames[1:]
            if rest and rest[0].kind == v.COMPOUND_DIRECTED:
                parts = rest[0].directed
                m.to, m.cmd = parts[1], parts[2] if len(parts) > 2 else ""
                m.num = parts[3] if len(parts) > 3 else ""
                rest = rest[1:]
        m.body = "".join(f.message for f in rest if f.kind == v.DATA)
        if not m.sender:                                 # plain text: "CALL: TEXT" by convention
            hit = _SENDER.match(m.body)
            if hit and v.is_valid_callsign(hit.group(1))[0]:
                m.sender, m.body = hit.group(1), hit.group(2)
                word = _FIRST_WORD.match(m.body)
                if word and (word.group(1).startswith("@") or word.group(1) == self.mycall):
                    m.to, m.body = word.group(1), word.group(2)
        if m.cmd and v._CHECKSUM_CMDS.get(v.DIRECTED_CMDS.get(m.cmd, -99)) == 16 and m.body:
            text, _, check = m.body.strip().rpartition(" ")
            m.checksum_ok = bool(text) and v.checksum16_valid(check, text)
            if m.checksum_ok:
                m.body = text
        m.body = m.body.strip()
        return m

    # ---- transmit ---------------------------------------------------------------
    def frames_for(self, text: str, selected: str = "", normal_speed: bool = True):
        """Frames for an outgoing message, plus the text as receivers will show it."""
        text = v.clean_text(text).strip()
        frames = v.build_frames(self.mycall, self.mygrid[:4].upper(), selected, text,
                                normal_speed=normal_speed)
        shown = "".join(v.decode_frame(f, flags).message for f, flags in frames).strip()
        return frames, shown

    # ---- relayed and stored messages (JS8Call's conventions) -------------------------
    @staticmethod
    def _relay_calls(sender: str, text: str) -> list[str]:
        """Stations a relayed message came through, nearest first, originator last."""
        calls = [sender]
        for hit in _RELAY_FROM.finditer(text):
            calls.insert(1, hit.group(1))
        return calls

    def _unwrap(self, m: Message) -> Message:
        """A relayed message that ends here and carries a command ("W1AW>N0ABC MSG ...",
        "W1AW>N0ABC SNR?") is treated as that command, remembering the way back."""
        if m.cmd != ">" or m.to != self.mycall or not m.sender or _RELAY_NEXT.match(m.body) \
                or m.body.startswith("ACK"):
            return m
        words = m.body.split(" ")
        first = words[0]
        if first not in v.DIRECTED_CMDS and " " + first in v.DIRECTED_CMDS:
            first = " " + first
            words = words[1:]
            if first == " MSG" and words and words[0].startswith("TO:"):
                first = " MSG TO:"
                words = words[1:] if words[0] == "TO:" else [words[0][3:]] + words[1:]
            elif first == " QUERY" and words and words[0] in ("MSGS", "MSGS?", "CALL"):
                first += " " + words[0].rstrip("?")
                words = words[1:]
        if v.DIRECTED_CMDS.get(first) not in v.AUTOREPLY_CMDS:
            return m
        inner = Message(**{**m.__dict__, "cmd": first, "body": " ".join(words)})
        inner.relay_path = ">".join(self._relay_calls(m.sender, m.body))
        return inner

    def receive(self, m: Message) -> box.Entry | None:
        """Bookkeeping that happens whether or not automatic replies are on: a message
        sent with MSG to this station, or to a group it belongs to, goes into the inbox.
        Returns the new entry."""
        if self.inbox is None or not m.complete or m.checksum_ok is False or not m.sender \
                or m.sender == self.mycall:
            return None
        m = self._unwrap(m)
        if m.cmd != " MSG" or not m.body or not (m.to == self.mycall or m.to in self.groups):
            return None
        calls = self._relay_calls(m.sender, m.body)
        origin = calls[-1]
        text = _RELAY_FROM.sub("", m.body).strip() if len(calls) > 1 else m.body
        hit = re.search(r"^(.*)\sFROM\s(" + _CALL + r")$", text, re.S)      # collected from a store
        if hit and len(calls) == 1:
            text, origin = hit.group(1).strip(), hit.group(2)
        return self.inbox.append(box.UNREAD, m.to, origin, text,
                                 ">".join(calls) if len(calls) > 1 else "", m.when, m.snr, int(m.freq))

    def reply_for(self, m: Message, now: float | None = None) -> str | None:
        """The automatic answer JS8 stations give. Sets `after_sent` when something has
        to happen once the reply is on the air (a stored message counts as delivered)."""
        self.after_sent = None
        now = time.time() if now is None else now
        if not m.complete or not m.sender or m.sender == self.mycall or m.checksum_ok is False:
            return None
        if m.heartbeat:
            return self._heartbeat_ack(m, now)
        to_me = m.to == self.mycall
        to_all, in_group = m.to == "@ALLCALL", m.to in self.groups
        if to_me and m.cmd == ">" and self.relay:
            hop = _RELAY_NEXT.match(m.body)
            if hop:                                      # not for us: pass it on, saying who it is from
                return f"{hop.group(1)}>{m.body[hop.end():]} *DE* {m.sender}"
            if m.body.startswith("ACK"):
                return None
            inner = self._unwrap(m)
            if inner is m:                               # plain relayed text for us: confirm it arrived
                return ">".join(self._relay_calls(m.sender, m.body)) + " ACK"
            m = inner
        via = m.relay_path if ">" in m.relay_path else m.sender
        if m.cmd == " MSG" and (to_me or in_group):
            return f"{via} ACK"
        if m.cmd == " MSG TO:" and to_me and self.relay and self.inbox is not None:
            dest, _, text = m.body.partition(" ")
            if not dest or not text.strip():
                return None
            calls = self._relay_calls(m.sender, text)
            self.inbox.append(box.STORE, box.base_callsign(dest), m.sender, text.strip(),
                              ">".join(calls) if len(calls) > 1 else "", m.when, m.snr, int(m.freq))
            return f"{via} ACK"
        if m.cmd == " QUERY MSGS" and self.inbox is not None and (to_me or to_all or in_group):
            who = via.split(">")[-1]
            mid = self.inbox.next_for(who)
            if mid == -1 and in_group:                   # asked of the group: anything held for the group?
                mid = self.inbox.next_for_group(m.to, who, now)
            if mid != -1:
                return f"{via} YES MSG ID {mid}"
            return None if to_all else f"{via} NO"
        if m.cmd == " QUERY" and (to_me or in_group) and self.inbox is not None:
            words = m.body.split()
            if len(words) < 2 or words[0] != "MSG" or not words[1].isdigit():
                return None
            who = via.split(">")[-1]
            e = self.inbox.get(int(words[1]))
            if e is None or e.type not in (box.STORE, box.DELIVERED) or not e.text.strip():
                return None
            for_group = e.to.startswith("@")             # mail for a group may be collected by anyone
            if not for_group and e.to not in (who, box.base_callsign(who)):
                return None
            inbox, mid = self.inbox, e.id
            if for_group:                                # it stays held for the other members
                self.after_sent = lambda: inbox.mark_group_delivered(mid, who)
            else:
                self.after_sent = lambda: inbox.set_type(mid, box.DELIVERED)
            return f"{via} MSG {e.text.strip()} FROM {e.sender}"
        if m.cmd == " QUERY CALL" and (to_me or to_all or in_group):
            return self._heard_reply(m, via, to_all, now)
        if not (to_me or in_group) or m.cmd not in QUERY_REPLIES:
            return None
        to = via
        if m.cmd in (" SNR?", "?"):
            return f"{to} SNR {v.format_snr(m.snr)}"
        if m.cmd == " GRID?":
            return f"{to} GRID {self.mygrid[:4].upper()}" if self.mygrid else None
        if m.cmd == " INFO?":
            return f"{to} INFO {self.info}" if self.info else None
        if m.cmd == " STATUS?":
            return f"{to} STATUS {self.status}" if self.status else None
        calls = sorted(self.heard.values(), key=lambda h: -h.when)[:4]
        return f"{to} HEARING {' '.join(h.call for h in calls)}" if calls else None

    def _heard_reply(self, m: Message, via: str, to_all: bool, now: float) -> str | None:
        """QUERY CALL: "can you hear K1ABC?" Answered only with YES, its report and how long
        ago; a station that has not heard it says nothing."""
        hit = _ANY_CALL.search(m.body.upper())
        if not hit:
            return None
        want = hit.group(0)
        if to_all and now - self._allcall_answered.get(m.sender, -1e12) < ALLCALL_INTERVAL:
            return None
        for h in sorted(self.heard.values(), key=lambda h: -h.when):
            if now - h.when < CALL_AGE_S and want in (h.call, box.base_callsign(h.call)):
                if to_all:
                    self._allcall_answered[m.sender] = now
                return f"{via} YES {v.format_snr(h.snr)} ({since(now - h.when)})"
        return None

    def _heartbeat_ack(self, m: Message, now: float) -> str | None:
        if not self.hb_ack or self._buffers:             # never talk over a message still arriving
            return None
        if now - self._hb_acked.get(m.sender, -1e12) < HB_ACK_INTERVAL:
            return None
        self._hb_acked[m.sender] = now
        mid = self.inbox.next_for(m.sender) if self.inbox is not None else -1
        extra = f" MSG ID {mid}" if mid != -1 else ""
        return f"{m.sender} HEARTBEAT SNR {v.format_snr(m.snr)}{extra}"
