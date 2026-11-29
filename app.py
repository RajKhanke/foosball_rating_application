import os
import io
import hmac
import uuid
import zipfile
from datetime import datetime, timedelta
from urllib.parse import urlparse

from flask import (
    Flask, render_template, request, redirect, url_for, flash,
    jsonify, send_file, abort, session,
)
from werkzeug.middleware.proxy_fix import ProxyFix

from config import (
    DATA_FILE, PREV_DATA_DIR, FACES_DIR, SECRET_KEY, APP_PASSWORD, LOGIN_IDLE_MINUTES,
    CROSS_SITE_COOKIES, REQUIRE_FACE_VERIFICATION, MAX_REQUEST_BYTES, PENDING_TTL_MIN,
    MAX_VERIFY_ATTEMPTS, MAX_PENDING_MATCHES, RECENT_MATCH_LIMIT, DELETE_MATCH_LIMIT,
)
from storage import DATA_LOCK, locked, load_data, save_data, normalize_name, display_name, seed_data_dir
from rating_engine import (
    blank_player_stats, replay_all_matches, recalculate_ranks, get_ordered_board,
    build_final_draw, compute_final_standings,
)
from face_engine import FaceError, load_face_index, enroll_face, verify_team
from archive import perform_monthly_reset, save_final_files, month_label

app = Flask(__name__)
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)
app.secret_key = SECRET_KEY
# Live photos arrive as base64 text inside a form field / JSON body
app.config["MAX_CONTENT_LENGTH"] = MAX_REQUEST_BYTES
app.config["MAX_FORM_MEMORY_SIZE"] = MAX_REQUEST_BYTES
if CROSS_SITE_COOKIES:
    app.config["SESSION_COOKIE_SAMESITE"] = "None"
    app.config["SESSION_COOKIE_SECURE"] = True

seed_data_dir()

# One live photo per team (both teammates in the frame together).
# (team key, colour, [(player slot key, role), ...]) in the order teams are verified
MATCH_TEAMS = [
    ("t1", "White", [("t1_d", "Defender"), ("t1_a", "Attacker")]),
    ("t2", "Yellow", [("t2_d", "Defender"), ("t2_a", "Attacker")]),
]
FINAL_TEAMS = [
    ("t1", "White", [("white_def", "Defender"), ("white_atk", "Attacker")]),
    ("t2", "Yellow", [("yellow_def", "Defender"), ("yellow_atk", "Attacker")]),
]

# -------------------------------------------------------------
# TEAM-PHOTO VERIFICATION (shared by league matches and Final matches)
# -------------------------------------------------------------
def new_verification(now_dt):
    return {
        "created_at": now_dt.isoformat(timespec="seconds"),
        "expires_at": (now_dt + timedelta(minutes=PENDING_TTL_MIN)).isoformat(timespec="seconds"),
        "verified": {},
        "attempts": {},
        "hashes": [],
    }

def is_expired(pend):
    try:
        return datetime.fromisoformat(pend["expires_at"]) <= datetime.now()
    except (KeyError, TypeError, ValueError):
        return True

def verify_page_teams(team_defs, slot_canonical, pend, players):
    registered = load_face_index()["faces"]
    teams = []
    for team_key, colour, members in team_defs:
        teams.append({
            "key": team_key,
            "team": colour,
            "verified": team_key in pend["verified"],
            "players": [
                {
                    "canonical": slot_canonical(slot_key),
                    "name": players[slot_canonical(slot_key)]["display_name"],
                    "role": role,
                    "has_photo": slot_canonical(slot_key) in registered,
                }
                for slot_key, role in members
            ],
        })
    return teams

def check_team_photo(pend, team_def, slot_canonical, players):
    """Verify the posted team photo. Records success on `pend`; returns (error message, attempts left)."""
    team_key = team_def[0]
    slot_keys = [slot for slot, _ in team_def[2]]
    payload = request.get_json(silent=True) or {}
    try:
        sims, digest = verify_team(
            [slot_canonical(s) for s in slot_keys], payload.get("image", ""), players, extra_hashes=pend["hashes"]
        )
    except FaceError as exc:
        attempts = pend["attempts"].get(team_key, 0) + 1
        pend["attempts"][team_key] = attempts
        return str(exc), MAX_VERIFY_ATTEMPTS - attempts
    pend["verified"][team_key] = {
        "similarities": {s: round(sims[slot_canonical(s)], 3) for s in slot_keys},
        "at": datetime.now().isoformat(timespec="seconds"),
    }
    pend["hashes"].append(digest)
    return None, None

