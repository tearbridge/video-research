"""Produce a fresh, evidence-only research folder. Human/agent notes stay separate."""

import argparse
import json
import os
import re
import shutil
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

import storage
from collect import (
    BIN,
    HOME,
    exe,
    fetch,
    fetch_comments,
    normalize,
    public_info,
    run,
    save,
)
from discussion import combine, load_tree
from evidence import index, report
from footage import overview, probe, speech, stamp, subtitles


def doctor():
    results = {}
    for name, flags in [
        ("ffmpeg", ["-version"]),
        ("ffprobe", ["-version"]),
        ("yt-dlp", ["--version"]),
        ("bili-dl", ["--version"]),
    ]:
        rc, body = run([exe(name), *flags], 15)
        results[name] = body.splitlines()[0][:70] if rc == 0 and body else "missing"
    results["offline_asr"] = any((HOME / "models").glob("**/model.bin"))
    python = BIN / ("python.exe" if os.name == "nt" else "python")
    results["playwright"] = (
        run(
            [
                str(python) if python.is_file() else sys.executable,
                "-B",
                "-c",
                "import playwright.sync_api",
            ]
        )[0]
        == 0
    )
    results["chrome"] = bool(exe("google-chrome") or exe("chrome"))
    print(json.dumps(results, ensure_ascii=False))
    return int("missing" in results.values())


