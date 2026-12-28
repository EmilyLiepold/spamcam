"""Offline checks of the procedural renderer and the public image refresh cycle."""

import json
import sys
import tempfile
import unittest
from contextlib import redirect_stderr
from email.message import Message
from email.utils import formatdate
from io import BytesIO, StringIO
from pathlib import Path
from unittest.mock import Mock, call, patch
from urllib.error import HTTPError, URLError

from PIL import Image

import refresh
import spamcam

NOW = 1800000000


def frame(stamp=NOW, sky="#78b7da"):
    camera = Image.new("RGB", (648, 380), sky)
    camera.paste("#776440", (0, 155, 648, 380))
    response = BytesIO()
    camera.save(response, "JPEG")
    response.seek(0)
    response.status = 200
    response.headers = Message()
    response.headers["Content-Type"] = "image/jpeg"
    response.headers["Last-Modified"] = formatdate(stamp, usegmt=True)
    return response


class SpamCamTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.image = self.folder / "latest.jpg"

    def update(self, reply, state, now=NOW):
        with patch.object(refresh, "urlopen", side_effect=[reply]) as request, patch.object(
            refresh.time, "time", return_value=now
        ), redirect_stderr(StringIO()):
            self.assertEqual(refresh.refresh(self.folder), state == "fresh")
            request.assert_called_once()
        self.status = json.loads((self.folder / "status.json").read_text(encoding="utf-8"))
        self.assertEqual(set(self.status), {"state", "checked_at", "updated_at"})
        self.assertEqual(self.status["state"], state)
        self.assertEqual(self.status["checked_at"], refresh.utc(now))
        return request.call_args.args[0]

    def test_first_run_rejects_stale_frame(self):
        with patch.object(sys, "argv", ["refresh.py", "--out", str(self.folder)]), patch.object(
            refresh, "urlopen", return_value=frame(NOW - refresh.MAX_AGE - 1)
        ), patch.object(refresh.time, "time", return_value=NOW), redirect_stderr(StringIO()):
            self.assertEqual(refresh.main(), 1)
        self.assertFalse(self.image.exists())
        status = json.loads((self.folder / "status.json").read_text(encoding="utf-8"))
        self.assertEqual(status["state"], "error")
        self.assertIsNone(status["updated_at"])

    def test_conditional_refresh_and_staleness(self):
        request = self.update(frame(), "fresh")
        self.assertIsNone(request.get_header("If-modified-since"))
        self.assertEqual(self.status["updated_at"], refresh.utc(NOW))
        self.assertEqual({p.name for p in self.folder.iterdir()}, {"latest.jpg", "status.json"})
        original = self.image.read_bytes()
        for age, state in [(300, "fresh"), (1500, "stale")]:
            unchanged = HTTPError(refresh.URL, 304, "Not Modified", {}, None)
            request = self.update(unchanged, state, now=NOW + age)
            self.assertEqual(request.get_header("If-modified-since"), formatdate(NOW, usegmt=True))
            self.assertEqual(self.status["updated_at"], refresh.utc(NOW))
            self.assertEqual(self.image.read_bytes(), original)

    def test_bad_frames_preserve_last_good_image_then_recover(self):
        self.update(frame(), "fresh")
        original = self.image.read_bytes()
        truncated = frame()
        truncated.truncate(65)
        html = frame()
        html.headers.replace_header("Content-Type", "text/html")
        missing_date = frame()
        del missing_date.headers["Last-Modified"]
        failures = [frame(NOW - 300), frame(NOW + 600), truncated, html, missing_date]
        for failure in failures:
            with self.subTest(failure=failure):
                self.update(failure, "error")
                self.assertEqual(self.status["updated_at"], refresh.utc(NOW))
                self.assertEqual(self.image.read_bytes(), original)
        self.update(frame(NOW + 300, "#080b12"), "fresh", now=NOW + 300)
        self.assertEqual(self.status["updated_at"], refresh.utc(NOW + 300))
        self.assertNotEqual(self.image.read_bytes(), original)
        with Image.open(self.image) as result:
            self.assertEqual(result.size, (3840, 2160))
            self.assertEqual(result.format, "JPEG")
            self.assertNotIn("parameters", result.info)
            result.verify()

    def test_timeout_then_read_reset_renders_and_samples_once(self):
        interrupted = frame()
        interrupted.read = Mock(side_effect=ConnectionResetError())
        with (
            patch.object(refresh, "urlopen", side_effect=[
                URLError(TimeoutError("timed out")), interrupted, frame(),
            ]) as request,
            patch.object(refresh.time, "sleep") as sleep,
            patch.object(refresh.time, "time", return_value=NOW),
            patch.object(refresh, "render", wraps=spamcam.render) as render,
            patch.dict(refresh.os.environ, REVIEW_START=refresh.utc(NOW)),
            patch("review_capture.capture") as capture,
            redirect_stderr(StringIO()),
        ):
            self.assertTrue(refresh.refresh(self.folder))
        self.assertTrue(interrupted.closed)
        self.assertEqual(request.call_count, 3)
        self.assertEqual(sleep.call_args_list, [call(2), call(4)])
        render.assert_called_once()
        self.assertEqual(render.call_args.kwargs, {"stamp": NOW})
        capture.assert_called_once()
        self.assertTrue(self.image.is_file())

    def test_exhausted_retries_keep_last_good_image(self):
        self.update(frame(), "fresh")
        original = self.image.read_bytes()
        with (
            patch.object(refresh, "urlopen", side_effect=TimeoutError()) as request,
            patch.object(refresh.time, "sleep") as sleep,
            patch.object(refresh.time, "time", return_value=NOW + 120),
            redirect_stderr(StringIO()),
        ):
            self.assertFalse(refresh.refresh(self.folder))
        self.assertEqual(request.call_count, 3)
        self.assertEqual(sleep.call_args_list, [call(2), call(4)])
        self.assertEqual(self.image.read_bytes(), original)
        status = json.loads((self.folder / "status.json").read_text())
        self.assertEqual(status["state"], "error")
        self.assertEqual(status["updated_at"], refresh.utc(NOW))

    def test_retry_keeps_conditional_header_and_stops_on_304(self):
        unavailable = HTTPError(refresh.URL, 503, "Unavailable", {}, BytesIO())
        unchanged = HTTPError(refresh.URL, 304, "Not Modified", {}, BytesIO())
        with (
            patch.object(refresh, "urlopen", side_effect=[unavailable, unchanged]) as request,
            patch.object(refresh.time, "sleep") as sleep,
            redirect_stderr(StringIO()),
        ):
            self.assertEqual(refresh.fetch(self.image, NOW), NOW)
        self.assertTrue(unavailable.closed and unchanged.closed)
        self.assertEqual(request.call_count, 2)
        sleep.assert_called_once_with(2)
        for args, kwargs in request.call_args_list:
            self.assertEqual(args[0].get_header("If-modified-since"), formatdate(NOW, usegmt=True))
            self.assertEqual(kwargs["timeout"], 15)

    def test_do_not_retry_permanent_errors_or_server_requested_delays(self):
        for exc in [
            HTTPError(refresh.URL, 404, "Not Found", {}, None),
            HTTPError(refresh.URL, 429, "Too Many Requests", {}, None),
            HTTPError(refresh.URL, 503, "Unavailable", {"Retry-After": "120"}, None),
            URLError("invalid certificate"),
        ]:
            with self.subTest(exc=exc), patch.object(refresh.time, "sleep") as sleep:
                self.update(exc, "error")
                sleep.assert_not_called()

    def test_renderer_timeout_does_not_refetch(self):
        with patch.object(refresh, "render", side_effect=TimeoutError()):
            self.update(frame(), "error")

    def test_wrong_camera_shape(self):
        with self.assertRaises(ValueError):
            spamcam.render(Image.new("RGB", (480, 480)))

    def test_repeatability_and_meadow(self):
        im = Image.new("RGB", (648, 380), "#698098")
        # A frame is sufficient. Rendering must work without a calibration file.
        with patch.object(Path, "read_text", side_effect=AssertionError("Unexpected file read")):
            a = spamcam.render(im)
        b = spamcam.render(im)
        self.assertEqual(a.tobytes(), b.tobytes())
        im.paste("#121322", (240, 290, 648, 340))
        c = spamcam.render(im)
        self.assertGreater(
            c.info["parameters"]["meadow_shadow"], a.info["parameters"]["meadow_shadow"]
        )

    def test_sky_changes_with_new_frame(self):
        with Image.open(frame()) as day, Image.open(frame(sky="#080b12")) as night:
            before = spamcam.read_light(day)
            after = spamcam.read_light(night)
        self.assertLess(after["sky_light"], before["sky_light"])
        self.assertEqual(after["daylight"], before["daylight"])

    def test_city_glow_leaves_dark_hills_dark(self):
        camera = Image.new("RGB", (259, 152), "#0a0a0a")
        camera.paste("#74839a", (0, 0, 259, 60))
        before = spamcam.read_light(camera)
        camera.paste("#fff8e3", (10, 63, 105, 74))
        after = spamcam.read_light(camera)
        self.assertGreater(after["valley_glow"], before["valley_glow"])
        self.assertLess(after["sky_light"], before["sky_light"])
        self.assertEqual(after["daylight"], before["daylight"])
        self.assertLess(after["daylight"], 0.1)


if __name__ == "__main__":
    unittest.main()
