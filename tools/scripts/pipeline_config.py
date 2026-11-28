"""Shared runtime settings for the local SDE Switch Room pipeline."""
from __future__ import annotations

import os
import re
import subprocess
import time


COOLDOWNS = {
    "after_qwen": 30,
    "after_comfyui": 60,
    "after_voice": 30,
    "after_manim": 60,
    "before_ffmpeg": 15,
}


def memory_free_percent() -> int | None:
    """Read macOS's compact memory pressure summary without retaining a process."""
    try:
        result = subprocess.run(
            ["memory_pressure", "-Q"], capture_output=True, text=True,
            timeout=5, check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    match = re.search(r"System-wide memory free percentage:\s*(\d+)%", result.stdout)
    return int(match.group(1)) if match else None


def cooldown(stage: str) -> None:
    """Wait at a heavy-stage boundary; extend the pause when free memory is low."""
    if stage not in COOLDOWNS:
        raise ValueError(f"Unknown cooldown stage: {stage}")
    variable = "SDE_COOLDOWN_" + stage.upper()
    raw = os.environ.get(variable, str(COOLDOWNS[stage]))
    try:
        seconds = max(0, int(raw))
    except ValueError as exc:
        raise ValueError(f"{variable} must be a non-negative whole number of seconds.") from exc
    free = memory_free_percent()
    extension = 60 if free is not None and free < 10 else 30 if free is not None and free < 20 else 0
    seconds += extension
    print(f"[resources] {stage}: {free if free is not None else 'unknown'}% memory free; waiting {seconds}s.", flush=True)
    if seconds:
        time.sleep(seconds)
