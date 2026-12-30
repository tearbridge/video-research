"""Normalize bili-dl, public previews and Chrome's bili-comment-capture/v1 exports."""

import json
from collections import Counter
from pathlib import Path

SCHEMA = "bili-comment-capture/v1"


def number(v):
    if isinstance(v, bool) or v is None:
        return None
    s = str(v)
    return int(s) if s.isdigit() and len(s) <= 24 else None


def ident(v):
    n = number(v)
    return str(n) if n else ""


def object_rows(rows):
    if not isinstance(rows, list) or any(not isinstance(r, dict) for r in rows):
        raise ValueError("评论结构无效，需要 JSON 对象数组")
    return rows


def chrome_export(raw):
    """The extension withholds MID. Preserve its owner flag with distinct provenance."""
    if not isinstance(raw.get("video"), dict) or not raw["video"].get("bvid"):
        raise ValueError("插件 JSON 缺少视频标识")
    ctx = raw.get("captureContext") or {}
    summary = raw.get("summary") or {}

    if not isinstance(ctx, dict) or not isinstance(summary, dict):
        raise ValueError("插件导出统计无效")

    def item(r, root=""):
        if not isinstance(r, dict):
            raise ValueError("缺少主评论内容")
        if ident(r.get("rootCommentId")) and ident(r.get("rootCommentId")) != (
            root or ident(r.get("commentId"))
        ):
            raise ValueError("楼中楼引用了另一个主楼")
        return dict(
            rpid_str=ident(r.get("commentId")),
            parent_str=ident(r.get("parentCommentId")) or root,
            content={"message": str(r.get("text") or "")},
            like=number(r.get("likeCount")) or 0,
            rcount=number(r.get("replyCount")),
            extension_owner=r.get("isVideoOwner") is True,
        )

    roots = []
    for thread in object_rows(raw.get("threads")):
        c = item(thread.get("rootComment"))
        c["pinned"] = thread.get("threadType") == "pinned"
        c["replies"] = [item(r, c["rpid_str"]) for r in object_rows(thread.get("replies", []))]
        roots.append(c)
    counts = [
        number(summary.get(key))
        for key in ("pinnedCommentCount", "rootCommentCount", "nestedReplyCount")
    ]
    return {
        "video": raw.get("video") or {},
        "comments": roots,
        "result": {
            "source": "chrome_json",
            "reached_root_end": ctx.get("reachedRootEnd") is True,
            "include_replies": ctx.get("includeReplies") is True,
            "root_pages": number(summary.get("fetchedRootPages")),
            "reply_pages": number(summary.get("fetchedReplyPages")),
            "declared_export": sum(counts) if None not in counts else None,
            "limits": {
                k: number(ctx.get(k))
                for k in ("rootLimit", "rootPageLimit", "replyLimitPerRoot", "replyPageLimitPerRoot")
            },
        },
    }


def load_tree(path, info):
    data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict):
        raise ValueError("评论导出需为 JSON 对象")
    if data.get("schemaVersion") == SCHEMA:
        data = chrome_export(data)
    elif "root_comment" in data and "replies" in data:
        data["comments"] = [dict(data["root_comment"], replies=data["replies"])]
        data.setdefault("result", {}).update(single_thread=True, complete=False)
    if not isinstance(data.get("comments"), list):
        raise ValueError("不支持的评论 JSON 格式")
    video = data.get("video") or {}
    if not isinstance(video, dict) or not isinstance(data.get("result", {}), dict):
        raise ValueError("评论文件元数据无效")
    for key in ("bvid", "aid"):
        if info.get(key) and video.get(key) and str(info[key]) != str(video[key]):
            raise ValueError("评论与视频标识不一致 " + key)
    if (info.get("bvid") or info.get("aid")) and not any(
        info.get(k) and video.get(k) for k in ("bvid", "aid")
    ):
        raise ValueError("无法核对评论导出的 BV 或 AV 号")
    return data


def record(row, root, owner, origin):
    if not isinstance(row.get("member") or {}, dict) or not isinstance(row.get("content") or {}, dict):
        raise ValueError("评论作者或正文格式错误")
    key = ident(row.get("rpid_str") or row.get("rpid"))
    mid = ident((row.get("member") or {}).get("mid") or row.get("mid"))
    source = "unverified"
    if owner and mid:
        source = "uid_match" if mid == owner else "uid_other"
    elif origin == "chrome_json" and row.get("extension_owner") is True:
        source = "extension_flag"
    return dict(
        id=key,
        root=root or key,
        parent=ident(row.get("parent_str") or row.get("parent")) or root or "0",
        text=str((row.get("content") or {}).get("message") or ""),
        author=source in ("uid_match", "extension_flag"),
        attribution=source,
        pinned=bool(row.get("pinned")),
        likes=number(row.get("like")) or 0,
        expected_replies=number(row.get("rcount")) if not root else None,
        origins=[origin],
    )


