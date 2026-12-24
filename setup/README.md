# setup: the offline installers

Made by `devtools/build_setup.py`. Everything a computer needs to run Hertzmes with no
internet connection is inside each file: a Python of its own, every package, the
program, the rotator firmware images and the Winlink standard forms.

| File | For | How |
|---|---|---|
| `windows/Hertzmes-<version>-Setup.exe` | Windows 10 / 11, 64-bit | Double-click. Desktop and Start menu icon. |
| `windows/Hertzmes-<version>-windows-x64.zip` | the same, as a folder | Unzip, run `Install.cmd`. |
| `linux/Hertzmes-<version>-linux-x86_64.tar.gz` | Linux, 64-bit Intel / AMD | `tar xzf`, then `./install.sh`. |
| `linux/Hertzmes-<version>-linux-aarch64.tar.gz` | Linux, 64-bit ARM (glibc 2.39 or newer: Debian 13, Ubuntu 24.04) | the same |
| `mac/Hertzmes-<version>-macos-arm64.tar.gz` | Macs with Apple silicon | Unpack, open `Install Hertzmes.command`. |
| `mac/Hertzmes-<version>-macos-x86_64.tar.gz` | Intel Macs | the same |

Nothing needs administrator rights. Where it goes: `%LOCALAPPDATA%\Programs\Hertzmes`,
`~/.local/share/hertzmes`, `~/Applications/Hertzmes.app`. The station's own data (log,
radios, keys, settings) is kept apart and is never touched by installing or removing.

## Making them again

    .venv\Scripts\python.exe devtools\build_setup.py

It downloads Python for each system and the packages once (kept in `setup/.cache`,
which can be deleted) and builds all six files on Windows. One target alone:
`devtools\build_setup.py linux-aarch64`.

## Publishing a version

1. Set the version in `hertzmes/__init__.py`, build, test.
2. On GitHub: Releases > Draft a new release, tag `v<version>` (for example `v0.2.0`),
   and attach the six files from this folder as assets. The update window picks a file by
   the end of its name (`Setup.exe`, `linux-x86_64.tar.gz`, `linux-aarch64.tar.gz`,
   `macos-arm64.tar.gz`, `macos-x86_64.tar.gz`): keep those endings.
3. Every installed copy with a lower version then tells its operator, within a day,
   that the new one is out.

These files are large and are not stored in git (`.gitignore`): they belong in a release.

## What has been tried (2026-12-13; the ARM package 2026-12-24)

- Linux on ARM: the `linux-aarch64` package was installed in an EMULATED ARM Ubuntu 24.04
  container (Docker on the Windows laptop), after installing the system libraries the
  install script names: its self-test built all 25 pages, and the Intel package refused to
  install there (`install.sh` checks the processor first). NOT tried: any real ARM
  computer, a screen, sound, a radio. It cannot run on Debian 12 / Raspberry Pi OS
  "bookworm": the Qt packages for ARM need glibc 2.39. 32-bit ARM has no package.

- Windows: the Setup.exe was run quietly into a scratch folder with no icons, and the
  installed copy built its whole window with its own Python. The folder zip's
  `Install.cmd` was tried the same way. NOT yet tried: the Setup.exe by double-click
  with its windows, the icons it makes, and the entry under Settings > Apps.
- Linux: installed in a plain Ubuntu 24.04 container. It builds every page, and the real
  program started and ran under a virtual X screen. A plain Ubuntu needed these first
  (the one thing that is not inside the package; most desktops have most of them):

      sudo apt install libportaudio2 libegl1 libgl1 libxkbcommon-x11-0 libxcb-cursor0 libxcb-icccm4 libxcb-keysyms1 libxcb-shape0 libfontconfig1 libdbus-1-3 libglib2.0-0 libgssapi-krb5-2

  Radios, sound cards and rotators have not been tried on Linux, nor the desktop icon on
  a real desktop.
- Mac: never run on a Mac. The package is put together from the Mac's own ready-made
  files, the same way as the Linux one.

The Setup.exe is this project's own small installer (`packaging/windows/Setup.cs`,
compiled with the C# compiler that is part of Windows). It is not code-signed, so
Windows SmartScreen will say "unknown publisher" (More info > Run anyway). A Mac will
want right-click > Open the first time.