def team_label(players, d, a, switched=False):
    if switched:
        return f"{players[d]['display_name']} & {players[a]['display_name']} (D↔A)"
    return f"{players[d]['display_name']} (D) & {players[a]['display_name']} (A)"

def find_pending(data, pid):
    return next((pm for pm in data.get("pending_matches", []) if pm.get("id") == pid), None)

def purge_expired_pending(data):
    """Drop pending matches whose verification window has passed. Returns True if anything changed."""
    keep = [pm for pm in data.get("pending_matches", []) if not is_expired(pm)]
    changed = len(keep) != len(data.get("pending_matches", []))
    data["pending_matches"] = keep
    return changed

def finalize_pending(data, pm):
    """Both team photos verified: move the match into the real list and recalculate ratings."""
    now_dt = datetime.now()
    keys = ["id", "t1_d", "t1_a", "t2_d", "t2_a", "t1_switched", "t2_switched",
            "s1", "s2", "t1_names", "t2_names", "score"]
    entry = {k: pm[k] for k in keys}
    entry["played_at"] = now_dt.isoformat(timespec="seconds")
    entry["timestamp"] = now_dt.strftime("%d %b %H:%M")
    entry["deltas"] = {}
    entry["face_verified"] = {
        slot: sim for team in pm["verified"].values() for slot, sim in team["similarities"].items()
    }
    data["pending_matches"] = [x for x in data["pending_matches"] if x["id"] != pm["id"]]
    data["matches"].append(entry)
    replay_all_matches(data, as_of=now_dt)
    save_data(data)

# -------------------------------------------------------------
# PASSWORD GATE (every page needs the password first)
# -------------------------------------------------------------
LOGIN_OPEN_ENDPOINTS = {"login", "static"}
# Random id created each time the server starts. Logins from before a restart are rejected.
APP_BOOT_ID = uuid.uuid4().hex

def is_logged_in():
    if session.get("boot") != APP_BOOT_ID:
        return False
    try:
        last_seen = datetime.fromisoformat(session.get("last_seen", ""))
    except (TypeError, ValueError):
        return False
    if datetime.now() - last_seen > timedelta(minutes=LOGIN_IDLE_MINUTES):
        return False
    session["last_seen"] = datetime.now().isoformat(timespec="seconds")
    return True

def roll_month_if_needed():
    """First request of a new calendar month archives the old one to prev_data/ and starts fresh."""
    now_month = datetime.now().strftime("%Y-%m")
    with DATA_LOCK:
        data = load_data()
        old_month = data["current_month"]
        if old_month >= now_month:
            return
        folder = perform_monthly_reset(data, now_month)
        save_data(data)
    flash(
        f"New season {month_label(now_month)} started! {month_label(old_month)} leaderboard, matches "
        f"and Final are saved in prev_data/{folder}/.", "info"
    )

@app.before_request
def require_login():
    if request.endpoint in LOGIN_OPEN_ENDPOINTS:
        return None
    if not is_logged_in():
        session.clear()
        target = request.path
        if request.query_string:
            target += "?" + request.query_string.decode("utf-8", "ignore")
        return redirect(url_for("login", next=target))
    if request.endpoint != "face_photo":
        roll_month_if_needed()
    return None

@app.after_request
def no_cached_pages(resp):
    # Stops the browser's Back button from showing a logged-in page after logout or expiry.
    if request.endpoint not in ("face_photo", "static"):
        resp.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
        resp.headers["Pragma"] = "no-cache"
    # The main page only renders right after an action (redirect to "/") or a fresh login.
    # A refresh or typed URL has no such grant, so it asks for the password again.
    loc = resp.headers.get("Location", "")
    if resp.status_code in (301, 302, 303) and urlparse(loc).path == "/":
        session["render_ok"] = True
    if request.endpoint == "verify_face_route":   # JSON success hands the browser to "/"
        session["render_ok"] = True
    return resp

@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        typed = request.form.get("password", "")
        if hmac.compare_digest(typed.encode("utf-8"), APP_PASSWORD.encode("utf-8")):
            session.clear()
            session["boot"] = APP_BOOT_ID
            session["last_seen"] = datetime.now().isoformat(timespec="seconds")
            nxt = request.args.get("next", "/")
            if not nxt.startswith("/") or nxt.startswith("//"):
                nxt = "/"
            return redirect(nxt)
        flash("Wrong password. Please try again.", "danger")
    return render_template("login.html", form_action=request.full_path)

