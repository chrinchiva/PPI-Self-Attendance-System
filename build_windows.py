"""Build the Windows installer:  PyInstaller (app folder)  ->  Inno Setup (Setup.exe)  ->  portable .zip.

Run via build_windows.bat. Options:
  --skip-installer   only build the app folder + portable zip
  --no-auto-inno     never download Inno Setup (just say what to do)
"""
import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DIST = ROOT / "dist" / "PPI-Attendance"
OUT = ROOT / "dist-installer"
INNO_URL = "https://github.com/jrsoftware/issrc/releases/download/is-6_7_4/innosetup-6.7.4.exe"  # official release, pinned


def step(msg: str) -> None:
    print(f"\n=== {msg}", flush=True)


def version() -> str:
    m = re.search(r'^VERSION = "(.+)"', (ROOT / "app" / "version.py").read_text(encoding="utf-8"), re.M)
    if not m:
        sys.exit("Cannot read VERSION from app/version.py")
    return m.group(1)


def run(cmd: list[str], **kw) -> None:
    print("> " + " ".join(str(c) for c in cmd), flush=True)
    r = subprocess.run(cmd, cwd=ROOT, **kw)
    if r.returncode:
        sys.exit(f"Command failed with exit code {r.returncode}")


def find_iscc() -> str | None:
    cands = []
    for ver in ("6", "7"):
        for var in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
            base = os.environ.get(var)
            if base:
                sub = f"Programs\\Inno Setup {ver}" if var == "LOCALAPPDATA" else f"Inno Setup {ver}"
                cands.append(Path(base) / sub / "ISCC.exe")
    cands.append(Path(shutil.which("iscc") or ""))
    return next((str(c) for c in cands if str(c) and c.is_file()), None)


def install_inno() -> str | None:
    """Download the official Inno Setup installer, verify its digital signature, install for the current user (no admin)."""
    step("Inno Setup not found - downloading the official installer (about 7 MB, from github.com/jrsoftware)")
    tmp = Path(tempfile.gettempdir()) / "innosetup-setup.exe"
    try:
        req = urllib.request.Request(INNO_URL, headers={"User-Agent": "Mozilla/5.0 PPI-Attendance-build"})
        with urllib.request.urlopen(req, timeout=120) as r, tmp.open("wb") as f:
            shutil.copyfileobj(r, f)
    except Exception as e:
        print(f"Download failed: {e}")
        return None
    sig = subprocess.run(["powershell", "-NoProfile", "-Command",
                          f"(Get-AuthenticodeSignature '{tmp}').Status"], capture_output=True, text=True).stdout.strip()
    if sig != "Valid":
        print(f"Downloaded file has no valid digital signature ({sig or 'unknown'}) - not running it.")
        return None
    print("Signature OK. Installing for the current user (no admin needed) ...")
    subprocess.run([str(tmp), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/CURRENTUSER", "/SP-"], check=False)
    return find_iscc()


def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main() -> None:
    skip_installer = "--skip-installer" in sys.argv
    auto_inno = "--no-auto-inno" not in sys.argv
    v = version()
    print(f"PPI Attendance {v}")
    OUT.mkdir(exist_ok=True)

    step("1/3  Building the app (PyInstaller) - takes 1-3 minutes")
    shutil.rmtree(ROOT / "dist", ignore_errors=True)
    run([sys.executable, "-m", "PyInstaller", "packaging/ppi_attendance.spec", "--noconfirm", "--clean"])
    if not (DIST / ("PPI-Attendance.exe" if os.name == "nt" else "PPI-Attendance")).exists():
        sys.exit("PyInstaller did not produce the app folder.")

    step("2/3  Portable zip")
    z = shutil.make_archive(str(OUT / f"PPI-Attendance-portable-{v}"), "zip", DIST.parent, DIST.name)
    print("  ->", z)

    if skip_installer:
        print("\nSkipped installer (--skip-installer). App folder:", DIST)
        return

    step("3/3  Installer (Inno Setup)")
    iscc = find_iscc() or (install_inno() if auto_inno and os.name == "nt" else None)
    if not iscc:
        print("\nInno Setup 6 is not available, so Setup.exe was not made.")
        print("The app itself is built: run  dist\\PPI-Attendance\\PPI-Attendance.exe")
        print("and the portable zip is in dist-installer\\ .")
        print("To get Setup.exe: install Inno Setup (6 or 7) from https://jrsoftware.org/isdl.php and run this again.")
        sys.exit(2)
    run([iscc, f"/DAppVersion={v}", str(ROOT / "packaging" / "installer.iss")])
    exe = OUT / f"PPI-Attendance-Setup-{v}.exe"
    if not exe.exists():
        sys.exit("Inno Setup finished but the installer file is missing.")
    (OUT / (exe.name + ".sha256")).write_text(f"{sha256(exe)}  {exe.name}\n", encoding="ascii")
    print(f"\nDONE  ->  {exe}  ({exe.stat().st_size / 1048576:.1f} MB)")
    print("Upload this file to a GitHub Release (tag v%s) so the in-app update check can find it." % v)
    if os.name == "nt":
        os.startfile(str(OUT))  # type: ignore[attr-defined]


if __name__ == "__main__":
    main()
