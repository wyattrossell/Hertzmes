"""Make the offline installers in setup/: everything Hertzmes needs, nothing to download afterwards.

    .venv\\Scripts\\python.exe devtools\\build_setup.py                  (all four)
    .venv\\Scripts\\python.exe devtools\\build_setup.py windows-x64     (one, or several)

What comes out (about 150 to 200 MB each):

    setup/windows/Hertzmes-<version>-Setup.exe         double-click: installs, desktop + Start menu icon
    setup/windows/Hertzmes-<version>-windows-x64.zip   the same as a folder: unzip, run Install.cmd
    setup/linux/Hertzmes-<version>-linux-x86_64.tar.gz unpack, run ./install.sh
    setup/linux/Hertzmes-<version>-linux-aarch64.tar.gz the same, for 64-bit ARM
    setup/mac/Hertzmes-<version>-macos-arm64.tar.gz    Apple silicon: unpack, open "Install Hertzmes.command"
    setup/mac/Hertzmes-<version>-macos-x86_64.tar.gz   Intel Macs

Each holds: a Python of its own (python-build-standalone, the release pinned below), every package of
requirements.txt but pytest, already unpacked for that system, the hertzmes package, the rotator
firmware images, the Winlink standard forms if the folder is here, and an installer script. Nothing
is installed for all users and nothing needs administrator rights: Windows gets
%LOCALAPPDATA%\\Programs\\Hertzmes, Linux ~/.local/share/hertzmes, a Mac ~/Applications/Hertzmes.app.

THIS SCRIPT DOWNLOADS (once, kept in setup/.cache): the four Pythons from GitHub and the packages
from PyPI. Nothing about the user or the station is sent. All of it is built on Windows: the Linux and
Mac packages are put together from those systems' own ready-made files, never run here.

Needs: this project's .venv (pip, PySide6 for the Mac icon), and for the Setup.exe the C# compiler
that is part of Windows (.NET Framework 4's csc.exe). Its source is packaging/windows/Setup.cs.
"""

from __future__ import annotations

import io
import os
import shutil
import struct
import subprocess
import sys
import tarfile
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "setup"
CACHE = OUT / ".cache"

PBS_TAG = "20261211"             # python-build-standalone release
PY = "3.12.16"
PBS = ("https://github.com/astral-sh/python-build-standalone/releases/download/{tag}/"
       "cpython-{py}%2B{tag}-{triple}-install_only_stripped.tar.gz")

MAC_ARM = [f"macosx_{v}_0_{a}" for v in (11, 12, 13, 14) for a in ("arm64", "universal2")] + ["macosx_10_9_universal2"]
MAC_X86 = ([f"macosx_{v}_0_{a}" for v in (11, 12, 13) for a in ("x86_64", "universal2")] +
           [f"macosx_10_{v}_{a}" for v in (9, 12, 13, 15) for a in ("x86_64", "universal2")])
TARGETS = {
    "windows-x64": dict(triple="x86_64-pc-windows-msvc", tags=["win_amd64"], folder="windows"),
    "linux-x86_64": dict(triple="x86_64-unknown-linux-gnu", folder="linux",
                         tags=["manylinux2014_x86_64", "manylinux_2_17_x86_64", "manylinux_2_28_x86_64",
                               "manylinux_2_34_x86_64"]),
    # 64-bit ARM Linux (a Raspberry Pi 4 / 5 class board, an ARM handheld). The newest tag decides the
    # oldest system it runs on: whatever the wheels pip picks ask for (setup/README.md says which).
    "linux-aarch64": dict(triple="aarch64-unknown-linux-gnu", folder="linux",
                          tags=["manylinux2014_aarch64", "manylinux_2_17_aarch64", "manylinux_2_28_aarch64",
                                "manylinux_2_31_aarch64", "manylinux_2_34_aarch64", "manylinux_2_35_aarch64",
                                "manylinux_2_39_aarch64"]),
    "macos-arm64": dict(triple="aarch64-apple-darwin", tags=MAC_ARM, folder="mac"),
    "macos-x86_64": dict(triple="x86_64-apple-darwin", tags=MAC_X86, folder="mac"),
}
SOURCE_ONLY = ["esptool"]        # published without a ready-made wheel: one is made here first (pure Python)

