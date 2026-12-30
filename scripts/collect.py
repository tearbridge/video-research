"""One standard Bilibili UGC video at a time. No imports of browser state."""

import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.parse as url
import urllib.request as http
from pathlib import Path

HOME = (
    Path(os.environ.get("VIDEO_RESEARCH_HOME", Path.home() / ".local/share/video-research"))
    .expanduser()
    .resolve()
)
BIN = HOME / "venv" / ("Scripts" if os.name == "nt" else "bin")
BV = re.compile(r"BV[A-Za-z0-9]{10}", re.I)


def exe(name):
    candidate = BIN / (name + ".exe" if os.name == "nt" else name)
    return str(candidate) if candidate.is_file() else shutil.which(name)


def bili_args():
    return [exe("bili-dl"), "--session-dir", str(HOME / "bilibili-session"), "--json"]


def save(path, data):
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def run(args, timeout=90):
    if not args[0]:
        return 127, ""
    try:
        proc = subprocess.run(
            args,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            stdin=subprocess.DEVNULL,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
        )
        return proc.returncode, proc.stdout
    except (OSError, subprocess.TimeoutExpired):
        return 124, ""


def normalize(source):
    if BV.fullmatch(source) or re.fullmatch("av[0-9]+", source, re.I):
        source = "https://www.bilibili.com/video/" + source
    for _ in range(4):
        parts = url.urlsplit(source)
        if parts.scheme not in ("http", "https") or parts.username or parts.password or parts.port:
            break
        if parts.hostname in ("b23.tv", "www.b23.tv") and re.fullmatch("/[a-zA-Z0-9]+/?", parts.path):

            class StopRedirect(http.HTTPRedirectHandler):
                def redirect_request(self, *args, **kwargs):
                    return None

            try:
                with http.build_opener(StopRedirect()).open("https://b23.tv" + parts.path, timeout=10):
                    break
            except http.HTTPError as err:
                if err.code not in (301, 302, 303, 307, 308):
                    raise
                source = err.headers.get("Location", "")
            continue
        if parts.hostname in ("bilibili.com", "www.bilibili.com", "m.bilibili.com"):
            match = re.fullmatch("/video/(BV[A-Za-z0-9]{10}|av[0-9]+)/?", parts.path, re.I)
            if match:
                part = int(url.parse_qs(parts.query).get("p", ["1"])[0])
                if part < 1:
                    break
                vid = match[1]
                return "https://www.bilibili.com/video/" + vid + "?p=" + str(part), part
        break
    raise ValueError("需要单个普通投稿的 BV 号、AV 号或 B 站视频链接。")


def public(path, query):
    req = http.Request(
        "https://api.bilibili.com/" + path + "?" + url.urlencode(query),
        headers={"User-Agent": "VideoResearch/0.3.0", "Referer": "https://www.bilibili.com/"},
    )
    with http.urlopen(req, timeout=12) as res:
        data = json.load(res)
    if data.get("code") != 0 or not isinstance(data.get("data"), dict):
        raise ValueError("公开接口未返回数据")
    return data["data"]


def public_info(target):
    vid = url.urlsplit(target).path.split("/")[-1]
    query = {"bvid": vid} if BV.fullmatch(vid) else {"aid": vid[2:]}
    row = public("x/web-interface/view", query)
    owner = row.get("owner", {})
    return dict(
        bvid=row["bvid"],
        aid=row["aid"],
        title=row["title"],
        description=row.get("desc", ""),
        owner={"name": owner.get("name", ""), "mid": owner.get("mid")},
        stats={"reply": (row.get("stat") or {}).get("reply")},
        pages=row.get("pages", []),
    )


def public_threads(info, count, replies, expand):
    """One page of public comments plus reply previews. Never claim full coverage."""
    data = public("x/v2/reply", dict(type=1, oid=info["aid"], pn=1, ps=min(count, 20), sort=2))
    if not isinstance(data.get("replies"), list):
        raise ValueError("评论不可用")

    def lean(row):
        return {
            "rpid_str": str(row.get("rpid_str") or row.get("rpid", "")),
            "parent_str": str(row.get("parent_str") or row.get("parent", 0)),
            "member": {"mid": str(row.get("mid") or (row.get("member") or {}).get("mid", ""))},
            "content": {"message": (row.get("content") or {}).get("message", "")},
            "like": row.get("like", 0),
            "rcount": row.get("rcount"),
        }

    result, seen = [], set()
    pinned = data.get("top_replies") or []
    for row in pinned + data["replies"]:
        c = lean(row)
        if not c["rpid_str"] or c["rpid_str"] in seen:
            continue
        seen.add(c["rpid_str"])
        c["pinned"] = row in pinned
        c["replies"] = [lean(r) for r in (row.get("replies") or [])[:replies]]
        result.append(c)
        if len(result) >= count:
            break
    # Expand a bounded number of public threads, prioritizing production questions.
    from evidence import topics

    candidates = [c for c in result if c["replies"] and len(c["replies"]) < replies]
    candidates.sort(
        key=lambda c: (c["pinned"], bool(topics(c["content"]["message"])), c["like"]), reverse=True
    )
    expanded = 0
    for c in candidates[:expand]:
        try:
            time.sleep(1)
            page = public(
                "x/v2/reply/reply",
                dict(type=1, oid=info["aid"], root=c["rpid_str"], pn=1, ps=min(replies, 20)),
            )
            if not isinstance(page.get("replies"), list):
                break
            known = {r["rpid_str"] for r in c["replies"]}
            for reply in page["replies"]:
                if len(c["replies"]) >= replies:
                    break
                item = lean(reply)
                if item["rpid_str"] and item["rpid_str"] not in known:
                    c["replies"].append(item)
                    known.add(item["rpid_str"])
            expanded += 1
        except (OSError, ValueError, KeyError):
            break
    return {
        "video": {"aid": info["aid"], "bvid": info.get("bvid")},
        "comments": result,
        "result": {"complete": False, "stopped_reason": "public_sample", "expanded": expanded},
    }


