"""Shared setup for every JackieG Reel Editor script. Import it first: `import reel_env` (scripts/ is on sys.path when a script runs).

- PATH: Claude Desktop's Code tab doesn't load ~/.zprofile, so Homebrew's ffmpeg, ffprobe and whisper-cli aren't found by name.
  Put the usual install folders in front, for this process and everything it starts.
- Telemetry and self-updates of HyperFrames: off.
- HyperFrames: only the pinned copy in this skill (package.json + package-lock.json), never `npx -y`.
- Language: one place that decides es / en for a reel folder, so transcription, filler detection, review and QA agree."""
import json, os, sys
from pathlib import Path

SKILL = Path(__file__).resolve().parent.parent
HOME = Path(os.environ.get("REELS_HOME", "~/reels")).expanduser()

_extra = ["/opt/homebrew/bin", "/usr/local/bin", str(Path("~/.local/bin").expanduser())]
os.environ["PATH"] = os.pathsep.join(_extra + [p for p in os.environ.get("PATH", "").split(os.pathsep) if p and p not in _extra])
for k in ("HYPERFRAMES_NO_TELEMETRY", "DO_NOT_TRACK", "HYPERFRAMES_NO_UPDATE_CHECK", "HYPERFRAMES_NO_AUTO_INSTALL"):
    os.environ[k] = "1"

HF_BIN = SKILL / "node_modules" / ".bin" / "hyperframes"
LANGS = ("es", "en")
DEFAULT_MODEL = "large-v3"   # caption test, Nov 2026: best Spanish/Spanglish accuracy; small.en turned Spanish into invented English


def hyperframes():
    """Path to the pinned HyperFrames, or stop with a fix the person can follow."""
    if not HF_BIN.exists():
        sys.exit("JG-HF: HyperFrames no está instalado en el editor. / HyperFrames isn't installed. "
                 f"Fix: cd \"{SKILL}\" && npm ci --ignore-scripts")
    return str(HF_BIN)


def brand():
    f = HOME / "brand.json"
    return json.load(open(f)) if f.exists() else {}


def whisper_model(b=None):
    return (b if b is not None else brand()).get("whisper_model", DEFAULT_MODEL)


def reel_language(folder, b=None):
    """The reel's spoken language: brand.json "language" if fixed to es/en, else what transcribe.py detected
    for this folder (language.json), else None (not known yet: let Whisper detect it)."""
    b = b if b is not None else brand()
    if b.get("language") in LANGS:
        return b["language"]
    f = Path(folder) / "language.json"
    if f.exists():
        lang = json.load(open(f)).get("language")
        if lang in LANGS:
            return lang
    return None


def save_language(folder, lang, source, model):
    json.dump({"language": lang, "source": source, "model": model}, open(Path(folder) / "language.json", "w"))


def ui_lang():
    """The language the person picked at install (es / en), for the review page and messages.
    REEL_LANG overrides; default Spanish."""
    v = os.environ.get("REEL_LANG")
    if not v:
        f = Path("~/.config/jackieg-reel-editor/lang").expanduser()
        v = f.read_text().strip() if f.exists() else ""
    return v if v in ("es", "en") else "es"


# ---- smooth motion: frame rate, dropped frames, camera movement -----------------------------------------------------
# A reel output at a different frame rate from its footage repeats frames (24 fps footage at 30 fps freezes every 5th
# frame), and phones drop frames while recording (a 67 ms gap in a 33 ms stream). Both read as jitter on a phone.

def _probe_video(src, entries):
    import subprocess
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", entries, "-of", "json", str(src)],
                       capture_output=True, text=True, check=True)
    return json.loads(r.stdout)


def video_fps(src):
    """Whole-number output frame rate that matches the footage: 24 and 25 fps footage stays 24/25 (23.976 -> 24: one
    repeated frame every 42 s, unseen), everything else (30, 29.97, 60, 120, phones' variable rate) becomes 30."""
    s = _probe_video(src, "stream=avg_frame_rate")["streams"][0]["avg_frame_rate"]
    n, _, d = s.partition("/")
    f = float(n) / float(d or 1) if float(d or 1) else 30.0
    return 24 if 23 < f < 24.5 else 25 if 24.5 <= f < 26 else 30


