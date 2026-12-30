"""Offline contract tests. Only synthetic comments, never contact Bilibili."""

import json
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from browser import expand, roots
from collect import fetch_comments
from discussion import SCHEMA, chrome_export, combine, load_tree
from evidence import index

VID = "BV1234567890"
INFO = {"owner": {"mid": 77}, "bvid": VID, "stats": {"reply": 3}}


def item(i, n=0, uid=3):
    return {
        "rpid_str": str(i),
        "rcount": n,
        "member": {"mid": uid},
        "content": {"message": "测试" + str(i)},
        "replies": [],
    }


def fixture():
    return dict(
        schemaVersion=SCHEMA,
        video=dict(bvid=VID),
        captureContext=dict(includeReplies=True, reachedRootEnd=True),
        summary=dict(pinnedCommentCount=1, rootCommentCount=0, nestedReplyCount=2),
        threads=[
            dict(
                threadType="pinned",
                rootComment={"commentId": "1", "replyCount": 2, "text": "项目在哪"},
                replies=[
                    {"commentId": "2", "text": "这是工具吗", "parentCommentId": "1"},
                    {
                        "commentId": "3",
                        "text": "https://example.invalid/demo",
                        "isVideoOwner": True,
                        "parentCommentId": "2",
                    },
                ],
            )
        ],
    )


