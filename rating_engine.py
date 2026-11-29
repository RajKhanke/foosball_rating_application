"""FRS-PRO rating engine: Elo replay, leaderboard ordering, monthly seeds and the 4-player final draw."""
import math
import random
from datetime import datetime, timedelta

from config import BLEND_ALPHA, ELO_SCALE, NORM_RANGE, NORM_Z_SCALE

# -------------------------------------------------------------
# PLAYER RECORDS
# -------------------------------------------------------------
def blank_player_stats(canonical, disp_name, start_rating=0.0, on_board=False):
    return {
        "canonical": canonical,
        "display_name": disp_name,
        "start_rating": round(float(start_rating), 2),
        "raw_rating": round(float(start_rating), 2),
        "rating": round(float(start_rating), 2),
        "form_momentum": 0.0,
        "prev_rank": None,
        "current_rank": None,
        "qualified": False,
        "on_board": on_board,
        "matches": 0,
        "wins": 0,
        "losses": 0,
        "role_history": [],
        "def_count": 0,
        "atk_count": 0,
        "def_wins": 0,
        "atk_wins": 0,
        "streak": 0,
        "has_played": False,
        "last_played_at": None,
        "idle_days": 0.0,
        "is_idle_locked": False
    }

def get_pair_key(p1, p2):
    return "__".join(sorted([p1, p2]))

# -------------------------------------------------------------
# ELO RATING ALGORITHM ENGINE
# -------------------------------------------------------------
def get_adaptive_k(matches_played, is_winner):
    """
    Smooth per-match K-factor tuned for Lichess-scale range (300-900+)
    centered around N_avg = 30:
      - Below 30 matches: decays exponentially from 240.0 toward 80.0
      - At/above 30 matches (overplay):
          * Win:  stays low (~80.0)
          * Loss: rises smoothly up toward ~142 as overplay penalty
    """
    if matches_played < 30 or is_winner:
        return 80.0 + 160.0 * math.exp(-matches_played / 7.0)
    else:
        k_at_30 = 80.0 + 160.0 * math.exp(-29.0 / 7.0)
        return k_at_30 + 60.0 * (1.0 - math.exp(-(matches_played - 30) / 10.0))

def compute_bayesian_rating(raw_rating, matches_played, start_rating=0.0):
    if matches_played <= 0:
        return float(start_rating)
    confidence = (matches_played ** 2) / ((matches_played ** 2) + 10)
    return start_rating + (raw_rating - start_rating) * confidence

def get_blended_expectation(player_raw, opp_team_avg, team_exp, alpha=BLEND_ALPHA):
    ind_exp = 1.0 / (1.0 + 10 ** ((opp_team_avg - player_raw) / ELO_SCALE))
    return (1.0 - alpha) * team_exp + alpha * ind_exp

def get_newcomer_dampener(opp1_matches, opp2_matches):
    min_opp = min(opp1_matches, opp2_matches)
    return {
        0: 0.55,
        1: 0.68,
        2: 0.79,
        3: 0.88,
        4: 0.95
    }.get(min_opp, 1.00)

def get_form_volatility_multiplier(form_momentum, matches_played, is_winner):
    if matches_played < 5 or not is_winner or form_momentum <= 0.18:
        return 1.00
    return min(1.40, 1.00 + (form_momentum - 0.18) * 1.35)

def get_margin_multiplier(score_winner, score_loser):
    diff = score_winner - score_loser
    margin_map = {
        1: 0.80,   # 10-9
        2: 0.87,   # 10-8
        3: 0.93,   # 10-7
        4: 1.00,   # 10-6
        5: 1.07,   # 10-5
        6: 1.13,   # 10-4
        7: 1.20,   # 10-3
        8: 1.27,   # 10-2
        9: 1.33,   # 10-1
        10: 1.40   # 10-0 KO
    }
    return margin_map.get(diff, 1.00)

def get_pair_decay(freq):
    lookup = {
        1: 1.00, 2: 0.95, 3: 0.90, 4: 0.85, 5: 0.79,
        6: 0.73, 7: 0.67, 8: 0.61, 9: 0.55, 10: 0.52
    }
    if freq <= 10:
        return lookup.get(freq, 1.00)
    return 0.50

