"""Uploading QSOs to online logbooks.

Each service takes the operator's own account details (kept in the secret store)
and receives QSOs as ADIF. Verification status of each interface as written:

  HamQTH.com  from HamQTH's API v2 guide, supplied by the operator (see hamqth.py)
  eQSL.cc     from eQSL's published ImportADIF interface description
  LoTW        through ARRL's TQSL program, from its command-line documentation
  Wavelog     (and Cloudlog) from the Wavelog API v1 documentation
  QRZ.com     from the Logbook API's published parameter names; endpoint from memory
  Club Log    real-time endpoint confirmed; parameter names from memory

None has been exercised against the live service from here (no accounts).
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field

from . import __version__, hamqth
from .logbook import Qso, adif_field, adif_header, adif_record

USER_AGENT = f"Hertzmes/{__version__}"
TIMEOUT = 20


@dataclass
class Field:
    key: str
    label: str
    secret: bool = False
    optional: bool = False
    default: str = ""


@dataclass
class Service:
    key: str
    name: str
    short: str                       # two or three letters for the log table
    fields: list[Field]
    help: str
    batch_limit: int = 0             # most QSOs to send in one go (0 = no limit)


@dataclass
class Result:
    ok: bool
    detail: str = ""
    stop: bool = False               # do not send anything else to this service now


SERVICES: dict[str, Service] = {s.key: s for s in [
    Service("hamqth", "HamQTH.com", "HQ", [
        Field("callsign", "HamQTH CALLSIGN (LOGIN)"),
        Field("password", "HamQTH PASSWORD", secret=True),
    ], "Your HamQTH.com login. It does two things: looks up the stations you tap or log (name, "
       "QTH, locator, QSL details), and sends each contact you save to your log on HamQTH. "
       "HamQTH is free: register at hamqth.com and keep your own entry up to date, because the "
       "callbook is only as good as the entries in it. Data provided by HamQTH.com."),
    Service("qrz", "QRZ.com Logbook", "QRZ", [
        Field("key", "LOGBOOK API KEY", secret=True),
    ], "QRZ.com > My Logbook > Settings shows the API key for each logbook. Uploading through "
       "the API needs a QRZ XML-level subscription or higher."),
    Service("clublog", "Club Log", "CL", [
        Field("email", "CLUB LOG E-MAIL"),
        Field("password", "APPLICATION PASSWORD", secret=True),
        Field("callsign", "CALLSIGN IN CLUB LOG"),
        Field("api", "APPLICATION API KEY", secret=True),
    ], "Create an Application Password in Club Log's settings rather than using your main "
       "password. The API key is issued by the Club Log helpdesk to whoever maintains the "
       "software, so you will need to request one. Club Log asks that this real-time "
       "interface is not used for backlogs: older QSOs should be exported and uploaded on "
       "its website.", batch_limit=5),
    Service("eqsl", "eQSL.cc", "eQ", [
        Field("user", "eQSL USER (CALLSIGN)"),
        Field("password", "eQSL PASSWORD", secret=True),
        Field("nickname", "QTH NICKNAME", optional=True),
    ], "Your eQSL.cc login. The QTH nickname is only needed if the account has more than "
       "one QTH profile."),
    Service("wavelog", "Wavelog / Cloudlog", "WL", [
        Field("url", "SERVER ADDRESS", default="https://"),
        Field("key", "API KEY", secret=True),
        Field("station", "STATION PROFILE ID"),
    ], "In Wavelog: account menu > API Keys (create a read/write key). The station profile "
       "ID is the number in the address bar when you edit a station location."),
    Service("lotw", "LoTW (via TQSL)", "LoTW", [
        Field("location", "TQSL STATION LOCATION NAME"),
        Field("password", "CERTIFICATE PASSWORD", secret=True, optional=True),
        Field("user", "LoTW USER NAME", optional=True),
        Field("web_password", "LoTW WEBSITE PASSWORD", secret=True, optional=True),
    ], "Uploads: LoTW only accepts logs signed by ARRL's TQSL program, which must be installed "
       "with your callsign certificate; Hertzmes hands TQSL each saved contact. Confirmations: "
       "with your LoTW website user name and password, Hertzmes asks LoTW which contacts have "
       "been confirmed (once a day, and with GET CONFIRMATIONS)."),
]}


def configured(service: Service, cfg: dict) -> bool:
    return all(cfg.get(f.key) for f in service.fields if not f.optional)


# ---- HTTP helpers -----------------------------------------------------------------
def _request(url: str, data: bytes | None = None, headers: dict | None = None):
    """(status, body). Network trouble raises OSError."""
    req = urllib.request.Request(url, data=data, headers={"User-Agent": USER_AGENT, **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            return resp.status, resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")


def _form(params: dict) -> bytes:
    return urllib.parse.urlencode(params).encode("ascii")


def _short(text: str, n: int = 160) -> str:
    return " ".join(re.sub(r"<[^>]+>", " ", text).split())[:n]


# ---- QRZ.com ------------------------------------------------------------------------
QRZ_URL = "https://logbook.qrz.com/api"


def _qrz_call(cfg: dict, params: dict) -> dict:
    """QRZ's answer as a dict, with the HTTP status under "HTTP".

    QRZ says why it refused in the body even when the status is not 200 (seen on the real
    server, 2026-11-22: an unknown key is HTTP 401 with RESULT=AUTH&REASON=invalid api key),
    so the body is read whatever the status."""
    status, body = _request(cfg.get("url") or QRZ_URL, _form({"KEY": cfg["key"].strip(), **params}))
    r = {k: v[0].strip() for k, v in
         urllib.parse.parse_qs(body.strip(), keep_blank_values=True).items()}
    if "RESULT" not in r:
        # not QRZ's own answer: a web page from whatever stands in front of it
        r = {"RESULT": "AUTH" if status in (401, 403) else "FAIL",
             "REASON": f"HTTP {status} {_short(body, 100)}".strip()}
    r["HTTP"] = str(status)
    return r


def _qrz_refusal(r: dict) -> str:
    reason = _short(r.get("REASON", "")) or f"HTTP {r.get('HTTP', '?')}"
    if "invalid api key" in reason.lower():
        return ("QRZ does not know this key: " + reason + ". Copy it again from QRZ.com > "
                "My Logbook > Settings (the key of the logbook, not the XML data password).")
    return ("QRZ refused this key: " + reason + ". Using a logbook from another program "
            "needs a paid QRZ subscription (XML Logbook Data or higher).")


def _qrz_upload(cfg: dict, q: Qso, my_call: str, my_grid: str) -> Result:
    r = _qrz_call(cfg, {"ACTION": "INSERT", "ADIF": adif_record(q, my_call, my_grid)})
    result, reason = r.get("RESULT", ""), r.get("REASON", "")
    if result in ("OK", "REPLACE"):
        return Result(True, f"logged (id {r.get('LOGID', '?')})")
    if result == "AUTH":
        return Result(False, _qrz_refusal(r), stop=True)
    if "duplicate" in reason.lower():
        return Result(True, "already in the QRZ logbook")
    return Result(False, "QRZ: " + (_short(reason) or "no result in reply"))


def _qrz_test(cfg: dict) -> Result:
    r = _qrz_call(cfg, {"ACTION": "STATUS"})
    if r.get("RESULT") == "OK":
        return Result(True, "QRZ accepted the key")
    if r.get("RESULT") == "AUTH":
        return Result(False, _qrz_refusal(r))
    return Result(False, "QRZ: " + (_short(r.get("REASON", "")) or r.get("RESULT", "no reply")))


# ---- Club Log -------------------------------------------------------------------------
CLUBLOG_URL = "https://clublog.org/realtime.php"


def _clublog_upload(cfg: dict, q: Qso, my_call: str, my_grid: str) -> Result:
    status, body = _request(cfg.get("url") or CLUBLOG_URL, _form({
        "email": cfg["email"], "password": cfg["password"], "callsign": cfg["callsign"],
        "adif": adif_record(q, my_call, my_grid), "api": cfg["api"]}))
    text = _short(body)
    if status == 200:
        return Result(True, text or "QSO OK")
    if status == 403:
        # Club Log firewalls clients that keep retrying a rejected login
        return Result(False, "Club Log rejected the login or API key: " + text, stop=True)
    if status == 400:
        return Result(False, "Club Log rejected the QSO: " + text)
    return Result(False, f"Club Log is unavailable (HTTP {status})", stop=True)


# ---- eQSL.cc ----------------------------------------------------------------------------
EQSL_URL = "https://www.eQSL.cc/qslcard/ImportADIF.cfm"


def _eqsl_upload(cfg: dict, q: Qso, my_call: str, my_grid: str) -> Result:
    extra = adif_field("APP_EQSL_QTH_NICKNAME", cfg.get("nickname", ""))
    adif = adif_header() + adif_record(q, my_call, my_grid, extra)
    query = urllib.parse.urlencode({"ADIFData": adif, "EQSL_USER": cfg["user"],
                                    "EQSL_PSWD": cfg["password"]})
    status, body = _request((cfg.get("url") or EQSL_URL) + "?" + query)
    if status != 200:
        return Result(False, f"eQSL is unavailable (HTTP {status})", stop=True)
    low = body.lower()
    if "error:" in low:
        msg = _short(body[low.index("error:"):])
        login = "no match on eqsl_user" in low or "missing eqsl" in low or "multiple accounts" in low
        return Result(False, "eQSL " + msg, stop=login or "down" in low)
    m = re.search(r"result:\s*(\d+)\s+out of\s+(\d+)", low)
    if m and int(m.group(1)) >= 1:
        return Result(True, "eQSL added the QSO")
    if "duplicate" in low:
        return Result(True, "already in eQSL")
    if "warning:" in low:
        return Result(False, "eQSL " + _short(body[low.index("warning:"):]))
    return Result(False, "eQSL gave an unexpected reply: " + _short(body))


# ---- Wavelog / Cloudlog ---------------------------------------------------------------------
def _wavelog_base(cfg: dict) -> str:
    base = cfg["url"].strip().rstrip("/")
    if not re.match(r"https?://", base):
        base = "https://" + base
    return base if base.endswith("/index.php") else base + "/index.php"


_JSON = {"Content-Type": "application/json", "Accept": "application/json"}


def _wavelog_upload(cfg: dict, q: Qso, my_call: str, my_grid: str) -> Result:
    body = json.dumps({"key": cfg["key"], "station_profile_id": str(cfg["station"]), "type": "adif",
                       "string": adif_record(q, my_call, my_grid)}).encode("utf-8")
    status, text = _request(_wavelog_base(cfg) + "/api/qso", body, _JSON)
    if status in (401, 403):
        return Result(False, "The server refused the API key: " + _short(text), stop=True)
    failed = '"status":"failed"' in text.replace(" ", "").lower()
    if 200 <= status < 300 and not failed:
        return Result(True, "logged")
    return Result(False, f"Server replied HTTP {status}: {_short(text)}", stop=status >= 500)


def _wavelog_test(cfg: dict) -> Result:
    status, text = _request(_wavelog_base(cfg) + "/api/version",
                            json.dumps({"key": cfg["key"]}).encode("utf-8"), _JSON)
    if 200 <= status < 300 and '"status":"ok"' in text.replace(" ", "").lower():
        return Result(True, "Server accepted the key: " + _short(text))
    return Result(False, f"Server replied HTTP {status}: {_short(text)}")


# ---- LoTW through TQSL ------------------------------------------------------------------------
_TQSL_STATUS = {1: "cancelled", 2: "rejected by LoTW", 3: "unexpected response from LoTW",
                4: "TQSL error", 5: "TQSL library error", 6: "could not open the log file",
                7: "could not write the signed file", 10: "command syntax error",
                11: "no connection to LoTW"}


def find_tqsl(cfg: dict | None = None) -> str:
    explicit = (cfg or {}).get("tqsl")
    if explicit:
        return explicit if os.path.exists(explicit) else ""
    found = shutil.which("tqsl")
    if found:
        return found
    for base in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles")):
        path = os.path.join(base or "", "TrustedQSL", "tqsl.exe")
        if base and os.path.exists(path):
            return path
    return ""


def _lotw_upload_batch(cfg: dict, qsos: list[Qso], my_call: str, my_grid: str) -> list[Result]:
    tqsl = find_tqsl(cfg)
    if not tqsl:
        return [Result(False, "TQSL is not installed (it is needed to sign logs for LoTW)",
                       stop=True)] * len(qsos)
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "hertzmes-lotw.adi")
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write(adif_header())
            for q in qsos:
                f.write(adif_record(q, my_call, my_grid) + "\n")
        # -d no date dialog, -u upload, -a compliant: skip duplicates quietly, -x batch mode
        cmd = [tqsl, "-d", "-u", "-a", "compliant", "-x", "-l", cfg["location"]]
        if cfg.get("password"):
            cmd += ["-p", cfg["password"]]
        try:
            proc = subprocess.run(cmd + [path], capture_output=True, text=True, timeout=180)
        except (OSError, subprocess.TimeoutExpired) as e:
            return [Result(False, f"could not run TQSL: {e}", stop=True)] * len(qsos)
    m = re.search(r"Final Status:\s*(.*?)\s*\((\d+)\)", proc.stderr or "")
    if not m:
        return [Result(False, "TQSL gave no final status: " + _short(proc.stderr or proc.stdout),
                       stop=True)] * len(qsos)
    code = int(m.group(2))
    if code in (0, 8, 9):          # signed and uploaded; 8/9 = some or all were already there
        return [Result(True, "sent to LoTW" if code == 0 else "sent (duplicates skipped)")] * len(qsos)
    return [Result(False, "LoTW: " + _TQSL_STATUS.get(code, m.group(1)), stop=True)] * len(qsos)


def _lotw_test(cfg: dict) -> Result:
    path = find_tqsl(cfg)
    return Result(bool(path), f"TQSL found at {path}" if path else
                  "TQSL was not found. Install it from the ARRL LoTW site first.")


# ---- HamQTH.com -------------------------------------------------------------------------------
# A contact corrected after HamQTH accepted it: qso id -> the contact as HamQTH has it, so
# that the corrected one replaces it there instead of being added beside it. Kept only while
# the program runs; after a restart a corrected contact is simply added.
_HAMQTH_REPLACES: dict[int, Qso] = {}


def hamqth_replaces(old: Qso) -> None:
    """Note that the contact with old.id was changed here after HamQTH had accepted it."""
    if old.id is not None:
        _HAMQTH_REPLACES.setdefault(old.id, old)


def _hamqth_client(cfg: dict):
    return hamqth.client_for(cfg["callsign"], cfg["password"], cfg.get("url") or "")


def _hamqth_upload(cfg: dict, q: Qso, my_call: str, my_grid: str) -> Result:
    try:
        client = _hamqth_client(cfg)
        fields = hamqth.qso_fields(q, my_grid)
        old = _HAMQTH_REPLACES.get(q.id)
        status, detail = 0, ""
        if old is not None:
            status, detail = client.replace_qso(hamqth.qso_key(old), fields)
            if 200 <= status < 300:
                _HAMQTH_REPLACES.pop(q.id, None)
                return Result(True, "corrected in the HamQTH log")
        if old is None or status == 404:         # not there to replace (or never was): add it
            status, detail = client.add_qso(fields)
            _HAMQTH_REPLACES.pop(q.id, None)
            if status == 201:
                return Result(True, "added to the HamQTH log")
    except hamqth.AuthError as e:
        return Result(False, str(e), stop=True)
    except hamqth.HamQthError as e:
        return Result(False, str(e), stop=True)
    if status == 409:
        _HAMQTH_REPLACES.pop(q.id, None)
        return Result(True, "already in the HamQTH log")
    if status == 422:
        return Result(False, "HamQTH did not accept the contact: " + detail)
    if status == 403:
        return Result(False, "HamQTH: this login may not write to that log: " + detail, stop=True)
    return Result(False, f"HamQTH is not answering properly ({detail})", stop=True)


def _hamqth_test(cfg: dict) -> Result:
    try:
        _hamqth_client(cfg).login()
    except hamqth.HamQthError as e:
        return Result(False, str(e))
    return Result(True, "HamQTH accepted the login")


# ---- dispatch -----------------------------------------------------------------------------------
_UPLOAD = {"hamqth": _hamqth_upload, "qrz": _qrz_upload, "clublog": _clublog_upload, "eqsl": _eqsl_upload,
           "wavelog": _wavelog_upload}
_TEST = {"hamqth": _hamqth_test, "qrz": _qrz_test, "wavelog": _wavelog_test, "lotw": _lotw_test}


def upload(service_key: str, cfg: dict, qsos: list[Qso], my_call: str, my_grid: str = "",
           progress=lambda done, total: None) -> list[Result | None]:
    """Send QSOs to one service. Returns a Result per QSO; None where it was not
    attempted (the service said stop, or its batch limit was reached)."""
    service = SERVICES[service_key]
    if not configured(service, cfg):
        return [Result(False, "account details are incomplete", stop=True)] + [None] * (len(qsos) - 1)
    limit = service.batch_limit or len(qsos)
    try:
        if service_key == "lotw":
            return list(_lotw_upload_batch(cfg, qsos, my_call, my_grid))
        out: list[Result | None] = []
        stopped = False
        for i, q in enumerate(qsos):
            if stopped or i >= limit:
                out.append(None)
                continue
            r = _UPLOAD[service_key](cfg, q, my_call, my_grid)
            out.append(r)
            stopped = r.stop             # once refused, send nothing more this time
            progress(i + 1, min(limit, len(qsos)))
        return out
    except OSError as e:
        done = locals().get("out", [])
        return done + [Result(False, f"no connection to {service.name}: {e}", stop=True)] \
            + [None] * (len(qsos) - len(done) - 1)


def test(service_key: str, cfg: dict) -> Result:
    """Check account details without logging anything, where the service allows it."""
    service = SERVICES[service_key]
    if not configured(service, cfg):
        return Result(False, "fill in every field first")
    fn = _TEST.get(service_key)
    if fn is None:
        return Result(True, f"{service.name} has no way to check details without sending a QSO; "
                            "they will be checked on the first upload.")
    try:
        return fn(cfg)
    except OSError as e:
        return Result(False, f"no connection to {service.name}: {e}")
