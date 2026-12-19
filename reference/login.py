import os
import sys
import re
import math
import json
import pickle
import hashlib
import traceback

import cv2
import numpy as np
from scipy.spatial.distance import cosine

# ==========================================
# PROTOBUF DEPENDENCY HELL BYPASS
# ==========================================
try:
    from google.protobuf import runtime_version

    # We overwrite the security check with a blank function so it passes silently
    runtime_version.ValidateProtobufRuntimeVersion = lambda *args, **kwargs: None
except ImportError:
    pass
# ==========================================

from PyQt6.QtWidgets import QApplication, QWidget, QLabel, QVBoxLayout
from PyQt6.QtCore import Qt, QTimer, QThread, pyqtSignal
from PyQt6.QtGui import QPainter, QRadialGradient, QColor

from deepface import DeepFace

def exception_hook(exc_type, exc_value, exc_traceback):
    print("\n--- CAUGHT PYTHON EXCEPTION ---")
    traceback.print_exception(exc_type, exc_value, exc_traceback)
    print("-------------------------------\n")
    sys.exit(1)


sys.excepthook = exception_hook

# ==========================================
# CONFIG
# ==========================================
DB_PATH = "authorized_faces"
MODEL_NAME = "SFace"          # lighter/faster than VGG-Face, still decent accuracy
DETECTOR_BACKEND = "yunet"    # fast + accurate. Use "opencv" if yunet isn't available

# THIS WAS THE MAIN BUG: 0.4 is far stricter than SFace's actual working
# range for cosine distance. DeepFace's own verification tables use ~0.593
# as the SFace/cosine boundary between "same person" and "different person".
# At 0.4 you were rejecting your own authorized face on most frames unless
# lighting/angle were near-identical to the enrollment photo -- that's the
# "doesn't detect faces well" symptom. 0.55 gives some margin below the
# official boundary so you're not sitting right on the edge.
DISTANCE_THRESHOLD = 0.55

EMBEDDINGS_CACHE = "face_embeddings.pkl"

# Capture at 640x480; only downscale further if you need more speed than
# accuracy. The previous default (480) was shrinking an already-small
# 640x480 frame down again, which hurt detection of anything but a face
# dead-center and close to the camera.
DOWNSCALE_WIDTH = 640

# Require this many consecutive matching frames before accepting, so a
# single lucky/unlucky frame can't flip the result either way.
CONSECUTIVE_MATCHES_REQUIRED = 2


# ==========================================
# HELPERS
# ==========================================
def _identity_key(stem: str) -> str:
    """
    'sameer_01.jpg', 'sameer_02.jpg', 'sameer.jpg' all collapse to the
    identity key 'sameer'. This is what lets you enroll multiple photos
    per person (different angles/lighting) instead of the previous
    one-embedding-per-file scheme, which was fragile to any deviation
    from that single enrollment shot.
    """
    m = re.match(r"^(.*?)[_\-]?\d+$", stem)
    return m.group(1) if m else stem


def _normalize_lighting(bgr_frame: np.ndarray) -> np.ndarray:
    """
    CLAHE on the luminance channel. Cheap, and it materially helps
    detector + embedding quality under uneven room lighting or webcam
    auto-exposure hunting, which is a common cause of intermittent
    'no face detected' on laptop webcams.
    """
    lab = cv2.cvtColor(bgr_frame, cv2.COLOR_BGR2LAB)
    l, a, b = cv2.split(lab)
    clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
    l = clahe.apply(l)
    return cv2.cvtColor(cv2.merge((l, a, b)), cv2.COLOR_LAB2BGR)


def _db_fingerprint() -> str:
    """Hash of filenames + mtimes so the cache auto-invalidates when you
    add/remove/replace enrollment photos, instead of silently going stale."""
    entries = []
    for filename in sorted(os.listdir(DB_PATH)):
        if not filename.lower().endswith((".jpg", ".jpeg", ".png")):
            continue
        path = os.path.join(DB_PATH, filename)
        entries.append((filename, os.path.getmtime(path)))
    return hashlib.md5(json.dumps(entries).encode()).hexdigest()


