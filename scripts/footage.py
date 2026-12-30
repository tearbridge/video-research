"""Probe, sample and index local footage with FFmpeg."""

import json
import math
import re
import sys
from fractions import Fraction
from pathlib import Path

from collect import BIN, HOME, exe, run


def stamp(seconds):
    ms = round(seconds * 1000)
    return f"{ms // 3600000:02}:{ms // 60000 % 60:02}:{ms // 1000 % 60:02}.{ms % 1000:03}"


def subtitles(file):
    raw = file.read_text(encoding="utf-8-sig", errors="replace")
    rows = []

    def seconds(h, m, s, ms):
        return int(h or 0) * 3600 + int(m) * 60 + int(s) + int(ms) * 0.001

    tc = r"(?:(\d+):)?(\d\d):(\d\d)[.,](\d{3})"
    for block in re.split(r"\n[ \t]*\n", raw):
        m = re.search(tc + r"\s*-->\s*" + tc + r"[^\n]*\n([\s\S]+)", block)
        if m:
            rows.append(
                dict(
                    start=seconds(*m.groups()[:4]),
                    end=seconds(*m.groups()[4:8]),
                    text=re.sub("<[^>]+>", "", m[9]).strip().replace("\n", " "),
                )
            )
    return rows


def probe(movie):
    rc, body = run(
        [
            exe("ffprobe"),
            "-v",
            "error",
            "-protocol_whitelist",
            "file,pipe",
            "-show_entries",
            "stream=codec_type,codec_name,width,height,avg_frame_rate,duration:stream_disposition=attached_pic:format=duration",
            "-of",
            "json",
            str(movie),
        ]
    )
    if rc:
        raise ValueError("ffprobe 读取失败")
    meta = json.loads(body)
    streams = meta["streams"]
    video = next(
        (
            s
            for s in streams
            if s.get("codec_type") == "video" and not s.get("disposition", {}).get("attached_pic")
        ),
        None,
    )
    if not video:
        raise ValueError("无有效画面")
    duration = float(meta.get("format", {}).get("duration") or video.get("duration") or 0)
    if not math.isfinite(duration) or duration <= 0:
        raise ValueError("时长不可用")
    try:
        fps = round(float(Fraction(video["avg_frame_rate"])), 4)
    except (KeyError, ValueError, ZeroDivisionError):
        fps = 0
    return dict(
        width=video["width"],
        height=video["height"],
        fps=fps,
        duration=duration,
        audio=any(s.get("codec_type") == "audio" for s in streams),
    )


def overview(movie, meta, folder, opt):
    d = folder / "frames"
    d.mkdir()
    duration = meta["duration"]
    start = opt.at
    end = min(duration, start + opt.span) if opt.span else duration
    if end <= start:
        raise ValueError("采样起点超过时长")
    count = min(opt.samples, max(1, int((end - start) * (meta["fps"] or 24))))
    ff = [exe("ffmpeg"), "-nostdin", "-v", "error", "-threads", "2", "-filter_threads", "2"]
    rows = []
    for i in range(count):
        t = start + (end - start) * (i + 0.5) / count
        name = f"{len(rows) + 1:03d}.jpg"
        rc, _ = run(
            ff
            + [
                "-ss",
                f"{t:.6f}",
                "-protocol_whitelist",
                "file,pipe",
                "-i",
                str(movie),
                "-map",
                "0:V:0",
                "-frames:v",
                "1",
                "-q:v",
                "2",
                str(d / name),
            ]
        )
        if rc == 0 and (d / name).is_file():
            rows.append({"t": round(t, 4), "file": "frames/" + name})
    if len(rows) != count:
        raise ValueError("抽帧不完整")
    cols = min(4, len(rows))
    height = math.ceil(len(rows) / cols)
    vf = f"scale=440:248:force_original_aspect_ratio=decrease,pad=440:248:(ow-iw)/2:(oh-ih)/2,setsar=1,tile={cols}x{height}:padding=3:margin=3"
    rc, _ = run(
        ff
        + [
            "-start_number",
            "1",
            "-i",
            str(d / "%03d.jpg"),
            "-vf",
            vf,
            "-frames:v",
            "1",
            "-q:v",
            "2",
            str(folder / "overview.jpg"),
        ]
    )
    if rc or not (folder / "overview.jpg").is_file():
        raise ValueError("概览图生成失败")
    return rows


def speech(movie, folder):
    py = BIN / ("python.exe" if sys.platform == "win32" else "python")
    out = folder / "asr.json"
    rc, _ = run(
        [
            str(py) if py.is_file() else sys.executable,
            str(Path(__file__).with_name("transcribe.py")),
            str(HOME / "models"),
            str(movie),
            str(out),
        ],
        7200,
    )
    if rc or not out.is_file():
        return None
    return json.loads(out.read_text(encoding="utf-8"))
