"""User-initiated first-time login. QR key remains in memory, output is ephemeral."""

import os
import sys
from pathlib import Path

from bili_dl.cli.presenter import write_qr_png
from bili_dl.client import BiliClient
from collect import HOME


def main(path):
    if path.suffix.lower() != ".png" or path.exists() or path.is_symlink():
        raise ValueError("new_png_only")
    if os.name == "posix":
        os.umask(0o077)
    session_dir = HOME / "bilibili-session"
    session_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    with BiliClient(session_dir=session_dir) as client:
        state = client.start_qr_login()
        write_qr_png(path, state.url)
        try:
            print("QR_READY", flush=True)
            client.complete_qr_login(
                state.key, wait_seconds=175, on_scanned=lambda *args, **kw: print("SCANNED", flush=True)
            )
            print("AUTHORIZED", flush=True)
        finally:
            path.unlink(missing_ok=True)


if __name__ == "__main__":
    try:
        main(Path(sys.argv[1]))
    except Exception as exc:
        print("LOGIN_STOPPED", type(exc).__name__, getattr(exc, "code", ""))
        sys.exit(1)