# ==========================================
# 0. ONE-TIME EMBEDDING BUILDER
# ==========================================
def build_known_embeddings():
    """
    Computes (or loads from cache) embeddings per authorized identity.
    Each identity can now have MULTIPLE reference embeddings (multiple
    enrollment photos), which is what actually fixes recognition quality --
    one photo can't represent how your face looks across lighting/angle,
    and matching against several closes that gap without slowing anything
    down (still zero re-scanning during the live loop).
    """
    fingerprint = _db_fingerprint()

    if os.path.exists(EMBEDDINGS_CACHE):
        with open(EMBEDDINGS_CACHE, "rb") as f:
            cached = pickle.load(f)
        if cached.get("fingerprint") == fingerprint:
            return cached["embeddings"]
        print("[INFO] authorized_faces changed since last run, rebuilding embeddings...")

    embeddings = {}
    for filename in sorted(os.listdir(DB_PATH)):
        if not filename.lower().endswith((".jpg", ".jpeg", ".png")):
            continue
        path = os.path.join(DB_PATH, filename)
        try:
            img = cv2.imread(path)
            if img is None:
                print(f"[WARN] Could not read {filename}")
                continue
            img = _normalize_lighting(img)

            rep = DeepFace.represent(
                img_path=img,
                model_name=MODEL_NAME,
                detector_backend=DETECTOR_BACKEND,
                enforce_detection=True,
            )
            stem = os.path.splitext(filename)[0]
            key = _identity_key(stem)
            embeddings.setdefault(key, []).append(np.array(rep[0]["embedding"]))
        except Exception as e:
            print(f"[WARN] Could not embed {filename}: {e}")

    with open(EMBEDDINGS_CACHE, "wb") as f:
        pickle.dump({"fingerprint": fingerprint, "embeddings": embeddings}, f)

    return embeddings


# ==========================================
# 1. BACKGROUND VISION THREAD (Non-Blocking)
# ==========================================
class VisionThread(QThread):
    auth_success = pyqtSignal(str)
    model_ready = pyqtSignal()

    def __init__(self, known_embeddings):
        super().__init__()
        self.known_embeddings = known_embeddings
        self._running = True

    def stop(self):
        """Safe shutdown instead of QThread.terminate()."""
        self._running = False
        self.wait(1000)

    def _best_match(self, probe_embedding):
        """Return (name, distance) of the closest identity, checking every
        enrolled embedding for that identity and keeping the closest one."""
        best_name, best_distance = None, DISTANCE_THRESHOLD
        for name, ref_embeddings in self.known_embeddings.items():
            for ref in ref_embeddings:
                dist = cosine(probe_embedding, ref)
                if dist < best_distance:
                    best_name, best_distance = name, dist
        return best_name, best_distance

    def run(self):
        # Warm up the model synchronously here, once, before touching the
        # webcam -- this is the "forever to load" delay, happening up front
        # instead of looking like a freeze on the first polling frame.
        DeepFace.build_model(MODEL_NAME)
        self.model_ready.emit()

        cap = cv2.VideoCapture(0, cv2.CAP_DSHOW)  # faster webcam open on Windows
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)

        streak_name, streak_count = None, 0

        while self._running:
            ret, frame = cap.read()
            if not ret:
                self.msleep(100)
                continue

            h, w = frame.shape[:2]
            if w > DOWNSCALE_WIDTH:
                scale = DOWNSCALE_WIDTH / w
                frame = cv2.resize(frame, (DOWNSCALE_WIDTH, int(h * scale)))

            frame = _normalize_lighting(frame)

            try:
                reps = DeepFace.represent(
                    img_path=frame,
                    model_name=MODEL_NAME,
                    detector_backend=DETECTOR_BACKEND,
                    enforce_detection=True,
                )

                # Skip faces that are too small/far to embed reliably.
                area = reps[0].get("facial_area", {})
                face_w = area.get("w", 0)
                if face_w and face_w < 60:
                    print("[SCANNING] Face too small/far, skipping frame.")
                    self.msleep(200)
                    continue

                probe_embedding = np.array(reps[0]["embedding"])
                best_name, best_distance = self._best_match(probe_embedding)

                if best_name:
                    if best_name == streak_name:
                        streak_count += 1
                    else:
                        streak_name, streak_count = best_name, 1

                    print(f"[SCANNING] Match candidate: {best_name} "
                          f"(distance={best_distance:.3f}, streak={streak_count})")

                    if streak_count >= CONSECUTIVE_MATCHES_REQUIRED:
                        print(f"\n[SUCCESS] Face confirmed as {best_name}!")
                        self.auth_success.emit(best_name)
                        break
                else:
                    streak_name, streak_count = None, 0
                    print("[SCANNING] Face detected, but not a close enough match.")

            except ValueError:
                # No face detected in frame at all -- normal, keep scanning
                streak_name, streak_count = None, 0
            except Exception as e:
                print(f"\n[ERROR] {e}")

            self.msleep(200)

        cap.release()


