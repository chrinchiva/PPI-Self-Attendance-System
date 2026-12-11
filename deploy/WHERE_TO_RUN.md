# Where should PPI Attendance run?

| | Windows PC (installer) | Synology NAS (Docker) |
|---|---|---|
| Setup | double-click Setup.exe | Container Manager + docker-compose.yml |
| Always on (bot answers 24/7) | only while PC is on | yes - best |
| Admin opens dashboard | that PC (http://127.0.0.1:8000) | any PC: http://NAS-IP:8000 |
| Backups | local + folder/WebDAV | local volume + Hyper Backup / Cloud Sync |
| Updates | download new Setup.exe | rebuild container (`docker compose up -d --build`) |

**Recommendation:** start on the PC with "Another folder" pointing at the NAS or at Google Drive for desktop
(Settings → Backup). When the school wants the bot always online, move to the NAS: copy the PC's
`%LOCALAPPDATA%\PPI-Attendance\data` folder to `/volume1/docker/ppi-attendance/data` and start the container.

**Google Drive:** install "Google Drive for desktop" on the PC, then use its folder (e.g. `G:\My Drive\PPI-Backups`) as
"Another folder". On the NAS use *Cloud Sync* between the backups folder and Google Drive.

Keep the live database on the machine that runs the app (PC disk or NAS volume). Never put the .db file on a network
share that the app opens over SMB - SQLite can be corrupted that way. Backups (zip files) are safe to copy anywhere.

NAS security: the dashboard has a password but no HTTPS. Keep it on the school LAN/VPN; for outside access use a
reverse proxy with a certificate. Change the default admin password first.
