"""Remake hertzmes/rig/hamlib_rigs.txt, the list of radios Hamlib knows.

Two ways to get the list, both Hamlib's own:

    python devtools/get_hamlib_list.py                 from the Hamlib wiki's "Supported Radios" page (needs the internet)
    python devtools/get_hamlib_list.py "C:\\...\\rigctl.exe"   from a Hamlib that is on this computer (rigctl -l)

It takes the newest release on the wiki page, or whatever the rigctl given prints. Nothing
about the operator or the station is sent: the wiki page is fetched like any web page.
After running it: `pytest tests/test_radio_library.py` (the count in it will need changing),
and look at what `models.counts()` says."""
from __future__ import annotations

import re
import subprocess
import sys
import urllib.request
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "hertzmes" / "rig" / "hamlib_rigs.txt"
WIKI = "https://raw.githubusercontent.com/wiki/Hamlib/Hamlib/Supported-Radios.md"


def table(lines: list[str]) -> list[tuple[int, str, str, str]]:
    """Rows of a `rigctl -l` listing: the columns sit under the words of its heading."""
    head = next(line for line in lines if "Rig #" in line and "Mfg" in line)
    at = {name: head.index(name) for name in ("Mfg", "Model", "Version", "Status")}
    end = head.index("Macro") if "Macro" in head else None
    rows = []
    for line in lines:
        m = re.match(r"\s*(\d+)\s", line)
        if not m or len(line) <= at["Status"]:
            continue
        rows.append((int(m.group(1)), line[at["Mfg"]:at["Model"]].strip(), line[at["Model"]:at["Version"]].strip(),
                     line[at["Status"]:end].strip().split()[0] if line[at["Status"]:end].strip() else ""))
    return rows


def main() -> None:
    if len(sys.argv) > 1:
        text = subprocess.run([sys.argv[1], "-l"], capture_output=True, text=True, timeout=30).stdout
        lines, source = text.splitlines(), f"`{Path(sys.argv[1]).name} -l` on this computer"
        release = ""
    else:
        with urllib.request.urlopen(WIKI, timeout=30) as r:
            page = r.read().decode("utf-8").splitlines()
        starts = [i for i, line in enumerate(page) if re.match(r"## \d", line)]
        first = starts[0]
        stop = next((i for i in starts if i > first), len(page))
        release = page[first][3:].strip()
        lines, source = page[first + 1:stop], 'the Hamlib wiki page "Supported Radios" (github.com/Hamlib/Hamlib/wiki)'
    rows = table(lines)
    if len(rows) < 200:
        raise SystemExit(f"only {len(rows)} radios read: the listing was not understood, nothing written")
    import datetime

    head = (f"# Hamlib's list of radios{', release ' + release if release else ''}: rig number|maker|model|status, "
            "as `rigctl -l` prints it.\n"
            f"# From {source}, fetched {datetime.date.today().isoformat()}.\n"
            "# The number is what rigctld's -m option takes. Not edited by hand: devtools/get_hamlib_list.py remakes it.\n")
    OUT.write_text(head + "".join(f"{n}|{mfg}|{model}|{status}\n" for n, mfg, model, status in rows), encoding="utf-8",
                   newline="\n")
    print(f"{len(rows)} radios written to {OUT}")


if __name__ == "__main__":
    main()
