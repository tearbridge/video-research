"""Retire a verified download only. No scans of past runs or user media."""

import json
import os
import re
import stat
import tempfile
from pathlib import Path

from collect import HOME, exe, run, save

VIDEO = {".mp4", ".mkv", ".webm", ".mov", ".flv", ".m4v"}


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def identity(folder, path):
    if path.resolve(strict=True) != path or not path.is_relative_to(folder / "video"):
        raise ValueError("下载路径不匹配")
    s = path.lstat()
    if not stat.S_ISREG(s.st_mode) or s.st_nlink != 1 or not s.st_size:
        raise ValueError("下载文件类型或链接数异常")
    return [s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns]


def capture(folder, movie, status):
    if status.get("video") not in ("public", "bili-dl") or movie.suffix.lower() not in VIDEO:
        return None
    try:
        return dict(
            folder=str(folder), file=str(movie.relative_to(folder)), identity=identity(folder, movie)
        )
    except (OSError, ValueError):
        return None


def record(folder, state, **extra):
    fd, tmp = tempfile.mkstemp(dir=folder)
    os.close(fd)
    save(Path(tmp), dict(state=state, **extra))
    os.replace(tmp, folder / "storage.json")
    print("storage", state, extra, flush=True)


def check(folder, receipt):
    def artifact(name):
        p = folder / name
        if p.resolve(strict=True) != p or not p.is_file() or not p.stat().st_size:
            raise ValueError("归档缺失或文件被替换")
        return p

    if receipt["notes"] and not artifact("research.md").read_text(encoding="utf-8").strip():
        raise ValueError("研究笔记为空")
    if not artifact("evidence.md").read_text(encoding="utf-8").strip():
        raise ValueError("证据索引为空")
    manifest = read(artifact("manifest.json"))
    if (
        manifest != receipt["manifest"]
        or not manifest["sampling"]
        or read(artifact("coverage.json")) != manifest["coverage"]
        or len(read(artifact("threads.json"))) != manifest["comments"]
        or not read(artifact("info.json"))
    ):
        raise ValueError("归档校验失败")
    if manifest["cues"]:
        if (
            len(read(artifact("cues.json"))) != manifest["cues"]
            or not artifact("transcript.txt").read_text(encoding="utf-8").strip()
        ):
            raise ValueError("转写校验失败")
    for i, item in enumerate(manifest["sampling"], 1):
        if item["file"] != f"frames/{i:03}.jpg":
            raise ValueError("抽帧索引不匹配")
        artifact(item["file"])
    # Decode both the numbered sequence and the contact sheet independently of the video.
    rc, _ = run(
        [
            exe("ffmpeg"),
            "-nostdin",
            "-v",
            "error",
            "-xerror",
            "-f",
            "image2",
            "-protocol_whitelist",
            "file",
            "-start_number",
            "1",
            "-i",
            str(folder / "frames" / "%03d.jpg"),
            "-f",
            "image2",
            "-protocol_whitelist",
            "file",
            "-i",
            str(artifact("overview.jpg")),
            "-map",
            "0:v",
            "-map",
            "1:v",
            "-f",
            "null",
            "-",
        ]
    )
    if rc:
        raise ValueError("截图解码失败")


def retire(folder, receipt):
    if receipt["folder"] != str(folder):
        raise ValueError("档案不匹配")
    path = folder / receipt["file"]
    if path.suffix.lower() not in VIDEO or not path.is_relative_to(folder / "video"):
        raise ValueError("待清理文件超出范围")
    check(folder, receipt)
    if identity(folder, path) != receipt["identity"]:
        raise ValueError("原片已变化，保留文件")
    path.unlink()
    record(folder, "cleaned", bytes_reclaimed=receipt["identity"][2])


def ticket(folder):
    if not re.fullmatch(r"[0-9]{8}T[0-9]{6}Z-[a-z0-9_]{8}", folder.name):
        raise ValueError("无效档案名")
    return HOME / "pending" / (folder.name + ".json")


def finish(folder):
    folder = folder.expanduser().resolve(strict=True)
    proof = ticket(folder)
    if not proof.is_file():
        if read(folder / "storage.json")["state"] == "cleaned":
            print("storage already cleaned")
            return 0
        raise ValueError("没有本机待清理记录，保留文件")
    receipt = read(proof)
    if not receipt["notes"]:
        raise ValueError("非延迟清理任务")
    retire(folder, receipt)
    proof.unlink()
    return 0


def complete(folder, receipt, opt, failed):
    if opt.keep_video or failed:
        record(folder, "kept" if opt.keep_video else "incomplete")
        return 0
    if not receipt:
        record(folder, "unverified")
        return 1
    receipt.update(notes=opt.defer_cleanup, manifest=read(folder / "manifest.json"))
    if opt.defer_cleanup:
        proof = ticket(folder)
        proof.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with proof.open("x", encoding="utf-8") as fh:
            json.dump(receipt, fh)
        record(folder, "pending")
    else:
        retire(folder, receipt)
    return 0
