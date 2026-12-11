# Publishing a new version (GitHub)

## One-time setup
1. Create a GitHub repository, e.g. `your-account/ppi-attendance` (private is fine for building; the in-app update
   check needs the repo to be **public**, or releases to be public).
2. In this folder:
   ```
   git init
   git add .
   git commit -m "PPI Attendance 3.2.0"
   git branch -M main
   git remote add origin https://github.com/your-account/ppi-attendance.git
   git push -u origin main
   ```
   (`.env`, `data/` and builds are in `.gitignore`: your bot token and database are never uploaded.)
3. In the app: **Settings -> About & Updates -> GitHub repository** -> `your-account/ppi-attendance` (installed builds
   made by GitHub Actions already know their repository).

## Every release
1. Change `VERSION` in `app/version.py` (e.g. `3.3.0`), commit, push.
2. ```
   git tag v3.3.0
   git push --tags
   ```
3. GitHub Actions (Actions tab) runs the tests, builds `PPI-Attendance-Setup-3.3.0.exe` on Windows and attaches it,
   with a SHA-256 file, to a new Release. (~5-8 minutes.)
4. Running copies of the app show "⬆ Update 3.3.0" in the top bar (checked every 12 h, or press *Check for updates now*).
   Download the installer from there and run it: it closes the app, upgrades and keeps all data.

## Build locally instead
Install Python 3.10+ on Windows, then double-click `build_windows.bat` (it downloads Inno Setup automatically if missing).
Output: `dist-installer\PPI-Attendance-Setup-<version>.exe`.

## Notes
- The installer is per-user (no admin rights). Data lives in `%LOCALAPPDATA%\PPI-Attendance` and survives upgrades
  and uninstall. Back it up (Settings -> Backup).
- Windows SmartScreen may warn "unknown publisher" because the exe is not code-signed. Click *More info -> Run anyway*.
  A code-signing certificate removes this (paid).
