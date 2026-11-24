"""Where things are on each amateur band, for someone turning the tuning knob: which part is
for Morse, which for digital modes, which for speech, and which parts a given United States
licence class may use at all.

Two kinds of information are kept apart here, because they have different standing:

  RULES   what each licence class may transmit where: the FCC's rules (47 CFR 97.301,
          97.305, 97.307) as set out on ARRL's "US Amateur Radio Frequency Allocations" page
          (arrl.org/frequency-allocations), read 2026-11-23.
  USUAL   how each band is shared out by agreement: the ARRL band plan (arrl.org/band-plan),
          read the same day. It is voluntary. Where a line says "from memory", it is common
          practice that page does not list (the FT8 frequencies, mostly).

Morse may be sent anywhere a licence may transmit at all; "CW" below means the part of a band
kept for it by custom. Nothing here needs Qt.
"""

from __future__ import annotations

from dataclasses import dataclass

CLASSES = ("novice", "technician", "general", "advanced", "extra")
CLASS_NAMES = {"novice": "Novice", "technician": "Technician", "general": "General", "advanced": "Advanced",
               "extra": "Amateur Extra"}
N, T, G, A, E = CLASSES
GAE, TGAE = (G, A, E), (T, G, A, E)

# what a rule lets a class send in a stretch of band
CW_ONLY, DATA, PHONE, ALL = "cw", "data", "phone", "all"     # DATA = Morse and RTTY/data; PHONE = Morse, speech, pictures
# what a stretch is used for (these also choose its colour)
CW, DIGITAL, VOICE, FM, REPEATER, SATELLITE, BEACON, MIXED, OTHER = (
    "cw", "digital", "phone", "fm", "repeater", "satellite", "beacon", "mixed", "other")
KIND_NAMES = {CW: "CW", DIGITAL: "DIGITAL", VOICE: "PHONE", FM: "FM SIMPLEX", REPEATER: "REPEATERS",
              SATELLITE: "SATELLITES", BEACON: "BEACONS", MIXED: "ALL MODES", OTHER: "OTHER USES",
              "cw+digital": "CW / DIGITAL"}


def hz(mhz: float) -> int:
    return int(round(mhz * 1e6))


@dataclass(frozen=True)
class Band:
    name: str                   # "20 m"
    lo: int
    hi: int
    rules: dict                 # class -> [(lo MHz, hi MHz, CW_ONLY | DATA | PHONE | ALL)]
    usual: tuple = ()           # (lo MHz, hi MHz, kind, note)
    spots: tuple = ()           # (MHz, what, mode needed: CW_ONLY | DATA | PHONE)
    note: str = ""              # said under the plan, whatever the class
    class_notes: dict | None = None     # class -> a note of its own


def _same(classes, ranges) -> dict:
    return {c: ranges for c in classes}


HF_LOW_POWER = "Novice and Technician licensees are limited to 200 W PEP on HF."

