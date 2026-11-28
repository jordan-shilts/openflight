#!/usr/bin/env python3
"""Build the two copies of the shot-history page that ship.

    python3 embed.py HISTORY.json [--out DIR] [--generated-at ISO-TIME]

HISTORY.json holds {"shots": [...], "sessions": [...]}; a saved api/history answer
works as it is.

  dist/artifact.html  index.html with the data inside <script id="shot-data">, written as
                      page content only (no doctype/html wrapper), ready to publish as a
                      Claude artifact. It also opens straight from disk.
  dist/app.html       index.html with no data: the launch monitor serves it and the page
                      fetches api/history next to it.

Standard library only. Both files are pure ASCII, so they read the same whatever
charset a server or a file:// load assumes.
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
TEMPLATE = HERE / "index.html"
MAX_TEMPLATE_BYTES = 300_000        # index.html without data
MAX_ARTIFACT_BYTES = 16_000_000     # artifact page limit

SLOT = re.compile(r'(<script id="shot-data" type="application/json">)(.*?)(</script>)', re.S)
PREAMBLE_END = re.compile(r"^<!-- standalone-preamble-end.*?-->\n", re.M)
BACKSLASH = chr(92)


class BuildError(Exception):
    """Something about the template or the data stops the build."""


def read_template() -> str:
    raw = TEMPLATE.read_bytes()
    if len(raw) > MAX_TEMPLATE_BYTES:
        raise BuildError(f"index.html is {len(raw):,} bytes; the limit without data is {MAX_TEMPLATE_BYTES:,}.")
    try:
        text = raw.decode("ascii")
    except UnicodeDecodeError as err:
        line = raw.count(b"\n", 0, err.start) + 1
        raise BuildError(
            f"index.html line {line} has a non-ASCII character. Use an HTML entity or a JS escape instead."
        ) from err
    if len(SLOT.findall(text)) != 1:
        raise BuildError('index.html must hold exactly one <script id="shot-data" type="application/json"> block.')
    if len(PREAMBLE_END.findall(text)) != 1:
        raise BuildError("index.html must hold exactly one standalone-preamble-end comment line.")
    return text


def finite(value):
    """JSON has no NaN or Infinity; the page treats null as 'no value'."""
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, list):
        return [finite(v) for v in value]
    if isinstance(value, dict):
        return {k: finite(v) for k, v in value.items()}
    return value


def read_history(path: Path, generated_at: str | None) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except OSError as err:
        raise BuildError(f"Cannot read {path}: {err.strerror}.") from err
    except json.JSONDecodeError as err:
        raise BuildError(f"{path} is not valid JSON: {err}.") from err
    if not isinstance(data, dict) or not isinstance(data.get("shots"), list):
        raise BuildError(f'{path} must be an object with a "shots" list.')
    sessions = data.get("sessions")
    if sessions is None:
        sessions = []
    if not isinstance(sessions, list):
        raise BuildError(f'"sessions" in {path} must be a list.')
    stamp = generated_at or data.get("generated_at") or datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    try:
        datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
    except ValueError as err:
        raise BuildError(f"generated_at {stamp!r} is not an ISO date and time.") from err
    return finite({"shots": data["shots"], "sessions": sessions, "generated_at": stamp})


def script_safe_json(payload: dict) -> str:
    """Compact ASCII JSON that cannot close the <script> element it sits in."""
    text = json.dumps(payload, ensure_ascii=True, separators=(",", ":"), allow_nan=False)
    for char in "<>&":
        text = text.replace(char, f"{BACKSLASH}u{ord(char):04x}")
    return text


def fill(template: str, data_json: str) -> str:
    return SLOT.sub(lambda m: m.group(1) + data_json + m.group(3), template, count=1)


def build(history: Path, out_dir: Path, generated_at: str | None) -> list[tuple[Path, int]]:
    template = read_template()
    payload = read_history(history, generated_at)

    # The artifact publisher wraps the page in its own doctype/head/body, so that copy
    # starts after the standalone preamble.
    artifact = fill(template[PREAMBLE_END.search(template).end():], script_safe_json(payload))
    app = fill(template, "")

    if len(artifact) > MAX_ARTIFACT_BYTES:
        raise BuildError(f"artifact.html would be {len(artifact):,} bytes; the limit is {MAX_ARTIFACT_BYTES:,}.")

    out_dir.mkdir(parents=True, exist_ok=True)
    written = []
    for name, text in (("artifact.html", artifact), ("app.html", app)):
        target = out_dir / name
        target.write_text(text, encoding="ascii", newline="\n")
        written.append((target, len(text)))
    print(f"{len(payload['shots'])} shots, {len(payload['sessions'])} sessions, generated_at {payload['generated_at']}")
    for target, size in written:
        print(f"wrote {target} ({size:,} bytes)")
    return written


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Write dist/artifact.html (data embedded) and dist/app.html (live).")
    parser.add_argument("history", type=Path, help='JSON file with {"shots": [...], "sessions": [...]}')
    parser.add_argument("--out", type=Path, default=HERE / "dist", help="output folder (default: dist next to this script)")
    parser.add_argument("--generated-at", help="ISO time to record as generated_at (default: the file's own, else now)")
    args = parser.parse_args(argv)
    try:
        build(args.history, args.out, args.generated_at)
    except BuildError as err:
        print(f"embed.py: {err}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