class Coverage(unittest.TestCase):
    def test_attribution(self):
        data = chrome_export(fixture())
        rows, a = combine(INFO, [("provided", data)])
        self.assertEqual((a["scope"], a["pinned"], a["roots"], a["replies"]), ("counts_match", 1, 1, 2))
        owner = index(rows)[0]
        self.assertEqual((owner["parent_text"], owner["context"]), ("这是工具吗", "项目在哪"))
        self.assertEqual((a["author_by_uid"], a["author_by_export"]), (0, 1))

    def test_conflicting_owner(self):
        root = item(1, 2)
        root["replies"] = [item(3)]
        for files in [
            [("cli", dict(comments=[root])), ("import", chrome_export(fixture()))],
            [("import", chrome_export(fixture())), ("cli", dict(comments=[root]))],
        ]:
            _, a = combine(INFO, files)
            self.assertEqual(
                (a["unique"], a["duplicates"], a["scope"], a["conflicts"]), (3, 2, "sample", 1)
            )
            self.assertEqual(a["author_by_export"], 0)

    def test_mismatched_video(self):
        with TemporaryDirectory() as d:
            path = Path(d) / "a.json"
            path.write_text(json.dumps(fixture()))
            with self.assertRaises(ValueError):
                load_tree(path, {"bvid": "BV1111111111"})
            path.write_text("{}")
            with self.assertRaises(ValueError):
                load_tree(path, INFO)

    def test_partial(self):
        raw = fixture()
        raw["threads"][0]["replies"].pop()
        _, a = combine(INFO, [("import", chrome_export(raw))])
        self.assertEqual(a["scope"], "sample")
        self.assertEqual(a["gap"], 1)
        self.assertEqual(len(a["thread_gaps"]), 1)
        self.assertIn("export_count_differs", a["reasons"])

    def test_no_count_or_gate(self):
        data = chrome_export(fixture())
        _, a = combine({}, [("import", data)])
        self.assertEqual(a["scope"], "sample")
        data["result"]["reached_root_end"] = False
        self.assertEqual(combine(INFO, [("import", data)])[1]["scope"], "sample")

    def test_legacy(self):
        x, y = item(1, 2), item(2, uid=77)
        x["replies"] = [y, y]
        _, a = combine(INFO, [("public", {"comments": [x]})])
        self.assertEqual((a["unique"], a["duplicates"], a["author_by_uid"]), (2, 1, 1))

    def test_zero(self):
        _, a = combine(
            {"stats": {"reply": 0}}, [("public", dict(comments=[], result={"complete": True}))]
        )
        self.assertEqual(a["scope"], "counts_match")

    def test_login_gate(self):
        def read(offset):
            return dict(login=True, loaded=2, end=True, items=[item(1), item(2)], total=32)

        data, stats = roots(read, lambda: self.fail("continued after login gate"), 10, 5)
        self.assertEqual(len(data), 2)
        self.assertEqual((stats["reached_root_end"], stats["stopped_reason"]), (False, "login_required"))

    def test_pagination(self):
        def read(n):
            return dict(
                login=False, loaded=n + 2, items=[item(n + 1), item(n + 2)], end=n == 4, cursor=str(n)
            )

        data, stats = roots(read, lambda: True, 15, 10)
        self.assertEqual((len(data), stats["root_pages"], stats["reached_root_end"]), (6, 3, True))
        data, stats = roots(read, lambda: True, 3, 10)
        self.assertEqual((len(data), stats["stopped_reason"]), (3, "root_limit"))

    def test_stuck(self):
        def read(n):
            return dict(login=False, loaded=1, items=[item(1)], end=False, cursor="x")

        data, stats = roots(read, lambda: True, 40, 10)
        self.assertEqual((len(data), stats["stopped_reason"]), (1, "no_progress"))

    def test_nested(self):
        root = item(1, 24)
        root["replies"] = [item(2), item(3)]
        stats = dict(stopped_reason="end", reply_pages=0)
        expand(
            [root],
            stats,
            lambda key, pn: [item(i) for i in (range(2, 22) if pn == 1 else range(22, 26))],
            50,
            3,
        )
        self.assertEqual(
            (len(root["replies"]), stats["reply_pages"], stats["reply_cap_hits"]), (24, 2, 0)
        )

    def test_implicit_budget(self):
        for count, default, limit in [
            (32, True, "0"),
            (200, True, "0"),
            (201, True, "40"),
            (32, False, "40"),
            (None, True, "40"),
        ]:
            with TemporaryDirectory() as tmp, patch("collect.run", return_value=(0, "")) as called:
                opt = SimpleNamespace(
                    roots=40,
                    replies=12,
                    default_budget=default,
                    comment_source="auto",
                    all_comments=False,
                )
                fetch_comments(dict(url=VID, stats={"reply": count}), Path(tmp), opt, {}, True)
                args = called.call_args.args[0]
                self.assertEqual(args[args.index("--limit") + 1], limit)
                self.assertIn("--session-dir", args)
                self.assertIn("--with-replies", args)

    def test_changed_count(self):
        tree = chrome_export(fixture())
        tree["result"]["reported_count_last"] = 4
        self.assertIn("platform_count_changed", combine(INFO, [("test", tree)])[1]["reasons"])

    def test_bad_root(self):
        raw = fixture()
        raw["threads"][0]["replies"][0]["rootCommentId"] = "99"
        with self.assertRaises(ValueError):
            chrome_export(raw)

    def test_id_precision_and_parent(self):
        root = item("990000000000000012")
        root["replies"] = [item("990000000000000013"), item("990000000000000014")]
        root["replies"][1]["parent_str"] = "990000000000000013"
        rows, a = combine(INFO, [("test", dict(comments=[root]))])
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[-1]["parent_text"], rows[1]["text"])

    def test_reimport_cli(self):
        with TemporaryDirectory() as tmp:
            old = Path(tmp) / "old"
            old.mkdir()
            for name, obj in [
                ("threads", []),
                ("info", INFO),
                ("manifest", {"status": {}}),
                ("input", fixture()),
            ]:
                (old / (name + ".json")).write_text(json.dumps(obj))
            cmd = [
                sys.executable,
                "-B",
                str(ROOT / "scripts/research.py"),
                "--reuse",
                str(old),
                "--out",
                tmp,
                "--comments",
                str(old / "input.json"),
                "--require-counts",
            ]
            result = subprocess.run(cmd, capture_output=True, text=True, check=True)
            output = Path(result.stdout.splitlines()[0].split(" ", 1)[1])
            self.assertIn("插件标注", (output / "evidence.md").read_text(encoding="utf-8"))
            self.assertEqual(json.loads((output / "links.json").read_text())[0]["source"], "3")
            self.assertFalse((old / "coverage.json").exists())
            raw = fixture()
            raw["threads"][0]["replies"].pop()
            (old / "input.json").write_text(json.dumps(raw))
            self.assertEqual(subprocess.run(cmd, capture_output=True).returncode, 3)


if __name__ == "__main__":
    unittest.main()
