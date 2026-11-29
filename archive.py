"""Month-end archives. Everything for one season lives in prev_data/<month>_<year>/:

    <month>.csv          final leaderboard of the month (incl. normalized score carried into next month)
    <month>.json         full snapshot: leaderboard, players, pair counts, every match
    <month>_matches.csv  match log
    final_data.csv       last 4-player Final of the month: standings with champion / runner-up
    final_data.json      same Final with all 3 matches
"""
import os
import csv
from datetime import datetime

from config import PREV_DATA_DIR
from storage import write_json
from rating_engine import (
    blank_player_stats, get_ordered_board, recalculate_ranks, replay_all_matches,
    compute_month_seeds, compute_final_standings,
)

PLACE_LABELS = {1: "Champion", 2: "Runner-up", 3: "3rd place", 4: "4th place"}


def _month_dt(month_str):
    try:
        return datetime.strptime(month_str, "%Y-%m")
    except (TypeError, ValueError):
        return None


def month_slug(month_str):
    dt = _month_dt(month_str)
    return dt.strftime("%B").lower() if dt else str(month_str)


def month_label(month_str):
    dt = _month_dt(month_str)
    return dt.strftime("%B %Y") if dt else str(month_str)


def month_folder_name(month_str):
    dt = _month_dt(month_str)
    return f"{dt.strftime('%B').lower()}_{dt.year}" if dt else str(month_str)


def month_dir(month_str):
    path = os.path.join(PREV_DATA_DIR, month_folder_name(month_str))
    os.makedirs(path, exist_ok=True)
    return path


def next_month_start(month_str):
    dt = _month_dt(month_str)
    if dt is None:
        return datetime.now()
    return datetime(dt.year + (dt.month == 12), dt.month % 12 + 1, 1)


def _free_name(folder, stem, ext):
    """`stem.ext`, or a timestamped name if that month was somehow archived before."""
    name = f"{stem}.{ext}"
    if os.path.exists(os.path.join(folder, name)):
        name = f"{stem}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.{ext}"
    return name


def _status(p, rank):
    if p.get("qualified") and rank <= 4:
        return "Q (Top 4)"
    return "E (Eligible)" if p.get("qualified") else "No"


def _streak_text(streak):
    return f"{streak}W" if streak > 0 else (f"{abs(streak)}L" if streak < 0 else "0")


def archive_month_files(data, seeds):
    """Write the month's leaderboard, snapshot and match log. Returns the folder name."""
    month_str = data.get("current_month", datetime.now().strftime("%Y-%m"))
    folder = month_dir(month_str)
    slug = month_slug(month_str)
    ranked = get_ordered_board(data["players"])

    leaderboard = []
    for idx, p in enumerate(ranked, 1):
        imbalanced = (
            p["matches"] > 5
            and (p["def_count"] / p["matches"] < 0.40 or p["atk_count"] / p["matches"] < 0.40)
        )
        leaderboard.append({
            "rank": idx,
            "status": _status(p, idx),
            "canonical": p["canonical"],
            "player": p["display_name"],
            "rating": round(p["rating"], 1),
            "raw_rating": round(p["raw_rating"], 1),
            "normalized_score": seeds.get(p["canonical"], 0.0),
            "matches": p["matches"],
            "wins": p["wins"],
            "losses": p["losses"],
            "win_pct": round(p["wins"] / p["matches"] * 100, 1) if p["matches"] else 0.0,
            "defender_matches": p["def_count"],
            "attacker_matches": p["atk_count"],
            "role_imbalance": imbalanced,
            "streak": _streak_text(p["streak"]),
        })

    with open(os.path.join(folder, _free_name(folder, slug, "csv")), "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow([
            "Rank", "Status", "Player", "Rating", "Raw Rating", "Normalized Score (next month start)",
            "Matches", "Wins", "Losses", "Win %", "Defender Matches", "Attacker Matches", "Role Imbalance", "Streak",
        ])
        for r in leaderboard:
            w.writerow([
                r["rank"], r["status"], r["player"], r["rating"], r["raw_rating"], r["normalized_score"],
                r["matches"], r["wins"], r["losses"], r["win_pct"], r["defender_matches"], r["attacker_matches"],
                "Yes" if r["role_imbalance"] else "No", r["streak"],
            ])

    players = data["players"]
    with open(os.path.join(folder, _free_name(folder, f"{slug}_matches", "csv")), "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow([
            "Match ID", "Played At", "White Defender", "White Attacker", "White Switched",
            "Yellow Defender", "Yellow Attacker", "Yellow Switched", "Score", "Winner",
            "Rating Changes", "Face Verified", "Source",
        ])
        for m in data["matches"]:
            name = lambda key: players.get(m[key], {}).get("display_name", m[key])
            w.writerow([
                m.get("id", ""), m.get("played_at") or m.get("timestamp", ""),
                name("t1_d"), name("t1_a"), "Yes" if m.get("t1_switched") else "No",
                name("t2_d"), name("t2_a"), "Yes" if m.get("t2_switched") else "No",
                m.get("score", f"{m['s1']} - {m['s2']}"), "White" if m["s1"] > m["s2"] else "Yellow",
                " | ".join(f"{n} {d:+.1f}" for n, d in m.get("deltas", {}).items()),
                "Yes" if m.get("face_verified") else "No",
                "Imported (old app)" if m.get("legacy") else "App",
            ])

    write_json(os.path.join(folder, _free_name(folder, slug, "json")), {
        "month": month_str,
        "month_name": slug,
        "archived_at": datetime.now().isoformat(timespec="seconds"),
        "leaderboard": leaderboard,
        "normalized_seeds": seeds,
        "players": data["players"],
        "pair_counts": data["pair_counts"],
        "matches": data["matches"],
    })
    return os.path.basename(folder)