@app.route("/logout")
def logout():
    session.clear()
    flash("You have been logged out.", "info")
    return redirect(url_for("login"))

# -------------------------------------------------------------
# LEADERBOARD, PLAYERS & LEAGUE MATCHES
# -------------------------------------------------------------
@app.route("/")
def index():
    if not session.pop("render_ok", False):
        # Refresh / typed URL: ask for the password again before showing the main page
        return render_template("login.html", form_action="/login?next=/")
    data = load_data()
    if data["matches"]:
        replay_all_matches(data, as_of=datetime.now())

    with DATA_LOCK:
        if purge_expired_pending(data):
            save_data(data)

    players = data["players"]
    min_qual = recalculate_ranks(players)
    ranked_players = get_ordered_board(players)
    unranked_players = sorted(
        [p for p in players.values() if not p["has_played"] and not p.get("on_board")],
        key=lambda x: x["display_name"]
    )
    all_players = sorted(players.values(), key=lambda x: x["display_name"])

    faces = set(load_face_index()["faces"].keys())
    no_face_players = [p for p in all_players if p["canonical"] not in faces]
    pending_list = [
        {
            "id": pm["id"], "score": pm["score"],
            "t1_names": pm["t1_names"], "t2_names": pm["t2_names"],
            "verified": sum(1 for t in MATCH_TEAMS if t[0] in pm.get("verified", {})),
            "expires": pm["expires_at"][11:16],
        }
        for pm in data.get("pending_matches", [])
    ]

    recent_matches = data["matches"][-RECENT_MATCH_LIMIT:][::-1]
    recent_breakdowns = {m["id"]: m.get("breakdown") for m in recent_matches if m.get("breakdown")}
    delete_ids = [m["id"] for m in data["matches"][-DELETE_MATCH_LIMIT:]]

    final_banner = None
    fs = data.get("final_state")
    if fs and fs.get("completed_at"):
        final_banner = {"champion": fs["champion"]}

    return render_template(
        "index.html",
        ranked=ranked_players,
        unranked=unranked_players,
        all_players=all_players,
        recent_matches=recent_matches,
        recent_breakdowns=recent_breakdowns,
        delete_ids=delete_ids,
        current_month=data["current_month"],
        season_label=month_label(data["current_month"]),
        min_qual=min_qual,
        final_banner=final_banner,
        faces=faces,
        no_face_players=no_face_players,
        pending_list=pending_list,
        require_face=REQUIRE_FACE_VERIFICATION,
    )

@app.route("/player/<canonical>")
def player_profile(canonical):
    data = load_data()
    players = data["players"]
    canonical = canonical.lower()

    if canonical not in players:
        flash("Player profile not found.", "warning")
        return redirect(url_for("index"))

    if data["matches"]:
        replay_all_matches(data, as_of=datetime.now())
    else:
        recalculate_ranks(players)
    p = players[canonical]

    teammates = {}
    opponents = {}
    player_matches = []

    for m in data["matches"]:
        t1 = [m["t1_d"], m["t1_a"]]
        t2 = [m["t2_d"], m["t2_a"]]
        if canonical not in t1 and canonical not in t2:
            continue

        in_t1 = canonical in t1
        if (in_t1 and m.get("t1_switched")) or (not in_t1 and m.get("t2_switched")):
            role = "Switched (D↔A)"
        else:
            role = "Defender" if (in_t1 and m["t1_d"] == canonical) or (not in_t1 and m["t2_d"] == canonical) else "Attacker"
        partner = m["t1_a"] if (in_t1 and m["t1_d"] == canonical) else (
                  m["t1_d"] if (in_t1 and m["t1_a"] == canonical) else (
                  m["t2_a"] if (not in_t1 and m["t2_d"] == canonical) else m["t2_d"]))

        enemy_list = t2 if in_t1 else t1
        won = (in_t1 and m["s1"] > m["s2"]) or (not in_t1 and m["s2"] > m["s1"])

        partner_disp = players[partner]["display_name"]
        if partner_disp not in teammates:
            teammates[partner_disp] = {"matches": 0, "wins": 0, "losses": 0}
        teammates[partner_disp]["matches"] += 1
        teammates[partner_disp]["wins" if won else "losses"] += 1

        for opp in enemy_list:
            opp_disp = players[opp]["display_name"]
            if opp_disp not in opponents:
                opponents[opp_disp] = {"matches": 0, "wins": 0, "losses": 0}
            opponents[opp_disp]["matches"] += 1
            opponents[opp_disp]["wins" if won else "losses"] += 1

        delta_val = m["deltas"].get(p["display_name"], 0.0)
        player_matches.append({
            "timestamp": m["timestamp"],
            "role": role,
            "score": m["score"],
            "partner": partner_disp,
            "opponents": f"{players[enemy_list[0]]['display_name']} & {players[enemy_list[1]]['display_name']}",
            "won": won,
            "delta": delta_val
        })

    sorted_teammates = sorted(teammates.items(), key=lambda x: x[1]["matches"], reverse=True)
    sorted_opponents = sorted(opponents.items(), key=lambda x: x[1]["matches"], reverse=True)

    win_rate = round((p["wins"] / p["matches"] * 100), 1) if p["matches"] > 0 else 0.0
    def_win_rate = round((p.get("def_wins", 0) / p["def_count"] * 100), 1) if p.get("def_count", 0) > 0 else 0.0
    atk_win_rate = round((p.get("atk_wins", 0) / p["atk_count"] * 100), 1) if p.get("atk_count", 0) > 0 else 0.0

    return render_template(
        "profile.html",
        p=p,
        win_rate=win_rate,
        def_win_rate=def_win_rate,
        atk_win_rate=atk_win_rate,
        teammates=sorted_teammates,
        opponents=sorted_opponents,
        matches=player_matches[::-1],
        season_label=month_label(data["current_month"]),
        has_face=canonical in load_face_index()["faces"],
        require_face=REQUIRE_FACE_VERIFICATION,
    )

