#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import time


def compact(value: object, limit: int = 180) -> str:
    text = "" if value is None else str(value).replace("\n", " ").strip()
    if len(text) <= limit:
        return text
    return f"{text[: limit - 3]}..."


def main() -> int:
    event = json.load(sys.stdin)
    label = event.get("label") or "Claude Code"
    reason = event.get("reason") or "action_required"
    summary = compact(event.get("summary") or event.get("message") or "Claude Code needs action")
    session_id = compact(event.get("session_id") or "", limit=12)

    title = "Claude Code needs action"
    subtitle = f"{label}: {reason}"
    if session_id:
        subtitle = f"{subtitle} ({session_id})"

    afplay = shutil.which("afplay")
    if afplay:
        for _ in range(2):
            subprocess.run(
                [afplay, "-v", "3", "/System/Library/Sounds/Sosumi.aiff"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )
            time.sleep(0.15)

    subprocess.run(
        [
            "osascript",
            "-e",
            (
                "display notification "
                f"{json.dumps(summary)} "
                f"with title {json.dumps(title)} "
                f"subtitle {json.dumps(subtitle)} "
                'sound name "Ping"'
            ),
        ],
        check=True,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
