"""Radio model database.

protocol:
  icom          Icom CI-V
  yaesu         Yaesu "new CAT" ASCII (FT-991A, FT-891, FT-710, FTDX...)
  yaesu_legacy  Yaesu 5-byte binary (FT-817/818/857/897)
  kenwood       Kenwood ASCII
  elecraft      Elecraft (Kenwood-style ASCII)
  tmv71         Kenwood TM-V71A / TM-D710 (two bands, CR-ended lines; kenwood_tmv71.py)
  hamlib        Anything else, via a running Hamlib rigctld
  manual        No computer control: sound and an RTS/DTR keying line only
  sim           Built-in simulator (no hardware)
"""

from __future__ import annotations

from dataclasses import dataclass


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

    @property
    def label(self) -> str:
        return f"{self.maker} {self.name}"

    @property
    def bands(self) -> tuple:
        """The bands a hand-tuned FM radio has ("10m", "2m", ...); empty when not listed."""
        return tuple(self.coverage.split("/")) if self.protocol == "manual" and "m" in self.coverage else ()


def _icom(name, civ, baud=19200, coverage="HF/6m", data_mode=True, cat_ptt=True):
    mid = "icom-" + name.lower().replace(" ", "").replace("-", "")
    return RadioModel(mid, "Icom", name, "icom", baud, civ, "", data_mode, cat_ptt, coverage)


def _yaesu(name, id_code, baud=38400, coverage="HF/6m"):
    mid = "yaesu-" + name.lower().replace(" ", "").replace("-", "")
    return RadioModel(mid, "Yaesu", name, "yaesu", baud, 0, id_code, True, True, coverage)


def _kenwood(name, id_code, baud=9600, data_mode=False, coverage="HF/6m"):
    mid = "kenwood-" + name.lower().replace(" ", "").replace("-", "")
    return RadioModel(mid, "Kenwood", name, "kenwood", baud, 0, id_code, data_mode, True, coverage)


MODELS: list[RadioModel] = [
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
    # ---- Yaesu legacy 5-byte ----
    RadioModel("yaesu-ft817", "Yaesu", "FT-817/818", "yaesu_legacy", 9600, coverage="HF/VHF/UHF"),
    RadioModel("yaesu-ft857", "Yaesu", "FT-857D", "yaesu_legacy", 9600, coverage="HF/VHF/UHF"),
    RadioModel("yaesu-ft897", "Yaesu", "FT-897D", "yaesu_legacy", 9600, coverage="HF/VHF/UHF"),
    # ---- Kenwood ----
    _kenwood("TS-590S", "021", 115200, data_mode=True),
    _kenwood("TS-590SG", "023", 115200, data_mode=True),
    _kenwood("TS-890S", "024", 115200, data_mode=True),
    _kenwood("TS-990S", "022", 115200, data_mode=True),
    _kenwood("TS-2000", "019", 9600, coverage="HF/VHF/UHF"),
    _kenwood("TS-480", "020", 9600),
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
    # ---- QRP Labs (TS-480 style CAT over the radio's own USB serial port) ----
    RadioModel("qrplabs-qmx", "QRP Labs", "QMX / QMX+", "qrplabs", 115200, data_mode=False),
    RadioModel("qrplabs-qdx", "QRP Labs", "QDX", "qrplabs", 115200, data_mode=False),
    # ---- Xiegu (CI-V over the radio's own USB serial port; answers at the IC-705's address) ----
    RadioModel("xiegu-x6100", "Xiegu", "X6100", "icom", 19200, 0xA4, coverage="HF/6m"),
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
    # ---- an SDR by itself: receive only, tuned by the computer (the device is chosen in SETUP > SDR) ----
    RadioModel("sdr-receiver", "SDR", "SDR receiver (HackRF, RTL-SDR): receive only", "sdr", 0,
               data_mode=False, cat_ptt=False, coverage="1 MHz - 6 GHz"),
    # ---- generic / other ----
    RadioModel("generic-icom", "Generic", "Icom CI-V", "icom", 19200, 0x94),
    RadioModel("generic-yaesu", "Generic", "Yaesu new CAT", "yaesu", 38400),
    RadioModel("generic-kenwood", "Generic", "Kenwood", "kenwood", 9600, data_mode=False),
    RadioModel("hamlib", "Generic", "Hamlib rigctld (any radio)", "hamlib", 0, coverage="any"),
    # a handheld or any radio on a sound-card interface (Digirig and the like): sound and a
    # keying line, tuned by hand
    RadioModel("manual", "Generic", "No CAT: audio + PTT line (handheld)", "manual", 0,
               data_mode=False, cat_ptt=False, coverage="any"),
    # the usual handheld: speaker-microphone socket with the Kenwood two-pin plug (Baofeng, TYT,
    # Kenwood, Wouxun, Quansheng...), on a Digirig Lite or the like
    RadioModel("handheld-k1", "Generic", "Handheld, Kenwood two-pin plug (no CAT)", "manual", 0,
               data_mode=False, cat_ptt=False, coverage="2m/70cm"),
    RadioModel("sim", "Generic", "Simulator (no radio)", "sim", 0, coverage="any"),
]

BY_ID = {m.id: m for m in MODELS}


def get(model_id: str) -> RadioModel:
    try:
        return BY_ID[model_id]
    except KeyError:
        raise KeyError(f"unknown radio model {model_id!r}") from None


def makers() -> list[str]:
    seen: list[str] = []
    for m in MODELS:
        if m.maker not in seen:
            seen.append(m.maker)
    return seen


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
