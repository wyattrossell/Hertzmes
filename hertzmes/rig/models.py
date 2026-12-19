"""The radio library: every radio the program knows how to reach, and how.

protocol:
  icom          Icom CI-V (also Xiegu, which speaks it)
  yaesu         Yaesu "new CAT" ASCII (FT-991A, FT-891, FT-710, FTDX...)
  yaesu_legacy  Yaesu 5-byte binary (FT-817/818/857/897)
  kenwood       Kenwood ASCII (also the programs and radios that copy it)
  elecraft      Elecraft (Kenwood-style ASCII)
  qrplabs       QRP Labs (TS-480 style)
  tmv71         Kenwood TM-V71A / TM-D710 (two bands, CR-ended lines; kenwood_tmv71.py)
  hamlib        Through Hamlib's rigctld: one somebody else started (model "hamlib"), or one
                this program starts itself for the radio's Hamlib number (hamlib_run.py)
  manual        No computer control: sound and a keying line only
  sdr           A receiver by itself
  sim           Built-in simulator (no hardware)

Three kinds of entry:
  * radios one of this program's own drivers speaks to (the first six protocols). Their CI-V
    addresses, ID codes and default speeds are the makers' published ones AS REMEMBERED: only
    the radios marked in CLAUDE.md have been tried. A wrong default is put right in the form
    (BAUD, CI-V ADDRESS) or found by AUTO-DETECT; it is never a reason a radio cannot work.
  * every radio in Hamlib's own list (hamlib_rigs.txt, release 4.7.1: the list WSJT-X and
    JS8Call show) that has no driver here: reached through rigctld, which has to be on the
    computer (Hamlib itself, or the copy that comes with WSJT-X).
  * radios with no computer control at all, for sound-card interfaces.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from pathlib import Path

HAMLIB_LIST = Path(__file__).with_name("hamlib_rigs.txt")
HAMLIB_NET = 2            # Hamlib's "NET rigctl": a rigctld that is already running somewhere


@dataclass(frozen=True)
class RadioModel:
    id: str
    maker: str
    name: str
    protocol: str
    baud: int = 9600
    civ: int = 0              # Icom default CI-V address
    id_code: str = ""         # reply to "ID;" (Kenwood/Yaesu)
    data_mode: bool = True    # has a separate DATA flag/mode over CAT
    cat_ptt: bool = True
    coverage: str = "HF"
    tx_bands: tuple = ()      # (low, high) Hz pairs: keying anywhere else is refused by the program
    stopbits: int = 1         # the radio's usual serial framing (older ones want 2)
    hamlib_id: int = 0        # its number in Hamlib's list (rigctld -m), 0 = not in it
    note: str = ""            # shown in the setup form when the model is chosen
    quirks: tuple = ()        # "civ4": CI-V frequencies are four bytes, not five (IC-735)
                              # "fullaudio": makes RF only from sound at nearly full scale (QMX, QDX)

    @property
    def label(self) -> str:
        return f"{self.maker} {self.name}"

    @property
    def bands(self) -> tuple:
        """The bands a hand-tuned FM radio has ("10m", "2m", ...); empty when not listed."""
        return tuple(self.coverage.split("/")) if self.protocol == "manual" and "m" in self.coverage else ()

    @property
    def full_audio(self) -> bool:
        """The radio measures the pitch of the sound and makes the RF itself, and does so only when the sound
        is nearly full scale: on a QMX (firmware 1_04_010, Windows level 100 percent) 0.80 of full scale gave
        no power at all and 0.85 gave full power, seen with a second receiver on 2026-12-19. Loudness does not
        set its power, so such a radio is always sent full scale, whatever TX LEVEL says."""
        return "fullaudio" in self.quirks

    @property
    def data_modes(self) -> bool:
        """Sound-card modes are worked in a data mode of the radio's own (DATA-U and the like). That includes
        Elecraft and QRP Labs radios, whose digital mode is a mode number, not a flag."""
        return self.protocol not in ("sim", "sdr", "manual") and (self.data_mode or self.protocol in ("elecraft", "qrplabs"))

    @property
    def managed(self) -> bool:
        """Reached through a rigctld that this program starts itself."""
        return self.protocol == "hamlib" and self.hamlib_id not in (0, HAMLIB_NET)


def _slug(maker: str, name: str) -> str:
    return maker.lower().replace(" ", "") + "-" + re.sub(r"[^a-z0-9]", "", name.lower())


def _icom(name, civ, baud=19200, coverage="HF/6m", data_mode=True, cat_ptt=True, note="", quirks=()):
    return RadioModel(_slug("icom", name), "Icom", name, "icom", baud, civ, "", data_mode, cat_ptt, coverage,
                      note=note, quirks=quirks)


def _yaesu(name, id_code, baud=38400, coverage="HF/6m"):
    return RadioModel(_slug("yaesu", name), "Yaesu", name, "yaesu", baud, 0, id_code, True, True, coverage)


def _kenwood(name, id_code, baud=9600, data_mode=False, coverage="HF/6m", stopbits=1, note=""):
    return RadioModel(_slug("kenwood", name), "Kenwood", name, "kenwood", baud, 0, id_code, data_mode, True,
                      coverage, stopbits=stopbits, note=note)


def _manual(maker, name, coverage="2m/70cm", mid=""):
    return RadioModel(mid or _slug(maker, name), maker, name + " (no CAT)", "manual", 0, data_mode=False,
                      cat_ptt=False, coverage=coverage)


OLD_ICOM = ("An older Icom: it needs a CI-V level converter (CT-17 or the like) on its REMOTE jack, has no "
            "transmit command (key it by RTS or DTR through the interface), and its speed is set inside the radio.")
OLD_KENWOOD = ("An older Kenwood: it needs its serial interface (IF-232C, IF-10) and talks at 4800 baud with two "
               "stop bits. If it will not answer, try RTS/CTS handshake under ADVANCED.")
COPIES_KENWOOD = "Speaks Kenwood's commands (from the maker's description: not tried here)."
YAESU_5 = "Set the radio's CAT RATE menu to the BAUD chosen here (it leaves the factory at 4800)."

NATIVE: list[RadioModel] = [
    # ---- Icom (CI-V) ----
    _icom("IC-7300", 0x94, 115200),
    _icom("IC-7300MK2", 0xB6, 115200),
    _icom("IC-705", 0xA4, 115200, "HF/VHF/UHF"),
    _icom("IC-7100", 0x88, 19200, "HF/VHF/UHF"),
    _icom("IC-9700", 0xA2, 115200, "VHF/UHF/23cm"),
    _icom("IC-7610", 0x98, 115200),
    _icom("IC-7851", 0x8E, 115200),
    _icom("IC-7760", 0xB2, 115200),
    _icom("IC-905", 0xAC, 115200, "VHF/UHF/SHF"),
    _icom("IC-7600", 0x7A, 19200),
    _icom("IC-7700", 0x74, 19200),
    _icom("IC-7410", 0x80, 19200),
    _icom("IC-9100", 0x7C, 19200, "HF/VHF/UHF"),
    _icom("IC-7200", 0x76, 19200),
    _icom("IC-7000", 0x70, 19200, "HF/VHF/UHF", data_mode=False),
    _icom("IC-746PRO", 0x66, 19200, "HF/6m/2m", data_mode=False),
    _icom("IC-756PROIII", 0x6E, 19200, data_mode=False),
    _icom("IC-718", 0x5E, 19200, "HF", data_mode=False, cat_ptt=False),
    _icom("IC-706MKIIG", 0x58, 19200, "HF/VHF/UHF", data_mode=False, cat_ptt=False),
    # added 2026-12-07
    _icom("IC-7850", 0x8E, 115200),
    _icom("IC-7800", 0x6A, 19200),
    _icom("IC-7400", 0x66, 19200, "HF/6m/2m", data_mode=False),
    _icom("IC-756PROII", 0x64, 19200, data_mode=False, cat_ptt=False),
    _icom("IC-756PRO", 0x5C, 19200, data_mode=False, cat_ptt=False),
    _icom("IC-756", 0x50, 19200, data_mode=False, cat_ptt=False),
    _icom("IC-746", 0x56, 19200, "HF/6m/2m", data_mode=False, cat_ptt=False),
    _icom("IC-706MKII", 0x4E, 19200, "HF/6m/2m", data_mode=False, cat_ptt=False),
    _icom("IC-706", 0x48, 19200, "HF/6m/2m", data_mode=False, cat_ptt=False),
    _icom("IC-703", 0x68, 19200, data_mode=False, cat_ptt=False),
    _icom("IC-78", 0x62, 19200, "HF", data_mode=False, cat_ptt=False),
    _icom("IC-775", 0x46, 9600, "HF", data_mode=False, cat_ptt=False, note=OLD_ICOM),
    _icom("IC-781", 0x26, 9600, "HF", data_mode=False, cat_ptt=False, note=OLD_ICOM),
    _icom("IC-765", 0x2C, 9600, "HF", data_mode=False, cat_ptt=False, note=OLD_ICOM),
    _icom("IC-761", 0x1E, 1200, "HF", data_mode=False, cat_ptt=False, note=OLD_ICOM),
    _icom("IC-751A", 0x1C, 1200, "HF", data_mode=False, cat_ptt=False, note=OLD_ICOM),
    _icom("IC-738", 0x44, 9600, "HF", data_mode=False, cat_ptt=False, note=OLD_ICOM),
    _icom("IC-737", 0x3C, 9600, "HF", data_mode=False, cat_ptt=False, note=OLD_ICOM),
    _icom("IC-736", 0x40, 9600, "HF/6m", data_mode=False, cat_ptt=False, note=OLD_ICOM),
    _icom("IC-735", 0x04, 1200, "HF", data_mode=False, cat_ptt=False, quirks=("civ4",),
          note=OLD_ICOM + " Its frequencies are four bytes long, which this entry allows for."),
    _icom("IC-729", 0x3A, 9600, "HF/6m", data_mode=False, cat_ptt=False, note=OLD_ICOM),
    _icom("IC-728", 0x38, 9600, "HF", data_mode=False, cat_ptt=False, note=OLD_ICOM),
    _icom("IC-726", 0x30, 9600, "HF/6m", data_mode=False, cat_ptt=False, note=OLD_ICOM),
    _icom("IC-725", 0x28, 9600, "HF", data_mode=False, cat_ptt=False, note=OLD_ICOM),
    _icom("IC-707", 0x3E, 9600, "HF", data_mode=False, cat_ptt=False, note=OLD_ICOM),
    _icom("IC-910H", 0x60, 19200, "2m/70cm/23cm", data_mode=False, cat_ptt=False),
    _icom("IC-821H", 0x4C, 9600, "2m/70cm", data_mode=False, cat_ptt=False, note=OLD_ICOM),
    _icom("IC-820H", 0x42, 9600, "2m/70cm", data_mode=False, cat_ptt=False, note=OLD_ICOM),
    _icom("IC-970", 0x2E, 9600, "2m/70cm/23cm", data_mode=False, cat_ptt=False, note=OLD_ICOM),
    _icom("IC-275", 0x10, 1200, "2m", data_mode=False, cat_ptt=False, note=OLD_ICOM),
    _icom("IC-475", 0x14, 1200, "70cm", data_mode=False, cat_ptt=False, note=OLD_ICOM),
    _icom("IC-575", 0x16, 1200, "10m/6m", data_mode=False, cat_ptt=False, note=OLD_ICOM),
    _icom("IC-1275", 0x18, 1200, "23cm", data_mode=False, cat_ptt=False, note=OLD_ICOM),
    _icom("IC-271", 0x20, 1200, "2m", data_mode=False, cat_ptt=False, note=OLD_ICOM),
    _icom("IC-471", 0x22, 1200, "70cm", data_mode=False, cat_ptt=False, note=OLD_ICOM),
    _icom("IC-1271", 0x24, 1200, "23cm", data_mode=False, cat_ptt=False, note=OLD_ICOM),
    _icom("ID-5100", 0x8C, 19200, "2m/70cm", data_mode=False),
    _icom("ID-4100", 0x9A, 19200, "2m/70cm", data_mode=False),
    _icom("ID-52", 0xA6, 19200, "2m/70cm", data_mode=False),
    _icom("ID-51", 0x86, 19200, "2m/70cm", data_mode=False),
    _icom("IC-R8600", 0x96, 115200, "10 kHz - 3 GHz (receiver)", cat_ptt=False),
    _icom("IC-R9500", 0x72, 19200, "5 kHz - 3.3 GHz (receiver)", data_mode=False, cat_ptt=False),
    _icom("IC-R8500", 0x4A, 9600, "100 kHz - 2 GHz (receiver)", data_mode=False, cat_ptt=False),
    _icom("IC-R75", 0x5A, 19200, "HF/6m (receiver)", data_mode=False, cat_ptt=False),
    _icom("IC-R30", 0x9C, 19200, "wide (receiver)", data_mode=False, cat_ptt=False),
    _icom("IC-R9000", 0x2A, 9600, "100 kHz - 2 GHz (receiver)", data_mode=False, cat_ptt=False, note=OLD_ICOM),
    _icom("IC-R7000", 0x08, 1200, "25 MHz - 2 GHz (receiver)", data_mode=False, cat_ptt=False, note=OLD_ICOM),
    _icom("IC-R71", 0x1A, 1200, "HF (receiver)", data_mode=False, cat_ptt=False, note=OLD_ICOM),
    # ---- Yaesu new CAT ----
    _yaesu("FT-991A", "0670", 38400, "HF/VHF/UHF"),
    _yaesu("FT-991", "0570", 38400, "HF/VHF/UHF"),
    _yaesu("FT-891", "0650", 38400),
    _yaesu("FT-710", "0800", 38400),
    _yaesu("FTDX10", "0761", 38400),
    _yaesu("FTDX101D", "0681", 38400),
    _yaesu("FTDX101MP", "0682", 38400),
    _yaesu("FTDX3000", "0460", 38400),
    _yaesu("FTDX1200", "0583", 38400),
    _yaesu("FTDX5000", "0362", 38400),
    _yaesu("FT-950", "0310", 38400),
    _yaesu("FT-450D", "0244", 38400),
    _yaesu("FT-450", "0241", 38400),
    _yaesu("FT-2000", "0251", 38400),
    # added 2026-12-07
    _yaesu("FT-2000D", "0252", 38400),
    _yaesu("FTDX9000D", "0101", 38400),
    _yaesu("FTDX9000 Contest", "0102", 38400),
    _yaesu("FTDX9000MP", "0103", 38400),
    _yaesu("FTX-1", "", 38400, "HF/VHF/UHF"),
    # ---- Yaesu legacy 5-byte ----
    RadioModel("yaesu-ft817", "Yaesu", "FT-817 / FT-817ND", "yaesu_legacy", 9600, coverage="HF/VHF/UHF",
               stopbits=2, note=YAESU_5),
    RadioModel("yaesu-ft857", "Yaesu", "FT-857 / FT-857D", "yaesu_legacy", 9600, coverage="HF/VHF/UHF",
               stopbits=2, note=YAESU_5),
    RadioModel("yaesu-ft897", "Yaesu", "FT-897 / FT-897D", "yaesu_legacy", 9600, coverage="HF/VHF/UHF",
               stopbits=2, note=YAESU_5),
    RadioModel("yaesu-ft818", "Yaesu", "FT-818ND", "yaesu_legacy", 9600, coverage="HF/VHF/UHF",
               stopbits=2, note=YAESU_5),
    # ---- Kenwood ----
    _kenwood("TS-590S", "021", 115200, data_mode=True),
    _kenwood("TS-590SG", "023", 115200, data_mode=True),
    _kenwood("TS-890S", "024", 115200, data_mode=True),
    _kenwood("TS-990S", "022", 115200, data_mode=True),
    _kenwood("TS-2000", "019", 9600, coverage="HF/VHF/UHF"),
    _kenwood("TS-480", "020", 9600),
    # added 2026-12-07 (no ID codes given: several are shared, and a wrong one would name the wrong radio)
    _kenwood("TS-2000X", "", 9600, coverage="HF/VHF/UHF/23cm"),
    _kenwood("TS-B2000", "", 9600, coverage="HF/VHF/UHF"),
    _kenwood("TS-870S", "", 9600, coverage="HF"),
    _kenwood("TS-570D", "", 9600, coverage="HF"),
    _kenwood("TS-570S", "", 9600),
    _kenwood("TS-950SDX", "", 4800, coverage="HF", stopbits=2, note=OLD_KENWOOD),
    _kenwood("TS-850S", "", 4800, coverage="HF", stopbits=2, note=OLD_KENWOOD),
    _kenwood("TS-690S", "", 4800, stopbits=2, note=OLD_KENWOOD),
    _kenwood("TS-450S", "", 4800, coverage="HF", stopbits=2, note=OLD_KENWOOD),
    _kenwood("TS-790", "", 4800, coverage="2m/70cm/23cm", stopbits=2, note=OLD_KENWOOD),
    _kenwood("TS-50S", "", 4800, coverage="HF", stopbits=2, note=OLD_KENWOOD),
    _kenwood("TS-60S", "", 4800, coverage="6m", stopbits=2, note=OLD_KENWOOD),
    _kenwood("TS-940S", "", 4800, coverage="HF", stopbits=2, note=OLD_KENWOOD),
    _kenwood("TS-440S", "", 4800, coverage="HF", stopbits=2, note=OLD_KENWOOD),
    _kenwood("TS-140S", "", 4800, coverage="HF", stopbits=2, note=OLD_KENWOOD),
    _kenwood("TS-680S", "", 4800, stopbits=2, note=OLD_KENWOOD),
    # ---- Kenwood FM dual-banders (their own command set; full duplex across the two bands) ----
    RadioModel("kenwood-tmv71a", "Kenwood", "TM-V71A", "tmv71", 57600, id_code="TM-V71", data_mode=False,
               coverage="2m/70cm"),
    RadioModel("kenwood-tmd710", "Kenwood", "TM-D710 / D710G", "tmv71", 57600, id_code="TM-D710",
               data_mode=False, coverage="2m/70cm"),
    # the same radio through Hamlib instead (rigctld -m 2034): no band panel, and the program can
    # only judge the transmit frequency by what rigctld reports
    RadioModel("kenwood-tmv71a-hamlib", "Kenwood", "TM-V71A via Hamlib (rigctld -m 2034)", "hamlib", 0,
               data_mode=False, coverage="2m/70cm",
               tx_bands=((144_000_000, 148_000_000), (430_000_000, 450_000_000))),
    # ---- Elecraft ----
    RadioModel("elecraft-k3", "Elecraft", "K3/K3S", "elecraft", 38400, id_code="017"),
    RadioModel("elecraft-kx3", "Elecraft", "KX3", "elecraft", 38400, id_code="017"),
    RadioModel("elecraft-kx2", "Elecraft", "KX2", "elecraft", 38400, id_code="017"),
    RadioModel("elecraft-k4", "Elecraft", "K4", "elecraft", 115200, id_code="017"),
    RadioModel("elecraft-k2", "Elecraft", "K2 (with KIO2)", "elecraft", 4800, id_code="017", coverage="HF"),
    # ---- QRP Labs (TS-480 style CAT over the radio's own USB serial port) ----
    RadioModel("qrplabs-qmx", "QRP Labs", "QMX / QMX+", "qrplabs", 115200, data_mode=False, quirks=("fullaudio",)),
    RadioModel("qrplabs-qdx", "QRP Labs", "QDX", "qrplabs", 115200, data_mode=False, quirks=("fullaudio",)),
    RadioModel("qrplabs-qcx", "QRP Labs", "QCX / QCX+ / QCX-mini", "qrplabs", 38400, data_mode=False,
               coverage="one HF band", note="CW only. " + COPIES_KENWOOD),
    # ---- Xiegu (CI-V over the radio's own USB serial port; answers at the IC-705's address) ----
    RadioModel("xiegu-x6100", "Xiegu", "X6100", "icom", 19200, 0xA4, coverage="HF/6m"),
    RadioModel("xiegu-x6200", "Xiegu", "X6200", "icom", 19200, 0xA4, coverage="HF/6m",
               note="Taken to behave as the X6100 does; not tried."),
    RadioModel("xiegu-g90", "Xiegu", "G90", "icom", 19200, 0x70, data_mode=False, coverage="HF",
               note="CI-V at the IC-7000's address; taken to behave as the X6100 does; not tried."),
    RadioModel("xiegu-g106", "Xiegu", "G106", "icom", 19200, 0x70, data_mode=False, coverage="HF",
               note="CI-V at the IC-7000's address; not tried."),
    RadioModel("xiegu-x5105", "Xiegu", "X5105", "icom", 19200, 0x70, data_mode=False, coverage="HF/6m",
               note="CI-V at the IC-7000's address; not tried."),
    RadioModel("xiegu-x108g", "Xiegu", "X108G", "icom", 19200, 0x70, data_mode=False, coverage="HF",
               note="CI-V at the IC-7000's address; not tried."),
    # ---- radios and programs that copy Kenwood's commands ----
    RadioModel("flex-smartsdr", "FlexRadio", "FLEX-6000 / 8000 (SmartSDR CAT port)", "kenwood", 9600,
               data_mode=False, coverage="HF/6m",
               note="Choose the virtual COM port SmartSDR CAT makes (TS-2000 commands). " + COPIES_KENWOOD),
    RadioModel("apache-thetis", "Apache Labs", "ANAN (Thetis / PowerSDR CAT port)", "kenwood", 9600,
               data_mode=False, coverage="HF/6m",
               note="Choose the virtual COM port set under Thetis' CAT Control. " + COPIES_KENWOOD),
    RadioModel("expert-sunsdr", "Expert Electronics", "SunSDR (ExpertSDR CAT port)", "kenwood", 9600,
               data_mode=False, coverage="HF/6m", note="TS-480 commands on ExpertSDR's CAT port. " + COPIES_KENWOOD),
    RadioModel("elad-fdmduo", "ELAD", "FDM-DUO", "kenwood", 38400, data_mode=False, coverage="HF/6m",
               note="Its CAT USB socket, TS-480 commands. " + COPIES_KENWOOD),
    RadioModel("lab599-tx500", "Lab599", "Discovery TX-500", "kenwood", 9600, data_mode=False, coverage="HF/6m",
               note=COPIES_KENWOOD),
    RadioModel("dl2man-trusdx", "DL2MAN", "(tr)uSDX", "kenwood", 38400, data_mode=False, coverage="HF",
               note="TS-480 commands at 38400 baud. " + COPIES_KENWOOD),
    # ---- FM radios with no CAT, on a sound-card interface (Digirig and the like): tuned by hand ----
    RadioModel("tyt-th9800", "TYT", "TH-9800 (no CAT)", "manual", 0, data_mode=False, cat_ptt=False,
               coverage="10m/6m/2m/70cm"),
    RadioModel("baofeng-uv5r", "Baofeng", "UV-5R and alike (no CAT)", "manual", 0, data_mode=False,
               cat_ptt=False, coverage="2m/70cm"),
    RadioModel("tyt-md390", "TYT", "MD-390 / MD-380 in analog FM (no CAT)", "manual", 0, data_mode=False,
               cat_ptt=False, coverage="2m/70cm"),
    # the TM-V71A through its DATA socket alone (sound and keying), for an interface that cannot
    # talk to its PC socket: that socket needs RS-232 levels, which a standard Digirig does not give
    RadioModel("kenwood-tmv71a-nocat", "Kenwood", "TM-V71A / TM-D710 (no CAT: DATA socket only)", "manual", 0,
               data_mode=False, cat_ptt=False, coverage="2m/70cm"),
    # added 2026-12-07: more radios that are sound and a keying line only
    _manual("TYT", "MD-UV380 / MD-UV390 in analog FM"),
    _manual("TYT", "TH-7800", "2m/70cm"),
    _manual("Baofeng", "UV-82 / BF-F8HP / GT-3"),
    _manual("Baofeng", "UV-9R / UV-9G (multi-pin plug)"),
    _manual("Quansheng", "UV-K5 / UV-K6"),
    _manual("AnyTone", "AT-D878UV / AT-D868UV in analog FM"),
    _manual("AnyTone", "AT-778UV / AT-5888UV"),
    _manual("Wouxun", "KG-UV8D / KG-UV9D"),
    _manual("Radioddity", "GD-77 / GA-510"),
    _manual("Retevis", "RT-3S / RT-5R / RT-85"),
    _manual("Yaesu", "FT-60R / FT-65R / FT-4XR handheld"),
    _manual("Yaesu", "FT-70DR / FT-5DR handheld in analog FM"),
    _manual("Yaesu", "FT-2980R / FT-2900R", "2m"),
    _manual("Yaesu", "FT-7900R / FT-8800R / FT-8900R (DATA socket)", "10m/6m/2m/70cm"),
    _manual("Yaesu", "FTM-100 / FTM-300 / FTM-400 (DATA socket)"),
    _manual("Icom", "IC-2730A / IC-2300H / IC-208H (DATA socket)"),
    _manual("Icom", "IC-T70A / IC-V86 handheld"),
    _manual("Kenwood", "TH-K20 / TH-D72 / TH-F6 handheld (sound only)"),
    _manual("Kenwood", "TM-281A / TM-V7A (DATA socket)"),
    _manual("Alinco", "DR-135 / DR-635 / DR-735 (DATA socket)"),
    _manual("Alinco", "DJ-500 / DJ-VX50 handheld"),
    _manual("Generic", "FM mobile with a 6-pin DATA socket", "2m/70cm", mid="mobile-data6"),
    # ---- an SDR by itself: receive only, tuned by the computer (the device is chosen in SETUP > SDR) ----
    RadioModel("sdr-receiver", "SDR", "SDR receiver (HackRF, RTL-SDR): receive only", "sdr", 0,
               data_mode=False, cat_ptt=False, coverage="1 MHz - 6 GHz"),
    # ---- generic / other: a radio that is not in the list ----
    RadioModel("generic-icom", "Generic", "Icom CI-V", "icom", 19200, 0x94),
    RadioModel("generic-yaesu", "Generic", "Yaesu new CAT", "yaesu", 38400),
    RadioModel("generic-kenwood", "Generic", "Kenwood", "kenwood", 9600, data_mode=False),
    RadioModel("hamlib", "Generic", "Hamlib rigctld (any radio)", "hamlib", 0, coverage="any",
               hamlib_id=HAMLIB_NET),
    # a handheld or any radio on a sound-card interface (Digirig and the like): sound and a
    # keying line, tuned by hand
    RadioModel("manual", "Generic", "No CAT: audio + PTT line (handheld)", "manual", 0,
               data_mode=False, cat_ptt=False, coverage="any"),
    # the usual handheld: speaker-microphone socket with the Kenwood two-pin plug (Baofeng, TYT,
    # Kenwood, Wouxun, Quansheng...), on a Digirig Lite or the like
    RadioModel("handheld-k1", "Generic", "Handheld, Kenwood two-pin plug (no CAT)", "manual", 0,
               data_mode=False, cat_ptt=False, coverage="2m/70cm"),
    RadioModel("sim", "Generic", "Simulator (no radio)", "sim", 0, coverage="any"),
    # added 2026-12-07: more ways to describe a radio that is not listed (SETUP > RADIOS > ADVANCED has the rest)
    RadioModel("generic-icom-old", "Generic", "Icom CI-V, older radio (no transmit command)", "icom", 9600, 0x00,
               data_mode=False, cat_ptt=False, coverage="any",
               note="Type the radio's CI-V address (two hex digits, in its manual). " + OLD_ICOM),
    RadioModel("generic-kenwood-old", "Generic", "Kenwood, older radio (4800 baud, 2 stop bits)", "kenwood", 4800,
               data_mode=False, coverage="any", stopbits=2, note=OLD_KENWOOD),
    RadioModel("generic-elecraft", "Generic", "Elecraft-compatible", "elecraft", 38400, coverage="any"),
    RadioModel("generic-yaesu5", "Generic", "Yaesu 5-byte CAT (FT-817 family commands)", "yaesu_legacy", 4800,
               coverage="any", stopbits=2,
               note="For a radio that uses the FT-817's commands. Other old Yaesus have their own: find the "
                    "radio in the list (it will say Hamlib), or give its Hamlib number below."),
    RadioModel("hamlib-custom", "Generic", "Hamlib, by its rig number (rigctld -m)", "hamlib", 0, coverage="any",
               hamlib_id=-1,
               note="For a radio only a newer Hamlib knows: type its rig number under ADVANCED. Hertzmes starts "
                    "rigctld for it."),
]

# Hamlib's numbers for radios that have a driver here, where the names differ too much to pair
# up by themselves. (Any other radio is paired by maker and name.)
_HAMLIB_SAME = {
    1020: "yaesu-ft817", 1041: "yaesu-ft818", 1022: "yaesu-ft857", 1023: "yaesu-ft897", 1043: "yaesu-ft897",
    2029: "elecraft-k3", 2043: "elecraft-k3", 2045: "elecraft-kx3", 2044: "elecraft-kx2", 2047: "elecraft-k4",
    2021: "elecraft-k2", 2034: "kenwood-tmd710", 2035: "kenwood-tmv71a", 2009: "kenwood-ts850s",
    2052: "qrplabs-qdx", 2057: "qrplabs-qmx", 3024: "icom-ic751a", 3044: "icom-ic910h", 3075: "icom-ic7851",
}
_MAKER_NAMES = {"QRPLabs": "QRP Labs", "FlexRadio/Apache": "FlexRadio"}
# Hamlib's own pretend radios and the door to a running rigctld are offered under "Generic" already
_HAMLIB_SKIP = {1, 2, 6}
FIRST_MAKERS = ["Icom", "Yaesu", "Kenwood", "Elecraft", "FlexRadio", "Xiegu", "QRP Labs", "Ten-Tec"]
LAST_MAKERS = ["SDR", "Generic"]


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower())


def read_hamlib_list(path: Path = HAMLIB_LIST) -> list[tuple[int, str, str, str]]:
    """Hamlib's radios as (rig number, maker, model, status). [] if the file is not there."""
    rows = []
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return rows
    for line in text.splitlines():
        parts = line.split("|")
        if line.startswith("#") or len(parts) != 4:
            continue
        try:
            rows.append((int(parts[0]), parts[1].strip(), parts[2].strip(), parts[3].strip()))
        except ValueError:
            continue
    return rows