@app.route("/add_player", methods=["POST"])
@locked
def add_player():
    raw_name = request.form.get("player_name", "")
    canonical = normalize_name(raw_name)

    if not canonical:
        flash("Player name cannot be empty.", "danger")
        return redirect(url_for("index"))

    data = load_data()
    if canonical in data["players"]:
        flash(f"Player '{display_name(raw_name)}' already exists.", "warning")
        return redirect(url_for("index"))

    photo = request.form.get("photo_data", "")
    if REQUIRE_FACE_VERIFICATION or photo:
        if not request.form.get("consent"):
            flash("Please tick the consent box so the photo can be stored for match verification.", "danger")
            return redirect(url_for("index"))
        try:
            enroll_face(canonical, photo, data["players"])
        except FaceError as exc:
            flash(f"Could not add '{display_name(raw_name)}': {exc}", "danger")
            return redirect(url_for("index"))

    data["players"][canonical] = blank_player_stats(canonical, display_name(raw_name))
    save_data(data)
    flash(f"Added player '{display_name(raw_name)}' successfully!", "success")
    return redirect(url_for("index"))

@app.route("/register_face/<canonical>", methods=["POST"])
@locked
def register_face(canonical):
    """Register a face for an existing player that has none yet (never overwrites)."""
    canonical = canonical.lower()
    data = load_data()
    if canonical not in data["players"]:
        flash("Player profile not found.", "warning")
        return redirect(url_for("index"))
    back = url_for("player_profile", canonical=canonical)
    if not request.form.get("consent"):
        flash("Please tick the consent box so the photo can be stored for match verification.", "danger")
        return redirect(back)
    try:
        enroll_face(canonical, request.form.get("photo_data", ""), data["players"])
    except FaceError as exc:
        flash(str(exc), "danger")
        return redirect(back)
    flash(f"Face registered for {data['players'][canonical]['display_name']}.", "success")
    return redirect(back)

@app.route("/face/<canonical>")
def face_photo(canonical):
    rec = load_face_index()["faces"].get(canonical.lower())
    if not rec:
        abort(404)
    path = os.path.join(FACES_DIR, rec["photo"])
    if not os.path.exists(path):
        abort(404)
    return send_file(path, mimetype="image/jpeg", max_age=3600)

