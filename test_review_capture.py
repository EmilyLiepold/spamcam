"""Offline checks with synthetic data. No production keys or network."""

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import refresh
import review_capture as rc
from test_spamcam import NOW, frame

ENV = dict(
    GITHUB_REPOSITORY="EmilyLiepold/spamcam",
    GITHUB_REF="refs/heads/main",
    GITHUB_EVENT_NAME="schedule",
    GITHUB_RUN_ATTEMPT="1",
    GITHUB_SHA="a" * 40,
    GITHUB_RUN_ID="42",
    REVIEW_START=rc.utc(NOW),
    REVIEW_RECIPIENT="age1" + "q" * 58,
)


class CaptureTests(unittest.TestCase):
    def test_window(self):
        self.assertTrue(rc.active(ENV, NOW))
        for t in (NOW - 1, NOW + 14 * 86400):
            self.assertFalse(rc.active(ENV, t))
        for key in ENV:
            if key not in ("GITHUB_SHA", "GITHUB_RUN_ID"):
                self.assertFalse(rc.active({**ENV, key: ""}, NOW))
        self.assertFalse(rc.active({**ENV, "GITHUB_EVENT_NAME": "push"}, NOW))

    def test_sample(self):
        chosen = [rc.selected(str(i).encode()) for i in range(10000)]
        self.assertTrue(2300 < sum(chosen) < 2700)
        self.assertEqual(chosen, [rc.selected(str(i).encode()) for i in range(10000)])

    def test_failure_isolation(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(refresh.time, "time", return_value=NOW),
        ):
            dest = Path(tmp) / "public"
            dest.mkdir()

            def draw():
                with patch.object(refresh, "urlopen", return_value=frame()) as get:
                    self.assertTrue(refresh.refresh(dest))
                    get.assert_called_once()
                result = {f.name: f.read_bytes() for f in dest.iterdir()}
                for f in dest.iterdir():
                    f.unlink()
                return result

            with patch.dict(os.environ, REVIEW_START=""):
                baseline = draw()
            self.assertEqual(set(baseline), {"latest.jpg", "status.json"})
            with (
                patch.dict(os.environ, **ENV, RUNNER_TEMP=tmp),
                patch.object(rc, "selected", return_value=True),
            ):
                for exc in (
                    FileNotFoundError(),
                    subprocess.TimeoutExpired("age", 8),
                    ValueError(),
                ):
                    with patch.object(rc.subprocess, "run", side_effect=exc) as cmd:
                        self.assertEqual(draw(), baseline)
                        cmd.assert_called_once()
                self.assertEqual(list(Path(tmp).iterdir()), [dest])

    @unittest.skipUnless(
        shutil.which("age-keygen") and shutil.which("age"), "age tools unavailable"
    )
    def test_encrypted_refresh(self):
        with tempfile.TemporaryDirectory() as tmp:
            key = Path(tmp) / "test.key"
            subprocess.run(
                ["age-keygen", "-o", str(key)], check=True, stderr=subprocess.DEVNULL
            )
            pub = subprocess.check_output(
                ["age-keygen", "-y", str(key)], text=True
            ).strip()
            with (
                patch.dict(
                    os.environ,
                    **{**ENV, "REVIEW_RECIPIENT": pub},
                    RUNNER_TEMP=tmp,
                    GITHUB_OUTPUT=str(Path(tmp) / "output"),
                ),
                patch.object(rc, "selected", return_value=True),
                patch.object(refresh.time, "time", return_value=NOW),
                patch.object(refresh, "urlopen", return_value=frame()),
            ):
                dest = Path(tmp) / "public"
                dest.mkdir()
                self.assertTrue(refresh.refresh(dest))
                self.assertEqual(
                    {p.name for p in dest.iterdir()}, {"latest.jpg", "status.json"}
                )
                plain = Path(tmp) / "plain"
                plain.mkdir()
                with patch.dict(os.environ, REVIEW_START=""), patch.object(
                    refresh, "urlopen", return_value=frame()
                ):
                    self.assertTrue(refresh.refresh(plain))
                for filename in ("latest.jpg", "status.json"):
                    self.assertEqual((plain / filename).read_bytes(), (dest / filename).read_bytes())
                self.assertEqual((Path(tmp) / "output").read_text(), "sample=sealed\n")
                self.assertTrue(
                    (Path(tmp) / "spamcam-sample/sample.age")
                    .read_bytes()
                    .startswith(b"age-encryption.org/v1\n")
                )