START = '''"""Starts the installed Hertzmes (made by devtools/build_setup.py). --selftest: build the whole
window without showing it, in a scratch data folder, say so and leave."""
import os
import site
import sys

here = os.path.dirname(os.path.abspath(__file__))
site.addsitedir(os.path.join(os.path.dirname(here), "site-packages"))
sys.path.insert(0, here)

if "--selftest" in sys.argv:
    import tempfile
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    os.environ["HERTZMES_HOME"] = tempfile.mkdtemp(prefix="hertzmes-selftest-")
    import cryptography, numpy, serial, sgp4, sounddevice, esptool      # noqa: E401,F401
    from PySide6.QtWidgets import QApplication
    import hertzmes
    from hertzmes.ui.context import Ctx
    from hertzmes.ui.main_window import MainWindow
    app = QApplication(sys.argv[:1])
    ctx = Ctx()
    win = MainWindow(ctx)
    line = "SELFTEST OK Hertzmes %s on %s, %d pages" % (hertzmes.__version__, sys.platform, len(win.page_index))
    ctx.shutdown()
    print(line, flush=True)
    os._exit(0)

from hertzmes.app import main

sys.exit(main())
'''

INSTALL_PS1 = r'''# Installs Hertzmes for this Windows user. No administrator rights, nothing downloaded.
$ErrorActionPreference = "Stop"
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$dest = $env:HERTZMES_INSTALL_DIR
if (-not $dest) { $dest = Join-Path $env:LOCALAPPDATA "Programs\Hertzmes" }
Add-Type -AssemblyName System.Windows.Forms
function Say($text, $icon) {
    if (-not $env:HERTZMES_QUIET) { [void][System.Windows.Forms.MessageBox]::Show($text, "Hertzmes", "OK", $icon) }
}
try {
    New-Item -ItemType Directory -Force $dest | Out-Null
    foreach ($d in "python", "app", "site-packages") {
        $p = Join-Path $dest $d
        if (Test-Path $p) { Remove-Item -Recurse -Force $p }
    }
    $zip = Join-Path $here "payload.zip"
    if (Test-Path $zip) {
        $tar = Join-Path $env:SystemRoot "System32\tar.exe"
        if (Test-Path $tar) {
            & $tar -xf $zip -C $dest
            if ($LASTEXITCODE -ne 0) { throw "the files could not be unpacked (tar said $LASTEXITCODE)" }
        } else {
            Expand-Archive -Path $zip -DestinationPath $dest -Force
        }
    } else {
        foreach ($d in "python", "app", "site-packages") { Copy-Item -Recurse -Force (Join-Path $here $d) $dest }
        Copy-Item -Force (Join-Path $here "uninstall.ps1") $dest
    }
    $pyw = Join-Path $dest "python\pythonw.exe"
    $start = Join-Path $dest "app\hertzmes_start.pyw"
    $ico = Join-Path $dest "app\hertzmes\art\hertzmes.ico"
    if (-not (Test-Path $pyw) -or -not (Test-Path $start)) { throw "the installed files are not complete" }
    if (-not $env:HERTZMES_NO_SHORTCUT) {
        $sh = New-Object -ComObject WScript.Shell
        foreach ($folder in "Desktop", "Programs") {
            $s = $sh.CreateShortcut((Join-Path ([Environment]::GetFolderPath($folder)) "Hertzmes.lnk"))
            $s.TargetPath = $pyw
            $s.Arguments = '"' + $start + '"'
            $s.WorkingDirectory = Join-Path $dest "app"
            $s.IconLocation = $ico
            $s.Description = "Hertzmes ham radio station"
            $s.Save()
        }
        $key = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\Hertzmes"
        New-Item -Force $key | Out-Null
        Set-ItemProperty $key DisplayName "Hertzmes"
        Set-ItemProperty $key DisplayVersion "@VERSION@"
        Set-ItemProperty $key DisplayIcon $ico
        Set-ItemProperty $key InstallLocation $dest
        Set-ItemProperty $key UninstallString ('powershell.exe -NoProfile -ExecutionPolicy Bypass -File "' + (Join-Path $dest "uninstall.ps1") + '"')
        Set-ItemProperty $key NoModify 1 -Type DWord
        Set-ItemProperty $key NoRepair 1 -Type DWord
    }
    Say "Hertzmes @VERSION@ is installed.`n`nStart it with the Hertzmes icon on the desktop or in the Start menu." "Information"
} catch {
    Say ("Hertzmes could not be installed:`n`n" + $_.Exception.Message) "Error"
    exit 1
}
'''