BANDS: tuple[Band, ...] = (
    Band("160 m", hz(1.8), hz(2.0), _same(GAE, [(1.800, 2.000, ALL)]),
         usual=((1.800, 1.810, DIGITAL, "digital modes"), (1.810, 1.843, CW, ""),
                (1.843, 2.000, VOICE, "SSB, SSTV and other wide modes; beacons at the very top")),
         spots=((1.810, "CW QRP", CW_ONLY), (1.840, "FT8 (from memory)", DATA), (1.910, "SSB QRP", PHONE))),
    Band("80 m", hz(3.5), hz(4.0),
         {N: [(3.525, 3.600, CW_ONLY)], T: [(3.525, 3.600, CW_ONLY)],
          G: [(3.525, 3.600, DATA), (3.800, 4.000, PHONE)], A: [(3.525, 3.600, DATA), (3.700, 4.000, PHONE)],
          E: [(3.500, 3.600, DATA), (3.600, 4.000, PHONE)]},
         usual=((3.570, 3.600, DIGITAL, "RTTY and data"),),
         spots=((3.573, "FT8 (from memory)", DATA), (3.590, "RTTY / data DX", DATA), (3.790, "DX window to 3.800", PHONE),
                (3.845, "SSTV", PHONE), (3.885, "AM calling", PHONE)),
         note=HF_LOW_POWER),
    Band("60 m", hz(5.3305), hz(5.4063), _same(GAE, [(5.3305, 5.3333, ALL), (5.3465, 5.3493, ALL),
                                                    (5.3515, 5.3665, ALL), (5.3715, 5.3743, ALL),
                                                    (5.4035, 5.4063, ALL)]),
         usual=((5.3305, 5.3333, MIXED, "channel: USB dial 5330.5 kHz; CW and digital centred on 5332.0"),
                (5.3465, 5.3493, MIXED, "channel: USB dial 5346.5 kHz; CW and digital centred on 5348.0"),
                (5.3515, 5.3665, MIXED, "15 kHz for low power: 9.15 W ERP at most"),
                (5.3715, 5.3743, MIXED, "channel: USB dial 5371.5 kHz; CW and digital centred on 5373.0"),
                (5.4035, 5.4063, MIXED, "channel: USB dial 5403.5 kHz; CW and digital centred on 5405.0")),
         note="Shared with government stations, which come first. USB speech no wider than 2.8 kHz, CW, RTTY and "
              "data; one signal at a time on a channel; 100 W ERP at most on the four channels."),
    Band("40 m", hz(7.0), hz(7.3),
         {N: [(7.025, 7.125, CW_ONLY)], T: [(7.025, 7.125, CW_ONLY)],
          G: [(7.025, 7.125, DATA), (7.175, 7.300, PHONE)], A: [(7.025, 7.125, DATA), (7.125, 7.300, PHONE)],
          E: [(7.000, 7.125, DATA), (7.125, 7.300, PHONE)]},
         usual=((7.070, 7.125, DIGITAL, "RTTY and data (the ARRL plan says 7.080 up; PSK31 and FT8 sit just below, "
                                        "from 7.070: from memory)"),),
         spots=((7.040, "RTTY / data DX", DATA), (7.074, "FT8 (from memory)", DATA), (7.171, "SSTV", PHONE),
                (7.290, "AM calling", PHONE)),
         note=HF_LOW_POWER),
    Band("30 m", hz(10.1), hz(10.15), _same(GAE, [(10.100, 10.150, DATA)]),
         usual=((10.130, 10.150, DIGITAL, "RTTY 10.130 to 10.140, packet above"),),
         spots=((10.136, "FT8 (from memory)", DATA),),
         note="200 W PEP at most on this band, and no speech."),
    Band("20 m", hz(14.0), hz(14.35),
         {G: [(14.025, 14.150, DATA), (14.225, 14.350, PHONE)], A: [(14.025, 14.150, DATA), (14.175, 14.350, PHONE)],
          E: [(14.000, 14.150, DATA), (14.150, 14.350, PHONE)]},
         usual=((14.070, 14.0995, DIGITAL, "RTTY 14.070 to 14.095, packet above"),
                (14.0995, 14.1005, BEACON, "the NCDXF beacons on 14.100: keep clear"),
                (14.1005, 14.112, DIGITAL, "packet")),
         spots=((14.074, "FT8 (from memory)", DATA), (14.230, "SSTV", PHONE), (14.286, "AM calling", PHONE))),
    Band("17 m", hz(18.068), hz(18.168), _same(GAE, [(18.068, 18.110, DATA), (18.110, 18.168, PHONE)]),
         usual=((18.100, 18.110, DIGITAL, "RTTY 18.100 to 18.105, packet above"),),
         spots=((18.100, "FT8 (from memory)", DATA),)),
    Band("15 m", hz(21.0), hz(21.45),
         {N: [(21.025, 21.200, CW_ONLY)], T: [(21.025, 21.200, CW_ONLY)],
          G: [(21.025, 21.200, DATA), (21.275, 21.450, PHONE)], A: [(21.025, 21.200, DATA), (21.225, 21.450, PHONE)],
          E: [(21.000, 21.200, DATA), (21.200, 21.450, PHONE)]},
         usual=((21.070, 21.110, DIGITAL, "RTTY and data"),),
         spots=((21.074, "FT8 (from memory)", DATA), (21.340, "SSTV", PHONE)),
         note=HF_LOW_POWER),
    Band("12 m", hz(24.89), hz(24.99), _same(GAE, [(24.890, 24.930, DATA), (24.930, 24.990, PHONE)]),
         usual=((24.915, 24.930, DIGITAL, "RTTY and packet (the ARRL plan says 24.920 up; FT8 is on 24.915: from "
                                          "memory)"),),
         spots=((24.915, "FT8 (from memory)", DATA),)),
    Band("10 m", hz(28.0), hz(29.7),
         {N: [(28.000, 28.300, DATA), (28.300, 28.500, PHONE)], T: [(28.000, 28.300, DATA), (28.300, 28.500, PHONE)],
          G: [(28.000, 28.300, DATA), (28.300, 29.700, PHONE)], A: [(28.000, 28.300, DATA), (28.300, 29.700, PHONE)],
          E: [(28.000, 28.300, DATA), (28.300, 29.700, PHONE)]},
         usual=((28.000, 28.070, CW, ""), (28.070, 28.150, DIGITAL, "RTTY and data"), (28.150, 28.190, CW, ""),
                (28.200, 28.300, BEACON, "beacons"), (28.300, 29.000, VOICE, "SSB"), (29.000, 29.200, VOICE, "AM"),
                (29.200, 29.300, VOICE, ""), (29.300, 29.510, SATELLITE, "satellite links"),
                (29.520, 29.590, REPEATER, "FM repeater inputs"), (29.590, 29.610, FM, "FM simplex on 29.600"),
                (29.610, 29.700, REPEATER, "FM repeater outputs")),
         spots=((28.074, "FT8 (from memory)", DATA), (28.680, "SSTV", PHONE), (29.600, "FM simplex calling", PHONE)),
         note=HF_LOW_POWER,
         class_notes={N: "Speech on 28.300 to 28.500 is SSB only on this license.",
                      T: "Speech on 28.300 to 28.500 is SSB only on this license."}),
    Band("6 m", hz(50.0), hz(54.0), _same(TGAE, [(50.0, 50.1, CW_ONLY), (50.1, 54.0, ALL)]),
         usual=((50.0, 50.1, CW, "CW only by rule; beacons 50.060 to 50.080"),
                (50.1, 50.3, VOICE, "SSB and CW; DX window 50.100 to 50.125"), (50.3, 50.6, MIXED, "all modes"),
                (50.6, 50.8, DIGITAL, "non-voice modes"), (50.8, 51.0, OTHER, "radio remote control"),
                (51.0, 51.1, VOICE, "Pacific DX window"), (51.12, 51.48, REPEATER, "repeater inputs"),
                (51.5, 51.6, FM, "FM simplex"), (51.62, 51.98, REPEATER, "repeater outputs"),
                (52.0, 52.48, REPEATER, "repeater inputs"),
                (52.5, 52.98, REPEATER, "repeater outputs; 52.525 and 52.540 are FM simplex"),
                (53.0, 53.48, REPEATER, "repeater inputs"), (53.5, 53.98, REPEATER, "repeater outputs")),
         spots=((50.125, "SSB calling", PHONE), (50.313, "FT8 (from memory)", DATA), (50.620, "packet calling", DATA),
                (52.525, "FM simplex calling", PHONE))),
    Band("2 m", hz(144.0), hz(148.0), _same(TGAE, [(144.0, 144.1, CW_ONLY), (144.1, 148.0, ALL)]),
         usual=((144.00, 144.10, CW, "CW only by rule; EME and weak signals"),
                (144.10, 144.275, VOICE, "SSB: EME and weak signals; calling on 144.200"),
                (144.275, 144.30, BEACON, "propagation beacons"),
                (144.30, 144.50, SATELLITE, "OSCAR sub-band (APRS is on 144.390: from memory)"),
                (144.50, 144.60, OTHER, "linear translator inputs"), (144.60, 144.90, REPEATER, "FM repeater inputs"),
                (144.90, 145.10, FM, "weak signal and FM simplex; packet on 145.01 to 145.09"),
                (145.10, 145.20, OTHER, "linear translator outputs"), (145.20, 145.50, REPEATER, "FM repeater outputs"),
                (145.50, 145.80, MIXED, "miscellaneous and experimental modes"),
                (145.80, 146.00, SATELLITE, "OSCAR sub-band"), (146.01, 146.37, REPEATER, "repeater inputs"),
                (146.40, 146.58, FM, "FM simplex; 146.520 is the national calling frequency"),
                (146.61, 147.39, REPEATER, "repeater outputs"), (147.42, 147.57, FM, "FM simplex"),
                (147.60, 147.99, REPEATER, "repeater inputs")),
         spots=((144.200, "SSB calling", PHONE), (144.390, "APRS (from memory)", DATA),
                (145.800, "space station downlink (from memory)", PHONE), (146.520, "FM simplex calling", PHONE))),
    Band("1.25 m", hz(222.0), hz(225.0), _same(CLASSES, [(222.0, 225.0, ALL)]),
         usual=((222.00, 222.15, VOICE, "weak-signal CW and SSB; calling on 222.100"),
                (222.15, 222.25, OTHER, "as the local coordinator decides"),
                (222.25, 223.38, REPEATER, "FM repeater inputs"), (223.40, 223.52, FM, "FM simplex"),
                (223.52, 223.64, DIGITAL, "digital, packet"), (223.64, 223.70, OTHER, "links and control"),
                (223.71, 223.85, OTHER, "local option: FM simplex, packet, repeater outputs"),
                (223.85, 224.98, REPEATER, "repeater outputs")),
         spots=((222.100, "SSB and CW calling", PHONE),),
         class_notes={N: "Novice licensees are limited to 25 W PEP on this band."}),
    Band("70 cm", hz(420.0), hz(450.0), _same(TGAE, [(420.0, 450.0, ALL)]),
         usual=((420.0, 426.0, OTHER, "amateur television, control links, experimental"),
                (426.0, 432.0, OTHER, "amateur television simplex"), (432.00, 432.10, CW, "EME and weak-signal CW"),
                (432.10, 432.30, MIXED, "mixed modes and weak signals; calling on 432.100"),
                (432.30, 432.40, BEACON, "propagation beacons"), (432.40, 433.00, MIXED, "mixed modes and weak signals"),
                (433.0, 435.0, OTHER, "auxiliary and repeater links"), (435.0, 438.0, SATELLITE, "satellites only"),
                (438.0, 442.0, OTHER, "amateur television repeater input, repeater links"),
                (442.0, 445.0, REPEATER, "repeater inputs and outputs (local option)"),
                (445.0, 447.0, FM, "simplex, links and repeaters (local option); 446.000 is the national simplex "
                                   "frequency"),
                (447.0, 450.0, REPEATER, "repeater inputs and outputs (local option)")),
         spots=((432.100, "SSB and CW calling", PHONE), (446.000, "FM simplex calling", PHONE)),
         note="Power is restricted near some military sites on this band."),
)
BY_NAME = {b.name: b for b in BANDS}


