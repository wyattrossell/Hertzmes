"""What the two characters of an APRS symbol mean, and what to draw for them.

Every APRS position carries a symbol: a table character and a code character, written here
in that order as `ax25.Report.symbol` has them ("/>" is a car). The table is `/` (the
primary table), `\\` (the alternate table), or a digit or capital letter, which means the
alternate table's symbol with that character written over it ("S#" is a digipeater marked S).

`describe` gives the name, `shape` one of a few kinds of picture for a map that does not
carry the hundred and ninety little drawings, and `CHOICES` is the short list an operator
picks their own station's symbol from. No Qt.

THE TABLE IS FROM MEMORY of the symbol tables in the APRS Protocol Reference 1.0.1
(appendix 2) and of the later list kept at aprs.org (symbolsX.txt). No page was read while
it was written. It holds the symbols in common use, not all of them; the everyday ones (car,
house, person, digipeater, weather station, truck, van, boat, aircraft, balloon) are the
ones every APRS program agrees on. A symbol that is not in it has no name here and is drawn
as a dot.
"""

from __future__ import annotations

SHAPES = ("car", "house", "person", "digi", "weather", "boat", "air", "balloon", "dot")

# symbol -> (name, shape)
_TABLE: dict[str, tuple[str, str]] = {
    # ---- the primary table ----
    "/!": ("Police station", "house"),
    "/#": ("Digipeater", "digi"),
    "/$": ("Telephone", "dot"),
    "/%": ("DX cluster", "digi"),
    "/&": ("HF gateway", "digi"),
    "/'": ("Small aircraft", "air"),
    "/(": ("Mobile satellite station", "dot"),
    "/)": ("Wheelchair", "person"),
    "/*": ("Snowmobile", "car"),
    "/+": ("Red Cross", "house"),
    "/,": ("Scouts", "person"),
    "/-": ("House", "house"),
    "/.": ("X: a marked spot", "dot"),
    "//": ("Red dot", "dot"),
    "/:": ("Fire", "dot"),
    "/;": ("Camp, portable station", "house"),
    "/<": ("Motorcycle", "car"),
    "/=": ("Train", "car"),
    "/>": ("Car", "car"),
    "/?": ("File server", "digi"),
    "/@": ("Hurricane forecast", "weather"),
    "/A": ("Aid station", "house"),
    "/B": ("Bulletin board (BBS)", "digi"),
    "/C": ("Canoe", "boat"),
    "/E": ("Eyeball: an event", "dot"),
    "/F": ("Tractor", "car"),
    "/G": ("Grid square", "dot"),
    "/H": ("Hotel", "house"),
    "/I": ("Internet station (TCP/IP)", "digi"),
    "/K": ("School", "house"),
    "/L": ("Computer user", "dot"),
    "/N": ("Traffic net station (NTS)", "dot"),
    "/O": ("Balloon", "balloon"),
    "/P": ("Police", "car"),
    "/R": ("Camper (RV)", "car"),
    "/S": ("Space shuttle", "air"),
    "/T": ("SSTV", "dot"),
    "/U": ("Bus", "car"),
    "/V": ("Amateur television", "dot"),
    "/W": ("Weather service site", "weather"),
    "/X": ("Helicopter", "air"),
    "/Y": ("Sailing boat", "boat"),
    "/[": ("Person on foot", "person"),
    "/\\": ("Triangle: direction finding", "dot"),
    "/]": ("Post office", "house"),
    "/^": ("Large aircraft", "air"),
    "/_": ("Weather station", "weather"),
    "/`": ("Dish antenna", "dot"),
    "/a": ("Ambulance", "car"),
    "/b": ("Bicycle", "person"),
    "/c": ("Incident command post", "house"),
    "/d": ("Fire station", "house"),
    "/e": ("Horse rider", "person"),
    "/f": ("Fire engine", "car"),
    "/g": ("Glider", "air"),
    "/h": ("Hospital", "house"),
    "/i": ("Island on the air (IOTA)", "dot"),
    "/j": ("Jeep", "car"),
    "/k": ("Truck", "car"),
    "/l": ("Laptop", "dot"),
    "/m": ("Mic-E repeater", "digi"),
    "/n": ("Packet node", "digi"),
    "/o": ("Emergency operations centre", "house"),
    "/p": ("Rover (a dog)", "person"),
    "/r": ("Repeater", "digi"),
    "/s": ("Power boat, ship", "boat"),
    "/t": ("Truck stop", "house"),
    "/u": ("Articulated lorry (18-wheeler)", "car"),
    "/v": ("Van", "car"),
    "/w": ("Water station", "dot"),
    "/y": ("House with a beam antenna", "house"),
    # ---- the alternate table ----
    "\\!": ("Emergency", "dot"),
    "\\#": ("Digipeater (alternate)", "digi"),
    "\\$": ("Bank, cash machine", "house"),
    "\\&": ("Gateway (igate)", "digi"),
    "\\'": ("Crash site", "dot"),
    "\\(": ("Cloudy", "weather"),
    "\\*": ("Snow", "weather"),
    "\\+": ("Church", "house"),
    "\\,": ("Scouts", "person"),
    "\\-": ("House with an HF station", "house"),
    "\\.": ("Position not known", "dot"),
    "\\0": ("Circle: voice-over-internet node", "digi"),
    "\\9": ("Fuel station", "house"),
    "\\:": ("Hail", "weather"),
    "\\;": ("Park, picnic place", "dot"),
    "\\<": ("Weather advisory", "weather"),
    "\\>": ("Car (alternate)", "car"),
    "\\?": ("Information point", "dot"),
    "\\@": ("Hurricane, tropical storm", "weather"),
    "\\A": ("Box", "dot"),
    "\\B": ("Blowing snow", "weather"),
    "\\C": ("Coast guard", "boat"),
    "\\D": ("Drizzle", "weather"),
    "\\E": ("Smoke", "weather"),
    "\\F": ("Freezing rain", "weather"),
    "\\G": ("Snow shower", "weather"),
    "\\H": ("Haze", "weather"),
    "\\I": ("Rain shower", "weather"),
    "\\J": ("Lightning", "weather"),
    "\\K": ("Handheld radio", "person"),
    "\\L": ("Lighthouse", "dot"),
    "\\N": ("Navigation buoy", "dot"),
    "\\O": ("Rocket", "air"),
    "\\P": ("Parking", "dot"),
    "\\Q": ("Earthquake", "dot"),
    "\\R": ("Restaurant", "house"),
    "\\S": ("Satellite", "dot"),
    "\\T": ("Thunderstorm", "weather"),
    "\\U": ("Sunny", "weather"),
    "\\V": ("Navigation beacon (VORTAC)", "dot"),
    "\\W": ("Weather service site (alternate)", "weather"),
    "\\X": ("Pharmacy", "house"),
    "\\[": ("Wall cloud", "weather"),
    "\\^": ("Aircraft (alternate)", "air"),
    "\\_": ("Weather station with a digipeater", "weather"),
    "\\`": ("Rain", "weather"),
    "\\a": ("Emergency service group (ARES, RACES ...)", "dot"),
    "\\b": ("Blowing dust or sand", "weather"),
    "\\c": ("Civil defence", "dot"),
    "\\d": ("DX spot", "dot"),
    "\\e": ("Sleet", "weather"),
    "\\f": ("Funnel cloud", "weather"),
    "\\g": ("Gale", "weather"),
    "\\h": ("Radio shop", "house"),
    "\\i": ("Indoor digipeater", "digi"),
    "\\j": ("Road works", "dot"),
    "\\k": ("Off-road car (SUV)", "car"),
    "\\n": ("Triangle", "dot"),
    "\\o": ("Small circle", "dot"),
    "\\p": ("Partly cloudy", "weather"),
    "\\r": ("Toilets", "dot"),
    "\\s": ("Boat seen from above", "boat"),
    "\\t": ("Tornado", "weather"),
    "\\u": ("Truck (alternate)", "car"),
    "\\v": ("Van (alternate)", "car"),
    "\\w": ("Flooding", "weather"),
    "\\x": ("Wreck, obstruction", "dot"),
    "\\y": ("Storm spotter (Skywarn)", "weather"),
    "\\z": ("Shelter", "house"),
    "\\{": ("Fog", "weather"),
}