@app.route("/submit_match", methods=["POST"])
@locked
def submit_match():
    data = load_data()
    p = data["players"]

    t1_d = normalize_name(request.form.get("t1_def", ""))
    t1_a = normalize_name(request.form.get("t1_atk", ""))
    t2_d = normalize_name(request.form.get("t2_def", ""))
    t2_a = normalize_name(request.form.get("t2_atk", ""))

    selected = [t1_d, t1_a, t2_d, t2_a]
    if len(set(selected)) != 4 or any(x not in p for x in selected):
        flash("Error: You must pick 4 distinct, valid registered players.", "danger")
        return redirect(url_for("index"))

    try:
        s1 = int(request.form.get("score_t1", 0))
        s2 = int(request.form.get("score_t2", 0))
    except ValueError:
        flash("Error: Scores must be integers.", "danger")
        return redirect(url_for("index"))

    if not ((s1 == 10 and 0 <= s2 < 10) or (s2 == 10 and 0 <= s1 < 10)):
        flash("Invalid score! One team must score 10, loser must be < 10.", "danger")
        return redirect(url_for("index"))

    t1_switched = (request.form.get("t1_switched") == "on")
    t2_switched = (request.form.get("t2_switched") == "on")

    now_dt = datetime.now()
    match_entry = {
        "id": str(uuid.uuid4())[:8],
        "played_at": now_dt.isoformat(timespec="seconds"),
        "timestamp": now_dt.strftime("%d %b %H:%M"),
        "t1_d": t1_d,
        "t1_a": t1_a,
        "t2_d": t2_d,
        "t2_a": t2_a,
        "t1_switched": t1_switched,
        "t2_switched": t2_switched,
        "s1": s1,
        "s2": s2,
        "t1_names": team_label(p, t1_d, t1_a, t1_switched),
        "t2_names": team_label(p, t2_d, t2_a, t2_switched),
        "score": f"{s1} - {s2}",
        "deltas": {}
    }

    if REQUIRE_FACE_VERIFICATION:
        # Match is held as "pending" until both teams pass a live team-photo face check.
        registered = load_face_index()["faces"]
        missing = [p[k]["display_name"] for k in selected if k not in registered]
        if missing:
            flash(
                "Face not registered for: " + ", ".join(missing) +
                ". Open their profile and register a face first.", "danger"
            )
            return redirect(url_for("index"))

        purge_expired_pending(data)
        if len(data["pending_matches"]) >= MAX_PENDING_MATCHES:
            flash("Too many matches are waiting for verification. Finish or cancel one first.", "warning")
            return redirect(url_for("index"))

        pending = dict(match_entry)
        pending.update(new_verification(now_dt))
        data["pending_matches"].append(pending)
        save_data(data)
        flash("Match saved as pending. Now take ONE live photo of each team (both teammates together) to confirm it.", "info")
        return redirect(url_for("verify_page", pid=pending["id"]))

    data["matches"].append(match_entry)
    replay_all_matches(data, as_of=now_dt)
    save_data(data)

    flash("Match recorded & all ratings updated successfully!", "success")
    return redirect(url_for("index"))

@app.route("/verify/<pid>")
@locked
def verify_page(pid):
    data = load_data()
    if purge_expired_pending(data):
        save_data(data)
    pm = find_pending(data, pid)
    if not pm:
        flash("That match is no longer pending (already recorded, cancelled or expired).", "warning")
        return redirect(url_for("index"))

    teams = verify_page_teams(MATCH_TEAMS, lambda slot: pm[slot], pm, data["players"])
    return render_template(
        "verify.html",
        heading="🔐 Verify both teams",
        score=pm["score"], t1_names=pm["t1_names"], t2_names=pm["t2_names"],
        expires=pm["expires_at"][11:16],
        teams=teams,
        verify_url=f"/verify_face/{pm['id']}/",
        cancel_url=url_for("cancel_pending", pid=pm["id"]),
        back_url="/",
        back_text="← Back (match stays pending until it expires)",
        max_attempts=MAX_VERIFY_ATTEMPTS,
    )