def combine(info, trees, previous=()):
    """Do not infer completeness from an endpoint's end marker or author name."""
    owner = ident((info.get("owner") or {}).get("mid"))
    table = {}
    invalid = conflict = duplicates = 0
    sources = []
    if previous:
        sources.append(dict(source="previous", unique=len({r["id"] for r in previous})))

    def add(row):
        nonlocal invalid, conflict, duplicates
        if not ident(row["id"]) or not ident(row["root"]):
            invalid += 1
            return
        old = table.get(row["id"])
        if not old:
            table[row["id"]] = row
            return
        duplicates += 1
        if old["root"] != row["root"] or (
            old["attribution"] != "unverified"
            and row["attribution"] != "unverified"
            and old["author"] != row["author"]
        ):
            conflict += 1
        if row["parent"] not in ("0", row["root"]) and old["parent"] in ("0", old["root"]):
            old["parent"] = row["parent"]
        old["pinned"] |= row["pinned"]
        old["likes"] = max(old["likes"], row["likes"])
        old["origins"] = sorted(set(old["origins"] + row["origins"]))
        if not old["text"]:
            old["text"] = row["text"]
        if row["expected_replies"] is not None:
            old["expected_replies"] = row["expected_replies"]
        if row["attribution"].startswith("uid_") or old["attribution"] == "unverified":
            old.update(author=row["author"], attribution=row["attribution"])

    for r in previous:
        add(
            dict(
                r,
                attribution=r.get("attribution", "uid_match" if r.get("author") else "unverified"),
                origins=["previous"],
                expected_replies=r.get("expected_replies"),
            )
        )
    for origin, data in trees:
        stats = data.get("result") or {}
        if stats.get("source") == "chrome_json":
            origin = "chrome_json"
        seen = set()
        for raw in object_rows(data["comments"]):
            root = record(raw, "", owner, origin)
            if not root["id"]:
                invalid += 1
                continue
            add(root)
            seen.add(root["id"])
            for c in object_rows(raw.get("replies") or []):
                x = record(c, root["id"], owner, origin)
                add(x)
                seen.add(x["id"])
        fields = (
            "complete",
            "reached_root_end",
            "include_replies",
            "root_pages",
            "reply_pages",
            "stopped_reason",
            "declared_export",
            "reported_count",
            "reported_count_last",
            "fetched_root_count",
            "fetched_reply_count",
            "reply_requests",
            "pages",
            "fetched_count",
            "limits",
            "replies_failed_roots",
            "replies_truncated_roots",
            "expanded",
            "single_thread",
            "detail_failures",
            "reply_cap_hits",
        )
        sources.append(
            dict(source=origin, unique=len(seen), **{k: stats[k] for k in fields if k in stats})
        )
    rows = list(table.values())
    roots = [r for r in rows if r["id"] == r["root"]]
    counts = Counter(r["root"] for r in rows if r["root"] != r["id"])
    per_root = [
        dict(id=r["id"], expected=r["expected_replies"], observed=counts[r["id"]]) for r in roots
    ]
    gaps = [r for r in per_root if r["expected"] is not None and r["expected"] != r["observed"]]
    unknown = sum(r["expected"] is None for r in per_root)
    for r in rows:
        if r["id"] != r["root"] and r["root"] not in table:
            invalid += 1
        r["context"] = table.get(r["root"], {}).get("text", "") if r["id"] != r["root"] else ""
        r["parent_text"] = table.get(r["parent"], {}).get("text", "") if r["parent"] != r["root"] else ""
    total = number((info.get("stats") or {}).get("reply"))
    delta = None if total is None else total - len(rows)
    flags = []
    if delta:
        flags.append("platform_count_differs")
    if gaps:
        flags.append("thread_counts_differ")
    if invalid or conflict:
        flags.append("invalid_or_conflicting_rows")
    if not any(s.get("reached_root_end") is True or s.get("complete") is True for s in sources):
        flags.append("end_unconfirmed")
    if unknown and not any(s.get("complete") is True for s in sources):
        flags.append("reply_totals_unknown")
    for s in sources:
        if s.get("fetched_count") is not None and s["fetched_count"] != s["unique"]:
            flags.append("fetch_count_differs")
        if total is not None and any(
            s.get(k) is not None and s[k] != total for k in ("reported_count", "reported_count_last")
        ):
            flags.append("platform_count_changed")
        if s.get("declared_export") is not None and s["declared_export"] != s["unique"]:
            flags.append("export_count_differs")
        if s.get("replies_failed_roots") or s.get("detail_failures"):
            flags.append("failed_threads")
        if s.get("replies_truncated_roots") or s.get("reply_cap_hits"):
            flags.append("capped_threads")
        if s.get("single_thread") or s.get("include_replies") is False:
            flags.append("restricted_export")
    if total is None:
        flags.append("platform_total_unknown")
    if previous and not any(
        s.get("unique") == len(rows) and s.get("source") != "previous" for s in sources
    ):
        flags.append("merged_snapshots")
    audit = dict(
        scope="sample" if flags else "counts_match",
        reported=total,
        unique=len(rows),
        gap=delta,
        roots=len(roots),
        pinned=sum(r["pinned"] for r in roots),
        replies=len(rows) - len(roots),
        author_by_uid=sum(r["attribution"] == "uid_match" for r in rows),
        author_by_export=sum(r["attribution"] == "extension_flag" for r in rows),
        duplicates=duplicates,
        invalid=invalid,
        conflicts=conflict,
        unknown_thread_totals=unknown,
        thread_gaps=gaps,
        reasons=sorted(set(flags)),
        sources=sources,
    )
    return rows, audit