def _single_role_dampener(def_count, atk_count, single_role):
    new_def = def_count + (1.0 if single_role == "Defender" else 0.0)
    new_atk = atk_count + (1.0 if single_role == "Attacker" else 0.0)
    total_matches = new_def + new_atk

    if total_matches <= 5:
        return 1.00

    role_count = new_def if single_role == "Defender" else new_atk
    share = role_count / total_matches

    if share <= 0.60:
        return 1.00

    unbalance_ratio = min(1.0, (share - 0.60) / 0.40)
    return round(0.90 * ((0.70 / 0.90) ** unbalance_ratio), 4)

def get_role_dampener(def_count, atk_count, current_role):
    if current_role == "Flex":
        d_def = _single_role_dampener(def_count, atk_count, "Defender")
        d_atk = _single_role_dampener(def_count, atk_count, "Attacker")
        return round((d_def + d_atk) / 2.0, 4)
    return _single_role_dampener(def_count, atk_count, current_role)

def get_streak_multiplier(streak, is_winner):
    return 1.00

def count_office_hours(start_iso, end_dt):
    if not start_iso or end_dt is None:
        return 0.0
    try:
        start_dt = datetime.fromisoformat(start_iso)
    except ValueError:
        return 0.0
    if end_dt <= start_dt:
        return 0.0

    total_hours = 0.0
    cur_day = start_dt.date()
    end_day = end_dt.date()
    while cur_day <= end_day:
        if cur_day.weekday() not in (5, 6):  # Skip Sat (5) and Sun (6)
            day_start = datetime.combine(cur_day, datetime.min.time())
            day_end = day_start + timedelta(days=1)
            seg_start = max(start_dt, day_start)
            seg_end = min(end_dt, day_end)
            if seg_end > seg_start:
                total_hours += (seg_end - seg_start).total_seconds() / 3600.0
        cur_day += timedelta(days=1)
    return total_hours

def apply_inactivity_penalty(rating, office_hours):
    completed_hours = int(math.floor(office_hours))
    if completed_hours <= 48:
        return rating
    for h in range(49, completed_hours + 1):
        rate = 0.001 if h <= 72 else (0.0015 if h <= 96 else 0.002)
        step = max(abs(rating) * rate, 0.1)
        rating -= step
    return rating

def get_comeback_k_boost(office_hours):
    biz_days = office_hours / 24.0
    if biz_days < 3.0:
        return 1.00
    return 1.00 + min(0.35, 0.05 * (biz_days - 3.0))

def get_min_qual_matches(players):
    active = [p for p in players.values() if p["has_played"]]
    if not active:
        return 1
    top4_counts = sorted((p["matches"] for p in active), reverse=True)[:4]
    avg_top4 = sum(top4_counts) / len(top4_counts)
    return min(12, max(1, round(0.50 * avg_top4)))

def get_board_players(players):
    return [p for p in players.values() if p.get("has_played") or p.get("on_board")]

def recalculate_ranks(players):
    min_qual = get_min_qual_matches(players)
    any_played = any(p["has_played"] for p in players.values())

    for p in players.values():
        p["qualified"] = (
            p["has_played"]
            and (p["matches"] >= min_qual)
            and (not p.get("is_idle_locked", False))
        )

    board = get_board_players(players)
    if any_played:
        ranked = sorted(
            board,
            key=lambda x: (x["qualified"], x["has_played"], x["rating"], x["wins"]),
            reverse=True
        )
    else:
        ranked = sorted(
            board,
            key=lambda x: (x["rating"], x["display_name"]),
            reverse=True
        )

    for idx, p in enumerate(ranked):
        p["current_rank"] = idx + 1
    return min_qual