@app.route("/verify_face/<pid>/<team>", methods=["POST"])
@locked
def verify_face_route(pid, team):
    """Verify one TEAM photo (both teammates in the same frame)."""
    data = load_data()
    if purge_expired_pending(data):
        save_data(data)
    pm = find_pending(data, pid)
    if not pm:
        return jsonify(ok=False, fatal=True, redirect=url_for("index"),
                       message="This match expired, was cancelled or is already recorded.")
    team_def = next((t for t in MATCH_TEAMS if t[0] == team), None)
    if team_def is None:
        return jsonify(ok=False, message="Unknown team."), 400
    if team in pm["verified"]:
        return jsonify(ok=True, done=False, verified_count=len(pm["verified"]), message="Team already verified.")

    error, left = check_team_photo(pm, team_def, lambda slot: pm[slot], data["players"])
    if error:
        if left <= 0:
            data["pending_matches"] = [x for x in data["pending_matches"] if x["id"] != pid]
            save_data(data)
            flash("Match cancelled: too many failed face checks. Nothing was recorded.", "danger")
            return jsonify(ok=False, fatal=True, redirect=url_for("index"),
                           message="Too many failed attempts. The match was cancelled.")
        save_data(data)
        return jsonify(ok=False, message=error, attempts_left=left)

    if all(t[0] in pm["verified"] for t in MATCH_TEAMS):
        finalize_pending(data, pm)
        flash("✅ Both teams verified. Match recorded & ratings updated!", "success")
        return jsonify(ok=True, done=True, redirect=url_for("index"), verified_count=len(MATCH_TEAMS),
                       message="Both teams verified. Match recorded!")
    save_data(data)
    return jsonify(ok=True, done=False, verified_count=len(pm["verified"]),
                   message=f"Team {team_def[1]} verified ({len(pm['verified'])}/{len(MATCH_TEAMS)}).")

@app.route("/cancel_pending/<pid>", methods=["POST"])
@locked
def cancel_pending(pid):
    data = load_data()
    before = len(data["pending_matches"])
    data["pending_matches"] = [x for x in data["pending_matches"] if x["id"] != pid]
    if len(data["pending_matches"]) != before:
        save_data(data)
        flash("Pending match cancelled. Nothing was recorded.", "warning")
    return redirect(url_for("index"))

@app.route("/delete_match/<match_id>", methods=["POST"])
@locked
def delete_match(match_id):
    data = load_data()
    recent_ids = {m.get("id") for m in data["matches"][-DELETE_MATCH_LIMIT:]}

    if match_id not in recent_ids:
        flash(f"Only the {DELETE_MATCH_LIMIT} most recent matches can be deleted.", "danger")
        return redirect(url_for("index"))

    data["matches"] = [m for m in data["matches"] if m.get("id") != match_id]
    replay_all_matches(data)
    save_data(data)
    flash("Match deleted and rankings recalculated cleanly!", "warning")

    return redirect(url_for("index"))

@app.route("/backup")
def backup():
    """Zip of data.json, faces/ and prev_data/ (download before redeploying)."""
    buf = io.BytesIO()
    with DATA_LOCK, zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        if os.path.exists(DATA_FILE):
            zf.write(DATA_FILE, "data.json")
        for folder in (FACES_DIR, PREV_DATA_DIR):
            for root, _, files in os.walk(folder):
                for name in files:
                    full = os.path.join(root, name)
                    zf.write(full, os.path.join(os.path.basename(folder), os.path.relpath(full, folder)))
    buf.seek(0)
    return send_file(buf, mimetype="application/zip", as_attachment=True,
                     download_name=f"foosball_backup_{datetime.now().strftime('%Y%m%d_%H%M')}.zip")

# -------------------------------------------------------------
# FINAL MODE (4 finalists from the player list, every score face-verified)
# -------------------------------------------------------------
def final_season(data):
    """The month a new Final belongs to: the running month, or last month if nobody has played yet."""
    prev = data.get("prev_month") or {}
    if not data["matches"] and prev.get("month"):
        return prev["month"]
    return data["current_month"]

def final_slot_canonical(fm):
    return lambda slot: fm[slot]["canonical"]

def final_team_names(fm):
    return (f"{fm['white_def']['name']} (D) & {fm['white_atk']['name']} (A)",
            f"{fm['yellow_def']['name']} (D) & {fm['yellow_atk']['name']} (A)")

def apply_final_score(fs, target, sw, sy, face_verified=None):
    target["score_white"] = sw
    target["score_yellow"] = sy
    target["submitted"] = True
    target["submitted_at"] = datetime.now().isoformat(timespec="seconds")
    target["face_verified"] = face_verified
    if all(m["submitted"] for m in fs["matches"]):
        standings = compute_final_standings(fs)
        fs["champion"] = standings[0]["name"]
        fs["runner_up"] = standings[1]["name"]
        if not fs.get("completed_at"):
            fs["completed_at"] = datetime.now().isoformat(timespec="seconds")
        fs["csv_file"] = f"prev_data/{save_final_files(fs)}/final_data.csv"
        return f"Final Complete! 🏆 {fs['champion']} is the Champion!"
    return f"Match {target['match_no']} score saved!"

