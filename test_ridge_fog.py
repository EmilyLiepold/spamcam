"""Offline regression checks with synthetic visibility profiles."""

import unittest

from PIL import Image

import spamcam as sc


class RidgeFogTests(unittest.TestCase):
    def test_local_visibility_can_differ_from_ridges(self):
        p = dict(daylight=0.85, cloud_bank=0.0, valley_glow=0.0, local_fog=0.2)
        self.assertEqual(sc.ridge_fog(p, 0.5, 0.6, 1.8), 0.83)
        for detail in [(2, 0.6, 1.8), (0.5, 2, 3), (0.5, 0.6, 0.7)]:
            self.assertEqual(sc.ridge_fog(p, *detail), p["local_fog"])
        for guard in [dict(daylight=0.2), dict(cloud_bank=1), dict(valley_glow=1),
                      dict(local_fog=1)]:
            case = dict(p, **guard)
            self.assertEqual(sc.ridge_fog(case, 0.5, 0.6, 1.8), case["local_fog"])

    def test_unchanged_near_ground(self):
        # A band of sharply striped grass under smooth hills.
        camera = Image.new("RGB", (259, 152), "#989898")
        for x in range(50, 170, 12):
            camera.paste("#393932", (x, 111, x + 6, 134))
        p = sc.read_light(camera)
        self.assertGreater(p["fog"], p["local_fog"])
        scene = sc.Landscape.__new__(sc.Landscape)
        scene.p, scene.fog = p, p["local_fog"]
        scene.light, scene.pine_patch = p["daylight"], None
        scene.src = camera.resize((324, 190))
        scene.im = Image.new("RGB", (324, 180), "#193b24")
        near = scene.im.copy()
        scene.apply_mist(near, scene.fog)
        scene.mist()
        self.assertNotEqual(near.getpixel((100, 90)), scene.im.getpixel((100, 90)))
        bottom = (0, 176, 324, 180)
        self.assertEqual(near.crop(bottom).tobytes(), scene.im.crop(bottom).tobytes())

    def test_opacity_is_monotone(self):
        weights = [sc.foreground_weight(i, 2160) for i in range(2160)]
        self.assertEqual(weights, sorted(weights))
        self.assertEqual((weights[0], weights[1080], weights[-1]), (0, 0, 255))