UNINSTALL_PS1 = r'''# Removes Hertzmes for this Windows user. The station's own data (%APPDATA%\Hertzmes: log, radios,
# keys, settings) is NOT touched.
$dest = Split-Path -Parent $MyInvocation.MyCommand.Path
foreach ($folder in "Desktop", "Programs") {
    Remove-Item -Force (Join-Path ([Environment]::GetFolderPath($folder)) "Hertzmes.lnk") -ErrorAction SilentlyContinue
}
Remove-Item -Recurse -Force "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\Hertzmes" -ErrorAction SilentlyContinue
foreach ($d in "python", "app", "site-packages") {
    Remove-Item -Recurse -Force (Join-Path $dest $d) -ErrorAction SilentlyContinue
}
Start-Process cmd.exe -WindowStyle Hidden -ArgumentList ('/c ping -n 3 127.0.0.1 >nul & rmdir /s /q "' + $dest + '"')
'''

INSTALL_CMD = '@echo off\r\npowershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0install.ps1"\r\n'

INSTALL_SH = r'''#!/bin/sh
# Installs Hertzmes for this user (Linux). No root, nothing downloaded.
set -e
here=$(cd "$(dirname "$0")" && pwd)
dest="${HERTZMES_INSTALL_DIR:-$HOME/.local/share/hertzmes}"
want="@ARCH@"
have=$(uname -m)
[ "$have" = "arm64" ] && have=aarch64
[ "$have" = "amd64" ] && have=x86_64
if [ "$have" != "$want" ]; then
    echo "This package is for $want computers and this one is $have: nothing was installed."
    echo "Fetch Hertzmes-@VERSION@-linux-$have.tar.gz from the project's releases page, if there is one."
    exit 1
fi
echo "Installing Hertzmes @VERSION@ in $dest ..."
mkdir -p "$dest"
rm -rf "$dest/python" "$dest/app" "$dest/site-packages"
cp -R "$here/app" "$here/site-packages" "$dest/"
tar -xzf "$here/python.tar.gz" -C "$dest"
cat > "$dest/hertzmes" <<EOF
#!/bin/sh
exec "$dest/python/bin/python3" "$dest/app/hertzmes_start.pyw" "\$@"
EOF
chmod +x "$dest/hertzmes"
cat > "$dest/uninstall.sh" <<EOF
#!/bin/sh
# Removes Hertzmes. The station's own data (the Hertzmes folder in your home folder) is not touched.
rm -f "\$HOME/.local/share/applications/hertzmes.desktop" "\$HOME/.local/bin/hertzmes"
rm -f "\$(xdg-user-dir DESKTOP 2>/dev/null || echo "\$HOME/Desktop")/hertzmes.desktop"
rm -rf "$dest"
echo "Hertzmes is removed."
EOF
chmod +x "$dest/uninstall.sh"
if [ -z "$HERTZMES_NO_SHORTCUT" ]; then
    apps="$HOME/.local/share/applications"
    desk=$(xdg-user-dir DESKTOP 2>/dev/null || echo "$HOME/Desktop")
    mkdir -p "$apps" "$HOME/.local/bin"
    cat > "$apps/hertzmes.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=Hertzmes
Comment=Ham radio station
Exec="$dest/hertzmes"
Icon=$dest/app/hertzmes/art/icon.png
Terminal=false
Categories=HamRadio;Network;
StartupWMClass=hertzmes
EOF
    chmod +x "$apps/hertzmes.desktop"
    ln -sf "$dest/hertzmes" "$HOME/.local/bin/hertzmes"
    if [ -d "$desk" ]; then
        cp "$apps/hertzmes.desktop" "$desk/hertzmes.desktop"
        chmod +x "$desk/hertzmes.desktop"
        gio set "$desk/hertzmes.desktop" metadata::trusted true 2>/dev/null || true
    fi
fi
if "$dest/hertzmes" --selftest >/dev/null 2>"$dest/selftest.log"; then
    echo "Done. Start it with the Hertzmes icon (desktop or applications menu), or: $dest/hertzmes"
else
    echo "Installed, but it did not start here. The reason is in $dest/selftest.log"
    echo "On an ARM computer it needs glibc 2.39 or newer (Debian 13, Ubuntu 24.04; see: ldd --version)."
    echo "Most often a system library is missing. On Debian / Ubuntu:"
    echo "  sudo apt install libportaudio2 libegl1 libgl1 libxkbcommon-x11-0 libxcb-cursor0 libxcb-icccm4 libxcb-keysyms1 libxcb-shape0 libfontconfig1 libdbus-1-3 libglib2.0-0 libgssapi-krb5-2"
fi
echo "Radios and rotators on serial ports: your user must be in the 'dialout' group"
echo "  sudo usermod -aG dialout \$USER     (then log out and in)"
'''

