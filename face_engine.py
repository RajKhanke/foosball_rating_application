"""Face verification: OpenCV YuNet detector + SFace recognizer, face index stored in FACES_DIR."""
import os
import re
import json
import base64
import hashlib
import threading
import urllib.request
from datetime import datetime

try:
    import cv2
    import numpy as np
    FACE_LIB_OK = True
except ImportError:  # face features then fail closed with a clear message
    cv2 = None
    np = None
    FACE_LIB_OK = False

from config import (
    FACES_DIR, MODELS_DIR, FACE_DETECT_SCORE, FACE_MIN_SIZE, FACE_TEAM_MIN_SIZE,
    FACE_MATCH_THRESHOLD, FACE_DUP_THRESHOLD, MAX_PHOTO_BYTES,
)
from storage import DATA_LOCK

class FaceError(Exception):
    """A face problem that is safe to show to the user (bad photo, no match, ...)."""

_FACE_LOCK = threading.Lock()   # OpenCV network objects are not thread-safe
_face_models = {}

MODEL_FILES = {
    "detector": (
        "face_detection_yunet_2023mar.onnx",
        "https://github.com/opencv/opencv_zoo/raw/main/models/face_detection_yunet/face_detection_yunet_2023mar.onnx",
    ),
    "recognizer": (
        "face_recognition_sface_2021dec.onnx",
        "https://github.com/opencv/opencv_zoo/raw/main/models/face_recognition_sface/face_recognition_sface_2021dec.onnx",
    ),
}

def _model_path(key):
    fname, url = MODEL_FILES[key]
    path = os.path.join(MODELS_DIR, fname)
    if not os.path.exists(path):
        os.makedirs(MODELS_DIR, exist_ok=True)
        try:
            urllib.request.urlretrieve(url, path + ".part")
            os.replace(path + ".part", path)
        except Exception as exc:
            raise FaceError("Face model file is missing on the server and could not be downloaded.") from exc
    return path

def get_face_models():
    if not FACE_LIB_OK:
        raise FaceError("Face engine is not installed on the server (pip install opencv-python-headless numpy).")
    if "det" not in _face_models:
        _face_models["det"] = cv2.FaceDetectorYN.create(
            _model_path("detector"), "", (320, 320), FACE_DETECT_SCORE, 0.3, 5000
        )
        _face_models["rec"] = cv2.FaceRecognizerSF.create(_model_path("recognizer"), "")
    return _face_models["det"], _face_models["rec"]

def decode_photo(data_url):
    """data URL -> (raw jpeg bytes, BGR image)."""
    if not FACE_LIB_OK:
        raise FaceError("Face engine is not installed on the server (pip install opencv-python-headless numpy).")
    if not data_url or "," not in data_url:
        raise FaceError("No photo received. Take a live photo first.")
    try:
        raw = base64.b64decode(data_url.split(",", 1)[1])
    except Exception:
        raise FaceError("The photo data was damaged. Please retake it.")
    if len(raw) > MAX_PHOTO_BYTES:
        raise FaceError("The photo is too large. Please retake it.")
    img = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        raise FaceError("Could not read the photo. Please retake it.")
    return raw, img

def analyze_face(img):
    """Return (128-d embedding, resized image, face row). Raises FaceError with a friendly hint."""
    h, w = img.shape[:2]
    longest = max(h, w)
    if longest > 800:
        scale = 800.0 / longest
        img = cv2.resize(img, (int(w * scale), int(h * scale)), interpolation=cv2.INTER_AREA)
        h, w = img.shape[:2]

    det, rec = get_face_models()
    with _FACE_LOCK:
        det.setInputSize((w, h))
        _, faces = det.detect(img)
        if faces is None or len(faces) == 0:
            raise FaceError("No face found. Look straight at the camera in good light and retake.")

        faces = sorted(faces, key=lambda f: f[2] * f[3], reverse=True)
        main = faces[0]
        if len(faces) > 1 and faces[1][2] * faces[1][3] > 0.35 * main[2] * main[3]:
            raise FaceError("More than one face is in the photo. Only the player should be in the frame.")
        if main[2] < FACE_MIN_SIZE or main[3] < FACE_MIN_SIZE:
            raise FaceError("Face is too small. Move closer to the camera and retake.")

        x, y, fw, fh = [int(v) for v in main[:4]]
        crop = img[max(0, y):max(0, y) + fh, max(0, x):max(0, x) + fw]
        if crop.size == 0:
            raise FaceError("Face is cut off at the edge of the photo. Centre your face and retake.")
        brightness = float(crop.mean())
        if brightness < 45:
            raise FaceError("Photo is too dark. Move to better light and retake.")
        if brightness > 225:
            raise FaceError("Photo is too bright / washed out. Avoid strong backlight and retake.")

        aligned = rec.alignCrop(img, main)
        emb = rec.feature(aligned).flatten().astype(np.float32)
    return emb, img, main

