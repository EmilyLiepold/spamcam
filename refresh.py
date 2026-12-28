"""Publish Lick Observatory HamCam 1 artwork, once or every 5+ minutes."""

import argparse
import json
import os
import sys
import tempfile
import time
from datetime import datetime, timezone
from email.utils import formatdate, parsedate_to_datetime
from http.client import IncompleteRead
from io import BytesIO
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from PIL import Image

from spamcam import render

URL = "https://mthamilton.ucolick.org/hamcam/Cam1.ts.JPG"
MAX_AGE = 20 * 60
MAX_BYTES = 8 * 1024 * 1024
RETRY_DELAYS = (2, 4)


def utc(seconds):
    return datetime.fromtimestamp(seconds, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def publish(path, write):
    """Readers of this file always see a complete version, even during writes."""
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        name = Path(tmp.name)
        try:
            write(tmp)
            tmp.close()
            name.chmod(0o644)
            os.replace(name, path)
        finally:
            name.unlink(missing_ok=True)


def download_once(headers, previous):
    with urlopen(Request(URL, headers=headers), timeout=15) as response:
        if response.status != 200 or response.headers.get_content_type() != "image/jpeg":
            raise ValueError("Camera did not return a JPEG")
        modified = parsedate_to_datetime(response.headers.get("Last-Modified", ""))
        if modified.tzinfo is None:
            raise ValueError("Camera date has no time zone")
        stamp = modified.timestamp()
        if stamp > time.time() + 300:
            raise ValueError("Camera date is in the future. Check the system clock.")
        if previous is not None and stamp < previous:
            raise ValueError("Camera returned an older frame")
        if time.time() - stamp > MAX_AGE:
            raise ValueError("Camera frame is over 20 minutes old")
        data = response.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES or not data.endswith(b"\xff\xd9"):
            raise ValueError("Oversized or incomplete JPEG")
        return data, stamp


def transient(exc):
    if isinstance(exc, HTTPError):
        # Leave rate limits and server-directed delays to the next scheduled run.
        return exc.code in (408, 500, 502, 503, 504) and (
            not exc.headers or "Retry-After" not in exc.headers
        )
    cause = exc.reason if isinstance(exc, URLError) else exc
    return isinstance(cause, (TimeoutError, ConnectionError, IncompleteRead))


def fetch(image_path, previous):
    """Publish a valid new illustration and return its source modification time."""
    headers = {"User-Agent": "SpamCam/1.0", "Accept": "image/jpeg"}
    if previous is not None:
        headers["If-Modified-Since"] = formatdate(previous, usegmt=True)
    # Only repeat network I/O. Render, sample and publish at most once.
    for attempt in range(len(RETRY_DELAYS) + 1):
        try:
            data, stamp = download_once(headers, previous)
            break
        except (URLError, TimeoutError, ConnectionError, IncompleteRead) as exc:
            if isinstance(exc, HTTPError):
                exc.close()
                if exc.code == 304 and previous is not None:
                    return previous
            if attempt == len(RETRY_DELAYS) or not transient(exc):
                raise
            delay = RETRY_DELAYS[attempt]
            print(f"HamCam 1: {exc}. Retrying in {delay}s.", file=sys.stderr)
            time.sleep(delay)

    with Image.open(BytesIO(data), formats=["JPEG"]) as source:
        if source.width * source.height > 16_000_000:
            raise ValueError("Unexpectedly large camera frame")
        source.load()
        if stamp == previous:
            return previous
        art = render(source, stamp=stamp)
        if os.environ.get("REVIEW_START"):
            try:
                from review_capture import capture
                capture(data, source, art, stamp)
            except Exception:
                # Diagnostic failure cannot invalidate the illustration.
                print("Optional review sample skipped.", file=sys.stderr)
    publish(image_path, lambda out: art.save(out, "JPEG", quality=89, subsampling=0))
    return stamp


def refresh(directory):
    image = directory / "latest.jpg"
    status = directory / "status.json"
    previous = None
    if image.is_file() and status.is_file():
        try:
            old = json.loads(status.read_text(encoding="utf-8"))
            timestamp = datetime.strptime(old["updated_at"], "%Y-%m-%dT%H:%M:%SZ")
            previous = timestamp.replace(tzinfo=timezone.utc).timestamp()
        except (ValueError, KeyError, TypeError):
            pass  # Missing or damaged metadata: request an unconditional refresh.

    try:
        previous = fetch(image, previous)
        state = "fresh"
    except Exception as exc:
        print(f"HamCam 1: {exc}", file=sys.stderr)
        state = "error"
    now = time.time()
    if previous is not None and now - previous > MAX_AGE:
        state = "stale"
        print("HamCam 1: Saved image is over 20 minutes old", file=sys.stderr)
    record = dict(
        state=state,
        checked_at=utc(now),
        updated_at=utc(previous) if previous is not None else None,
    )
    payload = (json.dumps(record, indent=2) + "\n").encode()
    publish(status, lambda out: out.write(payload))
    return state == "fresh"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--out", type=Path, default=Path("public"), help="static directory (default: public)"
    )
    parser.add_argument("--watch", type=int, metavar="SECONDS", help="repeat every 300+ seconds")
    args = parser.parse_args()
    if args.watch is not None and args.watch < 300:
        parser.error("--watch must be at least 300 seconds")
    args.out.mkdir(parents=True, exist_ok=True)
    while True:
        try:
            ok = refresh(args.out)
        except OSError as exc:
            print(f"HamCam 1: {exc}", file=sys.stderr)
            ok = False
        if not args.watch:
            return 0 if ok else 1
        time.sleep(args.watch)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        pass
