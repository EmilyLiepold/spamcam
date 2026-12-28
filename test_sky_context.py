"""Synthetic light checks and independent geometric reference points."""

import json
import math
import unittest
from datetime import datetime, timezone

from PIL import Image

import spamcam
from sky_context import apply_light, capture_time, geometry


class SkyTests(unittest.TestCase):
    def test_camera_time(self):
        self.assertEqual(
            capture_time("2026-12-28T01:26:00Z"),
            capture_time("2026-12-27T17:26:00-08:00"),
        )
        with self.assertRaises(ValueError):
            capture_time("2026-12-28T01:26:00")

    def test_reference_positions(self):
        # Independent Astropy builtin ephemeris, topocentric, pressure zero.
        for iso, sun_alt, sun_az, moon_alt, moon_az in [
            ("2026-06-21T20:00:00Z", 75.98, 171.97, -2.31, 91.43),
            ("2026-12-24T08:00:00Z", -76.01, 354.26, 78.23, 152.59),
        ]:
            sky = geometry(capture_time(iso))
            for key, expected in zip(
                ("sun_alt", "sun_az", "moon_alt", "moon_az"),
                (sun_alt, sun_az, moon_alt, moon_az),
            ):
                self.assertAlmostEqual(sky[key], expected, delta=0.05)
        self.assertGreater(
            geometry(capture_time("2026-12-24T08:00:00Z"))["moon_fraction"], 0.99
        )
        self.assertLess(
            geometry(capture_time("2026-12-09T01:00:00Z"))["moon_fraction"], 0.01
        )

    def test_cycles_are_continuous(self):
        for date in (
            "2026-01-01T00:00:00Z",
            "2026-03-08T10:00:00Z",
            "2026-11-01T09:00:00Z",
            "2026-12-09T01:00:00Z",
        ):
            t = capture_time(date)
            before, after = geometry(t - 1), geometry(t + 1)
            for name in ("day", "lunation", "year"):
                x, y = name + "_cos", name + "_sin"
                self.assertAlmostEqual(math.hypot(before[x], before[y]), 1, places=6)
                self.assertLess(
                    math.hypot(before[x] - after[x], before[y] - after[y]), 0.001
                )

    def test_season_and_sunset(self):
        p = dict(
            fog=0, cloud_bank=0, snow_tone=0, daylight=0.8, warmth=0.4, greenery=0.5
        )
        spring = geometry(capture_time("2026-03-20T20:00:00Z"))
        autumn = geometry(capture_time("2026-09-23T20:00:00Z"))
        self.assertGreater(apply_light(p, spring)["greenery"], 0.5)
        self.assertLess(apply_light(p, autumn)["greenery"], 0.5)
        self.assertEqual(apply_light(dict(p, snow_tone=1), spring)["greenery"], 0.5)
        for az in (90, 270):
            lit = apply_light(p, dict(spring, sun_alt=-2, sun_az=az))
            self.assertEqual(lit["sunset_light"] > 0, az == 270)
            self.assertEqual(lit["moonlight"], 0)

    def test_moonlight_gates_and_weather(self):
        p = dict(
            fog=0,
            cloud_bank=0,
            snow_tone=0,
            daylight=0.2,
            warmth=0.1,
            greenery=0.4,
            valley_glow=0.25,
        )
        night = geometry(capture_time("2026-12-24T08:00:00Z"))
        self.assertGreater(apply_light(p, night)["moonlight"], 0.9)
        for change in [dict(moon_alt=-1), dict(moon_fraction=0), dict(sun_alt=1)]:
            self.assertEqual(apply_light(p, dict(night, **change))["moonlight"], 0)
        for key in ("fog", "cloud_bank"):
            hidden = apply_light(dict(p, **{key: 1}), night)
            self.assertEqual(hidden["moonlight"], 0)
            self.assertEqual(hidden["valley_glow"], 0.25)
            self.assertEqual(hidden[key], 1)
        self.assertNotIn("astronomy", p)

    def test_timed_light_reaches_the_drawing(self):
        src = Image.new("RGB", (259, 152), "#141c25")
        src.paste("#7594a8", (0, 0, 259, 58))
        src.paste("#fff8e3", (10, 63, 105, 74))
        plain = spamcam.render(src)
        timed = spamcam.render(src, stamp=capture_time("2026-12-24T08:00:00Z"))
        self.assertEqual(plain.size, timed.size)
        self.assertNotEqual(plain.tobytes(), timed.tobytes())
        self.assertEqual(
            plain.info["parameters"]["valley_glow"],
            timed.info["parameters"]["valley_glow"],
        )

    def test_untimed_input_and_determinism(self):
        src = Image.new("RGB", (259, 152), "#677687")
        stamp = datetime(2026, 12, 24, 8, tzinfo=timezone.utc).timestamp()
        original = spamcam.read_light(src)
        self.assertNotIn("astronomy", original)
        first = spamcam.read_light(src, stamp=stamp)
        self.assertEqual(first, spamcam.read_light(src, stamp=stamp))
        json.dumps(first, allow_nan=False)
        for k in ("fog", "local_fog", "cloud_bank", "snow_tone", "valley_glow"):
            self.assertEqual(first[k], original[k])