def apply_legacy_match(data, m):
    """Matches imported from the old PythonAnywhere app keep the points they were given back then.
    Counters, roles, streaks, form and pair counts are rebuilt; the rating formula is not re-run."""
    p = data["players"]
    t1_won = m["s1"] > m["s2"]
    r_t1 = (p[m["t1_d"]]["rating"] + p[m["t1_a"]]["rating"]) / 2.0
    r_t2 = (p[m["t2_d"]]["rating"] + p[m["t2_a"]]["rating"]) / 2.0
    e_t1 = 1.0 / (1.0 + 10 ** ((r_t2 - r_t1) / ELO_SCALE))

    for team in ("t1", "t2"):
        key = get_pair_key(m[f"{team}_d"], m[f"{team}_a"])
        data["pair_counts"][key] = data["pair_counts"].get(key, 0) + 1

    slots = [("t1_d", "Defender", "t1"), ("t1_a", "Attacker", "t1"), ("t2_d", "Defender", "t2"), ("t2_a", "Attacker", "t2")]
    pre = {}
    for slot, role, team in slots:
        pl = p[m[slot]]
        white = team == "t1"
        opp = ("t2_d", "t2_a") if white else ("t1_d", "t1_a")
        e_team = e_t1 if white else 1.0 - e_t1
        ind_exp = 1.0 / (1.0 + 10 ** (((r_t2 if white else r_t1) - pl["rating"]) / ELO_SCALE))
        won = t1_won if white else not t1_won
        pre[slot] = {
            "won": won,
            "surprise": (1.0 if won else 0.0) - ((1.0 - BLEND_ALPHA) * e_team + BLEND_ALPHA * ind_exp),
            "d_newcomer": get_newcomer_dampener(p[m[opp[0]]]["matches"], p[m[opp[1]]]["matches"]),
        }

    for slot, role, _ in slots:
        pl = p[m[slot]]
        st = pre[slot]
        delta = float(m.get("deltas", {}).get(pl["display_name"], 0.0))
        pl["rating"] += delta
        pl["raw_rating"] += delta
        pl["matches"] += 1
        pl["has_played"] = True
        pl["on_board"] = True
        vol_rate = 0.35 * st["d_newcomer"]
        pl["form_momentum"] = (1.0 - vol_rate) * pl["form_momentum"] + vol_rate * st["surprise"]
        if st["won"]:
            pl["wins"] += 1
            pl["def_wins" if role == "Defender" else "atk_wins"] += 1
            pl["streak"] = (pl["streak"] + 1) if pl["streak"] > 0 else 1
        else:
            pl["losses"] += 1
            pl["streak"] = (pl["streak"] - 1) if pl["streak"] < 0 else -1
        pl["role_history"].append(role)
        pl["def_count" if role == "Defender" else "atk_count"] += 1
        if m.get("played_at"):
            # The old app had no inactivity decay, so the idle clock starts at the import cutover
            pl["last_played_at"] = max(m["played_at"], data.get("legacy_cutover") or "")