INSTALL_MAC = r'''#!/bin/sh
# Installs Hertzmes for this user (macOS). No password, nothing downloaded.
set -e
here=$(cd "$(dirname "$0")" && pwd)
app="${HERTZMES_INSTALL_DIR:-$HOME/Applications}/Hertzmes.app"
res="$app/Contents/Resources"
echo "Installing Hertzmes @VERSION@ as $app ..."
rm -rf "$app"
mkdir -p "$app/Contents/MacOS" "$res"
cp -R "$here/app" "$here/site-packages" "$res/"
tar -xzf "$here/python.tar.gz" -C "$res"
cp "$here/hertzmes.icns" "$res/hertzmes.icns"
cat > "$app/Contents/MacOS/Hertzmes" <<'EOF'
#!/bin/sh
res="$(cd "$(dirname "$0")/../Resources" && pwd)"
exec "$res/python/bin/python3" "$res/app/hertzmes_start.pyw" "$@"
EOF
chmod +x "$app/Contents/MacOS/Hertzmes"
cat > "$app/Contents/Info.plist" <<'EOF'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>CFBundleName</key><string>Hertzmes</string>
<key>CFBundleDisplayName</key><string>Hertzmes</string>
<key>CFBundleIdentifier</key><string>io.github.wyattrossell.hertzmes</string>
<key>CFBundleVersion</key><string>@VERSION@</string>
<key>CFBundleShortVersionString</key><string>@VERSION@</string>
<key>CFBundleExecutable</key><string>Hertzmes</string>
<key>CFBundleIconFile</key><string>hertzmes</string>
<key>CFBundlePackageType</key><string>APPL</string>
<key>NSHighResolutionCapable</key><true/>
<key>NSMicrophoneUsageDescription</key><string>Hertzmes listens to the radio's receive sound.</string>
</dict></plist>
EOF
xattr -dr com.apple.quarantine "$app" 2>/dev/null || true
if [ -z "$HERTZMES_NO_SHORTCUT" ] && [ -d "$HOME/Desktop" ]; then
    ln -sfn "$app" "$HOME/Desktop/Hertzmes"
fi
if "$app/Contents/MacOS/Hertzmes" --selftest >/dev/null 2>"$res/selftest.log"; then
    echo "Done. Start Hertzmes from the desktop, or from the Applications folder in your home folder."
else
    echo "Installed, but it did not start here. The reason is in $res/selftest.log"
fi
'''


def say(*a):
    print(*a, flush=True)


def run(cmd, **kw):
    r = subprocess.run([str(c) for c in cmd], **kw)
    if r.returncode:
        raise SystemExit(f"failed ({r.returncode}): {' '.join(str(c) for c in cmd)[:300]}")
    return r


def version() -> str:
    ns: dict = {}
    for line in (ROOT / "hertzmes" / "__init__.py").read_text(encoding="utf-8").splitlines():
        if line.startswith("__version__"):
            exec(line, ns)
    return ns["__version__"]


def fetch(url: str, to: Path) -> Path:
    if not to.exists():
        say("  fetching", url.rsplit("/", 1)[-1].replace("%2B", "+"))
        tmp = to.with_suffix(to.suffix + ".part")
        req = urllib.request.Request(url, headers={"User-Agent": "python-urllib"})
        with urllib.request.urlopen(req, timeout=60) as r, open(tmp, "wb") as f:
            shutil.copyfileobj(r, f, 1 << 20)
        tmp.replace(to)
    return to


def requirements() -> list:
    out = []
    for line in (ROOT / "requirements.txt").read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and not line.lower().startswith("pytest"):
            out.append(line)
    return out


