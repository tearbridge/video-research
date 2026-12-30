"""Read one ordinary video page in a fresh Chrome context. See references/third-party.md."""

import argparse
import time
from pathlib import Path
from urllib.parse import urlsplit

from collect import normalize, save
from discussion import ident, number

# Only the live page's visible list. Never fabricate a component or change view limits.
VISIBLE = r"""({start,aid}) => {
    const e = document.querySelector('bili-comments');
    if(!e || String(e.oid)!==aid || Number(e.type)!==1) return null;
    function compact(c, children) {
        return {
            rpid_str:String(c.rpid_str||c.rpid||''), parent_str:String(c.parent_str||c.parent||0),
            member:{mid:String(c.member?.mid||c.mid||'')}, content:{message:String(c.content?.message||'')},
            like:c.like||0,rcount:c.rcount??c.count??null,pinned:!!c.reply_control?.is_up_top,
            replies:children?(c.replies||[]).map(r=>compact(r,false)):[]
        };
    }
    const arr = Array.isArray(e.list)?e.list:[];
    let cursor='';
    try {cursor=JSON.parse(e.paginationStr||'{}').offset||''} catch {}
    return {end:!!e.showEnd,total:e.count,cursor,loaded:arr.length,
        login:/登录后.{0,8}(查看|更多|评论)|登录查看更多/.test(e.shadowRoot?.textContent||''),
        items:arr.slice(start).filter(x=>!x.invisible).map(r=>compact(r,true))};
}"""


def roots(read, advance, limit, max_pages):
    out = {}
    cursors = set()
    loaded = 0
    end = False
    result = dict(source="browser", root_pages=0, reply_pages=0, stopped_reason="page_limit")
    for page in range(max_pages):
        batch = read(loaded)
        if not batch:
            result["stopped_reason"] = "component_unavailable"
            break
        result.update(root_pages=page + 1, reported_count=number(batch.get("total")))
        loaded = batch["loaded"]
        before = len(out)
        for row in batch["items"]:
            key = ident(row.get("rpid_str"))
            if key and (key in out or len(out) < limit):
                out[key] = row
        if batch["login"]:
            result["stopped_reason"] = "login_required"
            break
        if len(out) >= limit and (loaded > limit or not batch["end"]):
            result["stopped_reason"] = "root_limit"
            break
        if batch["end"]:
            result["stopped_reason"] = "end"
            end = True
            break
        if before == len(out) or not batch["cursor"] or batch["cursor"] in cursors:
            result["stopped_reason"] = "no_progress"
            break
        cursors.add(batch["cursor"])
        if page + 1 < max_pages and not advance():
            result["stopped_reason"] = "page_failed"
            break
    result["reached_root_end"] = end
    return list(out.values()), result


def expand(rows, stats, read_page, limit, max_pages):
    stats.update(include_replies=bool(limit), detail_failures=0, reply_cap_hits=0)
    for root in rows:
        available = number(root.get("rcount"))
        items = {ident(c["rpid_str"]): c for c in root.get("replies") or [] if ident(c.get("rpid_str"))}
        if (
            limit
            and available
            and stats["stopped_reason"] != "login_required"
            and not stats["detail_failures"]
        ):
            for pn in range(1, max_pages + 1):
                if len(items) >= min(limit, available):
                    break
                page = read_page(root["rpid_str"], pn)
                if page is None:
                    stats["detail_failures"] += 1
                    break
                stats["reply_pages"] += 1
                before = len(items)
                for c in page:
                    key = ident(c.get("rpid_str") or c.get("rpid"))
                    if key and key != root["rpid_str"]:
                        items[key] = dict(
                            rpid_str=key,
                            parent_str=ident(c.get("parent_str") or c.get("parent")),
                            member={"mid": ident((c.get("member") or {}).get("mid") or c.get("mid"))},
                            content={"message": (c.get("content") or {}).get("message", "")},
                            like=c.get("like", 0),
                        )
                if before == len(items) or len(page) < 20:
                    break
        root["replies"] = list(items.values())[:limit]
        if available is not None and len(root["replies"]) < available:
            stats["reply_cap_hits"] += 1


def route(request):
    r = request.request
    u = urlsplit(r.url)
    if (
        u.scheme != "https"
        or r.method != "GET"
        or r.resource_type in ("image", "media", "font", "websocket")
        or not (u.hostname or "").endswith(
            (".bilibili.com", ".hdslb.com", ".biliimg.com", ".biliapi.net")
        )
    ):
        request.abort()
    else:
        request.continue_()


def capture(args):
    from playwright.sync_api import Error, sync_playwright

    target, _ = normalize(args.target)
    target = target.split("?")[0] + "/"
    with sync_playwright() as pw:
        browser = pw.chromium.launch(
            channel="chrome",
            headless=True,
            chromium_sandbox=True,
            args=["--disable-gpu", "--autoplay-policy=user-gesture-required"],
        )
        try:
            page = browser.new_page(locale="zh-CN", service_workers="block")
            page.route("**/*", route)
            res = page.goto(target, wait_until="domcontentloaded", timeout=35000)
            if not res or not res.ok:
                raise ValueError("page_unavailable")
            page.wait_for_timeout(5000)
            page.mouse.wheel(0, 900)
            for idx in range(35):
                page.wait_for_timeout(1000)
                loaded = page.evaluate(
                    """()=>{const e=document.querySelector('bili-comments');return !!(e?.list?.length || e?.showEnd)}"""
                )
                if loaded:
                    break
                if idx in (8, 18):
                    page.mouse.wheel(0, 350)
            page.wait_for_timeout(900)

            def read(offset):
                try:
                    return page.evaluate(VISIBLE, dict(start=offset, aid=args.aid))
                except Error:
                    return None

            def advance():
                page.wait_for_timeout(950)
                try:
                    return page.evaluate("""async () => {
                        const e=document.querySelector('bili-comments');
                        if(!e || e.showEnd || typeof e.getList!=='function') return false;
                        return Promise.race([e.getList().then(()=>true),new Promise(r=>setTimeout(()=>r(false),15000))])
                    }""")
                except Error:
                    return False

            def nested(key, pn):
                time.sleep(1)
                try:
                    res = page.request.get(
                        "https://api.bilibili.com/x/v2/reply/reply",
                        params=dict(type=1, oid=args.aid, root=key, pn=pn, ps=20),
                        timeout=12000,
                        max_redirects=0,
                    )
                    if not res.ok:
                        return None
                    obj = res.json()
                    if obj.get("code") != 0:
                        return None
                    return (obj.get("data") or {}).get("replies") or []
                except (ValueError, Error):
                    return None

            data, stats = roots(read, advance, args.roots, args.pages)
            expand(data, stats, nested, args.replies, args.pages)
            save(Path(args.output), dict(video=dict(aid=args.aid), comments=data, result=stats))
        finally:
            browser.close()


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    for key in ("target", "aid", "output"):
        p.add_argument(key)
    for key in ("roots", "replies", "pages"):
        p.add_argument(key, type=int)
    try:
        capture(p.parse_args())
    except Exception as exc:
        print(type(exc).__name__)
        raise SystemExit(1)
