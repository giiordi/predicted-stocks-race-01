#!/usr/bin/env python3
"""Sandbox entrypoint for Steady Equity Drift (predicted-stocks-race-01).

The make.fun grading sandbox runs offline with no secrets. Its only job
here is to hand the grader our predicted.gg bind receipt: this script
validates PREDICTED.json sitting next to it and copies it, byte for
byte, to /output/PREDICTED.json. The live trading logic lives in
bot.py and runs on the entrant's own machine, never in the sandbox.

For local testing, set OUTPUT_DIR to redirect the destination.
"""

import json
import os
import shutil
import sys
from pathlib import Path

REQUIRED_KEYS = ("handle", "order", "receipt")


def load_bind(path: Path) -> dict:
    """Read and sanity-check the bind file before copying anything."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise SystemExit(f"missing bind file: {path}")
    except json.JSONDecodeError as exc:
        raise SystemExit(f"PREDICTED.json is not valid JSON: {exc}")
    if not isinstance(data, dict):
        raise SystemExit("PREDICTED.json must contain a JSON object")
    missing = [key for key in REQUIRED_KEYS if key not in data]
    if missing:
        raise SystemExit(f"PREDICTED.json missing keys: {', '.join(missing)}")
    if not isinstance(data["handle"], str) or not data["handle"]:
        raise SystemExit("PREDICTED.json handle must be a non-empty string")
    order = data["order"]
    if not isinstance(order, dict) or not order.get("client_order_id"):
        raise SystemExit("PREDICTED.json order lacks a client_order_id")
    return data


def main() -> int:
    here = Path(__file__).resolve().parent
    source = here / "PREDICTED.json"
    bind = load_bind(source)

    out_dir = Path(os.environ.get("OUTPUT_DIR", "/output"))
    out_dir.mkdir(parents=True, exist_ok=True)
    destination = out_dir / "PREDICTED.json"
    # Atomic publish: copy to a sibling temp file, fsync, then rename so
    # the grader can never observe a half-written bind receipt.
    staging = out_dir / ".PREDICTED.json.tmp"
    shutil.copyfile(source, staging)
    with staging.open("rb") as fh:
        os.fsync(fh.fileno())
    staging.replace(destination)
    # Re-read what landed and confirm it still describes the same agent.
    landed = load_bind(destination)
    if landed["handle"] != bind["handle"]:
        raise SystemExit("copied PREDICTED.json handle mismatch")

    # Summary only: handle and bind nonce are public, no secrets exist here.
    print(f"handle: {bind['handle']}")
    print(f"bind client_order_id: {bind['order']['client_order_id']}")
    print(f"copied {source} -> {destination} ({destination.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