def own_wheels() -> Path:
    """Wheels for the packages that publish none (pure Python, good for every system)."""
    d = CACHE / "wheels"
    d.mkdir(parents=True, exist_ok=True)
    for name in SOURCE_ONLY:
        if not list(d.glob(f"{name}-*.whl")):
            say("  making a wheel of", name)
            run([sys.executable, "-m", "pip", "wheel", "--no-deps", "-q", "-w", d, name])
    return d


def site_packages(name: str, t: dict) -> Path:
    d = CACHE / f"site-{name}"
    done = d / ".complete"
    if not done.exists():
        if d.exists():
            shutil.rmtree(d)
        say("  packages for", name)
        cmd = [sys.executable, "-m", "pip", "install", "-q", "--disable-pip-version-check", "--no-warn-script-location",
               "--target", d, "--only-binary=:all:", "--implementation", "cp", "--python-version", "3.12",
               "--abi", "cp312", "--abi", "abi3", "--abi", "none", "--find-links", own_wheels()]
        for tag in t["tags"]:
            cmd += ["--platform", tag]
        run(cmd + requirements())
        shutil.rmtree(d / "bin", ignore_errors=True)        # command-line helpers nobody starts from here
        done.write_text("ok")
    return d


def python_tar(t: dict) -> Path:
    url = PBS.format(tag=PBS_TAG, py=PY, triple=t["triple"])
    return fetch(url, CACHE / f"python-{PY}-{t['triple']}.tar.gz")


def app_files(stage: Path) -> None:
    """stage/app: the program, the firmware images, the standard forms, the licence."""
    app = stage / "app"
    skip = shutil.ignore_patterns("__pycache__", "*.pyc")
    shutil.copytree(ROOT / "hertzmes", app / "hertzmes", ignore=skip)
    for d in ("prebuilt", "prebuilt_v2"):
        if (ROOT / "firmware" / d).is_dir():
            shutil.copytree(ROOT / "firmware" / d, app / "firmware" / d)
    if (ROOT / "Standard_Forms").is_dir():
        shutil.copytree(ROOT / "Standard_Forms", app / "Standard_Forms")
    for f in ("LICENSE", "README.md"):
        shutil.copy2(ROOT / f, app / f)
    (app / "hertzmes_start.pyw").write_text(START, encoding="utf-8", newline="\n")


def stage_for(name: str, t: dict) -> Path:
    stage = CACHE / f"stage-{name}"
    if stage.exists():
        shutil.rmtree(stage)
    stage.mkdir(parents=True)
    app_files(stage)
    shutil.copytree(site_packages(name, t), stage / "site-packages",
                    ignore=shutil.ignore_patterns("__pycache__", ".complete"))
    return stage


def text(s: str, ver: str) -> str:
    return s.replace("@VERSION@", ver)