def drop_expired_final_pending(data):
    fs = data.get("final_state")
    if fs and fs.get("pending") and is_expired(fs["pending"]):
        fs["pending"] = None
        save_data(data)
        return True
    return False

@app.route("/final")
@locked
def final_mode():
    data = load_data()
    drop_expired_final_pending(data)
    fs = data.get("final_state")
    action = request.args.get("action", "")
    players = data["players"]

    season = final_season(data)
    if season == data["current_month"]:
        top4_defaults = [p["canonical"] for p in get_ordered_board(players) if p["has_played"]][:4]
    else:
        top4_defaults = [c for c in data["prev_month"].get("top4", []) if c in players]

    faces = set(load_face_index()["faces"].keys())
    finalists = [
        {"canonical": p["canonical"], "name": p["display_name"], "has_face": p["canonical"] in faces}
        for p in sorted(players.values(), key=lambda x: x["display_name"])
    ]

    standings = compute_final_standings(fs) if fs else None
    return render_template(
        "final.html",
        fs=fs,
        standings=standings,
        show_choice_prompt=bool(fs) and action != "resume",
        top4_defaults=top4_defaults,
        finalists=finalists,
        faces=faces,
        require_face=REQUIRE_FACE_VERIFICATION,
        season_label=month_label(fs.get("month", season) if fs else season),
        pending=fs.get("pending") if fs else None,
    )

@app.route("/final/create", methods=["POST"])
@locked
def final_create():
    data = load_data()
    players = data["players"]
    canonicals = [normalize_name(request.form.get(f"seed_{i}", "")) for i in range(1, 5)]

    if any(c not in players for c in canonicals) or len(set(canonicals)) != 4:
        flash("Please pick 4 different registered players for Rank 1, 2, 3 and 4.", "danger")
        return redirect(url_for("final_mode"))

    registered = load_face_index()["faces"]
    to_register = [
        (i, c) for i, c in enumerate(canonicals, 1)
        if c not in registered and (REQUIRE_FACE_VERIFICATION or request.form.get(f"seed_{i}_photo"))
    ]
    if to_register and not request.form.get("consent"):
        flash("Please tick the consent box so the new photos can be stored for match verification.", "danger")
        return redirect(url_for("final_mode"))
    for i, c in to_register:
        try:
            enroll_face(c, request.form.get(f"seed_{i}_photo", ""), players)
        except FaceError as exc:
            flash(f"Could not register the face of {players[c]['display_name']} (Rank #{i}): {exc}", "danger")
            return redirect(url_for("final_mode"))
    if to_register:
        flash("Face registered for: " + ", ".join(players[c]["display_name"] for _, c in to_register) + ".", "success")

    seeds_list = [
        {"seed": idx + 1, "name": players[c]["display_name"], "canonical": c}
        for idx, c in enumerate(canonicals)
    ]
    fs = build_final_draw(seeds_list, players)
    fs["month"] = final_season(data)
    fs["pending"] = None
    data["final_state"] = fs
    save_data(data)
    flash("3-Match Rotational Draw created! Every player plays both Defender & Attacker.", "success")
    return redirect(url_for("final_mode", action="resume"))

@app.route("/final/new", methods=["POST"])
@locked
def final_new():
    data = load_data()
    data["final_state"] = None
    save_data(data)
    flash("Previous Final cleared. Ready for a fresh Final!", "info")
    return redirect(url_for("final_mode"))

@app.route("/final/submit_score/<int:match_no>", methods=["POST"])
@locked
def final_submit_score(match_no):
    data = load_data()
    fs = data.get("final_state")
    if not fs:
        flash("No active Final found.", "danger")
        return redirect(url_for("final_mode"))

    try:
        sw = int(request.form.get("score_white", -1))
        sy = int(request.form.get("score_yellow", -1))
    except ValueError:
        flash("Scores must be integers.", "danger")
        return redirect(url_for("final_mode", action="resume"))

    if not ((sw == 10 and 0 <= sy < 10) or (sy == 10 and 0 <= sw < 10)):
        flash("Invalid score! One team must reach 10 and the other must be 0–9.", "danger")
        return redirect(url_for("final_mode", action="resume"))

    target = next((m for m in fs["matches"] if m["match_no"] == match_no), None)
    if not target:
        flash("Match not found.", "danger")
        return redirect(url_for("final_mode", action="resume"))

    if REQUIRE_FACE_VERIFICATION:
        registered = load_face_index()["faces"]
        slots = [slot for team in FINAL_TEAMS for slot, _ in team[2]]
        missing = [target[s]["name"] for s in slots if target[s]["canonical"] not in registered]
        if missing:
            flash("Face not registered for: " + ", ".join(missing) + ". Register it on their profile first.", "danger")
            return redirect(url_for("final_mode", action="resume"))
        # A new score replaces any unfinished verification; nothing counts until both teams pass.
        fs["pending"] = {"match_no": match_no, "score_white": sw, "score_yellow": sy}
        fs["pending"].update(new_verification(datetime.now()))
        save_data(data)
        flash(f"Final Match {match_no} score held as pending. Take ONE live photo of each team to confirm it.", "info")
        return redirect(url_for("final_verify_page"))

    msg = apply_final_score(fs, target, sw, sy)
    save_data(data)
    flash(msg, "success")
    return redirect(url_for("final_mode", action="resume"))

