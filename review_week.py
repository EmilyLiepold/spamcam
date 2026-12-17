"""Group existing encrypted samples for one connector download. No private keys."""

import argparse
import hashlib
import io
import json
import os
import re
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zipfile import ZipFile
from zoneinfo import ZoneInfo

REPO = "EmilyLiepold/spamcam"
LIMIT = 10 * 1024 * 1024
PACIFIC = ZoneInfo("America/Los_Angeles")


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def api(path):
    return subprocess.run(
        ["gh", "api", f"repos/{REPO}/actions/{path}"],
        stdout=subprocess.PIPE,
        check=True,
        timeout=45,
    ).stdout


def trial_week(start, now):
    """Only the first two Mondays after a Pacific Monday midnight start."""
    if not start:
        return None
    first = (
        datetime.strptime(start, "%Y-%m-%dT%H:%M:%SZ")
        .replace(tzinfo=timezone.utc)
        .astimezone(PACIFIC)
    )
    require(
        first.weekday() == 0 and first.time() == datetime.min.time(),
        "Expected a Pacific Monday midnight trial start",
    )
    for n in (1, 2):
        end = first + timedelta(weeks=n)
        # Allow delayed uploads and a same-day manual retry.
        if end + timedelta(hours=1) <= now < end + timedelta(days=1):
            return end - timedelta(weeks=1), end
    return None


def artifacts(name, get):
    page = 1
    seen = set()
    while True:
        items = json.loads(get(f"artifacts?name={name}&per_page=100&page={page}"))[
            "artifacts"
        ]
        for item in items:
            require(
                item["name"] == name and item["id"] not in seen,
                "Unstable artifact list",
            )
            seen.add(item["id"])
            if not item["expired"]:
                yield item
        if len(items) < 100:
            return
        page += 1


def download(item, get):
    require(0 < item["size_in_bytes"] <= LIMIT, "Unexpected archive size")
    raw = get(f"artifacts/{int(item['id'])}/zip")
    require(
        len(raw) == item["size_in_bytes"]
        and item["digest"] == "sha256:" + hashlib.sha256(raw).hexdigest(),
        "Invalid archive digest",
    )
    with ZipFile(io.BytesIO(raw)) as z:
        require(
            z.namelist() == ["sample.age"]
            and z.getinfo("sample.age").file_size <= LIMIT,
            "Unexpected archive layout",
        )
        cipher = z.read("sample.age")
    require(
        cipher.startswith(b"age-encryption.org/v1\n-> X25519 "), "Unexpected envelope"
    )
    return cipher


def collect(window, dest, get=api):
    start, end = window
    rows = []
    seen = set()
    dest.mkdir(mode=0o700)
    for item in artifacts("review-sample", get):
        created = datetime.fromisoformat(item["created_at"])
        # Exact capture time is encrypted. Filter the margins again on receipt.
        if not start - timedelta(minutes=5) <= created < end + timedelta(hours=1):
            continue
        ref = item["workflow_run"]
        if ref["head_branch"] != "main":
            continue
        rid = int(ref["id"])
        revision = ref["head_sha"]
        run = json.loads(get(f"runs/{rid}"))
        require(
            run["id"] == rid
            and run["path"] == ".github/workflows/pages.yml"
            and run["repository"]["full_name"]
            == run["head_repository"]["full_name"]
            == REPO
            and run["head_branch"] == "main"
            and run["event"] == "schedule"
            and run["head_sha"] == revision
            and re.fullmatch("[0-9a-f]{40}", revision)
            and run["run_attempt"] == 1,
            "Unexpected sample provenance",
        )
        if run["conclusion"] != "success":
            continue
        require(rid not in seen, "Duplicate sample run")
        seen.add(rid)
        cipher = download(item, get)
        (dest / f"{rid}.age").write_bytes(cipher)
        rows.append(
            {
                "run": rid,
                "revision": revision,
                "created_at": item["created_at"],
                "artifact": item["id"],
                "sha256": hashlib.sha256(cipher).hexdigest(),
            }
        )
    if rows:
        index = {"version": 1, "week": start.date().isoformat(), "entries": rows}
        (dest / "index.json").write_text(json.dumps(index))
    return len(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check-synthetic", action="store_true")
    if parser.parse_args().check_synthetic:
        item = next(artifacts("review-test", api), None)
        if item:
            download(item, api)
            print("Synthetic download and digest verified")
        else:
            print("No unexpired synthetic artifact available")
        return
    window = trial_week(os.environ.get("REVIEW_START"), datetime.now(timezone.utc))
    if window and collect(window, Path(os.environ["RUNNER_TEMP"]) / "review-week"):
        with open(os.environ["GITHUB_OUTPUT"], "a") as f:
            f.write("ready=yes\n")
    else:
        print("No completed trial week with eligible samples")


if __name__ == "__main__":
    main()
