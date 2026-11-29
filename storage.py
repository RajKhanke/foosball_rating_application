import os
import json
import time
import shutil
import functools
import threading
from datetime import datetime

from config import DATA_DIR, DATA_FILE, SEED_DATA_FILE

DATA_LOCK = threading.RLock()   # serialises every read-modify-write of data.json / faces index


def locked(fn):
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        with DATA_LOCK:
            return fn(*args, **kwargs)
    return wrapper


def write_json(path, obj, indent=2):
    """Atomic JSON write (temp file + rename)."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, indent=indent)
    for attempt in range(6):   # Windows can briefly lock the target (antivirus / indexer)
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            if attempt == 5:
                raise
            time.sleep(0.15 * (attempt + 1))


def seed_data_dir():
    """First boot on a fresh volume: start from the data.json bundled with the app."""
    os.makedirs(DATA_DIR, exist_ok=True)
    if not os.path.exists(DATA_FILE) and os.path.abspath(DATA_FILE) != os.path.abspath(SEED_DATA_FILE) \
            and os.path.exists(SEED_DATA_FILE):
        shutil.copyfile(SEED_DATA_FILE, DATA_FILE)


def load_data():
    if not os.path.exists(DATA_FILE):
        initial_data = {
            "current_month": datetime.now().strftime("%Y-%m"),
            "players": {},       # key: lower_name -> dict
            "pair_counts": {},   # key: "p1__p2" (sorted) -> int
            "matches": [],       # list of match objects
            "pending_matches": [],
            "final_state": None  # active or completed 4-player final
        }
        save_data(initial_data)
        return initial_data

    with open(DATA_FILE, "r", encoding="utf-8") as f:
        data = json.load(f)

    data.setdefault("current_month", datetime.now().strftime("%Y-%m"))
    data.setdefault("players", {})
    data.setdefault("pair_counts", {})
    data.setdefault("matches", [])
    data.setdefault("pending_matches", [])   # entered, waiting for team live-photo verifications
    data.setdefault("final_state", None)

    for canonical, pl in data["players"].items():
        pl.setdefault("start_rating", 0.0)
        pl.setdefault("raw_rating", pl.get("rating", 0.0))
        pl.setdefault("qualified", False)
        pl.setdefault("form_momentum", 0.0)
        pl.setdefault("on_board", pl.get("has_played", False) or pl.get("start_rating", 0.0) != 0.0)
        pl.setdefault("last_played_at", None)
        pl.setdefault("idle_days", 0.0)
        pl.setdefault("is_idle_locked", False)

    return data


def save_data(data):
    write_json(DATA_FILE, data)


def normalize_name(name):
    return " ".join(name.strip().split()).lower()


def display_name(name):
    return " ".join(word.capitalize() for word in name.strip().split())