def _build() -> list[RadioModel]:
    native = list(NATIVE)
    by_id = {m.id: i for i, m in enumerate(native)}
    by_name = {}
    for i, m in enumerate(native):
        if m.protocol not in ("manual", "sdr", "sim", "hamlib") and m.maker != "Generic":
            by_name.setdefault((_norm(m.maker), _norm(m.name)), i)
    extra: list[RadioModel] = []
    for number, maker, name, status in read_hamlib_list():
        if number in _HAMLIB_SKIP:
            continue
        maker = _MAKER_NAMES.get(maker, maker)
        at = by_id.get(_HAMLIB_SAME.get(number, ""))
        if at is None:
            at = by_name.get((_norm(maker), _norm(name)))
        if at is not None:                       # a radio with a driver here: just note its Hamlib number
            if not native[at].hamlib_id:
                native[at] = replace(native[at], hamlib_id=number)
            continue
        note = ("Reached through Hamlib (its rig number is %d): Hertzmes starts Hamlib's rigctld program for it, "
                "which has to be on this computer." % number)
        if status != "Stable":
            note += f" Hamlib calls its own support for this radio {status.lower()}."
        extra.append(RadioModel(f"hamlib-{number}", maker, f"{name}  (Hamlib)", "hamlib", 0, coverage="see Hamlib",
                                hamlib_id=number, note=note))
    extra.sort(key=lambda m: (m.maker.lower(), m.name.lower()))
    return native + extra