def analyze_team_faces(img, count=2):
    """Find exactly `count` faces in one team photo.
    Returns ([embedding per face, left to right], resized image). Raises FaceError with a friendly hint."""
    h, w = img.shape[:2]
    longest = max(h, w)
    if longest > 800:
        scale = 800.0 / longest
        img = cv2.resize(img, (int(w * scale), int(h * scale)), interpolation=cv2.INTER_AREA)
        h, w = img.shape[:2]

    det, rec = get_face_models()
    with _FACE_LOCK:
        det.setInputSize((w, h))
        _, faces = det.detect(img)
        if faces is None or len(faces) == 0:
            raise FaceError("No faces found. Both teammates must face the camera together, in good light.")
        faces = sorted(faces, key=lambda f: f[2] * f[3], reverse=True)
        if len(faces) < count:
            raise FaceError(
                f"Only {len(faces)} face found, but {count} are needed. "
                "Both teammates must stand close together in the same photo."
            )
        picked = faces[:count]
        smallest = min(picked, key=lambda f: f[2] * f[3])
        if len(faces) > count and faces[count][2] * faces[count][3] > 0.35 * smallest[2] * smallest[3]:
            raise FaceError(f"More than {count} people are in the photo. Only this team's {count} players should be in the frame.")

        for f in picked:
            if f[2] < FACE_TEAM_MIN_SIZE or f[3] < FACE_TEAM_MIN_SIZE:
                raise FaceError("A face is too small. Stand closer to the camera, shoulder to shoulder, and retake.")
            x, y, fw, fh = [int(v) for v in f[:4]]
            crop = img[max(0, y):max(0, y) + fh, max(0, x):max(0, x) + fw]
            if crop.size == 0:
                raise FaceError("A face is cut off at the edge of the photo. Centre both faces and retake.")
            brightness = float(crop.mean())
            if brightness < 45:
                raise FaceError("Photo is too dark. Move to better light and retake.")
            if brightness > 225:
                raise FaceError("Photo is too bright / washed out. Avoid strong backlight and retake.")

        if count == 2:
            a, b = picked
            ix = max(0.0, min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0]))
            iy = max(0.0, min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1]))
            if ix * iy > 0.3 * min(a[2] * a[3], b[2] * b[3]):
                raise FaceError("The two faces overlap. Stand side by side, not behind each other, and retake.")

        picked = sorted(picked, key=lambda f: f[0])
        embs = []
        for f in picked:
            aligned = rec.alignCrop(img, f)
            embs.append(rec.feature(aligned).flatten().astype(np.float32))
    return embs, img

def cosine_sim(a, b):
    return float(np.dot(a, b) / (np.linalg.norm(a) * np.linalg.norm(b) + 1e-9))

def face_index_path():
    return os.path.join(FACES_DIR, "index.json")

def load_face_index():
    idx = {}
    path = face_index_path()
    if os.path.exists(path):
        try:
            with open(path, "r") as f:
                idx = json.load(f)
        except (OSError, ValueError):
            idx = {}
    idx.setdefault("faces", {})        # canonical -> {"embeddings": [[...]], "photo": file, "registered_at": iso}
    idx.setdefault("used_hashes", [])  # sha256 of photos already accepted (blocks re-uploading the same file)
    return idx

def save_face_index(idx):
    os.makedirs(FACES_DIR, exist_ok=True)
    tmp = face_index_path() + ".tmp"
    with open(tmp, "w") as f:
        json.dump(idx, f)
    os.replace(tmp, face_index_path())

def remember_hash(idx, digest):
    idx["used_hashes"].append(digest)
    idx["used_hashes"] = idx["used_hashes"][-500:]

