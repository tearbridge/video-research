"""Local-only CPU transcription. Decode 5-minute PCM blocks with FFmpeg."""

import json
import os
import subprocess
import sys
from pathlib import Path

import numpy as np

os.environ["HF_HUB_OFFLINE"] = "1"
from faster_whisper import WhisperModel

model = WhisperModel(
    "base",
    device="cpu",
    compute_type="int8",
    cpu_threads=4,
    download_root=sys.argv[1],
    local_files_only=True,
)
rows = []
cmd = [
    "ffmpeg",
    "-nostdin",
    "-v",
    "error",
    "-protocol_whitelist",
    "file,pipe",
    "-i",
    sys.argv[2],
    "-map",
    "0:a:0",
    "-ac",
    "1",
    "-ar",
    "16000",
    "-f",
    "f32le",
    "pipe:1",
]
offset = 0
with subprocess.Popen(cmd, stdout=subprocess.PIPE) as proc:
    try:
        while data := proc.stdout.read(16000 * 4 * 300):
            audio = np.frombuffer(data, dtype="<f4").copy()
            segments, _ = model.transcribe(
                audio, vad_filter=True, beam_size=3, condition_on_previous_text=False
            )
            for segment in segments:
                if segment.text.strip():
                    rows.append(
                        dict(
                            start=round(offset + segment.start, 3),
                            end=round(offset + segment.end, 3),
                            text=segment.text.strip(),
                        )
                    )
            offset += len(audio) / 16000
    finally:
        proc.stdout.close()
if proc.returncode:
    raise SystemExit("audio decoding failed")
Path(sys.argv[3]).write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