def replay_all_matches(data, as_of=None):
    """
    Recalculates all player ratings, streaks, stats, office-hour idle decay,
    and plain-English match computation breakdowns deterministically.
    """
    if as_of is None:
        as_of = datetime.now()

    for canonical, p in data["players"].items():
        disp = p["display_name"]
        start_r = p.get("start_rating", 0.0)
        # A player shows on the board only after playing this month (seeds stay hidden)
        data["players"][canonical] = blank_player_stats(canonical, disp, start_r, False)

    data["pair_counts"] = {}
    p = data["players"]

    for m in data["matches"]:
        t1_d = m["t1_d"]
        t1_a = m["t1_a"]
        t2_d = m["t2_d"]
        t2_a = m["t2_a"]
        s1 = m["s1"]
        s2 = m["s2"]

        recalculate_ranks(p)
        for player_obj in p.values():
            player_obj["prev_rank"] = player_obj.get("current_rank")

        match_iso = m.get("played_at")
        match_dt = None
        if match_iso:
            try:
                match_dt = datetime.fromisoformat(match_iso)
            except ValueError:
                match_dt = None

        if m.get("legacy"):
            apply_legacy_match(data, m)
            continue

        c_rust_map = {}
        idle_notes = {}
        for p_key in (t1_d, t1_a, t2_d, t2_a):
            pl = p[p_key]
            if match_dt and pl.get("last_played_at"):
                h_gap = count_office_hours(pl["last_played_at"], match_dt)
                rating_before_idle = pl["rating"]
                if h_gap > 48:
                    pl["rating"] = apply_inactivity_penalty(pl["rating"], h_gap)
                    pl["raw_rating"] = apply_inactivity_penalty(pl["raw_rating"], h_gap)
                    idle_diff = pl["rating"] - rating_before_idle
                    idle_notes[p_key] = f"Idle decay before match: {idle_diff:+.1f} pts ({int(h_gap)}h Mon–Fri away)"
                else:
                    idle_notes[p_key] = None
                c_rust_map[p_key] = get_comeback_k_boost(h_gap)
            else:
                c_rust_map[p_key] = 1.00
                idle_notes[p_key] = None

        r_t1 = (p[t1_d]["rating"] + p[t1_a]["rating"]) / 2.0
        r_t2 = (p[t2_d]["rating"] + p[t2_a]["rating"]) / 2.0

        e_t1 = 1.0 / (1.0 + 10 ** ((r_t2 - r_t1) / ELO_SCALE))
        e_t2 = 1.0 - e_t1

        t1_won = s1 > s2
        s_t1 = 1.0 if t1_won else 0.0
        s_t2 = 0.0 if t1_won else 1.0

        margin_mult = get_margin_multiplier(10, min(s1, s2))

        pair1_key = get_pair_key(t1_d, t1_a)
        pair2_key = get_pair_key(t2_d, t2_a)
        data["pair_counts"][pair1_key] = data["pair_counts"].get(pair1_key, 0) + 1
        data["pair_counts"][pair2_key] = data["pair_counts"].get(pair2_key, 0) + 1

        pair1_count = data["pair_counts"][pair1_key]
        pair2_count = data["pair_counts"][pair2_key]
        d_pair1 = get_pair_decay(pair1_count)
        d_pair2 = get_pair_decay(pair2_count)

        opp_min_for_t1 = min(p[t2_d]["matches"], p[t2_a]["matches"])
        opp_min_for_t2 = min(p[t1_d]["matches"], p[t1_a]["matches"])
        d_newcomer1 = get_newcomer_dampener(p[t2_d]["matches"], p[t2_a]["matches"])
        d_newcomer2 = get_newcomer_dampener(p[t1_d]["matches"], p[t1_a]["matches"])

        t1_role_d = "Flex" if m.get("t1_switched") else "Defender"
        t1_role_a = "Flex" if m.get("t1_switched") else "Attacker"
        t2_role_d = "Flex" if m.get("t2_switched") else "Defender"
        t2_role_a = "Flex" if m.get("t2_switched") else "Attacker"

        config = [
            (t1_d, "White", t1_role_d, s_t1, e_t1, r_t2, d_pair1, pair1_count, d_newcomer1, opp_min_for_t1, t1_won),
            (t1_a, "White", t1_role_a, s_t1, e_t1, r_t2, d_pair1, pair1_count, d_newcomer1, opp_min_for_t1, t1_won),
            (t2_d, "Yellow", t2_role_d, s_t2, e_t2, r_t1, d_pair2, pair2_count, d_newcomer2, opp_min_for_t2, not t1_won),
            (t2_a, "Yellow", t2_role_a, s_t2, e_t2, r_t1, d_pair2, pair2_count, d_newcomer2, opp_min_for_t2, not t1_won)
        ]

        pre_match_state = {}
        for p_key, _, _, _, e_team, r_opp, _, _, _, _, is_winner in config:
            pl = p[p_key]
            ind_exp = 1.0 / (1.0 + 10 ** ((r_opp - pl["rating"]) / ELO_SCALE))
            exp_eff = (1.0 - BLEND_ALPHA) * e_team + BLEND_ALPHA * ind_exp
            base_k = get_adaptive_k(pl["matches"], is_winner)
            c_rust = c_rust_map[p_key]
            pre_match_state[p_key] = {
                "start_rating": pl["rating"],
                "e_team": e_team,
                "ind_exp": ind_exp,
                "exp_eff": exp_eff,
                "base_k": base_k,
                "c_rust": c_rust,
                "k_val": base_k * c_rust,
                "v_form": get_form_volatility_multiplier(pl["form_momentum"], pl["matches"], is_winner)
            }

        deltas = {}
        player_breakdowns = []

        for p_key, team_side, role, outcome, _, _, d_pair, pair_cnt, d_newcomer, opp_min, is_winner in config:
            pl = p[p_key]
            st = pre_match_state[p_key]
            exp_eff = st["exp_eff"]
            k_val = st["k_val"]
            v_form = st["v_form"]

            raw_d_role = get_role_dampener(pl["def_count"], pl["atk_count"], role)
            d_role = raw_d_role if is_winner else 1.00
            d_pair_eff = d_pair if is_winner else 1.00
            c_streak = get_streak_multiplier(pl["streak"], is_winner)

            raw_delta = (
                k_val
                * (outcome - exp_eff)
                * margin_mult
                * d_pair_eff
                * d_role
                * c_streak
                * d_newcomer
                * v_form
            )

            pl["matches"] += 1
            pl["has_played"] = True
            pl["on_board"] = True

            n = pl["matches"]
            confidence = (n ** 2) / ((n ** 2) + 10)
            delta = raw_delta * confidence

            pl["raw_rating"] += raw_delta
            pl["rating"] += delta
            deltas[p_key] = delta

            surprise = outcome - exp_eff
            vol_rate = 0.35 * d_newcomer
            pl["form_momentum"] = (1.0 - vol_rate) * pl["form_momentum"] + vol_rate * surprise

            if is_winner:
                pl["wins"] += 1
                if role == "Flex":
                    pl["def_wins"] = pl.get("def_wins", 0) + 0.5
                    pl["atk_wins"] = pl.get("atk_wins", 0) + 0.5
                elif role == "Defender":
                    pl["def_wins"] = pl.get("def_wins", 0) + 1
                else:
                    pl["atk_wins"] = pl.get("atk_wins", 0) + 1
                pl["streak"] = (pl["streak"] + 1) if pl["streak"] > 0 else 1
            else:
                pl["losses"] += 1
                pl["streak"] = (pl["streak"] - 1) if pl["streak"] < 0 else -1

            # Plain-English descriptions for non-developer UI modal
            if role == "Flex":
                role_label = "Switched Roles (D↔A)"
                if not is_winner:
                    role_text = "Lost match → 1.00× (full penalty, no role discount)"
                elif raw_d_role < 1.0:
                    role_text = f"Switched mid-match with past role imbalance → {d_role:.2f}×"
                else:
                    role_text = "Switched mid-match (balanced) → 1.00× (full points)"
            else:
                role_label = role
                if not is_winner:
                    role_text = "Lost match → 1.00× (full penalty, no role discount)"
                elif n <= 5:
                    role_text = "First 5 matches grace period → 1.00×"
                elif raw_d_role < 1.0:
                    role_text = f"Heavy {role} bias (>60% overall) → {d_role:.2f}×"
                else:
                    role_text = f"Balanced roles (≤60% {role}) → 1.00× (full points)"

            if not is_winner:
                pair_text = f"Partner game #{pair_cnt}, lost match → 1.00× (full penalty)"
            elif pair_cnt == 1:
                pair_text = "1st game together this month → 1.00× (full points)"
            else:
                pair_text = f"Game #{pair_cnt} together this month → {d_pair_eff:.2f}×"

            if d_newcomer < 1.0:
                newcomer_text = f"Opponent has only {opp_min} prior game(s) → {d_newcomer:.2f}× protection"
            else:
                newcomer_text = "Opponents are established (5+ games) → 1.00×"

            if v_form > 1.0:
                form_text = f"Hot upset form! → {v_form:.2f}× climb boost"
            else:
                form_text = "Normal form → 1.00×"

            if st["c_rust"] > 1.0:
                rust_text = f" × {st['c_rust']:.2f}× comeback speed"
            else:
                rust_text = ""

            k_eff_total = k_val * confidence
            player_breakdowns.append({
                "name": pl["display_name"],
                "team": team_side,
                "role": role_label,
                "won": is_winner,
                "idle_note": idle_notes[p_key],
                "pre_rating": round(st["start_rating"], 1),
                "post_rating": round(pl["rating"], 1),
                "team_win_pct": round(st["e_team"] * 100, 1),
                "personal_win_pct": round(st["ind_exp"] * 100, 1),
                "blended_win_pct": round(exp_eff * 100, 1),
                "surprise": round(surprise, 3),
                "match_num": n,
                "base_k": round(st["base_k"], 1),
                "conf_pct": round(confidence * 100, 1),
                "k_eff": round(k_eff_total, 1),
                "rust_text": rust_text,
                "margin_mult": round(margin_mult, 2),
                "pair_text": pair_text,
                "role_text": role_text,
                "newcomer_text": newcomer_text,
                "form_text": form_text,
                # Raw numbers so the UI can show the full step-by-step math
                "prior_games": n - 1,
                "outcome": outcome,
                "exp_eff": round(exp_eff, 4),
                "k_val": round(k_val, 4),
                "comeback": round(st["c_rust"], 4),
                "f_pair": round(d_pair_eff, 4),
                "f_role": round(d_role, 4),
                "f_newcomer": round(d_newcomer, 4),
                "f_form": round(v_form, 4),
                "confidence": round(confidence, 4),
                "raw_delta": round(raw_delta, 4),
                "delta": round(delta, 1)
            })

            pl["role_history"].append(role)
            if role == "Flex":
                pl["def_count"] += 0.5
                pl["atk_count"] += 0.5
            elif role == "Defender":
                pl["def_count"] += 1
            else:
                pl["atk_count"] += 1

            if match_iso:
                pl["last_played_at"] = match_iso

        m["deltas"] = {p[k]["display_name"]: round(v, 1) for k, v in deltas.items()}
        m["breakdown"] = {
            "score": m["score"],
            "timestamp": m.get("timestamp", ""),
            "winner": "White" if t1_won else "Yellow",
            "white_avg": round(r_t1, 1),
            "yellow_avg": round(r_t2, 1),
            "white_pct": round(e_t1 * 100, 1),
            "yellow_pct": round(e_t2 * 100, 1),
            "margin_mult": round(margin_mult, 2),
            "players": player_breakdowns
        }

    # Trailing office-hours idle decay & >= 5 business days Q/E lock up to `as_of`
    for pl in p.values():
        if pl.get("last_played_at"):
            h_now = count_office_hours(pl["last_played_at"], as_of)
            if h_now > 48:
                pl["rating"] = apply_inactivity_penalty(pl["rating"], h_now)
                pl["raw_rating"] = apply_inactivity_penalty(pl["raw_rating"], h_now)
            pl["idle_days"] = round(h_now / 24.0, 1)
            pl["is_idle_locked"] = (h_now >= 120.0)

    recalculate_ranks(p)