@app.route("/final/verify")
@locked
def final_verify_page():
    data = load_data()
    drop_expired_final_pending(data)
    fs = data.get("final_state")
    pend = fs.get("pending") if fs else None
    if not pend:
        flash("No Final score is waiting for verification (it may have expired).", "warning")
        return redirect(url_for("final_mode", action="resume"))
    target = next(m for m in fs["matches"] if m["match_no"] == pend["match_no"])
    white, yellow = final_team_names(target)
    teams = verify_page_teams(FINAL_TEAMS, final_slot_canonical(target), pend, data["players"])
    return render_template(
        "verify.html",
        heading=f"🏆 Verify Final Match {target['match_no']}",
        score=f"{pend['score_white']} - {pend['score_yellow']}", t1_names=white, t2_names=yellow,
        expires=pend["expires_at"][11:16],
        teams=teams,
        verify_url="/final/verify_face/",
        cancel_url=url_for("final_cancel_verify"),
        back_url=url_for("final_mode", action="resume"),
        back_text="← Back to Final (score stays pending until it expires)",
        max_attempts=MAX_VERIFY_ATTEMPTS,
    )

@app.route("/final/verify_face/<team>", methods=["POST"])
@locked
def final_verify_face(team):
    data = load_data()
    drop_expired_final_pending(data)
    fs = data.get("final_state")
    pend = fs.get("pending") if fs else None
    back = url_for("final_mode", action="resume")
    if not pend:
        return jsonify(ok=False, fatal=True, redirect=back,
                       message="This Final score expired, was cancelled or is already saved.")
    team_def = next((t for t in FINAL_TEAMS if t[0] == team), None)
    if team_def is None:
        return jsonify(ok=False, message="Unknown team."), 400
    if team in pend["verified"]:
        return jsonify(ok=True, done=False, verified_count=len(pend["verified"]), message="Team already verified.")

    target = next(m for m in fs["matches"] if m["match_no"] == pend["match_no"])
    error, left = check_team_photo(pend, team_def, final_slot_canonical(target), data["players"])
    if error:
        if left <= 0:
            fs["pending"] = None
            save_data(data)
            flash("Final score cancelled: too many failed face checks. Nothing was saved.", "danger")
            return jsonify(ok=False, fatal=True, redirect=back,
                           message="Too many failed attempts. The score was cancelled.")
        save_data(data)
        return jsonify(ok=False, message=error, attempts_left=left)

    if all(t[0] in pend["verified"] for t in FINAL_TEAMS):
        face = {slot: sim for t in pend["verified"].values() for slot, sim in t["similarities"].items()}
        msg = apply_final_score(fs, target, pend["score_white"], pend["score_yellow"], face)
        fs["pending"] = None
        save_data(data)
        flash("✅ Both teams verified. " + msg, "success")
        return jsonify(ok=True, done=True, redirect=back, verified_count=len(FINAL_TEAMS),
                       message="Both teams verified. Final score saved!")
    save_data(data)
    return jsonify(ok=True, done=False, verified_count=len(pend["verified"]),
                   message=f"Team {team_def[1]} verified ({len(pend['verified'])}/{len(FINAL_TEAMS)}).")

@app.route("/final/cancel_verify", methods=["POST"])
@locked
def final_cancel_verify():
    data = load_data()
    fs = data.get("final_state")
    if fs and fs.get("pending"):
        fs["pending"] = None
        save_data(data)
        flash("Pending Final score cancelled. Nothing was saved.", "warning")
    return redirect(url_for("final_mode", action="resume"))

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", "5000")), debug=os.environ.get("FLASK_DEBUG") == "1")