# What an operator picks from for their own station, the likeliest first.
CHOICES: list[tuple[str, str]] = [(s, _TABLE[s][0]) for s in (
    "/-", "/y", "/>", "/k", "/v", "/j", "/R", "/<", "/b", "/[", "/;", "/s", "/Y", "/#", "/_")]


def _entry(symbol: str) -> tuple[str, str, str]:
    """(name, shape, overlay) for a symbol; ("", "dot", "") when it is not known."""
    if not isinstance(symbol, str) or len(symbol) != 2:
        return "", "dot", ""
    table, code = symbol[0], symbol[1]
    overlay = table if table.isascii() and (table.isdigit() or table.isupper()) else ""
    name, kind = _TABLE.get(("\\" if overlay else table) + code, ("", "dot"))
    return name, kind, overlay if name else ""


def describe(symbol: str) -> str:
    """The name of a symbol: "Car" for "/>", "Digipeater (alternate), marked S" for "S#".
    An empty string for one this table does not have, or for anything that is not a table
    character and a code character."""
    name, _, overlay = _entry(symbol)
    return f"{name}, marked {overlay}" if overlay else name


def shape(symbol: str) -> str:
    """What to draw: one of SHAPES. "dot" for whatever has no better picture, known or not.
    "car" is anything with wheels and an engine, "person" anyone on foot, on a bicycle, a
    horse or in a wheelchair, "digi" the stations that pass traffic on (digipeaters,
    repeaters, gateways, nodes), "weather" stations and weather itself."""
    return _entry(symbol)[1]