def get_ordered_board(players):
    recalculate_ranks(players)
    any_played = any(p["has_played"] for p in players.values())
    board = get_board_players(players)
    if any_played:
        return sorted(board, key=lambda x: (x["qualified"], x["has_played"], x["rating"], x["wins"]), reverse=True)
    return sorted(board, key=lambda x: (x["rating"], x["display_name"]), reverse=True)

def compute_month_seeds(players):
    """Next month's hidden starting rating per player: z-score of this month's rating mapped to
    [-NORM_RANGE, +NORM_RANGE]. Only players who reached the Q/E minimum matches are normalized;
    everyone else starts the next month at 0.0 like a new contender."""
    min_qual = get_min_qual_matches(players)
    eligible = [p for p in players.values() if p["has_played"] and p["matches"] >= min_qual]
    seeds = {canonical: 0.0 for canonical in players}
    if len(eligible) >= 2:
        ratings = [p["rating"] for p in eligible]
        mean_r = sum(ratings) / len(ratings)
        std_r = math.sqrt(sum((r - mean_r) ** 2 for r in ratings) / len(ratings))
        for p in eligible:
            z = (p["rating"] - mean_r) / std_r if std_r > 1e-6 else 0.0
            seeds[p["canonical"]] = round(max(-NORM_RANGE, min(NORM_RANGE, z * NORM_Z_SCALE)), 1)
    elif len(eligible) == 1:
        p = eligible[0]
        seeds[p["canonical"]] = round(max(-NORM_RANGE, min(NORM_RANGE, p["rating"])), 1)
    return seeds