def band_of(freq_hz: int) -> Band | None:
    return next((b for b in BANDS if b.lo <= freq_hz <= b.hi), None)


@dataclass(frozen=True)
class Segment:
    lo: int                     # Hz
    hi: int
    kind: str                   # a key of KIND_NAMES, or "closed"
    note: str = ""
    allowed: str = ""           # CW_ONLY, DATA, PHONE or ALL: what the rule lets this class send here
    owners: tuple = ()          # for a closed stretch: the classes that may use it (none: not an amateur allocation)

    @property
    def label(self) -> str:
        return KIND_NAMES.get(self.kind, self.kind.upper())


@dataclass(frozen=True)
class Plan:
    band: Band
    licence: str                # the class it was worked out for
    open: tuple                 # Segments this class may use, in order
    closed: tuple               # Segments of the band it may not
    spots: tuple                # (Hz, what) this class may use
    notes: tuple                # lines to show underneath


def _rule_at(band: Band, licence: str, a: int, b: int) -> str:
    for lo, hi, mode in band.rules.get(licence, ()):
        if hz(lo) <= a and b <= hz(hi):
            return mode
    return ""


def plan(band: Band | str, licence: str) -> Plan:
    """A band as one licence class sees it. An unknown or empty class is taken as Amateur
    Extra, which may use everything."""
    if isinstance(band, str):
        band = BY_NAME[band]
    cls = licence if licence in CLASSES else E
    usual = [(hz(lo), hz(hi), kind, note) for lo, hi, kind, note in band.usual]
    digital = [u for u in usual if u[2] == DIGITAL]
    cuts = {band.lo, band.hi}
    for rules in band.rules.values():
        for lo, hi, _ in rules:
            cuts.update((hz(lo), hz(hi)))
    for lo, hi, _k, _n in usual:
        cuts.update((lo, hi))
    edges = sorted(c for c in cuts if band.lo <= c <= band.hi)
    open_, closed = [], []
    for a, b in zip(edges, edges[1:]):
        mode = _rule_at(band, cls, a, b)
        if not mode:
            owners = tuple(c for c in CLASSES if _rule_at(band, c, a, b))
            piece = Segment(a, b, "closed", owners=owners)
            if closed and closed[-1].hi == a and closed[-1].owners == owners:
                closed[-1] = Segment(closed[-1].lo, b, "closed", owners=owners)
            else:
                closed.append(piece)
            continue
        use = next(((k, n) for lo, hi, k, n in usual if lo <= a and b <= hi), None)
        if mode == CW_ONLY:
            kind, note = (BEACON, use[1]) if use and use[0] == BEACON else (CW, "")
            if not note:
                note = use[1] if use and use[0] == CW else "CW only on this license here"
        elif mode == DATA:
            if use and use[0] in (CW, DIGITAL, BEACON):
                kind, note = use
            elif digital and b <= min(d[0] for d in digital):
                kind, note = CW, ""                          # below where the digital modes start: Morse by custom
            else:
                kind, note = "cw+digital", "both are allowed; less used" if digital else ""
        elif mode == PHONE:
            kind, note = (use if use and use[0] in (VOICE, FM, REPEATER, SATELLITE, BEACON, MIXED, OTHER)
                          else (VOICE, ""))
        else:
            kind, note = use if use else (MIXED, "")
        if open_ and open_[-1].hi == a and (open_[-1].kind, open_[-1].note, open_[-1].allowed) == (kind, note, mode):
            open_[-1] = Segment(open_[-1].lo, b, kind, note, mode)
        else:
            open_.append(Segment(a, b, kind, note, mode))

    def may(f: int, need: str) -> bool:
        mode = next((s.allowed for s in open_ if s.lo <= f <= s.hi), "")
        return bool(mode) and (mode == ALL or need == CW_ONLY or mode == need)

    spots = tuple((hz(f), what) for f, what, need in band.spots if may(hz(f), need))
    notes = [n for n in (band.note, (band.class_notes or {}).get(cls, "")) if n]
    if not open_:
        notes.insert(0, f"A {CLASS_NAMES[cls]} license has no privileges on {band.name}.")
    return Plan(band, cls, tuple(open_), tuple(closed), spots, tuple(notes))


def owners_text(owners: tuple) -> str:
    """Who may use a stretch that this class may not."""
    if not owners:
        return "not an amateur allocation"
    names = [CLASS_NAMES[c] for c in owners]
    return (names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]) + " only"


def mhz(f: int) -> str:
    """A frequency as it is said: 14.070, 5.3305, 146.520."""
    text = f"{f / 1e6:.4f}"
    return text[:-1] if text.endswith("0") else text
