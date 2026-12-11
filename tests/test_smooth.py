"""Smooth picture: reels keep the footage's frame rate (24 stays 24), frames a phone dropped get filled, no trim lands
while the camera moves, and zoom-ins are calm by default (brand.json "zoom").
Run: python3 tests/test_smooth.py   (needs ffmpeg; no network)"""
import json, os, subprocess, sys, tempfile
from pathlib import Path

SKILL = Path(__file__).resolve().parents[1] / "skills/jackieg-reel-editor"
sys.path.insert(0, str(SKILL / "scripts"))


def ff(*args): subprocess.run(["ffmpeg", "-v", "error", "-y", *args], check=True)


with tempfile.TemporaryDirectory() as d:
    d = Path(d)
    os.environ["REELS_HOME"] = str(d)
    import reel_env as pe
    from pacing import zoom

    # 1. frame rate: 24 fps footage stays 24, 60 fps becomes 30
    ff("-f", "lavfi", "-i", "testsrc=s=160x284:r=24:d=3", "-pix_fmt", "yuv420p", str(d / "film24.mp4"))
    ff("-f", "lavfi", "-i", "testsrc=s=160x284:r=60:d=3", "-pix_fmt", "yuv420p", str(d / "phone60.mp4"))
    assert pe.video_fps(d / "film24.mp4") == 24, pe.video_fps(d / "film24.mp4")
    assert pe.video_fps(d / "phone60.mp4") == 30

    # 2. dropped frames: a 30 fps clip with every 7th frame missing is found and gets filled; a clean clip doesn't
    ff("-f", "lavfi", "-i", "testsrc=s=160x284:r=30:d=4", "-vf", "select='not(eq(mod(n\\,7)\\,3))'", "-fps_mode", "vfr",
       "-pix_fmt", "yuv420p", str(d / "dropped.mp4"))
    ff("-f", "lavfi", "-i", "testsrc=s=160x284:r=30:d=4", "-pix_fmt", "yuv420p", str(d / "clean.mp4"))
    assert pe.dropped_frames(d / "dropped.mp4") >= 10, pe.dropped_frames(d / "dropped.mp4")
    assert pe.dropped_frames(d / "clean.mp4") == 0
    assert pe.fps_filter(d / "dropped.mp4", 30, {}).startswith("minterpolate")
    assert pe.fps_filter(d / "dropped.mp4", 30, {"smooth": False}) == "fps=30"
    assert pe.fps_filter(d / "clean.mp4", 30, {}) == "fps=30"

    # 2b. uneven timing, nothing missing (phones stamp some frames early/late): re-timed, not re-gridded
    ff("-f", "lavfi", "-i", "testsrc=s=160x284:r=30:d=4", "-vf", "settb=1/30000,setpts='N*1000+if(eq(mod(N,9),4),360,0)'",   # every 9th frame 12 ms late
       "-fps_mode", "passthrough", "-enc_time_base", "1/30000", "-video_track_timescale", "30000", "-pix_fmt", "yuv420p", str(d / "uneven.mp4"))
    t = pe.frame_timing(d / "uneven.mp4")
    assert t["dropped"] == 0 and t["uneven"] > 2, t
    assert pe.fps_filter(d / "uneven.mp4", 30, {}).startswith("setpts=N/("), pe.fps_filter(d / "uneven.mp4", 30, {})

    # 3. movement: still for 3 s, then a fast pan (the test pattern sliding across) -> moving only during the pan
    ff("-f", "lavfi", "-i", "testsrc=s=640x284:r=30:d=6", "-vf",
       "crop=160:284:'if(lt(t,3),0,min(480,(t-3)*400))':0", "-pix_fmt", "yuv420p", str(d / "pan.mp4"))
    prof = pe.motion(d / "pan.mp4")
    assert not pe.is_moving(prof, 1.5), pe.moving_at(prof, 1.5)
    assert pe.is_moving(prof, 3.6), pe.moving_at(prof, 3.6)

    # 4. zoom presets: subtle by default (small, slow), punchy is the old snap, off = no auto punch-ins
    assert zoom({})["scale"] < 1.05 and zoom({})["duration"] >= 0.5
    assert zoom({"zoom": "punchy"})["scale"] == 1.07 and zoom({"zoom": "off"}) is None

    # 5. auto_edit spaces subtle punch-ins at least ~4.5 s apart and adds none when zoom is off
    reel = d / "reel"; reel.mkdir()
    words = [{"text": f"word{i}" + ("." if i % 4 == 3 else ""), "start": i * 0.5, "end": i * 0.5 + 0.4} for i in range(40)]
    (reel / "master_transcript.json").write_text(json.dumps(words))
    for z, check in (({}, lambda p: all(b - a >= 4.4 for a, b in zip(p, p[1:])) and len(p) >= 2),
                     ({"zoom": "off"}, lambda p: p == [])):
        (d / "brand.json").write_text(json.dumps(z))
        subprocess.run([sys.executable, str(SKILL / "scripts/auto_edit.py"), str(reel)], check=True, capture_output=True,
                       env={**os.environ, "REELS_HOME": str(d)})
        p = json.load(open(reel / "edit.json"))["punch"]
        assert check(p), (z, p)

print("ok: frame rate kept, dropped frames filled, no cuts mid-movement, calm zoom-ins")