MODELS: list[RadioModel] = _build()
BY_ID = {m.id: m for m in MODELS}


def get(model_id: str) -> RadioModel:
    try:
        return BY_ID[model_id]
    except KeyError:
        raise KeyError(f"unknown radio model {model_id!r}") from None


def makers() -> list[str]:
    """Every maker: the big names first, then the rest by the alphabet, then SDR and Generic."""
    seen: list[str] = []
    for m in MODELS:
        if m.maker not in seen:
            seen.append(m.maker)
    first = [m for m in FIRST_MAKERS if m in seen]
    last = [m for m in LAST_MAKERS if m in seen]
    rest = sorted((m for m in seen if m not in first and m not in last), key=str.lower)
    return first + rest + last


def of_maker(maker: str) -> list[RadioModel]:
    return [m for m in MODELS if m.maker == maker]


def search(text: str, limit: int = 0) -> list[RadioModel]:
    """Radios whose maker and name hold every word typed ("ic 7300", "ft817", "ten tec orion")."""
    words = [_norm(w) for w in text.split() if _norm(w)]
    out = []
    for m in MODELS:
        hay = _norm(m.maker + m.name)
        if all(w in hay for w in words):
            out.append(m)
            if limit and len(out) >= limit:
                break
    return out


def by_civ(addr: int) -> RadioModel | None:
    for m in MODELS:
        if m.protocol == "icom" and m.civ == addr and m.maker == "Icom":
            return m
    return None


def by_id_code(code: str) -> RadioModel | None:
    for m in MODELS:
        if code and m.id_code == code and m.maker != "Generic":
            return m
    return None


def counts() -> dict:
    """How many radios of each kind the library holds."""
    own = sum(1 for m in MODELS if m.protocol in ("icom", "yaesu", "yaesu_legacy", "kenwood", "elecraft",
                                                  "qrplabs", "tmv71") and m.maker != "Generic")
    return {"all": len(MODELS), "own_driver": own, "hamlib": sum(1 for m in MODELS if m.managed),
            "no_cat": sum(1 for m in MODELS if m.protocol == "manual"), "makers": len(makers())}
