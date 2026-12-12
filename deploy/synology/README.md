# Run PPI Attendance (dashboard + Telegram bot) on a Synology NAS

The NAS runs it 24/7, so the Telegram bot always answers. Teachers/students only need Telegram; admins open
`http://NAS-IP:8000` from any PC on the school network.

Pick ONE way:

| Way | Good when | Effort |
|---|---|---|
| **A. Ready image** (recommended) | NAS has *Container Manager* (DSM 7.2) or *Docker* (DSM 7.0/7.1) | 10 min, no building |
| **B. Build on the NAS** | same, but you did not publish the image on GitHub | 15 min |
| **C. No Docker** | older/small models without Container Manager | 20 min, Python package |

## A. Ready image (GitHub builds it for you)
1. **One time on GitHub:** push the project and a tag (`git tag v3.3.0 && git push --tags`, see RELEASING.md). The
   *Actions* tab builds `ghcr.io/<owner>/<repo>` for Intel **and** ARM NAS. Then on GitHub: your profile →
   *Packages* → the package → *Package settings* → **Change visibility → Public** (so the NAS can download it without a login).
2. **On the NAS (File Station):** create `/docker/ppi-attendance/data` (shared folder *docker* → folder *ppi-attendance* → *data*).
3. **Container Manager → Project → Create:** name `ppi-attendance`, path `/docker/ppi-attendance`, source *Create docker-compose.yml*,
   paste `docker-compose.image.yml` and put your repository in place of `OWNER/REPO` (lower-case). Next → *Done*.
4. Open `http://NAS-IP:8000`, sign in `admin / ChangeMe123`, **change the password** (Settings → Security).
5. Settings → **About & Updates** → paste the **Telegram bot token**. The top bar turns green *Bot online* within ~30 s.

## B. Build on the NAS
Copy the whole project folder to `/volume1/docker/ppi-attendance/src`, use `docker-compose.yml` (in the project root) as the
project file in Container Manager and press **Build**. Same steps 4–5 as above.

## C. Without Docker
Package Center → install **Python 3.11** (or newer). Copy the project folder to `/volume1/PPI-Attendance/app-src`.
Control Panel → **Task Scheduler → Create → Triggered Task → User-defined script**: event *Boot-up*, user *root*, command
`sh /volume1/PPI-Attendance/app-src/deploy/synology/run_without_docker.sh`. Run it once manually. Data lives in
`/volume1/PPI-Attendance/data-home`; the log is `run.log` there.

## Move the data from your PC
1. On the PC close the app (tray icon → Quit). Copy `%LOCALAPPDATA%\PPI-Attendance\data` (and the `.env` file next to it)
   to the NAS data folder (A/B: `/docker/ppi-attendance/data`; C: `/volume1/PPI-Attendance/data-home`).
2. Start the project. All teachers, classes, attendance and the bot token come with it.
3. Use the bot on **one** computer only: stop the PC copy first, otherwise Telegram answers *conflict* errors.

## Updating
- Way A: push a new tag on GitHub → Container Manager → Project → *Action → Build/Pull* → *Start*. Data stays in the volume.
- The in-app *Check for updates* shows the new version and these instructions.

## Safety checklist
- **Backups:** Settings → Backup. Add *Another folder* = a shared folder on the NAS (inside the container use `/data/backups`
  - already there) and let **Hyper Backup** copy `/docker/ppi-attendance/data` to a USB disk / cloud; or **Cloud Sync** → Google Drive.
- **Network:** keep port 8000 on the school LAN. Do **not** forward it on the router. For access from home use *QuickConnect*,
  a VPN (Synology VPN Server), or a reverse proxy with a certificate:
  Control Panel → Login Portal → Advanced → **Reverse Proxy** → `https://attendance.yourdomain` → `localhost:8000`
  (get the certificate in Control Panel → Security → Certificate → Let's Encrypt).
- **Time:** the compose file sets `TZ=Asia/Phnom_Penh`. Reports and late-minutes use it.
- **Health:** Container Manager shows the container *healthy*; the dashboard top bar shows *Bot online*.
- **Passwords:** change `admin / ChangeMe123` immediately; the dashboard has no HTTPS by itself.
