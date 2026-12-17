"""Offline tests for the ciphertext-only weekly collector."""

import hashlib
import io
import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from zipfile import ZipFile

import review_week as week

START = "2026-12-21T08:00:00Z"


def window(now="2026-12-28T13:37:00Z"):
    return week.trial_week(START, datetime.fromisoformat(now))


class WeeklyBundle(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dest = Path(tmp.name) / "week"
        self.run = {
            "id": 42,
            "path": ".github/workflows/pages.yml",
            "head_sha": "b" * 40,
            "head_branch": "main",
            "event": "schedule",
            "run_attempt": 1,
            "conclusion": "success",
            "repository": {"full_name": week.REPO},
            "head_repository": {"full_name": week.REPO},
        }
        self.item = {
            "id": 5,
            "name": "review-sample",
            "expired": False,
            "created_at": "2026-12-28T08:02:00Z",
            "workflow_run": {"id": 42, "head_branch": "main", "head_sha": "b" * 40},
        }
        self.cipher = b"age-encryption.org/v1\n-> X25519 fixture"
        self.archive({"sample.age": self.cipher})
        self.items = [self.item]

    def archive(self, files):
        buf = io.BytesIO()
        with ZipFile(buf, "w") as z:
            for k, v in files.items():
                z.writestr(k, v)
        self.raw = buf.getvalue()
        self.item.update(
            size_in_bytes=len(self.raw),
            digest="sha256:" + hashlib.sha256(self.raw).hexdigest(),
        )

    def api(self, path):
        if path == "runs/42":
            return json.dumps(self.run)
        if path == "artifacts/5/zip":
            return self.raw
        if path == "artifacts?name=review-sample&per_page=100&page=1":
            return json.dumps(
                {
                    "artifacts": [
                        dict(self.item, id=i + 20, expired=True) for i in range(100)
                    ]
                }
            )
        if path == "artifacts?name=review-sample&per_page=100&page=2":
            return json.dumps({"artifacts": self.items})
        self.fail(path)

    def test_trial_is_bounded(self):
        self.assertEqual(window()[0].date().isoformat(), "2026-12-21")
        self.assertEqual(
            window("2027-01-04T13:37:00Z")[0].date().isoformat(), "2026-12-28"
        )
        for now in (
            "2026-12-21T13:37:00Z",
            "2026-12-28T08:59:59Z",
            "2026-12-29T08:00:00Z",
            "2027-01-11T13:37:00Z",
        ):
            self.assertIsNone(window(now))
        self.assertIsNone(week.trial_week("", datetime.fromisoformat(START)))

    def test_pagination_upload_lag_and_exclusions(self):
        self.items.extend(
            [
                dict(self.item, id=6, created_at="2026-12-28T09:00:00Z"),
                dict(self.item, id=7, workflow_run={"head_branch": "other"}),
            ]
        )
        self.assertEqual(week.collect(window(), self.dest, self.api), 1)
        self.assertEqual((self.dest / "42.age").read_bytes(), self.cipher)
        index = json.loads((self.dest / "index.json").read_bytes())
        self.assertEqual(index["week"], "2026-12-21")
        self.assertEqual(
            index["entries"][0]["sha256"], hashlib.sha256(self.cipher).hexdigest()
        )

    def test_failed_run_no_bundle(self):
        self.run["conclusion"] = "failure"
        self.assertEqual(week.collect(window(), self.dest, self.api), 0)
        self.assertFalse(list(self.dest.iterdir()))

    def test_bad_provenance(self):
        self.run["event"] = "push"
        with self.assertRaisesRegex(ValueError, "provenance"):
            week.collect(window(), self.dest, self.api)

    def test_duplicate_run_never_finalizes(self):
        self.items.append(dict(self.item, id=6))
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            week.collect(window(), self.dest, self.api)
        self.assertFalse((self.dest / "index.json").exists())

    def test_digest_and_envelope(self):
        self.raw = self.raw[:-1] + b"x"
        with self.assertRaisesRegex(ValueError, "digest"):
            week.download(self.item, self.api)
        for files in (
            {"sample.age": b"plaintext"},
            {"sample.age": self.cipher, "extra": b"x"},
        ):
            self.archive(files)
            with self.assertRaises(ValueError):
                week.download(self.item, self.api)
