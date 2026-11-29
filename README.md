# 🏓 Foosball Challenge

A self-hosted web app for running a **monthly office foosball league** — 2v2 matches, a fair skill-based rating system, face-verified results, a month-end **Final**, and automatic archiving of every season.

Built with **Flask**, plain HTML/CSS/JS and **OpenCV** (on-server face recognition). No database. All data lives in readable JSON files.

---

## Table of contents

- [Features](#-features)
- [How it works](#-how-it-works)
  - [Rating engine (FRS-PRO)](#rating-engine-frs-pro)
  - [Leaderboard, Q/E and idle rules](#leaderboard-qe-and-idle-rules)
  - [Face verification](#face-verification)
  - [Final mode](#final-mode)
  - [Month rollover & archive](#month-rollover--archive)
- [Project structure](#-project-structure)
- [Getting started (local)](#-getting-started-local)
- [Configuration](#-configuration)
- [Deployment](#-deployment)
  - [Hugging Face Spaces (Docker)](#hugging-face-spaces-docker)
  - [PythonAnywhere](#pythonanywhere)
- [Data files & backups](#-data-files--backups)
- [Routes](#-routes)
- [Security notes](#-security-notes)
- [Troubleshooting](#-troubleshooting)

---

## ✨ Features

| Area | What you get |
|---|---|
| **League play** | Log 2v2 matches (Defender + Attacker per team, first to 10). Live leaderboard with rank, rating, W/L, form, streak and roles. |
| **Fair ratings** | Blended team + individual Elo with adaptive K-factor, Bayesian shrinkage, margin-of-victory, newcomer / repeat-pair / role / streak adjustments, and idle decay. |
| **"View Computation"** | Every match shows a plain-English breakdown of exactly how each player's points were calculated. |
| **Face verification** | Each team takes **one live photo** (both teammates in frame). The server checks both faces match the registered players before the result counts. |
| **Final mode** | Pick 4 finalists from the registered players, play a 3-match round-robin, every score face-verified. Champion and runner-ups are computed automatically. |
| **Monthly archive** | When a month ends, everything is saved to `prev_data/<month>_<year>/` as CSV + JSON, along with the last completed Final. |
| **Fresh start each month** | Stats reset; only name, photo and a **normalized starting score** carry over. |
| **Password gate** | Single shared password, 30-minute idle logout. |
| **One-click backup** | `/backup` downloads a zip of `data.json`, face photos and all archives. |
| **Imported history** | Legacy matches from the previous deployment are preserved with their original point deltas (tagged *Imported*). |

---

## 🧠 How it works

### Rating engine (FRS-PRO)

Ratings are **not** stored incrementally — after every change the app **replays the full match history deterministically** (`replay_all_matches`), so deleting a match or fixing data always yields a consistent leaderboard.

Each match combines:

- **Blended expectation** – 50 % team-average expectation + 50 % individual expectation (`BLEND_ALPHA`), logistic scale `ELO_SCALE = 600`.
- **Adaptive K-factor** – high for newcomers (starts at 240, decaying toward 80), with an overplay penalty on losses past 30 matches.
- **Bayesian shrinkage** – ratings are pulled toward the starting value until enough matches are played (`BAYESIAN_N0 = 8`).
- **Margin multiplier** – bigger wins move more points.
- **Newcomer dampener** – beating/losing to players with very few matches counts less.
- **Repeat-pair decay** – the same pair playing together repeatedly earns diminishing points (1.00 → 0.52 by the 10th time).
- **Role dampener** – balances Defender/Attacker specialists vs. all-rounders.
- **Streak & form** – hot/cold streak multipliers and recent-form volatility.
- **Idle decay & comeback boost** – see below.

### Leaderboard, Q/E and idle rules

- **Q/E (qualified / eligible)** – a player is *qualified* once they've played at least `round(0.5 × average matches of the top 4 players)` matches, **capped at 12**.
- Ranking sorts qualified players first, then by rating and wins.
- **Idle decay** – only Mon–Fri office hours count. After 48 working hours of inactivity, rating decays by 0.1–0.2 % per hour. Returning players get a small comeback K-boost.
- **Idle lock** – 5+ working days (120 h) away removes Q/E status until the player plays again.

### Face verification

- Uses OpenCV's **YuNet** (detection) and **SFace** (recognition) ONNX models.
- Models are **downloaded automatically on first use** into `models/` (Docker builds pre-download them).
- Every player registers one reference face from their profile page. Duplicate faces (a different player already registered with a very similar face) are rejected.
- When a match is submitted it is held as **pending**. Each team must take one photo showing **both** teammates:
  - exactly two faces required,
  - each face must match the correct registered player,
  - **10-minute** time limit and **5 failed attempts per team** before the pending match is cancelled.
- Final-mode scores go through the same check. If a finalist has no registered face yet, the setup screen asks for their initial photo right there.
- Set `REQUIRE_FACE_VERIFICATION=0` to disable (testing only).

### Final mode

1. Open **/final** and choose **4 finalists** from the registered player list (top 4 are auto-filled as seeds).
2. The app builds a **3-match round-robin** so every finalist partners with every other finalist once, seeded to balance team strength.
3. Each match score is submitted and face-verified.
4. Standings use wins, then point difference (goals for/against). When all 3 matches are in, the **Champion** and **Runner-up** are set and `final_data.csv/json` are written to the archive.

### Month rollover & archive

The rollover runs automatically on the **first logged-in request after the calendar month changes**.

What happens:

1. All matches are replayed to the exact start of the new month.
2. **Normalized scores** are computed for next month (see below).
3. Files are written to `prev_data/<month>_<year>/` (for example `prev_data/december_2026/`):

   | File | Contents |
   |---|---|
   | `<month>.csv` | Final player stats + the "Normalized Score (next month start)" column |
   | `<month>.json` | Same data, machine-readable |
   | `<month>_matches.csv` | Every match played that month |
   | `final_data.csv` / `final_data.json` | The latest **completed** Final of that month — Champion, Runner-up, 3rd, 4th |

4. The leaderboard is wiped. **Players, names and profile photos stay forever.**
5. Each player starts the new month at their normalized score; the previous month's ranks and stats are hidden (only available in `prev_data/`).

**Normalization**

- Only players who reached the Q/E minimum (≥ min matches, max 12) are normalized.
- Score = z-score of their rating × `0.55 × 75`, clamped to **±75**.
- Everyone else starts at **0.0** (treated as *unranked* until they play their first match of the new season).

---

## 📁 Project structure

```
.
├── app.py                 # Flask routes only (login gate, league, verify, final, backup)
├── config.py              # All settings, paths and thresholds (env-driven)
├── storage.py             # Atomic JSON read/write, locking, name helpers
├── rating_engine.py       # FRS-PRO engine, replay, month seeds, Final draw/standings
├── face_engine.py         # Face detection / enrolment / team verification (OpenCV)
├── archive.py             # Monthly rollover + prev_data CSV/JSON writers
├── data.json              # Seed data (players + matches); live copy lives in DATA_DIR
├── requirements.txt       # Python dependencies
├── Dockerfile             # Hugging Face / container image
├── templates/
│   ├── index.html         # Leaderboard, match form, feed, computation modals
│   ├── profile.html       # Player profile + face registration
│   ├── final.html         # Final setup, scoring, standings
│   ├── verify.html        # Shared team-photo verification page
│   └── login.html         # Password gate
├── static/
│   ├── css/               # index, profile, final, verify, login, face_capture
│   └── js/                # index, final, verify, face_capture, photo_form
├── models/                # ONNX face models (auto-downloaded, git-ignored)
├── faces/                 # Registered face photos + index (created at runtime)
├── prev_data/             # Monthly archives (created at runtime)
└── old_code_backup/       # Original single-file app (reference only)
```

---

## 🚀 Getting started (local)

**Requirements:** Python 3.10+ and a webcam/phone camera for face features.

```bash
# 1. Clone
git clone <your-repo-url>
cd <repo-folder>

# 2. Create a virtual environment
python -m venv .venv
# Windows:
.venv\Scripts\activate
# macOS / Linux:
source .venv/bin/activate

# 3. Install dependencies
pip install -r requirements.txt

# 4. Run
python app.py
```

Open <http://localhost:5000> and sign in with the default password `nobita`.

> ⚠️ Browsers only allow camera access on **HTTPS** or `localhost`. For phones on your network, deploy it or use an HTTPS tunnel.

Quick test without cameras:

```bash
# PowerShell
$env:REQUIRE_FACE_VERIFICATION="0"; python app.py
# bash
REQUIRE_FACE_VERIFICATION=0 python app.py
```

The first face registration downloads the models (~39 MB) into `models/`.

---

## ⚙️ Configuration

All settings are environment variables (see `config.py`).

| Variable | Default | Purpose |
|---|---|---|
| `APP_PASSWORD` | `nobita` | Shared login password. **Change it.** |
| `SECRET_KEY` | built-in dev key | Signs session cookies. **Set a long random value in production.** |
| `LOGIN_IDLE_MINUTES` | `30` | Auto-logout after inactivity |
| `REQUIRE_FACE_VERIFICATION` | `1` | `0` disables live-photo checks |
| `DATA_DIR` | auto | Where live data is written. Auto-uses `/data` if writable, else the project folder |
| `FACES_DIR` | `<DATA_DIR>/faces` | Registered face photos + index |
| `MODELS_DIR` | `./models` | Face model files |
| `CROSS_SITE_COOKIES` | auto | Set to `1` automatically on Hugging Face Spaces (iframe cookies) |
| `PORT` | `5000` | Port for `python app.py` |
| `FLASK_DEBUG` | off | `1` enables debug mode locally |

Generate a strong secret:

```bash
python -c "import secrets; print(secrets.token_hex(32))"
```

---

## ☁️ Deployment

> **Important – run a single process.** The app uses an in-process lock and a per-process session id. Use **one** worker (threads are fine). Multiple workers will cause random logouts and possible data races.

### Hugging Face Spaces (Docker)

1. Create a new Space → SDK: **Docker**.
2. Push this repository to the Space.
3. In **Settings → Variables and secrets**, add `APP_PASSWORD` and `SECRET_KEY` as secrets.
4. The included `Dockerfile`:
   - runs as non-root user `1000`,
   - pre-downloads the face models at build time,
   - serves on port **7860** with `gunicorn -w 1 --threads 4`.

⚠️ **Free Spaces have ephemeral disk** — data is lost on restart/rebuild. Either attach **persistent storage** (the app auto-uses `/data`) or download `/backup` regularly.

### PythonAnywhere

1. Upload all `.py` files, `data.json`, `requirements.txt`, `templates/` and `static/` to your home folder (e.g. `/home/<user>/`).
2. Create a virtualenv with **Python 3.10** and install requirements:
   ```bash
   mkvirtualenv --python=/usr/bin/python3.10 foosball
   pip install -r requirements.txt
   ```
3. In the **Web** tab, set the virtualenv path and Python version to match.
4. Create `flask_app.py` in your home folder:
   ```python
   import os, sys
   os.environ["APP_PASSWORD"] = "change-me"
   os.environ["SECRET_KEY"] = "<long random string>"
   sys.path.insert(0, "/home/<user>")
   from app import app
   application = app
   ```
5. Click **Reload** and open `https://<user>.pythonanywhere.com`.

Free accounts have a 512 MB disk quota and restricted outbound access; the face models are fetched from GitHub (allow-listed). If the download is blocked, upload the two `.onnx` files into `models/` manually.

---

## 💾 Data files & backups

| Path | What it is |
|---|---|
| `data.json` | Live state: players, matches, pending matches, Final state, current month |
| `faces/` | Registered face photos + embedding index |
| `prev_data/<month>_<year>/` | Archived seasons |
| `/backup` (route) | Downloads a zip of `data.json` + `faces/` + `prev_data/` |

- Writes are **atomic** (temp file + replace) with retry on Windows file locks.
- On first boot, the bundled `data.json` is copied into `DATA_DIR` if no live data exists.
- **Back up before every redeploy.**

---

## 🛣️ Routes

| Route | Method | Description |
|---|---|---|
| `/login`, `/logout` | GET/POST | Password gate |
| `/` | GET | Leaderboard, match form, feed |
| `/player/<name>` | GET | Player profile and stats |
| `/add_player` | POST | Register a new player |
| `/register_face/<name>` | POST | Save a player's reference face |
| `/face/<name>` | GET | Serve a player's profile photo |
| `/submit_match` | POST | Submit a match (goes pending if face verification is on) |
| `/verify/<id>` | GET | Team-photo verification page |
| `/verify_face/<id>/<team>` | POST | Verify one team's photo |
| `/cancel_pending/<id>` | POST | Cancel a pending match |
| `/delete_match/<id>` | POST | Delete one of the most recent matches |
| `/final` | GET | Final setup / scoring / standings |
| `/final/create`, `/final/new` | POST | Create or reset a Final |
| `/final/submit_score/<n>` | POST | Submit Final match score |
| `/final/verify`, `/final/verify_face/<team>`, `/final/cancel_verify` | GET/POST | Final photo verification |
| `/backup` | GET | Download full data backup zip |

---

## 🔒 Security notes

- Authentication is a **single shared password** — suitable for a trusted office group, not a public service.
- Always override `APP_PASSWORD` and `SECRET_KEY` in production; never commit real values.
- Face photos are stored on the server disk. Make sure everyone consents.
- Request size is capped (6 MB) and photo size is validated.

---

## 🩺 Troubleshooting

| Problem | Fix |
|---|---|
| Random logouts / "session expired" | You're running multiple workers. Use exactly **one**. |
| Camera doesn't open | Use **HTTPS** (or `localhost`) and allow browser camera permission. |
| "Face not registered" when submitting a match | Open the player's profile and register a face first. |
| First face action is slow | Models are downloading (~39 MB) on first use. |
| `ImportError: cannot import name 'app'` (PythonAnywhere) | `flask_app.py` must expose `app` (and `application`). |
| `_posixsubprocess` error creating venv | Use `python3.10` for the virtualenv. |
| Data vanished after redeploy (Hugging Face) | Free disk is ephemeral. Use persistent storage or `/backup`. |
| Can't write `data.json` on Windows | Antivirus/indexer lock — the app retries automatically. |

---