def dropped_frames(src):
    """How many frames the camera dropped while recording: gaps of 1.6x+ the usual frame interval."""
    return frame_timing(src)["dropped"]


def frame_timing(src):
    """How evenly the camera recorded: {"frames", "rate" (real frames per second), "dropped" (gaps of 1.6x+ the usual
    interval), "uneven" (frames stamped early/late, 25%+ off the usual interval, but none missing)}. Phones do both."""
    pts = sorted(float(p["pts_time"]) for p in _probe_video(src, "packet=pts_time")["packets"] if p.get("pts_time") not in (None, "N/A"))
    if len(pts) < 3: return {"frames": len(pts), "rate": 30.0, "dropped": 0, "uneven": 0}
    gaps = [b - a for a, b in zip(pts, pts[1:])]
    usual = sorted(gaps)[len(gaps) // 2] or 1 / 30
    dropped = sum(1 for g in gaps if g > 1.6 * usual)
    uneven = sum(1 for g in gaps if g <= 1.6 * usual and not 0.75 * usual <= g <= 1.25 * usual)
    return {"frames": len(pts), "rate": len(pts) / (pts[-1] - pts[0] + usual), "dropped": dropped, "uneven": uneven}


def fps_filter(src, fps, b=None):
    """ffmpeg filter that brings `src` to a steady `fps` without skipped or doubled frames:
    - dropped frames (gaps): filled by motion interpolation (slow: ~7x real time at 1080p, so only when frames are missing)
    - uneven timing, nothing missing: frames re-timed one after another at the clip's real rate, then to `fps`
      (re-gridding uneven stamps skips one frame and doubles the next: the jitter in a pan)
    - even: plain fps. brand.json "smooth": false always uses plain fps."""
    b = b if b is not None else brand()
    if not b.get("smooth", True): return f"fps={fps}"
    t = frame_timing(src)
    if t["dropped"] > 3:
        return f"minterpolate=fps={fps}:mi_mode=mci:mc_mode=aobmc:me_mode=bidir:vsbmc=1"
    if t["uneven"] > 2:
        return f"setpts=N/({t['rate']:.4f}*TB),fps={fps}"
    return f"fps={fps}"


def reel_fps(folder):
    """The frame rate cut.py chose for this reel (fps.json), so the render matches the master; 30 when unknown."""
    f = Path(folder) / "fps.json"
    return int(json.load(open(f)).get("fps", 30)) if f.exists() else 30


def motion(src, rate=10):
    """Camera movement over time: mean pixel change between frames sampled `rate` times a second (small greyscale).
    Returns [(t, change)]. A still talking head is ~1-4, a walk or pan 8-20."""
    import subprocess
    W, H = 64, 114
    p = subprocess.Popen(["ffmpeg", "-v", "error", "-i", str(src), "-an", "-vf", f"fps={rate},scale={W}:{H},format=gray",
                          "-f", "rawvideo", "-"], stdout=subprocess.PIPE)
    out, prev, k = [], None, 0
    while True:
        d = p.stdout.read(W * H)
        if len(d) < W * H: break
        if prev is not None: out.append(((k + 0.5) / rate, sum(abs(x - y) for x, y in zip(d, prev)) / (W * H)))
        prev, k = d, k + 1
    p.wait()
    return out


def moving_at(prof, t, window=0.3):
    """Mean camera movement in [t - window, t + window] from a motion() profile."""
    v = [m for tt, m in prof if abs(tt - t) <= window]
    return sum(v) / len(v) if v else 0.0


def is_moving(prof, t, window=0.3):
    """True when the camera is panning or walking around time t: a cut there makes the picture jump."""
    vals = sorted(m for _, m in prof) or [0]
    steady = vals[len(vals) // 2]
    return moving_at(prof, t, window) > max(2.5 * steady, 7.0)