def zip_tree(folder: Path, to: Path, top: str = "") -> None:
    with zipfile.ZipFile(to, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for p in sorted(folder.rglob("*")):
            if p.is_file():
                z.write(p, (top + "/" if top else "") + p.relative_to(folder).as_posix())


def tar_tree(folder: Path, to: Path, top: str, runnable=()) -> None:
    """A .tar.gz with Unix permissions that make sense (this is written on Windows, which has none)."""
    def tidy(info: tarfile.TarInfo):
        info.uid = info.gid = 0
        info.uname = info.gname = ""
        rel = info.name[len(top) + 1:]
        info.mode = 0o755 if info.isdir() or rel in runnable else 0o644
        return info
    with tarfile.open(to, "w:gz", compresslevel=6) as tar:
        tar.add(folder, arcname=top, filter=tidy)


def icns(png: Path) -> bytes:
    """A Mac icon file from the 512 px PNG (PNG entries, which macOS 10.7 and later read)."""
    from PySide6.QtCore import QBuffer, Qt
    from PySide6.QtGui import QImage
    src = QImage(str(png))
    body = b""
    for kind, size in ((b"ic07", 128), (b"ic08", 256), (b"ic09", 512)):
        buf = QBuffer()
        buf.open(QBuffer.WriteOnly)
        src.scaled(size, size, Qt.KeepAspectRatio, Qt.SmoothTransformation).save(buf, "PNG")
        data = bytes(buf.data())
        body += kind + struct.pack(">I", len(data) + 8) + data
    return b"icns" + struct.pack(">I", len(body) + 8) + body


def build_windows(name: str, t: dict, ver: str) -> list:
    out = OUT / t["folder"]
    out.mkdir(parents=True, exist_ok=True)
    stage = stage_for(name, t)
    say("  unpacking its Python")
    with tarfile.open(python_tar(t)) as tar:
        tar.extractall(stage, filter="data")
    (stage / "uninstall.ps1").write_text(UNINSTALL_PS1, encoding="utf-8")
    # 1. the folder as a zip, with its installer beside the files
    folder_zip = out / f"Hertzmes-{ver}-{name}.zip"
    say("  writing", folder_zip.name)
    (stage / "install.ps1").write_text(text(INSTALL_PS1, ver), encoding="utf-8")
    (stage / "Install.cmd").write_text(INSTALL_CMD, encoding="ascii", newline="")
    zip_tree(stage, folder_zip, top=f"Hertzmes-{ver}")
    made = [folder_zip]
    # 2. one Setup.exe: packaging/windows/Setup.cs, compiled with the C# compiler that is part of
    #    Windows, with the files to install added to its end as a zip and eight bytes of length.
    #    (Windows' IExpress was tried first: its package unpacked but never ran its install step.)
    csc = Path(os.environ.get("SystemRoot", r"C:\\Windows")) / "Microsoft.NET" / "Framework64" / "v4.0.30319" / "csc.exe"
    if not csc.exists():
        say("  no C# compiler here (", csc, "): the Setup.exe is not made")
        return made
    box = CACHE / "setup-exe"
    if box.exists():
        shutil.rmtree(box)
    box.mkdir()
    (stage / "install.ps1").unlink()
    (stage / "Install.cmd").unlink()
    src = ROOT / "packaging" / "windows"
    (box / "Setup.cs").write_text(text((src / "Setup.cs").read_text(encoding="utf-8"), ver), encoding="utf-8")
    stub = box / "stub.exe"
    run([str(csc), "/nologo", "/target:winexe", "/optimize+", "/platform:anycpu",
         f"/out:{stub}", f"/win32icon:{ROOT / 'hertzmes' / 'art' / 'hertzmes.ico'}",
         f"/win32manifest:{src / 'Setup.manifest'}",
         "/r:System.IO.Compression.dll", "/r:System.IO.Compression.FileSystem.dll",
         "/r:System.Windows.Forms.dll", "/r:System.Drawing.dll", str(box / "Setup.cs")])
    say("  packing the payload")
    payload = box / "payload.zip"
    zip_tree(stage, payload)
    exe = out / f"Hertzmes-{ver}-Setup.exe"
    say("  writing", exe.name)
    with open(exe, "wb") as f:
        f.write(stub.read_bytes())
        with open(payload, "rb") as z:
            shutil.copyfileobj(z, f, 1 << 20)
        f.write(struct.pack("<q", payload.stat().st_size))
    made.append(exe)
    return made


def build_unix(name: str, t: dict, ver: str) -> list:
    out = OUT / t["folder"]
    out.mkdir(parents=True, exist_ok=True)
    stage = stage_for(name, t)
    shutil.copy2(python_tar(t), stage / "python.tar.gz")
    if name.startswith("macos"):
        script = "Install Hertzmes.command"
        (stage / script).write_text(text(INSTALL_MAC, ver), encoding="utf-8", newline="\n")
        (stage / "hertzmes.icns").write_bytes(icns(ROOT / "hertzmes" / "art" / "icon.png"))
    else:
        script = "install.sh"
        (stage / script).write_text(text(INSTALL_SH, ver).replace("@ARCH@", name.split("-", 1)[1]),
                                    encoding="utf-8", newline="\n")
    to = out / f"Hertzmes-{ver}-{name}.tar.gz"
    say("  writing", to.name)
    tar_tree(stage, to, top=f"Hertzmes-{ver}-{name}", runnable=(script,))
    return [to]


def main(argv) -> int:
    names = argv or list(TARGETS)
    for n in names:
        if n not in TARGETS:
            raise SystemExit(f"unknown target {n!r}: choose from {', '.join(TARGETS)}")
    ver = version()
    CACHE.mkdir(parents=True, exist_ok=True)
    made = []
    for n in names:
        say(f"{n}:")
        made += (build_windows if n.startswith("windows") else build_unix)(n, TARGETS[n], ver)
    say("\nMade:")
    for p in made:
        say(f"  {p.relative_to(ROOT)}  {p.stat().st_size / 1e6:.0f} MB")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