def read(f):
    return json.loads(f.read_text(encoding="utf-8-sig"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", nargs="?", help="Bilibili UGC URL, BV/AV or local video file")
    policy = parser.add_mutually_exclusive_group()
    policy.add_argument("--keep-video", action="store_true", help="keep this download permanently")
    policy.add_argument("--defer-cleanup", action="store_true", help="review frames before --finish")
    policy.add_argument("--finish", type=Path, help="verify a deferred archive and remove its download")
    parser.add_argument("--doctor", action="store_true")
    parser.add_argument("--out", type=Path, default=HOME / "library")
    parser.add_argument("--info", type=Path, help="saved bili-dl info JSON for local source")
    parser.add_argument(
        "--comments", action="append", type=Path, help="bili-dl or Chrome v1 JSON, repeat to merge"
    )
    parser.add_argument(
        "--reuse", type=Path, help="refresh comments in a new archive, reuse frames/transcript"
    )
    parser.add_argument("--comment-source", choices=["auto", "browser", "public", "cli"], default="auto")
    parser.add_argument(
        "--all-comments", action="store_true", help="remove item limits in authenticated bili-dl mode"
    )
    parser.add_argument(
        "--require-counts", action="store_true", help="return 3 for unconfirmed comment coverage"
    )
    parser.add_argument(
        "--pages",
        type=int,
        default=10,
        help="browser page budget, independently for roots and each thread",
    )
    parser.add_argument("--subs", type=Path, help="local SRT or VTT")
    parser.add_argument("--metadata-only", action="store_true")
    parser.add_argument("--no-video", action="store_true", help="skip remote video download")
    parser.add_argument("--no-asr", action="store_true")
    parser.add_argument("--roots", type=int)
    parser.add_argument("--replies", type=int)
    parser.add_argument(
        "--expand", type=int, choices=range(0, 9), default=3, help="max public threads to expand"
    )
    parser.add_argument("--samples", type=int, default=12)
    parser.add_argument("--at", type=float, default=0, help="frame sampling start in seconds")
    parser.add_argument("--span", type=float, help="frame sampling window in seconds")
    opt = parser.parse_args()
    opt.default_budget = opt.roots is None and opt.replies is None
    if opt.roots is None:
        opt.roots = 40
    if opt.replies is None:
        opt.replies = 12
    if not opt.default_budget and opt.all_comments:
        parser.error("choose either --all-comments or explicit sampling limits")
    if opt.finish:
        if opt.source or opt.reuse or len(sys.argv) > 3:
            parser.error("use --finish ARCHIVE alone")
        return storage.finish(opt.finish)
    if opt.doctor:
        return doctor()
    if bool(opt.source) == bool(opt.reuse):
        parser.error("specify a video or --reuse")
    if opt.all_comments and (
        opt.comment_source not in ("auto", "cli")
        or opt.comments
        or not opt.roots
        or not opt.replies
        or opt.metadata_only
    ):
        parser.error("--all-comments requires CLI/auto with roots and replies enabled")
    if opt.reuse and (opt.metadata_only or opt.info or opt.subs):
        parser.error("--reuse reuses the existing media metadata")
    if opt.metadata_only and opt.comments:
        parser.error("--metadata-only does not import comments")
    if not 1 <= opt.pages <= 200:
        parser.error("--pages 1–200")
    if not 1 <= opt.samples <= 64 or not 0 <= opt.roots <= 200 or not 0 <= opt.replies <= 100:
        parser.error("samples 1–64, roots 0–200, replies 0–100")
    if not 0 <= opt.at < 1e7 or (opt.span is not None and not 0 < opt.span <= 1e7):
        parser.error("invalid time window")
    source = Path(opt.source or ".").expanduser()
    try:
        local = bool(opt.source) and source.is_file()
    except OSError:
        local = False
    if not local and not opt.reuse:
        if opt.info:
            parser.error("--info requires local video")
        target, part = normalize(opt.source)
    if local and opt.all_comments:
        parser.error("use --comments with a local file")
    root = opt.out.expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True)
    prefix = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ-")
    folder = Path(tempfile.mkdtemp(prefix=prefix, dir=root))
    print("archive", folder, flush=True)
    status = {}
    movie = None
    receipt = None
    frames = []
    meta = {}
    cues = []
    previous = []
    sources = []
    if opt.reuse:
        old = opt.reuse.expanduser().resolve()
        info = read(old / "info.json")
        prior = read(old / "manifest.json")
        previous = read(old / "threads.json")
        frames, meta = prior.get("sampling", []), prior.get("media", {})
        status = {"reuse": True, "transcript": prior["status"].get("transcript", "not_collected")}
        for frame in frames:
            name = frame["file"]
            if not re.fullmatch(r"frames/[0-9]+[.]jpg", name):
                raise ValueError("非法帧路径")
            (folder / "frames").mkdir(exist_ok=True)
            shutil.copyfile(old / name, folder / name)
        for name in ["overview.jpg", "transcript.txt", "asr.json", "cues.json"]:
            if (old / name).is_file():
                shutil.copyfile(old / name, folder / name)
        for name in ["cues.json", "asr.json"]:
            if (folder / name).is_file():
                cues = read(folder / name)
                break
        if not cues and (folder / "transcript.txt").exists():
            for line in (folder / "transcript.txt").read_text(encoding="utf-8").splitlines():
                m = re.match(r"^\[([0-9:.]+) – ([0-9:.]+)\] (.*)", line)
                if m:

                    def secs(tc):
                        h, mm, ss = tc.split(":")
                        return int(h) * 3600 + int(mm) * 60 + float(ss)

                    cues.append(dict(start=secs(m[1]), end=secs(m[2]), text=m[3]))
        if not opt.comments and opt.roots:
            vid = info.get("bvid")
            if not vid:
                raise ValueError("本地档案无 BV 号，请用 --comments 导入")
            target, _ = normalize(vid)
            info["url"] = target.split("?")[0] + "?p=" + str(int(info.get("part", 1)))
            try:
                data = public_info(target)
                if data["bvid"] != vid:
                    raise ValueError("视频不同")
                info["stats"] = data["stats"]
                status["count_source"] = "refreshed"
            except (OSError, KeyError, ValueError):
                status["count_source"] = "previous_or_unknown"
            fetch_comments(info, folder, opt, status)
        elif opt.comments:
            status["count_source"] = "archived"
    elif local:
        movie = source.resolve()
        info = read(opt.info) if opt.info else {}
        info.setdefault("title", movie.stem)
        info.setdefault("url", movie.name)
    else:
        info = fetch(target, part, folder, opt, status)
        videos = [
            f for f in (folder / "video").rglob("*") if f.suffix.lower() in storage.VIDEO and f.is_file()
        ]
        if len(videos) == 1:
            movie = videos[0]
            receipt = storage.capture(folder, movie, status)
        elif videos:
            status["missing_single_video"] = True
        if not (opt.no_video or opt.metadata_only) and not movie:
            status["missing_video"] = True
    if opt.comments:
        status["comments"] = "import"
        for path in opt.comments:
            tree = load_tree(path, info)
            video = tree.get("video") or {}
            for k in ("bvid", "aid"):
                if video.get(k) and not info.get(k):
                    info[k] = video[k]
            sources.append(("provided", tree))
    for path in sorted((folder / "comments").glob("*.json")):
        tag = {"browser": "browser", "preview": "public", "empty": "platform_zero"}.get(
            path.stem, "bili-dl"
        )
        sources.append((tag, load_tree(path, info)))
    save(folder / "info.json", info)
    requested = bool(opt.comments or (not local and not opt.metadata_only and opt.roots))
    rows, audit = combine(info, sources, previous)
    rows = index(rows)
    if not requested:
        audit["scope"] = "not_requested"
    elif not sources or (not rows and audit["reported"] not in (None, 0)):
        status["missing_comments"] = True
    if audit["scope"] == "counts_match" and status.get("count_source") == "previous_or_unknown":
        audit["scope"] = "sample"
        audit["reasons"].append("count_not_refreshed")
    status["comment_scope"] = audit["scope"]
    save(folder / "coverage.json", audit)
    save(folder / "threads.json", rows)
    srt = opt.subs
    if not srt:
        srt = next((folder / "subtitles").rglob("*.srt"), None)
        if not srt and local and movie.with_suffix(".srt").is_file():
            srt = movie.with_suffix(".srt")
    if srt and not opt.metadata_only:
        cues = subtitles(srt)
        if cues:
            status["transcript"] = "subtitles"
    if movie and not opt.metadata_only:
        meta = probe(movie)
        status["video"] = "local" if local else status.get("video", "available")
        try:
            frames = overview(movie, meta, folder, opt)
            status["frames"] = len(frames)
        except ValueError:
            status["missing_frames"] = True
        if not cues and meta["audio"] and not opt.no_asr:
            result = speech(movie, folder)
            cues = result or []
            status["transcript"] = (
                "local_asr" if cues else ("asr_failed" if result is None else "no_speech_detected")
            )
        if not meta["audio"] and not cues:
            status["transcript"] = "no_audio"
    if not cues:
        status.setdefault("transcript", "not_collected")
    if cues:
        save(folder / "cues.json", cues)
        (folder / "transcript.txt").write_text(
            "".join(f"[{stamp(c['start'])} – {stamp(c['end'])}] {c['text']}\n" for c in cues),
            encoding="utf-8",
        )
    links = report(info, rows, cues, frames, meta, status, folder, audit)
    save(folder / "links.json", links)
    save(
        folder / "manifest.json",
        dict(
            version=3,
            media=meta,
            coverage=audit,
            sampling=frames,
            status=status,
            comments=len(rows),
            author_comments=sum(r["author"] for r in rows),
            links=len(links),
            cues=len(cues),
        ),
    )
    print(
        json.dumps(
            dict(
                status=status,
                reported=audit["reported"],
                unique=audit["unique"],
                roots=audit["roots"],
                replies=audit["replies"],
            ),
            ensure_ascii=False,
        )
    )
    if (opt.require_counts or opt.all_comments) and audit["scope"] != "counts_match":
        result = 3
    else:
        result = int(
            any(k.startswith("missing_") or str(v).startswith("failed_") for k, v in status.items())
            or status.get("metadata") == "unavailable"
            or status["transcript"] == "asr_failed"
        )
    if movie and not local:
        policy_result = storage.complete(folder, receipt, opt, result)
        return result or policy_result
    return result


if __name__ == "__main__":
    if os.name == "posix":
        os.umask(0o077)
    try:
        sys.exit(main())
    except (OSError, ValueError, KeyError) as e:
        print("Research error:", str(e)[:160], file=sys.stderr)
        sys.exit(2)
