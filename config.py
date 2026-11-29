import os

BASE_DIR = os.path.dirname(os.path.abspath(__file__))


def _pick_data_dir():
    """Where live data is written. Hugging Face mounts persistent storage at /data."""
    env = os.environ.get("DATA_DIR")
    if env:
        return env
    if os.path.isdir("/data") and os.access("/data", os.W_OK):
        return "/data"
    return BASE_DIR


# --- Storage locations ------------------------------------------------------
DATA_DIR = _pick_data_dir()
DATA_FILE = os.path.join(DATA_DIR, "data.json")
SEED_DATA_FILE = os.path.join(BASE_DIR, "data.json")   # copied to DATA_DIR on first boot
PREV_DATA_DIR = os.path.join(DATA_DIR, "prev_data")    # prev_data/<month>_<year>/ archives
FACES_DIR = os.environ.get("FACES_DIR", os.path.join(DATA_DIR, "faces"))   # photos + face index
MODELS_DIR = os.environ.get("MODELS_DIR", os.path.join(BASE_DIR, "models"))

# --- Login gate -------------------------------------------------------------
SECRET_KEY = os.environ.get("SECRET_KEY", "foosball_secret_key_pro_v2")
APP_PASSWORD = os.environ.get("APP_PASSWORD", "nobita")
LOGIN_IDLE_MINUTES = int(os.environ.get("LOGIN_IDLE_MINUTES", "30"))
# Hugging Face shows the app inside an iframe on huggingface.co, which needs a cross-site cookie.
CROSS_SITE_COOKIES = os.environ.get("CROSS_SITE_COOKIES", "1" if os.environ.get("SPACE_ID") else "0") == "1"

# --- Face verification ------------------------------------------------------
# Set REQUIRE_FACE_VERIFICATION=0 to turn the live-photo checks off (testing only).
REQUIRE_FACE_VERIFICATION = os.environ.get("REQUIRE_FACE_VERIFICATION", "1") != "0"
FACE_DETECT_SCORE = 0.85       # min detector confidence for a face
FACE_MIN_SIZE = 80             # min face width/height in px (after resize) for a single-face photo
FACE_TEAM_MIN_SIZE = 60        # same, for team photos where two faces share the frame
FACE_MATCH_THRESHOLD = 0.363   # SFace cosine threshold (published same-person cut-off)
FACE_DUP_THRESHOLD = 0.45      # a new registration this similar to an existing face is rejected
MAX_PHOTO_BYTES = 4 * 1024 * 1024
MAX_REQUEST_BYTES = 6 * 1024 * 1024    # final setup may carry up to 4 registration photos (~250 KB each)
PENDING_TTL_MIN = 10           # minutes a match may wait for its team verifications
MAX_VERIFY_ATTEMPTS = 5        # failed tries per team before the pending match is cancelled
MAX_PENDING_MATCHES = 6

# --- Rating engine & leaderboard ---------------------------------------------
BAYESIAN_N0 = 8      # Confidence constant for Bayesian shrinkage
RECENT_MATCH_LIMIT = 8   # Recent matches shown in feed (View Computation on all)
DELETE_MATCH_LIMIT = 2   # Delete button only on the most recent N matches
BLEND_ALPHA = 0.50   # 50% team expectation + 50% individual expectation
ELO_SCALE = 600.0    # Wider logistic scale so active ratings climb to 400-900+

# --- Month-end normalization ---------------------------------------------------
NORM_RANGE = 75.0                  # next month's starting ratings stay within -75 .. +75
NORM_Z_SCALE = 0.55 * NORM_RANGE   # points per standard deviation (same curve as the old ±100 / 55)