# -------------------------------------------------------------
# FINAL MODE ENGINE (4-PLAYER ROTATIONAL DOUBLES)
# -------------------------------------------------------------
def build_final_draw(seeds_list, players_data):
    p1, p2, p3, p4 = seeds_list
    base_pairings = [
        ((p1, p2), (p3, p4)),
        ((p1, p3), (p2, p4)),
        ((p1, p4), (p2, p3)),
    ]

    def_pref = {}
    for p in seeds_list:
        pl = players_data.get(p["canonical"])
        if pl and (pl["def_count"] + pl["atk_count"]) > 0:
            def_pref[p["canonical"]] = pl["def_count"] / (pl["def_count"] + pl["atk_count"])
        else:
            def_pref[p["canonical"]] = 0.5

    valid_configs = []
    for mask in range(64):
        def_counts = {p["canonical"]: 0 for p in seeds_list}
        atk_counts = {p["canonical"]: 0 for p in seeds_list}
        match_roles = []
        pref_score = 0.0

        for idx, ((a, b), (c, d)) in enumerate(base_pairings):
            bit_t1 = (mask >> (idx * 2)) & 1
            bit_t2 = (mask >> (idx * 2 + 1)) & 1

            t1_def, t1_atk = (a, b) if bit_t1 == 0 else (b, a)
            t2_def, t2_atk = (c, d) if bit_t2 == 0 else (d, c)

            def_counts[t1_def["canonical"]] += 1
            atk_counts[t1_atk["canonical"]] += 1
            def_counts[t2_def["canonical"]] += 1
            atk_counts[t2_atk["canonical"]] += 1

            pref_score += def_pref[t1_def["canonical"]] + def_pref[t2_def["canonical"]]
            pref_score += (1.0 - def_pref[t1_atk["canonical"]]) + (1.0 - def_pref[t2_atk["canonical"]])
            match_roles.append((t1_def, t1_atk, t2_def, t2_atk))

        if all(def_counts[p["canonical"]] >= 1 and atk_counts[p["canonical"]] >= 1 for p in seeds_list):
            valid_configs.append((pref_score + random.uniform(0.0, 0.35), match_roles))

    valid_configs.sort(key=lambda x: x[0], reverse=True)
    chosen_roles = valid_configs[0][1]

    indices = [0, 1, 2]
    random.shuffle(indices)

    matches = []
    for m_num, idx in enumerate(indices, 1):
        t1_d, t1_a, t2_d, t2_a = chosen_roles[idx]
        if random.choice([True, False]):
            white_d, white_a, yellow_d, yellow_a = t1_d, t1_a, t2_d, t2_a
        else:
            white_d, white_a, yellow_d, yellow_a = t2_d, t2_a, t1_d, t1_a

        matches.append({
            "match_no": m_num,
            "white_def": white_d,
            "white_atk": white_a,
            "yellow_def": yellow_d,
            "yellow_atk": yellow_a,
            "score_white": None,
            "score_yellow": None,
            "submitted": False
        })

    return {
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "seeds": seeds_list,
        "matches": matches,
        "completed_at": None,
        "champion": None,
        "csv_file": None
    }