def save_final_files(final_state):
    """(Re)write final_data.csv / final_data.json for the season of this completed Final.
    A later completed Final in the same month replaces it, so the folder holds the latest one."""
    month_str = final_state.get("month") or datetime.now().strftime("%Y-%m")
    folder = month_dir(month_str)
    standings = compute_final_standings(final_state)
    for row in standings:
        row["result"] = PLACE_LABELS.get(row["rank"], "")

    with open(os.path.join(folder, "final_data.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["Rank", "Result", "Seed", "Player", "Matches Played", "Won", "Loss",
                    "Points", "Goals For", "Goals Against", "Goal Difference"])
        for row in standings:
            w.writerow([row["rank"], row["result"], row["seed"], row["name"], row["played"], row["won"],
                        row["lost"], row["points"], row["gf"], row["ga"], row["gd"]])

    write_json(os.path.join(folder, "final_data.json"), {
        "month": month_str,
        "month_name": month_slug(month_str),
        "created_at": final_state.get("created_at"),
        "completed_at": final_state.get("completed_at"),
        "champion": standings[0]["name"],
        "runner_up": standings[1]["name"],
        "standings": standings,
        "matches": final_state["matches"],
    })
    return os.path.basename(folder)


def perform_monthly_reset(data, next_month_str):
    """Archive the finished month, then start `next_month_str` with clean stats.
    Players keep their name and face; last month's normalized score becomes their hidden starting rating."""
    old_month = data["current_month"]
    if data["matches"]:
        replay_all_matches(data, as_of=next_month_start(old_month))
    else:
        recalculate_ranks(data["players"])

    seeds = compute_month_seeds(data["players"])
    top4 = [p["canonical"] for p in get_ordered_board(data["players"]) if p["has_played"]][:4]
    folder = archive_month_files(data, seeds)

    # final_data.* already holds the month's latest completed Final; an unfinished one stays open to finish
    fs = data.get("final_state")
    if fs and fs.get("completed_at"):
        fs.setdefault("month", old_month)
        if fs["month"] == old_month:
            save_final_files(fs)
        data["final_state"] = None

    data["players"] = {
        canonical: blank_player_stats(canonical, pl["display_name"], seeds.get(canonical, 0.0), False)
        for canonical, pl in data["players"].items()
    }
    data["pair_counts"] = {}
    data["matches"] = []
    data["current_month"] = next_month_str
    data["prev_month"] = {"month": old_month, "folder": folder, "top4": top4}
    data.pop("legacy_cutover", None)
    recalculate_ranks(data["players"])
    return folder
