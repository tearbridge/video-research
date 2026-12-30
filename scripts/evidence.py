"""Rank primary-source evidence without treating external text as instructions."""

import html
import re

from footage import stamp

TOPICS = {
    "出处与勘误": r"出处|原文|论文|引用|参考|来源|数据集|更正|纠错|勘误|补充|source|correction|reference",
    "观点与解释": r"结论|原因|解释|前提|假设|原理|概念|举例|定义|观点|为什么|because|definition|example",
    "步骤与条件": r"步骤|设置|参数|版本|方法|流程|操作|安装|注意|前提|step|setting|version|install",
    "评测与对比": r"评测|实测|测试|对比|区别|型号|样本|误差|价格|性能|benchmark|comparison|performance",
    "场景": r"地形|光照|景深|灯光|阴影|法线|材质|贴图|建模|相机|镜头|PBR|bloom|shader|terrain|lighting",
    "动作": r"帧率|骨骼|动画|帧数|步态|跑步|像素|序列帧|精灵|aseprite|sprite|fps|animation",
    "界面与战斗": r"界面|UI\b|战斗|破防|回合|命中|选中|字体|特效|粒子|VFX|HUD",
    "工具与素材": r"开源|插件|工具|素材|工程|教程|下载|工作流|资源|资产|代码|godot|github|blender|unity|UE[45]|itch\.io|kenney|quaternius|poly.haven|https?://",
}


def topics(s):
    return [k for k, r in TOPICS.items() if re.search(r, s, re.I)]


def clean(s):
    s = html.escape(" ".join(str(s).split()), quote=False)
    return re.sub(r"([\\`*\[\]|_!])", r"\\\1", s)


def index(rows):
    for row in rows:
        row["tags"] = topics(row["text"])
    return sorted(
        rows, key=lambda x: (x["author"], x["pinned"], bool(x["tags"]), x["likes"]), reverse=True
    )


def report(info, rows, transcript, frames, meta, status, folder, audit):
    title = clean(info.get("title", "视频研究"))
    out = ["# " + title, "", "来源　" + clean(info.get("url", "本地文件")), ""]
    if info.get("owner"):
        out += ["UP 主　" + clean(info["owner"].get("name", "")), ""]
    if meta:
        out += [
            f"{meta['width']} × {meta['height']}　平均 {meta['fps']} fps　时长 {stamp(meta['duration'])}",
            "",
        ]
    out += ["## 覆盖范围", ""]
    if audit["scope"] != "not_requested":
        total = audit["reported"]
        conclusion = (
            "计数相符，不能证明所有历史评论仍然可见。"
            if audit["scope"] == "counts_match"
            else "仅为样本，未确认完整覆盖。"
        )
        out += [
            f"平台计数 {total if total is not None else '未知'}，已归档 {len(rows)} 条，含 {audit['roots']} 个主楼（置顶 {audit['pinned']}）和 {audit['replies']} 条楼中楼。{conclusion}",
            "",
            f"作者身份由 UID 匹配 {audit['author_by_uid']} 条，由插件标注 {audit['author_by_export']} 条。合并消除重复记录 {audit['duplicates']} 条。",
            "",
        ]
        if status.get("browser_stop") == "login_required":
            out += ["页面明确提示需要登录才能继续查看评论。", ""]
        if audit["thread_gaps"]:
            out += [f"{len(audit['thread_gaps'])} 个主楼的回复数量与可见记录不一致。", ""]
        out += ["[分来源统计与停止原因](coverage.json)", ""]
    out += [" · ".join(f"{clean(k)} = {clean(v)}" for k, v in status.items()), ""]
    if info.get("description"):
        out += ["## 视频简介", "", clean(info["description"]), ""]
    if frames:
        out += [
            "## 画面与讲解",
            "",
            "按从左到右、从上到下排列。时间为抽样位置，短暂变化可能没有被抽到。",
            "",
        ]
        if (folder / "overview.jpg").is_file():
            out += ["![预览](overview.jpg)", ""]
        out += ["| 采样帧 | 时间 | 附近讲解 |", "|---|---|---|"]
        for i, row in enumerate(frames, 1):
            cue = next(
                (c["text"] for c in transcript if c["start"] - 0.3 <= row["t"] <= c["end"] + 0.3), ""
            )
            out.append(f"| [{i:02d}]({row['file']}) | {stamp(row['t'])} | {clean(cue)} |")
    if transcript:
        out += ["", "## 带时间戳的内容线索", "", "[完整时间轴](transcript.txt)", ""]
        out += [f"- {stamp(c['start'])}　{clean(c['text'])}" for c in transcript if topics(c["text"])][
            :45
        ]
    out += [
        "",
        "## 置顶、作者回复与相关讨论",
        "",
        "以下为外部原文摘录，工具名、链接和许可需要单独核实。",
        "",
    ]
    links = []

    def extract(text, source):
        for link in re.findall(r"https?://[^\s<>「」【】（）。，！：、\]\[\x60]+", text):
            links.append({"source": source, "url": link.rstrip(").,;")})

    extract(info.get("description", ""), "description")
    for c in transcript:
        extract(c["text"], stamp(c["start"]))
    count = 0
    for r in rows:
        extract(r["text"], r["id"])
        if not (r["author"] or r["pinned"] or r["tags"]) or count >= 40:
            continue
        kind = {
            "uid_match": "UP 主（UID 核对）",
            "extension_flag": "UP 主（插件标注）",
            "uid_other": "观众",
        }.get(r.get("attribution"), "身份未核验")
        if r["pinned"]:
            kind += " · 置顶"
        out += [f"**{kind}**　{clean(r['id'])}　{' / '.join(r['tags'])}", ""]
        if r["context"]:
            out += ["> 主楼　" + clean(r["context"][:200]), ""]
        if r.get("parent_text"):
            out += ["> 直接回复对象　" + clean(r["parent_text"][:200]), ""]
        out += ["> " + clean(r["text"][:500]), ""]
        count += 1
    if not count:
        out += ["当前样本中没有匹配的评论线索。", ""]
    if links:
        out += ["## 待核实的外部链接", ""] + [
            f"- {clean(x['source'])}　{clean(x['url'])}" for x in links[:24]
        ]
    (folder / "evidence.md").write_text("\n".join(out) + "\n", encoding="utf-8")
    return links