def compute_final_standings(final_state):
    table = {}
    for s in final_state["seeds"]:
        table[s["canonical"]] = {
            "canonical": s["canonical"],
            "name": s["name"],
            "seed": s["seed"],
            "played": 0,
            "won": 0,
            "lost": 0,
            "points": 0,
            "gf": 0,
            "ga": 0,
            "gd": 0,
            "def_played": 0,
            "atk_played": 0
        }

    for m in final_state["matches"]:
        w_d = m["white_def"]["canonical"]
        w_a = m["white_atk"]["canonical"]
        y_d = m["yellow_def"]["canonical"]
        y_a = m["yellow_atk"]["canonical"]

        table[w_d]["def_played"] += 1
        table[w_a]["atk_played"] += 1
        table[y_d]["def_played"] += 1
        table[y_a]["atk_played"] += 1

        if not m["submitted"]:
            continue

        sw = m["score_white"]
        sy = m["score_yellow"]
        white_won = sw > sy
        margin = abs(sw - sy)

        win_pts = 3
        if margin >= 6:
            win_pts += 1
        if min(sw, sy) == 0:
            win_pts += 1

        for key in (w_d, w_a):
            row = table[key]
            row["played"] += 1
            row["gf"] += sw
            row["ga"] += sy
            if white_won:
                row["won"] += 1
                row["points"] += win_pts
            else:
                row["lost"] += 1

        for key in (y_d, y_a):
            row = table[key]
            row["played"] += 1
            row["gf"] += sy
            row["ga"] += sw
            if not white_won:
                row["won"] += 1
                row["points"] += win_pts
            else:
                row["lost"] += 1

    for row in table.values():
        row["gd"] = row["gf"] - row["ga"]

    standings = sorted(
        table.values(),
        key=lambda r: (r["points"], r["gd"], -r["seed"]),
        reverse=True
    )
    for idx, row in enumerate(standings, 1):
        row["rank"] = idx
    return standings
