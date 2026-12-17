"""Optional, time-limited encrypted diagnostic sample. Never store plaintext."""

import hashlib
import json
import os
import re
import subprocess
import time
from datetime import datetime, timedelta, timezone
from io import BytesIO
from math import log1p
from pathlib import Path
from zipfile import ZipFile

from PIL import Image, ImageChops, ImageFilter, ImageStat


def digest(data):
    return hashlib.sha256(data).hexdigest()


def utc(seconds):
    return datetime.fromtimestamp(seconds, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def active(env, now):
    if (
        env.get("GITHUB_REPOSITORY") != "EmilyLiepold/spamcam"
        or env.get("GITHUB_REF") != "refs/heads/main"
        or env.get("GITHUB_EVENT_NAME") != "schedule"
        or env.get("GITHUB_RUN_ATTEMPT") != "1"
        or not re.fullmatch(r"age1[0-9a-z]{58}", env.get("REVIEW_RECIPIENT", ""))
    ):
        return False
    try:
        start = datetime.strptime(
            env.get("REVIEW_START", ""), "%Y-%m-%dT%H:%M:%SZ"
        ).replace(tzinfo=timezone.utc)
    except ValueError:
        return False
    return start.timestamp() <= now < (start + timedelta(days=14)).timestamp()


def selected(data):
    return hashlib.sha256(data).digest()[0] < 64


def clip(x):
    return min(1.0, max(0.0, x))


def measure(image, landscape=None):
    if landscape:
        # Ignore the sky extension. Align the rest of the drawing in camera coordinates.
        w, h, extra = landscape
        box = (0, image.height * extra / (h + extra), image.width, image.height)
    else:
        box = (0, 0, image.width, image.width * 1360 / 2592)
    small = image.resize((192, 100), Image.Resampling.BILINEAR, box=box)
    light = small.convert("L")
    detail = ImageChops.difference(
        light.filter(ImageFilter.GaussianBlur(0.8)),
        light.filter(ImageFilter.GaussianBlur(3)),
    )

    def stats(box):
        r, g, b = ImageStat.Stat(small.crop(box)).mean
        return (
            ImageStat.Stat(light.crop(box)).mean[0],
            b - r,
            ImageStat.Stat(detail.crop(box)).mean[0],
        )

    sky, valley, hills, meadow = map(
        stats, [(6, 9, 185, 36), (6, 48, 85, 56), (53, 61, 169, 83), (76, 88, 131, 98)]
    )
    return {
        "Valley light": (valley[0] - hills[0]) / 100,
        "Sky versus valley": (sky[0] - valley[0]) / 100,
        "Meadow shadow": (meadow[0] - hills[0]) / 80,
        "Sky color": sky[1] / 100,
        "Valley color": valley[1] / 100,
        "Hill texture": log1p(hills[2]),
        "Valley texture": log1p(valley[2]),
    }


def score_pair(source, drawing, landscape=(2592, 1360, 98)):
    src = measure(source)
    art = measure(drawing, landscape)
    diff = {k: abs(src[k] - art[k]) for k in src}
    top = sorted(diff, key=diff.get, reverse=True)[:2]
    return dict(score=sum(diff[k] for k in top), top=top, p=drawing.info["parameters"])


def valley_check(source, p):
    """Independent visual cue: does luminance stay high below the western skyline?
    This is a flag for review, not a probability. The cutoffs are exploratory.
    """
    small = source.resize((259, 152), Image.Resampling.BOX)
    y = small.convert("L")

    def mean(box):
        return ImageStat.Stat(y.crop(box)).mean[0]

    valley = (6, 64, 100, 71)
    red, _, blue = ImageStat.Stat(small.crop(valley)).mean
    rim = mean((6, 54, 100, 60))
    floor = mean(valley)
    slope = mean((80, 105, 175, 127))
    # In daylight, look for a pale, bright band continuing past the ridge.
    # Strong blue haze, city lights or an obscured foreground confound this cue.
    evidence = min(
        clip((floor - rim + 20) / 25),
        clip((floor - 105) / 35),
        clip((floor - slope - 15) / 45),
        clip((85 - abs(blue - red)) / 30),
    )
    visible = min(
        clip((p["daylight"] - 0.15) / 0.3), 1 - p["valley_glow"], 1 - p["fog"]
    )
    delta = visible * (evidence - p["cloud_bank"])
    return dict(
        contrast=round(floor - rim, 1), cue=round(evidence, 4), gap=round(delta, 4)
    )


def diagnostics(source, art):
    from spamcam import H, T, W

    result = score_pair(source, art, (W, H, T))
    result.update(valley_check(source, result["p"]))
    return result


def seal(data, art, stamp, scores, env, synthetic=False):
    recipient = env["REVIEW_RECIPIENT"]
    if not re.fullmatch(r"age1[0-9a-z]{58}", recipient):
        raise ValueError("Expected one age X25519 recipient")
    revision = env["GITHUB_SHA"]
    if not re.fullmatch(r"[0-9a-f]{40}", revision):
        raise ValueError("Invalid revision")
    preview = BytesIO()
    small = art.copy()
    small.thumbnail((800, 450))
    small.save(preview, "JPEG", quality=89)
    files = {"frame.jpg": data, "preview.jpg": preview.getvalue()}
    record = dict(
        version=1,
        synthetic=synthetic,
        revision=revision,
        run=int(env["GITHUB_RUN_ID"]),
        stamp=utc(stamp),
        scorer=digest(Path(__file__).read_bytes()),
        hashes={name: digest(blob) for name, blob in files.items()},
        scores=scores,
    )
    payload = BytesIO()
    with ZipFile(payload, "w") as z:
        for name, blob in files.items():
            z.writestr(name, blob)
        z.writestr("record.json", json.dumps(record, allow_nan=False))
    # No shell, unencrypted temporary file, or fallback upload.
    cipher = subprocess.run(
        ["age", "-r", recipient],
        input=payload.getvalue(),
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        timeout=8,
        check=True,
    ).stdout
    if not cipher.startswith(b"age-encryption.org/v1\n"):
        raise ValueError("Encryption failed")
    folder = Path(env["RUNNER_TEMP"]) / "spamcam-sample"
    folder.mkdir(mode=0o700, exist_ok=False)
    staged = folder / "pending"
    staged.write_bytes(cipher)
    staged.replace(folder / "sample.age")


def capture(data, source, art, stamp):
    if not active(os.environ, time.time()) or not active(os.environ, stamp):
        return
    scores = diagnostics(source, art)
    if selected(data):
        seal(data, art, stamp, scores, os.environ)
        if os.environ.get("GITHUB_OUTPUT"):
            with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
                output.write("sample=sealed\n")


def synthetic():
    from spamcam import render

    data = BytesIO()
    Image.new("RGB", (648, 380), "#7198bb").save(data, "JPEG")
    with Image.open(BytesIO(data.getvalue())) as source:
        art = render(source)
        seal(
            data.getvalue(),
            art,
            time.time(),
            diagnostics(source, art),
            os.environ,
            True,
        )


if __name__ == "__main__":
    synthetic()