# ==========================================
# 2. FRONTEND UI ENGINE
# ==========================================
class FastLockScreen(QWidget):
    # Gemini-style palette: cool blue through violet, magenta, into warm
    # orange/red -- the "fiery" flow effect comes from cycling blobs
    # through this ordered palette rather than a random hue wheel.
    PALETTE = [
        QColor(66, 133, 244),   # blue
        QColor(142, 68, 173),   # violet
        QColor(216, 27, 96),    # magenta/pink
        QColor(251, 140, 0),    # orange
        QColor(229, 57, 53),    # red
    ]

    def __init__(self):
        super().__init__()

        self.time_step = 0.0

        self.pin_buffer = ""
        self.master_pin = "1234"

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint |
            Qt.WindowType.WindowStaysOnTopHint |
            Qt.WindowType.Tool
        )

        self.greeting_label = QLabel("Loading face recognition\u2026")
        self.greeting_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.greeting_label.setStyleSheet("""
            color: rgba(255, 255, 255, 1.0); 
            font-size: 84px; 
            font-weight: 200; 
            font-family: 'Segoe UI', 'SF Pro Display', sans-serif;
            letter-spacing: 2px;
            padding-right: 200px; 
        """)

        layout = QVBoxLayout()
        layout.addWidget(self.greeting_label)
        self.setLayout(layout)

        self.anim_timer = QTimer(self)
        self.anim_timer.timeout.connect(self.animate_gradient)
        self.anim_timer.start(30)
        self.showFullScreen()

        self.final_name = ""
        self.typewriter_index = 0
        self.typewriter_timer = QTimer(self)
        self.typewriter_timer.timeout.connect(self.type_next_character)

        # Build/load known-face embeddings ONCE, up front.
        known_embeddings = build_known_embeddings()

        self.vision_thread = VisionThread(known_embeddings)
        self.vision_thread.auth_success.connect(self.start_typewriter_effect)
        self.vision_thread.model_ready.connect(self.on_model_ready)
        self.vision_thread.start()

    def on_model_ready(self):
        self.greeting_label.setText("Hello, ")

    def keyPressEvent(self, event):
        """Hidden PIN logic bypassing UI inputs."""
        if event.key() == Qt.Key.Key_Return or event.key() == Qt.Key.Key_Enter:
            if self.pin_buffer == self.master_pin:
                self.vision_thread.stop()  # safe shutdown, not terminate()
                self.start_typewriter_effect("User")
            else:
                print("Incorrect PIN")
            self.pin_buffer = ""

        elif event.key() == Qt.Key.Key_Escape:
            sys.exit(0)

        elif event.text().isdigit():
            self.pin_buffer += event.text()

    def animate_gradient(self):
        self.time_step += 0.012
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        width = self.width()
        height = self.height()

        # Dark base so the blobs read as glowing light rather than washed
        # out flat color.
        painter.fillRect(self.rect(), QColor(6, 6, 10))

        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Plus)

        n = len(self.PALETTE)
        blob_count = 5
        diag = math.hypot(width, height)

        for i in range(blob_count):
            phase = i * (2 * math.pi / blob_count)

            # Each blob orbits with its own frequency/radius so paths never
            # repeat in sync -- this is what reads as "flowing" instead of
            # a spinning wheel.
            cx = width * 0.5 + math.cos(self.time_step * (0.6 + 0.15 * i) + phase) * width * 0.38
            cy = height * 0.5 + math.sin(self.time_step * (0.45 + 0.2 * i) + phase * 1.3) * height * 0.38

            radius = diag * (0.28 + 0.06 * math.sin(self.time_step * 0.8 + phase))

            # Slide smoothly through the palette over time instead of a
            # fixed color per blob, so hues bleed into each other.
            color_pos = (self.time_step * 0.06 + i / blob_count) % 1.0
            idx = color_pos * n
            c1 = self.PALETTE[int(idx) % n]
            c2 = self.PALETTE[(int(idx) + 1) % n]
            t = idx - int(idx)
            color = QColor(
                int(c1.red() + (c2.red() - c1.red()) * t),
                int(c1.green() + (c2.green() - c1.green()) * t),
                int(c1.blue() + (c2.blue() - c1.blue()) * t),
            )

            gradient = QRadialGradient(cx, cy, radius)
            glow = QColor(color)
            glow.setAlpha(200)
            fade = QColor(color)
            fade.setAlpha(0)
            gradient.setColorAt(0.0, glow)
            gradient.setColorAt(1.0, fade)

            painter.setBrush(gradient)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawEllipse(int(cx - radius), int(cy - radius), int(radius * 2), int(radius * 2))

        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)

        # Subtle dark vignette on top so text stays readable against the glow.
        vignette = QRadialGradient(width / 2, height / 2, diag * 0.6)
        vignette.setColorAt(0.0, QColor(0, 0, 0, 0))
        vignette.setColorAt(1.0, QColor(0, 0, 0, 130))
        painter.setBrush(vignette)
        painter.drawRect(self.rect())

        painter.end()

    def start_typewriter_effect(self, name):
        self.final_name = name
        self.typewriter_index = 0
        self.greeting_label.setStyleSheet("""
            color: rgba(255, 255, 255, 1.0); font-size: 84px; font-weight: 200; 
            font-family: 'Segoe UI', 'SF Pro Display', sans-serif;
            letter-spacing: 2px; padding-right: 0px; 
        """)
        self.typewriter_timer.start(120)

    def type_next_character(self):
        if self.typewriter_index <= len(self.final_name):
            self.greeting_label.setText(f"Hello, {self.final_name[:self.typewriter_index]}")
            self.typewriter_index += 1
        else:
            self.typewriter_timer.stop()
            QTimer.singleShot(1000, self.launch_assistant_interface)

    def launch_assistant_interface(self):
        """Handoff target: Closes the splash login panel and initializes the assistant framework."""
        self.close()
        print("\n[SYSTEM] Authentication successful. Initializing Assistant Core Engine...")

        from assistant import AssistantDashboard
        # Pass self.final_name into the dashboard so it knows who it is talking to
        self.assistant_window = AssistantDashboard(self.final_name)
        self.assistant_window.show()


if __name__ == '__main__':
    app = QApplication(sys.argv)
    app.setOverrideCursor(Qt.CursorShape.BlankCursor)
    window = FastLockScreen()
    sys.exit(app.exec())