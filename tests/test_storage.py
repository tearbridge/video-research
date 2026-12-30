"""Run the real sampling, report and cleanup paths with a synthetic offline download."""

import io
import shutil
import subprocess
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import research
import storage

BV = "BV1234567890"


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg required")
class Storage(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.local = self.root / "source.mp4"
        subprocess.run(
            [
                "ffmpeg",
                "-nostdin",
                "-v",
                "error",
                "-f",
                "lavfi",
                "-i",
                "testsrc2=size=96x64:rate=8:duration=1",
                "-c:v",
                "mpeg4",
                str(self.local),
            ],
            check=True,
        )
        self.sub = self.root / "local.srt"
        self.sub.write_text("1\n00:00:00,000 --> 00:00:00,950\ntest\n", encoding="utf-8")
        self.enterContext(patch.object(storage, "HOME", self.root / "private"))
        self.enterContext(patch.object(research, "fetch", self.fetch))
        self.enterContext(redirect_stdout(io.StringIO()))

    def fetch(self, target, part, folder, opt, status):
        self.folder = folder
        if not (opt.no_video or opt.metadata_only):
            self.movie = folder / "video" / "source.mp4"
            self.movie.parent.mkdir()
            shutil.copyfile(self.local, self.movie)
            status["video"] = "public"
        if opt.roots and not opt.metadata_only:
            (folder / "comments").mkdir()
            research.save(
                folder / "comments/preview.json",
                {
                    "video": {"bvid": BV},
                    "comments": [{"rpid_str": "88", "content": {"message": "example"}}],
                    "result": {"complete": False},
                },
            )
        return {"title": "synthetic", "url": target, "bvid": BV, "stats": {"reply": 5}}

    def invoke(self, *args):
        with patch.object(sys, "argv", ["research.py", *map(str, args)]):
            return research.main()

    def collect(self, *extra):
        return self.invoke(BV, "--samples", 2, "--out", self.root, "--subs", self.sub, *extra)

    def deferred(self):
        self.assertEqual(self.collect("--defer-cleanup"), 0)
        self.assertTrue(self.movie.exists())
        self.notes = self.folder / "research.md"
        self.notes.write_text("tested", encoding="utf-8")

    def finish(self):
        return self.invoke("--finish", self.folder)

    def test_auto_and_reuse(self):
        self.assertEqual(self.collect(), 0)
        self.assertFalse(self.movie.exists())
        self.assertEqual(
            storage.read(self.folder / "storage.json")["bytes_reclaimed"], self.local.stat().st_size
        )
        self.assertEqual(len(storage.read(self.folder / "threads.json")), 1)
        self.assertEqual(self.invoke("--reuse", self.folder, "--roots", 0, "--out", self.root), 0)
        self.assertTrue(self.sub.exists())

    def test_local_and_skip(self):
        self.assertEqual(self.invoke(self.local, "--out", self.root, "--samples", 1), 0)
        self.assertTrue(self.local.is_file())
        self.assertEqual(self.collect("--no-video"), 0)
        self.assertFalse((self.folder / "storage.json").exists())

    def test_keep_and_failed(self):
        for opt, code in [("--keep-video", 0), ("--require-counts", 3)]:
            self.assertEqual(self.collect(opt), code)
            self.assertTrue(self.movie.exists())
            with self.assertRaises(ValueError):
                self.finish()
            self.assertTrue(self.movie.exists())

    def test_notes_details_and_repeat(self):
        self.deferred()
        self.notes.write_text(" ", encoding="utf-8")
        with self.assertRaises(ValueError):
            self.finish()
        self.assertTrue(self.movie.exists())
        self.notes.write_text("reviewed", encoding="utf-8")
        other = self.movie.with_name("user.mp4")
        other.write_bytes(b"unrelated")
        self.assertEqual(self.finish(), 0)
        self.assertFalse(self.movie.exists())
        self.assertEqual(self.finish(), 0)
        self.assertTrue(other.is_file())

    def test_evidence_damage(self):
        self.deferred()
        for name in ["frames/001.jpg", "overview.jpg", "threads.json", "transcript.txt", "cues.json"]:
            p = self.folder / name
            data = p.read_bytes()
            p.write_bytes(b" " if name.endswith("txt") else b"invalid")
            with self.subTest(file=name), self.assertRaises((OSError, ValueError)):
                self.finish()
            self.assertTrue(self.movie.exists())
            p.write_bytes(data)

    def test_changed_movie(self):
        self.deferred()
        self.movie.write_bytes(b"new owner")
        with self.assertRaises(ValueError):
            self.finish()
        self.assertEqual(self.movie.read_bytes(), b"new owner")
        self.movie.unlink()
        self.movie.symlink_to(self.local)
        with self.assertRaises(ValueError):
            self.finish()
        self.assertTrue(self.movie.is_symlink())
        self.assertTrue(self.local.is_file())

    def test_failed_sampling(self):
        with patch.object(research, "overview", side_effect=ValueError):
            self.assertEqual(self.collect(), 1)
        self.assertTrue(self.movie.is_file())
        self.assertFalse(storage.ticket(self.folder).exists())


if __name__ == "__main__":
    unittest.main()