def fetch(target, part, folder, opt, status):
    code, payload = run([*bili_args(), "info", target])
    info = {}
    if code == 0:
        info = json.loads(payload)
        status["metadata"] = "bili-dl"
    else:
        status["bili-dl"] = "login_required" if code == 3 else "unavailable_" + str(code)
        try:
            info = public_info(target)
            status["metadata"] = "public"
        except (OSError, ValueError, KeyError):
            status["metadata"] = "unavailable"
    info.update(url=target, part=part)
    save(folder / "info.json", info)
    if info.get("pages") and part > len(info["pages"]):
        raise ValueError("该分 P 不存在")
    if opt.metadata_only:
        return info
    if code == 0:
        for label, flags in [("video", ["--video", "--quality", "best"]), ("subtitles", ["--subtitle"])]:
            if label == "video" and opt.no_video:
                continue
            dest = folder / label
            dest.mkdir()
            rc, _ = run(
                [
                    *bili_args(),
                    "download",
                    target,
                    "--parts",
                    str(part),
                    "--output-dir",
                    str(dest),
                    "--template",
                    "{bvid}",
                    *flags,
                ],
                3600 if label == "video" else 120,
            )
            status[label] = "bili-dl" if rc == 0 else "failed_" + str(rc)
    else:
        # Public streams only. Do not load personal yt-dlp configs or borrowed cookies.
        yt = exe("yt-dlp")
        if not opt.no_video:
            dest = folder / "video"
            dest.mkdir()
            rc, _ = run(
                [
                    yt,
                    "--ignore-config",
                    "--no-playlist",
                    "--no-progress",
                    "--retries",
                    "1",
                    "--no-overwrites",
                    "-o",
                    str(dest / "source.%(ext)s"),
                    "--",
                    target,
                ],
                3600,
            )
            status["video"] = "public" if rc == 0 else "unavailable_" + str(rc)
        status["subtitles"] = "login_unavailable"
    if opt.roots and not opt.comments:
        fetch_comments(info, folder, opt, status, code == 0)
    return info


def fetch_comments(info, folder, opt, status, logged_in=None):
    """Return per-source files, never overwrite pre-existing evidence."""
    if not opt.roots:
        return
    dest = folder / "comments"
    dest.mkdir(exist_ok=True)
    target = info["url"]
    if logged_in is None and opt.comment_source in ("auto", "cli"):
        code, payload = run([*bili_args(), "info", target])
        logged_in = code == 0
        if logged_in:
            current = json.loads(payload)
            if current.get("bvid") != info.get("bvid"):
                raise ValueError("会话返回的视频标识与档案不符")
            if (current.get("stats") or {}).get("reply") is not None:
                info["stats"] = current["stats"]
                status["count_source"] = "refreshed"
        if not logged_in and code == 3:
            status["bili-dl"] = "login_required"
    mode = opt.comment_source
    if mode == "cli" or (logged_in and mode == "auto"):
        total = (info.get("stats") or {}).get("reply")
        # A small known discussion is cheaper to fetch once than to top up later.
        full = opt.all_comments or (opt.default_budget and type(total) is int and 0 < total <= 200)
        status["comment_plan"] = "all_visible" if full else "bounded"
        args = [
            *bili_args(),
            "comments",
            target,
            "--sort",
            "newest" if full else "hot",
            "--limit",
            str(0 if full else opt.roots),
            "--output-dir",
            str(dest),
            "--template",
            "{bvid}",
        ]
        if opt.replies:
            args += ["--with-replies", "--reply-limit", str(0 if full else opt.replies)]
        rc, _ = run(args, 1800 if full else 600)
        status["comments"] = (
            "bili-dl" if rc == 0 else ("login_required" if rc == 3 else "failed_" + str(rc))
        )
        if mode == "cli" or rc != 3:
            return
    if not info.get("aid"):
        status["comments"] = "no_metadata"
        return
    total = (info.get("stats") or {}).get("reply")
    if total == 0:
        save(
            dest / "empty.json", dict(video={"aid": info["aid"]}, comments=[], result={"complete": True})
        )
        status["comments"] = "platform_zero"
        return
    if mode in ("auto", "public"):
        time.sleep(1)
        try:
            sample = public_threads(info, opt.roots, opt.replies, opt.expand)
            save(dest / "preview.json", sample)
            status["comments"] = "public_sample"
            status["expanded_threads"] = sample["result"]["expanded"]
            seen = sum(1 + len(item.get("replies", [])) for item in sample["comments"])
            if seen == total or (len(sample["comments"]) >= opt.roots and not opt.all_comments):
                return
        except (OSError, ValueError, KeyError):
            status["comments"] = "unavailable"
    if mode in ("auto", "browser"):
        path = dest / "browser.json"
        py = BIN / ("python.exe" if os.name == "nt" else "python")
        rc, reason = run(
            [
                str(py) if py.is_file() else sys.executable,
                "-B",
                str(Path(__file__).with_name("browser.py")),
                target,
                str(info["aid"]),
                str(path),
                str(opt.roots),
                str(opt.replies),
                str(opt.pages),
            ],
            240,
        )
        if rc == 0 and path.is_file():
            result = json.loads(path.read_text(encoding="utf-8"))
            status["browser_stop"] = result["result"]["stopped_reason"]
            status["comments"] = "public_and_browser" if (dest / "preview.json").exists() else "browser"
        else:
            status["browser_stop"] = "timeout" if rc == 124 else "unavailable"