def similarities(emb, idx):
    """Best cosine similarity of `emb` against every registered player."""
    out = {}
    for canonical, rec in idx["faces"].items():
        out[canonical] = max(
            cosine_sim(emb, np.asarray(e, dtype=np.float32)) for e in rec["embeddings"]
        )
    return out

def photo_filename(canonical):
    slug = re.sub(r"[^a-z0-9]+", "_", canonical.lower()).strip("_")[:30] or "player"
    return f"{slug}_{hashlib.md5(canonical.encode('utf-8')).hexdigest()[:8]}.jpg"

def make_avatar(img, face, size=256):
    """Square crop around the face -> JPEG bytes for the profile picture."""
    h, w = img.shape[:2]
    x, y, fw, fh = [float(v) for v in face[:4]]
    side = min(max(fw, fh) * 1.9, float(min(h, w)))
    x0 = int(min(max(0, x + fw / 2 - side / 2), w - side))
    y0 = int(min(max(0, y + fh / 2 - side / 2), h - side))
    crop = img[y0:y0 + int(side), x0:x0 + int(side)]
    crop = cv2.resize(crop, (size, size), interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(".jpg", crop, [cv2.IMWRITE_JPEG_QUALITY, 88])
    return buf.tobytes()

def enroll_face(canonical, data_url, players):
    """Register a player's face. Never overwrites an existing registration."""
    raw, img = decode_photo(data_url)
    emb, img, face = analyze_face(img)
    digest = hashlib.sha256(raw).hexdigest()
    with DATA_LOCK:
        idx = load_face_index()
        if canonical in idx["faces"]:
            raise FaceError("This player already has a registered face.")
        if digest in idx["used_hashes"]:
            raise FaceError("This exact photo was already used. Take a fresh live photo.")
        sims = similarities(emb, idx)
        if sims:
            other = max(sims, key=sims.get)
            if sims[other] >= FACE_DUP_THRESHOLD:
                nm = players.get(other, {}).get("display_name", other)
                raise FaceError(f"This face is already registered as {nm}. One person can't have two profiles.")
        os.makedirs(FACES_DIR, exist_ok=True)
        fname = photo_filename(canonical)
        with open(os.path.join(FACES_DIR, fname), "wb") as f:
            f.write(make_avatar(img, face))
        idx["faces"][canonical] = {
            "embeddings": [emb.tolist()],
            "photo": fname,
            "registered_at": datetime.now().isoformat(timespec="seconds"),
        }
        remember_hash(idx, digest)
        save_face_index(idx)

def verify_team(canonicals, data_url, players, extra_hashes=()):
    """Check ONE live photo shows exactly this team's two players (either order).
    Returns ({canonical: similarity}, photo hash) or raises FaceError."""
    raw, img = decode_photo(data_url)
    digest = hashlib.sha256(raw).hexdigest()
    embs, img = analyze_team_faces(img, len(canonicals))
    names = {c: players.get(c, {}).get("display_name", c) for c in canonicals}
    with DATA_LOCK:
        idx = load_face_index()
        for c in canonicals:
            if c not in idx["faces"]:
                raise FaceError(f"{names[c]} has no registered face yet.")
        if digest in idx["used_hashes"] or digest in extra_hashes:
            raise FaceError("This exact photo was already used. Take a fresh live photo.")

        face_sims = [similarities(e, idx) for e in embs]   # one dict per face, left to right
        p0, p1 = canonicals
        straight = face_sims[0][p0] + face_sims[1][p1]
        swapped = face_sims[0][p1] + face_sims[1][p0]
        assignment = [(0, p0), (1, p1)] if straight >= swapped else [(0, p1), (1, p0)]

        problems, result = [], {}
        for face_i, c in assignment:
            sims = face_sims[face_i]
            own = sims[c]
            if own < FACE_MATCH_THRESHOLD:
                problems.append(f"{names[c]} was not recognised (score {own:.2f}, needs {FACE_MATCH_THRESHOLD:.2f}+)")
                continue
            top = max(sims, key=sims.get)
            if top != c:
                other = players.get(top, {}).get("display_name", top)
                problems.append(f"the face assigned to {names[c]} looks more like {other}")
                continue
            result[c] = own
        if problems:
            raise FaceError(
                "Team photo rejected: " + "; ".join(problems) +
                ". Both players must face the camera together, in good light."
            )
        remember_hash(idx, digest)
        save_face_index(idx)
    return result, digest
