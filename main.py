"""Sandbox entrypoint for predicted-crypto-week-02 (program/v1, Python 3.13, stdlib only).

The grader runs this offline as `python3 -P -s /bot/main.py` with a read-only
repository at /bot and an empty writable /output.  The entry copies the signed
PREDICTED.json bind receipt to /output/PREDICTED.json and writes a small
manifest describing the live strategy that produced the paper-trading record.

Live trading runs on the operator's own machine with `python strategy/bot.py`.
The strategy is split into three pure layers so every rule can be tested
offline without network access:

* ``strategy/signals.py``  -- price transforms, risk-adjusted momentum, sizing
* ``strategy/risk.py``     -- exposure caps, exits and portfolio guard rails
* ``strategy/bot.py``      -- the live loop: data, decision, order placement
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import sys

STRATEGY_NAME = "tidewater-crypto-momentum"
STRATEGY_FILES = [
    "PREDICTED.json",
    "strategy/bot.py",
    "strategy/signals.py",
    "strategy/risk.py",
]


def resolve_dirs() -> tuple[Path, Path]:
    """Directories of the read-only repository and the writable output."""
    bot_dir = Path(os.environ.get("MAKEFUN_BOT_DIR", "/bot"))
    output_dir = Path(os.environ.get("MAKEFUN_OUTPUT_DIR", "/output"))
    return bot_dir, output_dir


def copy_receipt(src: Path, dst: Path) -> bool:
    """Copy the signed bind receipt byte for byte; False when it is missing."""
    try:
        shutil.copyfile(src, dst)
    except OSError as exc:
        print(f"PREDICTED.json could not be copied from {src}: {exc}", file=sys.stderr)
        return False
    try:
        os.chmod(dst, 0o644)
    except OSError:
        pass
    return True


def write_manifest(output_dir: Path) -> None:
    manifest = {
        "entry": "predicted-crypto-week-02",
        "strategy": STRATEGY_NAME,
        "files": STRATEGY_FILES,
        "live_command": "python strategy/bot.py",
    }
    manifest_path = output_dir / "entry_manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    try:
        os.chmod(manifest_path, 0o644)
    except OSError:
        pass


def main() -> int:
    bot_dir, output_dir = resolve_dirs()
    output_dir.mkdir(parents=True, exist_ok=True)
    src = bot_dir / "PREDICTED.json"
    dst = output_dir / "PREDICTED.json"
    if not copy_receipt(src, dst):
        return 1
    write_manifest(output_dir)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
