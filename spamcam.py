#!/usr/bin/env python3
"""A little moving landscape after Lick Observatory's west-facing HamCam.
The west camera supplies the light. Terrain is drawn by hand.
Requires only Pillow. Run with --help for offline rendering.
"""

from __future__ import annotations
import argparse
import json
import math
import random
from pathlib import Path
from PIL import Image, ImageDraw, ImageFilter, ImageStat, ImageChops, ImageOps

W, H = 2592, 1360
T = 98  # extend the sky to frame the full landscape at 16:9
SIZE = (3840, 2160)
SCALE = 2  # draw at 5184 × 2916 before antialiasing down to UHD
R = Image.Resampling


def scaled(*coords):
    """Convert landscape coordinates to drawing pixels, leaving camera samples alone."""
    return tuple(round(v * SCALE) for v in coords)


def clamp(n, low=0.0, high=1.0):
    return max(low, min(high, n))


def rgb(c):
    return tuple(bytes.fromhex(c)) if isinstance(c, str) else c


def mix(a, b, t):
    t = clamp(t)
    return tuple(round(x + (y - x) * t) for x, y in zip(rgb(a), rgb(b)))


def ramp(stops, t):
    for (x, a), (y, b) in zip(stops, stops[1:]):
        if t <= y:
            return mix(a, b, (t - x) / (y - x))
    return rgb(stops[-1][1])


def luma(c):
    return (c[0] * 3 + c[1] * 6 + c[2]) / 10


def read_light(source, *, stamp=None):
    # Sample 10px cells, well clear of the yellow timestamp and edge vignette.
    small = source.resize((259, 152), R.BOX)

    p = refine_light(base_light(small), small)
    if stamp is not None:
        from sky_context import apply_light, geometry

        p = apply_light(p, geometry(stamp))
    return p


def base_light(small):
    def patch(x0, y0, x1, y1):
        return tuple(round(n) for n in ImageStat.Stat(small.crop((x0, y0, x1, y1))).mean)

    sky = patch(22, 12, 235, 25)
    edge = patch(50, 49, 210, 56)
    land = patch(65, 86, 220, 116)
    valley = patch(28, 65, 85, 71)
    field = patch(120, 122, 162, 130)
    # The camera uses automatic exposure. At night the valley can be whiter
    # than a midday sky. Meter the shaded foothills and meadow independently.
    near = patch(75, 102, 216, 119)
    ground = 0.35 * luma(near) + 0.25 * luma(land) + 0.4 * luma(field)
    light = clamp((ground - 10) / 80) ** 0.74
    glare = clamp((luma(valley) - 174) / 58) * clamp((35 - ground) / 20)
    sky_light = clamp(
        0.52 * light + 0.32 * clamp((luma(sky) - 63) / 88) + 0.31 * clamp((luma(edge) - 78) / 88)
    )
    sky_light *= 1 - 0.87 * glare
    sunset = patch(1, 45, 80, 57)
    warmth = (
        clamp((edge[0] - edge[2] + 9) / 103) * 0.65
        + clamp((sunset[0] - sunset[2] + 4) / 115) * 0.35
    )
    warmth *= clamp(sky_light * 3)
    pink = patch(22, 26, 232, 41)
    rose = clamp((pink[0] - pink[2] - 2) / 32) * clamp((edge[2] - edge[0]) / 24)
    blue = clamp((sky[2] - sky[0] - 7) / 140)
    green = clamp((field[1] - field[0] + 18) / 37)
    contrast = ImageStat.Stat(small.crop((20, 74, 218, 128)).convert("L")).stddev[0]
    relief = abs(luma(edge) - luma(valley))
    haze = clamp(1 - (0.65 * relief + 0.35 * contrast) / 55)
    valley_detail = ImageStat.Stat(small.crop((8, 59, 212, 76)).convert("L")).stddev[0]
    fog = (
        clamp((21 - valley_detail) / 14)
        * clamp((24 - contrast) / 13)
        * clamp((68 - abs(luma(edge) - luma(land))) / 42)
    )
    fog *= clamp((luma(land) - 20) / 23)
    if fog > 0.02:
        light *= 1 - fog * clamp((100 - luma(sky)) / 53)
        sky_light *= 1 - fog * clamp((100 - luma(sky)) / 53)
    strength = clamp((contrast - 10) / 28)
    # A bright, fairly neutral band in the valley over darker lower slopes.
    bank = patch(10, 66, 113, 74)
    deep = patch(12, 87, 112, 97)
    patch_luma = small.convert("L")
    texture = ImageChops.difference(patch_luma, patch_luma.filter(ImageFilter.GaussianBlur(2.5)))
    texture = ImageStat.Stat(texture.crop((3, 68, 118, 74))).mean[0]
    deck = clamp((luma(bank) - 99) / 29) * clamp((70 - (bank[2] - bank[0])) / 36)
    deck *= max(clamp((texture - 4.5) / 2.6), clamp((luma(deep) - luma(near) - 40) / 29))
    deck *= clamp((luma(bank) - luma(near) - 38) / 33) * (1 - glare) * (1 - fog)
    depth = deck * clamp((luma(deep) - luma(near) - 12) / 62)
    # Pale, cool, bright areas on the slopes can indicate snow, unlike
    # golden summer grass, which has a strong positive red/blue difference.
    snow = (
        clamp((field[2] - field[0] + 5) / 10)
        * clamp((luma(field) - 71) / 34)
        * clamp((contrast - 19) / 10)
    )
    p = {
        "sky_rgb": sky,
        "horizon_rgb": edge,
        "hills_rgb": land,
        "grass_rgb": field,
        "daylight": light,
        "sky_light": sky_light,
        "valley_glow": glare,
        "warmth": warmth,
        "rose_band": rose,
        "sky_blue": blue,
        "greenery": green,
        "haze": haze,
        "fog": fog,
        "cloud_bank": deck,
        "bank_depth": depth,
        "snow_tone": snow,
        "sunlit_contrast": strength,
    }
    return {k: round(v, 3) if isinstance(v, float) else v for k, v in p.items()}


def refine_light(p, small):
    """Distinguish fog, snow and city light using the texture of this frame."""
    gray = small.convert("L")
    fine = gray.filter(ImageFilter.GaussianBlur(0.8))
    broad = gray.filter(ImageFilter.GaussianBlur(2.4))
    ridges = ImageChops.difference(fine, broad)
    grain = ImageChops.difference(gray, fine)

    def detail(box):
        return max(
            0.0,
            ImageStat.Stat(ridges.crop(box)).mean[0]
            - 0.6 * ImageStat.Stat(grain.crop(box)).mean[0],
        )

    def average(box):
        return ImageStat.Stat(gray.crop(box)).mean[0]

    ctx = (5, 62, 115, 73)
    slopes = (38, 79, 212, 117)
    near_box = (55, 111, 169, 133)
    horizon = (15, 48, 190, 55)
    high = (14, 13, 226, 35)
    g = gray.crop(ctx)

    def fraction(im, minimum):
        return sum(im.histogram()[minimum:]) / (im.width * im.height)

    r, _, b = small.crop(near_box).split()
    cool = ImageChops.subtract(b, r, offset=128).point(lambda a: 255 * clamp((a - 121) / 9))
    white = ImageChops.darker(r, b).point(lambda a: 255 * clamp((a - 97) / 28))
    snow_area = ImageStat.Stat(ImageChops.multiply(white, cool)).mean[0] / 255
    valley = ImageStat.Stat(g)

    hi, rim, val, land, near = map(average, (high, horizon, ctx, slopes, near_box))
    valley_edges, hills, meadow = map(detail, (ctx, slopes, near_box))
    pine = detail((5, 97, 43, 131))
    clipped, std = fraction(g, 230), valley.stddev[0]
    step = average((10, 70, 112, 80)) - average((10, 83, 112, 94))
    depth = average((10, 82, 112, 96)) - average((90, 105, 175, 126))
    sky_variation = ImageStat.Stat(gray.crop(high)).stddev[0]

    def blue_excess(box):
        r, _, b = ImageStat.Stat(small.crop(box)).mean
        return b - r

    blue_sky, blue_rim, blue_valley = map(blue_excess, (high, horizon, ctx))

    # A clipped strip of lights, or a steep drop from a luminous valley
    # to black hills, can survive long exposures after dark.
    dark_slope = clamp((98 - near) / 62)
    sharp = clamp((step - 69) / 37) * clamp((val - 110) / 53)
    glare = max(clamp((clipped - 0.035) / 0.41), sharp) * dark_slope
    glare = max(glare, p["valley_glow"])
    glare *= 1 - 0.68 * clamp((p["warmth"] - 0.44) / 0.4) * clamp((hi - 132) / 53)
    # Low broad-scale contrast alone can describe a clear night. A
    # featureless valley *and* featureless hills indicate an obscured view.
    smooth = clamp((1.6 - hills) / 0.94) * clamp((2.0 - valley_edges) / 1.31)
    uniform = clamp((1.5 - meadow) / 0.88) * clamp((1.85 - hills) / 1.0)
    dusk = clamp((max(abs(rim - val), abs(hi - near)) - 40) / 63)
    obscured = smooth * (0.52 + 0.48 * uniform) * (1 - 0.80 * dusk)
    obscured = max(obscured, p["fog"] * 0.82)
    obscured = clamp((obscured - 0.04) * 1.20) * (1 - glare)
    # Sharp nearby grass under a blank horizon indicates partial haze.
    obscured *= 1 - 0.38 * clamp((meadow - 1.15) / 1.08)
    # Read snow from a wide region, away from reflective cottage roofs.
    # Reject fog, and keep exposed brown grass where a field is patchy.
    snow_weight = clamp((snow_area - 0.008) / 0.12)
    snow_weight *= clamp((meadow - 1.0) / 1.4) * (1 - 0.92 * obscured)
    # A bank of low clouds should have local variation, and be fairly
    # neutral in color. Avoid mistaking a warm clear horizon for a bank.
    texture = clamp((valley_edges - 2.45) / 1.65)
    neutral = clamp((65 - abs(blue_valley)) / 29)
    evidence = max(texture, clamp((depth - 55) / 23) * clamp((68 - near) / 42))
    deck = p["cloud_bank"] * (0.26 + 0.74 * evidence)
    deck *= neutral * (1 - glare) * (1 - obscured) * (1 - 0.95 * snow_weight)
    # Fast variations in stormy skies also travel over the ridge in
    # projection. Only boost the deck where the valley itself has texture.
    if sky_variation > 23:
        deck *= 1 - 0.66 * clamp((sky_variation - 23) / 10)
    deck = max(
        deck,
        clamp((valley_edges - 3.5) / 1.5)
        * clamp((val - 118) / 13)
        * clamp((std - 10) / 7)
        * clamp((blue_sky - 90) / 34)
        * clamp((55 - blue_valley) / 14)
        * (1 - glare),
    )
    deck = max(
        deck,
        clamp((depth - 30) / 20)
        * clamp((valley_edges - 2) / 1.3)
        * clamp((val - 120) / 26)
        * clamp((19 - std) / 6)
        * (1 - glare)
        * clamp((25 - sky_variation) / 12),
    )
    deck *= 1 - 0.76 * clamp((abs(blue_rim) - 22) / 30) * clamp((3.7 - valley_edges) / 1.4)
    deck *= 1 - 0.81 * clamp((-blue_rim - 41) / 28) * clamp((-blue_valley - 17) / 18)
    deck = max(
        deck,
        0.72
        * clamp((valley_edges - 3.5) / 0.85)
        * clamp((val - 115) / 15)
        * clamp((blue_sky - 92) / 34)
        * clamp((63 - blue_valley) / 9)
        * (1 - glare),
    )
    deck = clamp((deck - 0.14) / 0.82)
    p["bank_depth"] = deck * clamp((depth - 12) / 62)
    p["cloud_bank"] = deck
    p["fog"] = obscured
    p["snow_tone"] = snow_weight
    p["pine_detail"] = clamp((pine - 0.65) / 2.05)
    p["valley_glow"] = glare
    level = p["daylight"]
    level = level * (1 - glare) + min(0.145, level * 0.2 + 0.025) * glare
    # In gray-out conditions the local light is a better guide to the ink
    # than the high gain of a dark camera or the pale color of the clouds.
    level = level * (1 - obscured) + clamp((0.6 * near + 0.4 * hi - 51) / 95) * obscured
    p["daylight"] = level * clamp((max(near, land) - 10) / 6)
    p["sky_light"] = p["sky_light"] * (1 - 0.81 * glare) + 0.055 * glare
    p["warmth"] *= 1 - 0.8 * glare
    p["haze"] = max(p["haze"], obscured)
    p["snow_area"] = snow_area
    p["sky_variation"] = clamp((sky_variation - 9) / 28)
    p = {k: round(v, 4) if isinstance(v, float) else v for k, v in p.items()}
    p["local_fog"] = p["fog"]
    p["fog"] = ridge_fog(p, valley_edges, detail((38, 75, 212, 101)), meadow)
    return p


def ridge_fog(p, valley, middle, meadow):
    """A sharp meadow can remain visible below featureless distant hills."""
    flat = clamp((1.6 - max(valley, middle)) / 0.9)
    depth = clamp((meadow - middle - 0.2) / 0.75)
    light = clamp((p["daylight"] - 0.35) / 0.30)
    strength = flat * depth * light * (1 - p["cloud_bank"]) * (1 - p["valley_glow"])
    return max(p["local_fog"], round(0.83 * strength, 4))


def foreground_weight(row, height):
    """Ease from ridge to local visibility over the near slope in camera coordinates."""
    y = ((row + 0.5) / height * (H + T) - T) / 10
    t = clamp((y - 94) / 38)
    return round(255 * t * t * (3 - 2 * t))


def sky_art(src, p):
    # Estimate the sky from diffuse color, the vertical profile and the
    # shapes in the residual light.
    im = src.resize((432, 253), R.BOX)
    # Interpolate over the lettering in the top left of the camera image.
    for y in range(6, 18):
        row = Image.blend(im.crop((0, 5, 216, 6)), im.crop((0, 18, 216, 19)), (y - 5) / 13)
        im.paste(row, (0, y))
    band = Image.new("RGB", (432, 118))
    for x in range(432):
        top = 0
        y = int(102 - 7 * min(1, x / 188))
        ix = int(clamp(x, 2, 429))
        col = im.crop((ix, top, ix + 1, y)).resize((1, 118), R.BILINEAR)
        band.paste(col, (x, 0))

    band = band.filter(ImageFilter.GaussianBlur(1.08))
    base = band.resize((32, 20), R.BILINEAR).resize(band.size, R.BICUBIC)
    light, warm, blue = p["sky_light"], p["warmth"], p["sky_blue"]
    rose = p["rose_band"]
    top = mix(mix("71849c", "125088", blue), "443264", warm)
    mid = mix(mix("bec4c9", "69bfd2", blue), "f0756b", warm)
    bottom = mix(mix("f3e3d1", "ffe1a2", blue), "ffb747", warm)
    mid = mix(mid, "ffa796", rose)
    bottom = mix(bottom, "8daacb", rose)
    stops = [
        (0, top),
        (0.34, mix(top, mid, 0.57)),
        (0.61, mid),
        (0.88, mix(bottom, mid, 0.14)),
        (1, bottom),
    ]
    grad = Image.new("RGB", band.size)
    pen = ImageDraw.Draw(grad)
    for y in range(band.height):
        t = y / (band.height - 1)
        nocturne = mix("08152f", mix("634863", "e67b55", warm), t**3.4)
        c = mix(nocturne, ramp(stops, t), light)
        if p.get("sunset_light"):
            c = mix(c, "496995", 0.45 * p["sunset_light"] * (1 - t))
        pen.line((0, y, band.width, y), fill=c)
    blend = clamp(0.42 - 0.26 * blue + 0.07 * warm) * (0.12 + 0.88 * light)
    grad = Image.blend(grad, base, blend)
    # Cool diffuse moonlight, without inventing a disc or a city halo.
    if p.get("moonlight"):
        tint = mix("9bb4db", p["sky_rgb"], 0.65)
        grad = Image.blend(grad, Image.new("RGB", grad.size, tint), 0.045 * p["moonlight"])
    # Retain the sky's uneven light, especially in stormy or moonlit skies.
    gray = base.convert("L")
    detail = p["sky_variation"]
    if detail > 0.05 or p["valley_glow"] > 0.08:
        mean = ImageStat.Stat(gray).mean[0]
        strength = max(detail * 0.36, p["valley_glow"] * 0.53)
        tint = ImageOps.colorize(
            gray.point(lambda v: 128 + (v - mean) * 2.3),
            mix("040d22", "405577", light),
            mix("92617a", "ffebc3", light),
        )
        grad = Image.blend(grad, tint, strength)
    # Warm the sunlit end of a glowing horizon.
    horizon = clamp(warm + 0.35 * p.get("sunset_light", 0))
    lit = base.convert("L").point(lambda t: 195 * clamp((t - 147) / 75) * horizon)
    grad.paste((255, 191, 88), (0, 0, *band.size), lit)

    # Clouds are drawn with a few contour levels. A vertical ramp suppresses
    # edge artifacts at the very top.
    signal = band.convert("L")
    red, green, bl = band.split()
    reference = signal.filter(ImageFilter.GaussianBlur(16))
    dev = ImageChops.subtract(signal, reference, offset=128)
    chroma = ImageChops.subtract(bl, red)
    neutral = ImageChops.subtract(chroma.filter(ImageFilter.GaussianBlur(16)), chroma)
    dev = ImageChops.add(dev, neutral.point(lambda a: a * 0.29)).filter(
        ImageFilter.GaussianBlur(0.86)
    )
    soft = Image.new("L", band.size, 255)
    soft.paste(Image.linear_gradient("L").resize((432, 12)), (0, 0))
    bright = dev.point(lambda a: 0 if a < 139 else 69 if a < 149 else 130 if a < 167 else 184)
    shade = dev.point(lambda a: 0 if a > 116 else 59 if a > 103 else 112 if a > 84 else 155)
    bright = ImageChops.multiply(bright, soft)
    shade = ImageChops.multiply(shade, soft)
    c = mix("50476a", mix("fff7e0", "ffdb95", warm), clamp(light * 1.42))
    grad.paste(c, (0, 0, *band.size), bright)
    grad.paste(
        (255, 230, 133),
        (0, 0, *band.size),
        signal.point(lambda a: 165 * clamp((a - 198) / 41) * warm),
    )
    grad.paste(mix("111931", "414b71", light), (0, 0, *band.size), shade)
    p["bright_cloud_detail"] = round(ImageStat.Stat(bright).mean[0] / 255, 3)
    p["dark_cloud_detail"] = round(ImageStat.Stat(shade).mean[0] / 255, 3)

    # A compact, blown-out light source gets a soft halo and a crisp disc.
    hot = ImageChops.darker(red, green).point(lambda v: 255 if v >= 230 else 0)

    bounds = hot.getbbox()
    if bounds and light > 0.35:
        x, y, u, v = bounds
        count = ImageStat.Stat(hot).sum[0] / 255
        if (
            count > 110
            and p["valley_glow"] < 0.55
            and u - x < 113
            and v - y < 104
            and count > 0.49 * (u - x) * (v - y)
            and 0.5 < (v - y) / (u - x) < 1.9
        ):
            cx, cy = (x + u) / 2, (y + v) / 2
            radius = clamp(math.sqrt(count / math.pi) * 0.31, 4, 14)
            p["sun_position"] = [round(cx / 432, 3), round(cy / 118, 3)]
            glow = Image.new("L", band.size)
            ImageDraw.Draw(glow).ellipse(
                (cx - radius * 2, cy - radius * 2, cx + radius * 2, cy + radius * 2), fill=230
            )
            grad.paste(
                (255, 224, 140),
                (0, 0, *band.size),
                glow.filter(ImageFilter.GaussianBlur(radius * 1.45)),
            )
            # Remove false cloud contours where the camera sensor clips.
            glow = Image.new("L", band.size)
            ImageDraw.Draw(glow).ellipse(
                (cx - 3.4 * radius, cy - 3.4 * radius, cx + 3.4 * radius, cy + 3.4 * radius),
                fill=237,
            )
            grad.paste(
                (255, 206, 117),
                (0, 0, *band.size),
                glow.filter(ImageFilter.GaussianBlur(radius * 1.25)),
            )
            ImageDraw.Draw(grad).ellipse(
                (cx - radius, cy - 0.87 * radius, cx + radius, cy + 0.87 * radius),
                fill=(255, 251, 212),
            )
    if p["local_fog"] > 0.02:
        mist = mix("403953", mix("c6d6d1", "ffd4ab", p["warmth"]), p["daylight"])
        alpha = (
            Image.linear_gradient("L")
            .resize(band.size)
            .point(lambda t: 255 * p["local_fog"] * clamp(t / 200))
        )
        grad.paste(mist, (0, 0, *band.size), alpha)
    return grad.resize(scaled(W, T + 650), R.BICUBIC)


def smooth(points, n=1):
    for _ in range(n):
        out = [points[0]]
        for (x, y), (a, b) in zip(points, points[1:]):
            out.extend(
                [
                    (0.73 * x + 0.27 * a, 0.73 * y + 0.27 * b),
                    (0.27 * x + 0.73 * a, 0.27 * y + 0.73 * b),
                ]
            )
        out.append(points[-1])
        points = out
    return points


def points(data):
    if not isinstance(data, str):
        return data
    a = list(map(float, data.split()))
    if len(a) % 2:
        raise ValueError("Odd coordinate count: " + data)
    return list(zip(a[::2], a[1::2]))


class Landscape:
    def __init__(self, src, *, stamp=None):
        self.p = p = read_light(src, stamp=stamp)
        self.im = Image.new("RGB", scaled(W, H + T))
        self.im.paste(sky_art(src, p), (0, 0))
        self.pen = ImageDraw.Draw(self.im)
        self.r = random.Random(1888)
        self.light = p["daylight"]
        self.fog = p["local_fog"]
        self.far = mix("403953", mix("c6d6d1", "ffd4ab", p["warmth"]), self.light)
        self.grass = mix(mix("f4a639", "99b24f", p["greenery"]), "d9dfeb", 0.47 * p["snow_tone"])
        self.gleam = mix(mix("ffdf83", "d6d57c", p["greenery"]), "fff5e9", p["snow_tone"])
        self.src = src.resize((324, 190), R.BOX).filter(ImageFilter.GaussianBlur(1.8))
        self.cache = {}

    def color(self, c):
        # Change the entire drawing's ink palette as light fades.
        if c not in self.cache:
            lit = rgb(c)
            f = luma(lit) / 255
            dusk = mix(
                lit, ("ed8551" if f > 0.53 else "663853"), self.p["warmth"] * (0.15 + f * 0.42)
            )
            gray = mix("233b48", "dad9cb", f)
            cool = mix(dusk, gray, 0.22 * (1 - self.p["sunlit_contrast"]))
            night = mix("061124", mix("393f68", "603c64", self.p["warmth"]), f**1.6)
            if self.p.get("moonlight"):
                night = mix(night, "839fc4", 0.05 * self.p["moonlight"])
            self.cache[c] = mix(night, cool, self.light**1.25)
        return self.cache[c]

    def poly(self, c, a, n=0):
        pts = smooth(points(a), n)
        self.pen.polygon([scaled(x, y + T) for x, y in pts], fill=self.color(c))

    def hill(self, c, a, n=1):
        pts = smooth(points(a), n)
        self.poly(c, pts + [(pts[-1][0], H + 1), (pts[0][0], H + 1)])

    def line(self, c, a, w=2, n=1):
        self.pen.line(
            [scaled(x, y + T) for x, y in smooth(points(a), n)],
            fill=self.color(c),
            width=w * SCALE,
            joint="curve",
        )

    def oval(self, c, x, y, rx, ry):
        self.pen.ellipse(scaled(x - rx, y + T - ry, x + rx, y + T + ry), fill=self.color(c))

    def wash(self, t):
        if t > 0.005:
            wash = Image.new("L", (1, H - 560), round(255 * clamp(t)))
            wash.paste(
                Image.linear_gradient("L").resize((1, 90)).point(lambda x: x * clamp(t)), (0, 0)
            )
            self.im.paste(
                self.far, scaled(0, T + 560, W, H + T), wash.resize(scaled(W, H - 560), R.NEAREST)
            )

    def distance(self):
        # From left to right: peninsula, salt ponds and the north end of the valley.
        hill, poly, line = self.hill, self.poly, self.line
        hill(
            "c5bda6",
            "0 638 190 615 230 619 390 600 551 607 777 593 880 596 985 591 1020 596 1130 589 1248 593 1380 598 1486 588 1577 596 1650 590 1690 593 1780 579 1848 575 1902 581 2004 582 2101 587 2214 583 2290 582 2370 591 2465 584 2600 595",
        )
        hill(
            "90b2b2",
            "0 646 218 621 315 626 444 620 551 613 696 607 778 601 836 602 900 609 949 606 993 598 1070 594 1110 601 1238 595 1317 599 1430 597 1492 590 1570 600 1642 594 1755 597 1877 587 2044 601 2301 583 2592 602",
        )
        hill(
            "4c819a",
            "0 647 65 642 115 645 245 628 302 632 387 627 464 628 556 614 624 613 677 605 719 608 791 602 868 606 964 618 1021 615 1167 632 1340 638 1499 624 1790 611 1980 630 2295 597 2600 608",
        )
        poly(
            "7ea5ab",
            "330 674 575 622 666 617 809 606 717 624 756 625 885 613 913 616 769 642 594 654",
        )
        poly(
            "568498", "0 652 265 638 343 646 411 634 524 635 432 652 628 637 698 643 611 661 0 739"
        )
        poly(
            "93c6c6",
            "836 660 1025 636 1205 626 1350 613 1604 605 1830 600 1821 618 1490 646 1200 675 1050 678",
        )
        poly(
            "c4d7c6",
            "860 668 1080 645 1341 632 1260 629 1384 618 1560 613 1390 624 1465 626 1282 639 1370 642 1070 656",
        )
        poly("ffe7af", "1166 646 1239 637 1322 634 1307 637 1266 638 1266 641")
        for x, y, w in [
            (1380, 618, 132),
            (1330, 620, 65),
            (1368, 631, 79),
            (1285, 632, 64),
            (1180, 641, 35),
            (1016, 656, 139),
            (1100, 650, 85),
            (1520, 611, 104),
            (1324, 644, 109),
        ]:
            line("ffe8ae", [(x, y), (x + w, y - 3)], 2, 0)
        hill(
            "689098",
            "0 716 410 670 550 671 769 645 915 649 1020 637 1160 639 1030 648 938 667 1122 659 1260 662 1410 633 1565 635 1712 618 2032 620 2592 628",
            0,
        )
        poly("acc1b1", "493 711 900 671 1107 662 1182 662 886 698 815 690")
        # Scattered ink flecks follow the live valley's brightest pixels.
        for i in range(790):
            x = self.r.uniform(0, 1600)
            y = self.r.uniform(690 - x * 0.041, 776 - x * 0.077)
            val = luma(self.src.getpixel((int(x / 8), int(y / 8))))
            dark = self.light < 0.42
            if dark:
                continue
            color = self.r.choice(["538193", "acc3b6", "e1d6ac"])
            if val > 137:
                color = "ffe5a5"
            w = self.r.uniform(2, 34)
            self.line(color, [(x, y), (x + w, y - w * 0.09)], self.r.choice([1, 2, 3]), 0)
        self.r.seed(114)
        for x in [180, 192, 206, 224, 272, 283, 292, 303, 310, 321, 326, 377, 391, 622, 639, 651]:
            h = self.r.uniform(4, 16)
            y = 752 - x * 0.073
            self.poly("427588", [(x, y), (x, y - h), (x + 6, y - h), (x + 6, y)])
            self.line("ede1b5", [(x + 6, y), (x + 6, y - h)], 2)
        self.wash(0.035 + self.p["haze"] * 0.6 + self.fog * 0.33)

    def middle(self):
        hill, poly, line = self.hill, self.poly, self.line
        hill(
            "608b92",
            "0 808 690 786 967 747 1100 713 1180 679 1263 670 1321 670 1367 654 1450 653 1504 644 1550 656 1677 640 1720 650 1797 615 1880 596 1942 598 1960 593 2120 615 2264 587 2340 585 2470 604 2592 598",
        )
        poly(
            "87a4a1",
            "1417 695 1620 652 1671 643 1735 655 1790 620 1932 599 1864 626 1892 628 1752 665 1724 685",
        )
        hill(
            "3e7080",
            "0 782 89 770 137 782 246 756 308 751 392 748 462 747 584 746 626 737 745 743 824 737 907 752 1007 740 1103 720 1182 699 1258 696 1308 684 1362 670 1465 685 1547 668 1621 659 1701 668 1794 636 1885 641 1970 609 2057 637 2120 616 2215 602 2342 650 2464 627 2592 601",
        )
        poly(
            "618b8c",
            "1772 672 1910 644 1966 614 1947 646 1993 628 2051 640 2208 608 2168 631 2221 622 2158 666 1974 740",
            1,
        )
        poly(
            "426776",
            "2011 714 2145 679 2214 609 2284 635 2250 662 2415 641 2500 617 2592 602 2592 833 2066 815",
            1,
        )
        poly(
            "759697",
            "0 835 207 768 308 754 426 751 312 762 367 779 494 758 623 739 743 748 659 762 622 781 806 747 873 750 778 787 577 820 351 834",
            1,
        )
        hill(
            "224f67",
            "0 783 82 770 139 793 204 788 273 798 377 790 495 802 585 797 663 794 755 773 816 787 869 774 924 782 1012 759 1054 765 1162 727 1191 729 1334 696 1444 707 1524 684 1627 689 1778 674 1881 691 2074 720 2132 692 2290 680 2351 669 2442 677 2549 615 2600 610",
        )
        self.wash(0.07 + 0.32 * self.p["haze"] + 0.57 * self.fog)
        hill(
            "718977",
            "0 914 184 892 287 867 362 863 497 818 557 821 632 803 744 796 817 774 862 782 955 772 1013 785 1087 758 1177 758 1234 736 1287 734 1350 706 1417 689 1481 684 1594 674 1649 685 1765 681 1835 670 1900 682 1974 673 2136 745 2223 832 2375 759 2488 713 2534 671 2592 691",
        )
        poly(
            "4e7472",
            "0 905 212 817 330 820 439 806 576 787 689 796 555 817 451 852 640 830 768 795 866 788 720 849 452 877 0 1027",
            1,
        )
        poly(
            "3f6868",
            "800 888 1074 762 1182 755 1289 734 1425 696 1304 754 1457 710 1582 692 1652 714 1340 849 891 950",
            1,
        )
        poly(
            "2c5960",
            "1681 735 1833 672 1882 684 1941 736 1920 692 2030 744 1990 700 2119 738 2219 815 2320 759 2450 730 2573 683 2592 701 2592 1015 1843 956",
            1,
        )
        self.wash(0.04 + 0.28 * self.p["haze"] + 0.51 * self.fog)

    def foothills(self):
        hill, poly, line = self.hill, self.poly, self.line
        g = self.grass
        sun = mix(g, "b7a456", 0.27)
        shadow = "204d50"
        light = mix(self.gleam, "ccb878", 0.26)
        hill(
            "275965",
            "0 943 105 928 231 925 311 915 479 888 530 883 621 851 710 842 782 824 900 841 1078 816 1229 772 1376 763 1554 732 1634 718 1728 697 1866 718 2056 832 2172 835 2318 821 2453 771 2532 756 2592 767",
        )
        poly(
            sun,
            "0 943 122 925 246 923 348 910 493 885 570 870 653 846 702 845 791 822 830 858 849 884 880 922 999 958 821 990 527 1005 170 1080 0 1066",
            1,
        )
        poly(
            light,
            "13 943 234 921 388 903 484 888 645 844 730 840 790 821 749 850 654 854 616 868 569 871 476 899 423 901 391 909 361 909 181 934",
            1,
        )
        poly(
            "527556",
            "0 963 239 938 312 930 239 959 475 910 668 869 577 912 508 952 621 938 740 861 705 910 734 921 700 977 473 1061 0 1130",
            1,
        )
        poly(
            shadow,
            "0 977 70 954 128 948 0 1009 0 1102 220 984 278 955 251 980 420 927 379 958 277 1015 559 958 753 911 550 1020 260 1130 0 1133",
            1,
        )
        poly(
            "214752",
            "785 823 841 846 918 883 1027 925 982 859 1030 876 1086 928 1148 891 1268 909 1062 1003 928 1010 863 936 865 910 834 894 834 868 807 861",
            1,
        )
        poly(
            "618259",
            "812 830 871 830 924 816 1049 815 1153 792 1255 774 1353 767 1140 861 1108 922 1068 914 1048 854 967 835 892 837 872 844",
            1,
        )
        poly("af9857", "998 818 1185 782 1240 784 1203 798 1240 797 1170 818 1085 821 1129 810", 1)
        poly(
            sun,
            "1066 953 1110 907 1182 875 1245 866 1308 823 1435 785 1532 749 1617 714 1644 719 1729 699 1811 709 1905 754 1742 730 1844 779 1721 750 1687 749 1795 844 1740 825 1644 803 1533 863 1564 839 1512 822 1400 839 1349 895",
            1,
        )
        poly(
            light,
            "1184 876 1310 802 1407 779 1550 742 1614 716 1649 718 1728 698 1820 710 1753 710 1608 730 1563 747 1553 754 1451 777 1388 803 1320 809",
            1,
        )
        poly(
            "56724f",
            "1300 864 1438 805 1532 777 1640 751 1592 786 1700 775 1768 828 2005 883 1629 974 1142 970",
            1,
        )
        poly(
            "15424a",
            "1735 731 1918 779 2050 870 2133 876 2124 823 2220 817 2326 786 2225 856 2347 822 2592 768 2592 1011 2084 1044 1841 881",
            1,
        )
        hill(
            "51734e",
            "0 1123 235 1082 381 1041 494 1022 591 1019 663 986 731 972 798 948 920 958 1033 951 1099 930 1214 880 1330 850 1460 818 1572 814 1650 837 1795 842 1914 828 2054 849 2150 821 2253 812 2434 765 2533 752 2592 766",
        )
        poly(
            "a59050",
            "1026 969 1167 902 1316 866 1372 839 1456 824 1564 818 1631 843 1715 854 1625 858 1498 847 1457 857 1287 890 1232 920",
            1,
        )
        poly(
            "355d4c",
            "1366 936 1440 872 1573 855 1713 870 1677 884 1958 858 2012 866 2326 798 2234 835 2336 815 2593 784 2593 1111 1659 1093",
            1,
        )
        poly(
            "214d46",
            "1628 966 1837 891 1960 883 1917 928 2098 867 2196 853 2140 879 2230 863 2502 820 2463 856 2592 832 2592 1136 2000 1143",
            1,
        )
        # The switchbacks of Mt Hamilton Road, in small disconnected strokes.
        line(
            "c6b176", "935 955 1200 943 1280 960 1375 955 1411 941 1543 940 1626 923 1605 919", 3, 2
        )
        line(
            "dec37c",
            "1756 888 1861 884 1880 893 1840 904 1880 916 1968 897 1920 892 1915 886 2037 886 2114 876",
            3,
            2,
        )
        line("b69562", "2308 958 2474 938 2492 913 2594 908", 4, 2)
        self.wash(0.04 + 0.17 * self.p["haze"] + 0.55 * self.fog)

    def marine_layer(self):
        # Follow the lower edge of any cloud shelf. Silhouettes are curves at
        # four depths, with scallops and spacing taken from the local relief.
        amount = self.p["cloud_bank"]
        if amount < 0.025:
            return
        depth = self.p["bank_depth"]
        lum = self.src.convert("L")
        cloud = Image.new("RGBA", scaled(W, 530))
        pen = ImageDraw.Draw(cloud)
        rng = random.Random(421)
        ink = mix("505d86", "8fafc5", self.p["sky_light"])
        rim = mix("ffeacc", "ffbb94", self.p["warmth"])
        hues = [mix(ink, rim, t) for t in [0.78, 0.44, 0.58, 0.23]]
        lower = []
        for x in range(0, W + 1, 24):
            j = min(323, x // 8)
            row = range(78, 97 + int(39 * depth))
            last = max((y for y in row if lum.getpixel((j, y)) > 94 - 14 * depth), default=76)
            lower.append((x, max(603, 8 * last)))
        # A few dark pixels should not punch a steep notch into a cloud.
        kernel = [1, 2, 3, 4, 5, 4, 3, 2, 1]
        padded = [lower[0]] * 4 + lower + [lower[-1]] * 4
        lower = [
            (x, min(1038, sum(w * padded[j + k][1] for k, w in enumerate(kernel)) / sum(kernel)))
            for j, (x, _) in enumerate(lower)
        ]
        lower = smooth(lower, 2)
        for i, c in enumerate(hues):
            upper = []
            for x, edge in lower[::4]:
                wave = (
                    math.sin(x / 43 + 2 * i) * 6 + math.sin(x / 101 + i) * 10 + rng.uniform(-11, 11)
                )
                y = 617 - 29 * x / W + (edge - 620) * (0.20 * i) - 23 * depth + wave
                upper.append((x, y - 525))
            upper = smooth(upper, 2)
            outline = upper + [(x, edge - 525) for x, edge in reversed(lower)]
            pen.polygon([scaled(x, y) for x, y in outline], fill=c)
            for j in range(2, len(upper), 3):
                x, y = upper[j]
                r = rng.uniform(13, 49)
                if y + 14 > lower[min(j, len(lower) - 1)][1] - 525:
                    continue
                pen.ellipse(scaled(x - r, y - r * 0.38, x + r, y + r * 0.66), fill=c)
        # Fade where there is no evidence of a bright bank, e.g. the
        # eastern edge, where the top of a ridge can break through the fog.
        field = lum.crop((0, 65, 324, 132)).resize(scaled(W, 530), R.BILINEAR)
        alpha = field.point(
            lambda t: round(247 * amount * max(depth, clamp((t - 68 + 15 * depth) / 20)))
        )
        mask = ImageChops.multiply(cloud.getchannel("A"), alpha)
        self.im.paste(cloud.convert("RGB"), scaled(0, T + 525), mask)

    def near(self):
        hill, poly, line = self.hill, self.poly, self.line
        g = self.grass
        hill(
            "143e3e",
            "0 1099 229 1102 347 1051 540 1016 630 1021 708 983 847 990 925 983 979 999 1103 973 1147 980 1224 953 1300 972 1374 1020 1472 1068 1544 1095 1643 1139 1812 1162 2017 1185 2118 1115 2277 1141 2360 1164 2595 1005",
        )
        poly(
            "69804b",
            "341 1057 444 1025 537 1012 583 1016 632 1013 717 971 820 948 949 961 929 979 1047 951 1099 955 1025 976 1157 981 1203 957 1280 954 1390 1039 1691 1185 1484 1154 1220 1099 1014 1058 808 1068 727 1053 632 1037 514 1062",
            1,
        )
        poly(g, "589 1034 715 993 776 966 905 956 800 983 773 1001 668 1031", 1)
        poly(
            "b08c43",
            "823 1044 959 983 1033 975 1110 987 1164 968 1266 955 1322 1016 1262 991 1233 997 1138 990 1033 1007 936 1036",
            1,
        )
        poly(
            "204b3d",
            "701 1055 829 1002 932 995 875 1018 927 1014 873 1055 1052 1028 1140 1009 1274 988 1160 1023 1277 1055 1302 1036 1404 1091 1549 1163 1199 1163 1030 1094 845 1083",
            1,
        )
        poly(
            "0e3439",
            "404 1078 706 1040 819 1049 932 1048 1067 1016 1177 1019 1232 1050 1137 1038 1195 1070 1381 1131 1574 1183 1433 1213 1167 1262 883 1175 658 1167",
            1,
        )
        hill(
            "838644",
            "1251 968 1408 937 1580 946 1750 938 1821 924 2029 964 2194 956 2291 980 2451 958 2592 991",
        )
        poly(
            "183f3a",
            "1120 1047 1170 993 1250 962 1284 961 1330 996 1430 1065 1651 1143 1580 1188 1330 1133 1223 1074",
            1,
        )
        poly(
            "465f40",
            "1327 968 1470 935 1563 948 1533 962 1668 965 1764 938 1811 927 1760 983 1714 1007 1779 1014 1662 1043 1605 1025 1577 1051 1478 1009 1524 1042 1475 1055",
            1,
        )
        poly("c19148", "1260 960 1438 945 1382 960 1320 963 1377 985 1418 1032 1384 1004", 1)
        poly(
            "2a5242",
            "1690 1064 1866 973 1876 945 1956 953 1909 993 2066 960 1999 1019 2093 991 2222 980 2318 1000 2404 985 2449 998 2600 981 2600 1338 2359 1226 2062 1214 1933 1163 1904 1111 1802 1112",
            1,
        )
        poly(
            "9a8949",
            "1620 1078 1790 1040 1944 1048 1910 1077 2017 1096 2040 1072 2093 1119 2148 1178 2266 1206 1884 1199 1783 1136",
            1,
        )
        poly(
            "153c39",
            "1291 970 1398 1047 1598 1135 1778 1181 1848 1222 1721 1220 1589 1173 1426 1089 1358 1028",
            1,
        )
        hill(
            "123234",
            "0 1168 343 1090 504 1096 702 1125 753 1151 826 1170 974 1243 1115 1217 1269 1177 1345 1196 1436 1187 1600 1210 1779 1204 1864 1210 1991 1183 2072 1211 2281 1205 2381 1220 2489 1197 2592 1216",
        )
        poly(
            "9f8749",
            "221 1190 276 1156 331 1116 485 1071 539 1109 632 1098 743 1146 838 1201 711 1189 571 1184 464 1228",
            1,
        )
        poly(
            "d2a04c",
            "399 1102 504 1082 481 1098 534 1101 560 1117 631 1117 696 1137 610 1126 501 1113",
            1,
        )
        poly(
            g,
            "393 1370 465 1312 533 1223 647 1216 730 1192 807 1170 879 1183 955 1245 1058 1282 964 1350 637 1325",
            1,
        )
        poly(
            "d48e3e",
            "541 1248 672 1225 747 1201 803 1178 713 1229 711 1248 612 1252 573 1280 599 1296 535 1299",
            1,
        )
        poly(
            "bc8642",
            "752 1378 896 1307 976 1268 1033 1270 1140 1222 1256 1193 1400 1185 1560 1254 1668 1219 1797 1242 1912 1193 2100 1202 2451 1209 2592 1210 2592 1380",
            1,
        )
        poly(
            g,
            "689 1374 779 1331 886 1321 1019 1271 1123 1235 1243 1193 1297 1186 1377 1203 1443 1196 1515 1252 1634 1241 1702 1235 1787 1246 1933 1199 2061 1213 2250 1201 2340 1233 2490 1213 2592 1218 2592 1380",
            1,
        )
        poly(
            "ce9544",
            "1440 1370 1730 1311 1823 1270 1947 1233 1921 1256 1888 1305 1720 1342 1680 1370",
            1,
        )
        poly(self.gleam, "1685 1241 1800 1248 1954 1203 2059 1210 2060 1219 1936 1221 1814 1257", 1)
        poly(
            self.gleam,
            "827 1327 950 1298 1074 1250 1176 1220 1271 1189 1201 1224 1080 1267 1053 1266 1024 1276 1001 1297 957 1304",
            1,
        )
        line("a96e3d", "1212 1254 1270 1291 1327 1308 1363 1338 1367 1384", 12, 2)
        line("ffe2a1", "1213 1251 1272 1286 1331 1304 1369 1336 1374 1376", 6, 2)
        line("fbd48b", "906 1307 914 1274 936 1257 996 1254 1014 1262 1020 1274", 5, 2)
        self.meadow_shadow()
        self.wash(0.48 * self.fog)

    def snow(self):
        # Apply bands of cool white below trees and buildings at the positions
        # of the actual bright areas. No brightening on golden or green hills.
        amount = self.p["snow_tone"]
        if amount < 0.03:
            return
        patch = self.src.crop((0, 105, 324, 170))
        r, g, b = patch.split()
        shade = ImageChops.darker(r, b).resize(scaled(W, 520), R.BICUBIC)
        chroma = ImageChops.subtract(b, r, offset=128).point(lambda a: 255 * clamp((a - 113) / 13))
        mask = shade.point(
            lambda t: amount * (249 if t > 113 else 175 if t > 89 else 84 if t > 74 else 0)
        )
        mask = ImageChops.multiply(mask, chroma.resize(mask.size, R.BICUBIC))
        fade = Image.linear_gradient("L").resize(scaled(W, 117))
        mask.paste(0, scaled(0, 0, W, 117), ImageOps.invert(fade))
        self.im.paste((223, 232, 244), scaled(0, T + 840), mask)

    def meadow_shadow(self):
        # As the summit shadow recedes we can see sun on the meadow and
        # cottages. Use two broad ink tones, clipped to the lower slope.
        region = (120, 145, 324, 170)
        grass = self.src.convert("L").crop(region).filter(ImageFilter.GaussianBlur(1.3))
        # Keep little white roofs from cutting bright holes into a cast shadow.
        ground = grass.filter(ImageFilter.MinFilter(7)).filter(ImageFilter.MaxFilter(7))
        grass.paste(ground.crop((118, 0, 204, 25)), (118, 0))
        cutoff = clamp(luma(self.p["hills_rgb"]) * 0.86, 45, 100)
        coverage = clamp(self.light * 2) * (1 - self.fog)
        left, top, right, bottom = [x * 8 for x in region]
        field = grass.resize(scaled(right - left, bottom - top), R.BICUBIC)
        shade = field.point(
            lambda a: coverage * (244 if a < cutoff else 165 if a < cutoff + 4 else 0)
        )
        self.p["meadow_shadow"] = round(ImageStat.Stat(shade).mean[0] / 244, 3)
        fade = Image.linear_gradient("L")
        shade.paste(
            0,
            (0, 0, shade.width, 44 * SCALE),
            ImageOps.invert(fade.resize((shade.width, 44 * SCALE))),
        )
        shade.paste(
            0,
            (0, 0, 94 * SCALE, shade.height),
            fade.transpose(Image.Transpose.ROTATE_270).resize((94 * SCALE, shade.height)),
        )
        self.im.paste(self.color("0f3035"), scaled(left, T + top, right, T + bottom), shade)

    def grove(self, x, y, spread, height, count, shadows, lit, lean=0):
        r = self.r.uniform
        fade = self.fog * clamp((1200 - y) / 380)
        if fade > 0:
            shadows = mix(shadows, self.far, fade)
            lit = mix(lit, self.far, fade)
        for j in range(count):
            u = r(-1, 1)
            x0 = x + spread * u
            y0 = y + height * r(-0.16, 0.19) + lean * u
            h = height * r(0.48, 1.16) * (1 - 0.42 * u * u)
            col = mix(shadows, lit, self.r.choice([0.1, 0.25, 0.36, 0.6]))
            self.oval(shadows, x0, y0 - 2, h * 0.67, h * 0.26)
            for i in range(5):
                a = r(-0.48, 0.48)
                self.oval(
                    col,
                    x0 + a * h,
                    y0 - h * (0.48 - abs(a) * 0.32) + h * r(-0.15, 0.15),
                    h * r(0.26, 0.42),
                    h * r(0.32, 0.52),
                )
            if j % 3 == 0:
                self.oval(lit, x0 - 0.23 * h, y0 - 0.72 * h, 0.24 * h, 0.14 * h)
                self.oval(lit, x0 - 0.43 * h, y0 - 0.6 * h, 0.17 * h, 0.13 * h)

    def pine(self, x, y, h, width, ink, glint, tilt=0.04):
        # Sparse, asymmetric foothill pine with small light-facing branch tips.
        r = self.r.uniform

        def pt(t, dx=0):
            return x + dx * width + (1 - t) * h * tilt, y - h * (1 - t)

        self.poly(
            ink,
            [
                pt(-0.01),
                pt(0.37, -0.012),
                pt(0.72, -0.038),
                pt(1.02, -0.04),
                pt(1.02, 0.045),
                pt(0.48, 0.02),
            ],
        )
        self.line(
            mix(ink, glint, 0.48),
            [pt(0.36), pt(0.68, -0.014), pt(0.95, -0.03)],
            max(1, int(h * 0.006)),
        )
        for i in range(21):
            t = 0.011 + i * 0.043
            for s in [-1, 1]:
                yy = t + r(-0.035, 0.035)
                a = s * (0.07 + t**0.72) * r(0.50, 1.05)
                if i > 6 and r(0, 1) < 0.19:
                    continue
                u = yy + r(-0.07, 0.055) * abs(a)
                tip = pt(u, a)
                self.poly(
                    ink,
                    [
                        pt(yy + 0.059),
                        pt(yy + 0.034, a * 0.55),
                        tip,
                        pt(yy + 0.057, a * 0.49),
                        pt(yy + 0.09),
                    ],
                )
                k = max(1, int(abs(a) * width / 11))
                for j in range(k + 1):
                    b = j / k
                    xx, by = pt(yy + 0.041 + (u - yy - 0.041) * b, a * b)
                    by += r(-0.018, 0.014) * h
                    dx = h * r(0.009, 0.028)
                    dy = h * r(0.025, 0.072)
                    if i < 2:
                        dx *= 0.63
                    c = ink if r(0, 1) < 0.75 else mix(ink, glint, 0.24)
                    self.poly(
                        c,
                        [
                            (xx - dx, by + dy * 0.23),
                            (xx - dx * 0.96, by - dy * 0.27),
                            (xx - dx * 0.65, by - dy * 0.10),
                            (xx - dx * 0.58, by - dy * 0.66),
                            (xx - dx * 0.23, by - dy * 0.49),
                            (xx + s * dx * 0.21, by - dy),
                            (xx + dx * 0.48, by - dy * 0.28),
                            (xx + dx * 0.73, by - dy * 0.52),
                            (xx + dx, by + dy * 0.21),
                            (xx, by + dy * 0.41),
                        ],
                        1,
                    )
                    if (s < 0 or i < 4) and r(0, 1) > 0.47:
                        self.poly(
                            glint,
                            [
                                (xx - dx, by),
                                (xx - dx * 0.4, by - dy * 0.75),
                                (xx - dx * 0.18, by - dy * 0.18),
                                (xx + dx * 0.14, by - dy * 0.33),
                                (xx - dx * 0.25, by + dy * 0.08),
                            ],
                            1,
                        )

    def oak(self, x, y, h, ink, leaf):
        self.poly(
            ink,
            [
                (x + 0.04 * h, y),
                (x - 0.04 * h, y),
                (x - 0.035 * h, y - h * 0.27),
                (x - 0.28 * h, y - h * 0.52),
                (x, y - 0.36 * h),
                (x + 0.28 * h, y - h * 0.62),
                (x + 0.044 * h, y - 0.29 * h),
            ],
        )
        self.line(
            mix(ink, leaf, 0.7),
            [(x, y), (x - 0.45 * h, y + 0.034 * h), (x - 0.67 * h, y + 0.035 * h)],
            max(2, round(h / 16)),
        )
        self.grove(x, y - 0.47 * h, h * 0.43, h * 0.52, 9, ink, leaf, -h * 0.08)

    def stipple(self):
        # Flecks run across the contours, with density controlled by the hillside.
        jitter = random.Random(115)
        j = jitter.uniform
        for _ in range(3050):
            x = j(0, W - 4)
            y = j(765, 1320)
            if y < 920 - x * 0.074 or (x < 540 and y > 1095):
                continue
            tone = self.im.getpixel(scaled(x, y + T))
            a = j(1, 6) * (y / 950) ** 1.8
            c = mix(tone, "ffe8a8" if j(0, 1) < 0.61 else "092c32", j(0.08, 0.36))
            rise = j(-0.05, 0.32) * a
            if luma(tone) >= 53:
                self.pen.line(
                    scaled(x, y + T, x + a, y + T - rise),
                    fill=c,
                    width=SCALE * (1 if y < 976 else 2),
                )

    def detail(self):
        # Irregular scrub and windbreaks. Keep the random sequence fixed across frames.
        for x, y, r, h, n, l in [
            (96, 788, 104, 16, 25, -1),
            (405, 794, 67, 13, 14, -10),
            (1186, 759, 123, 11, 24, -35),
            (1351, 687, 45, 8, 12, -10),
            (2209, 635, 50, 10, 18, 14),
            (2314, 669, 103, 12, 24, 30),
            (2406, 771, 85, 16, 18, -28),
        ]:
            self.grove(x, y, r, h, n, "385f69", "6b8b83", l)
        for x, y, r, h, n, l in [
            (359, 967, 147, 18, 26, -49),
            (653, 938, 75, 26, 19, -23),
            (905, 912, 70, 16, 23, 24),
            (1045, 931, 56, 34, 12, 2),
            (1266, 866, 126, 20, 24, -25),
            (1518, 871, 66, 14, 15, -13),
            (1683, 868, 105, 23, 13, 8),
            (1940, 852, 100, 22, 24, 7),
            (2311, 877, 165, 25, 30, -41),
            (2394, 1005, 139, 19, 28, -12),
            (1926, 1055, 96, 21, 19, 19),
            (1735, 1106, 147, 28, 28, 28),
            (2298, 1128, 58, 32, 15, -24),
        ]:
            self.grove(x, y, r, h, n, "254f47", "617447", l)
        for x, y, r, h, n, l in [
            (469, 1082, 155, 25, 24, -32),
            (666, 1077, 100, 34, 23, 19),
            (1149, 1133, 111, 53, 18, 54),
            (1012, 1119, 72, 44, 21, -1),
            (1338, 1157, 103, 46, 18, 38),
            (765, 1177, 93, 45, 19, -12),
            (916, 1216, 86, 48, 20, 25),
            (1047, 1234, 93, 51, 18, -26),
            (1162, 1204, 33, 47, 8, -10),
            (1460, 1198, 58, 38, 11, 10),
            (1653, 1236, 87, 38, 15, 3),
            (1796, 1241, 40, 28, 12, 11),
            (578, 1345, 141, 63, 21, 14),
        ]:
            self.grove(x, y, r, h, n, "103539", "466342", l)
        # A few oak crowns punctuate the meadow.
        for x, y, h in [
            (443, 1117, 44),
            (834, 1183, 46),
            (1176, 1263, 67),
            (1109, 1346, 62),
            (1325, 1201, 46),
            (1420, 1216, 61),
            (1505, 1253, 60),
            (1560, 1250, 53),
            (1752, 1252, 54),
        ]:
            self.oak(x, y, h, "133537", "56633b")
        for i in range(88):
            x = self.r.uniform(1490, 2580)
            y = 1212 + math.sin(x * 0.031) * 9 + self.r.uniform(-4, 16)
            self.oak(x, y, self.r.uniform(24, 56), "102f34", "254a42")
        self.grove(785, 1340, 88, 38, 14, "0f3734", "375039", -16)
        self.grove(151, 1344, 226, 110, 24, "092d34", "2c4c3b", 20)
        self.pine(1445, 1192, 135, 35, "173936", "546841", -0.07)
        self.pine(972, 1221, 122, 28, "102e31", "405940", 0.025)
        self.pine(1012, 1236, 104, 31, "103737", "31553d", 0.025)
        self.pine(1296, 1164, 119, 31, "123633", "3c6346", -0.011)
        # Lick staff cottages, down in the shadow of the summit.
        for x, y, w in [(1928, 1262, 120), (2177, 1255, 110), (2380, 1282, 87)]:

            def house(c, a):
                self.poly(c, [(x + i * w / 100, y + j * w / 100) for i, j in a])

            house("34505a", [(0, 0), (63, 14), (63, 51), (0, 33)])
            house("527481", [(63, 14), (80, 7), (100, 18), (100, 46), (63, 51)])
            roof_light = luma(self.src.getpixel(((x + w // 2) // 8, y // 8)))
            glint = clamp((roof_light - 55) / 75)
            house(
                mix("91a7a0", "fff1ba", glint),
                [(-6, 1), (21, -10), (37, -10), (103, 17), (79, 12), (61, 24)],
            )
            house(mix("617b87", "d8d6bc", glint), [(-6, 2), (22, -8), (80, 12), (61, 24)])
            house("163544", [(61, 24), (80, 12), (104, 17), (82, 16), (63, 28)])
            for a, b in [(7, 11), (23, 17), (45, 24), (71, 29), (90, 26)]:
                house(
                    "122d39" if self.light > 0.5 else "f8b46c",
                    [(a, b), (a + 6, b + 1), (a + 6, b + 9), (a, b + 8)],
                )
        self.grove(2209, 1360, 387, 55, 43, "0c282d", "163c38", -4)
        self.grove(363, 1372, 256, 90, 31, "0d2f31", "234939", -15)
        self.marine_layer()
        self.pine_patch = None
        if self.fog > 0.05 and self.p["pine_detail"] > 0.05:
            box = scaled(0, T + 835, 590, T + H)
            prior = self.im.crop(box)
        self.pine(46, 1421, 323, 110, "123637", "386147", 0.04)
        self.pine(313, 1430, 382, 128, "163f3b", "395b3b", -0.036)
        self.pine(235, 1437, 528, 179, "0b2d31", "48633b", -0.096)
        self.pine(385, 1436, 261, 89, "0b3031", "214738", 0.02)

        if self.fog > 0.05 and self.p["pine_detail"] > 0.05:
            self.pine_patch = (prior, self.im.crop(box))

    def mist(self):
        """Reduce distant terrain to a few washes if it vanishes in the source."""
        distant = self.p["fog"]
        if distant <= self.fog:
            self.apply_mist(self.im, self.fog)
            return
        near = self.im.copy()
        self.apply_mist(near, self.fog)
        self.apply_mist(self.im, distant)
        height = self.im.height
        mask = Image.new("L", (1, height))
        mask.putdata([foreground_weight(i, height) for i in range(height)])
        self.im.paste(near, (0, 0), mask.resize(self.im.size, R.NEAREST))

    def apply_mist(self, canvas, strength):
        if strength < 0.03:
            return
        # The ridgeline may be gone while a dark pine is still sharp.
        # Use the broad field of light above the roof to shape the mist.
        field = self.src.crop((0, 14, 324, 169)).resize((78, 54), R.BILINEAR)
        signal = field.convert("L").filter(ImageFilter.GaussianBlur(1.65))
        level = ImageStat.Stat(signal).mean[0]
        moon = clamp((self.p["sky_light"] * 0.43 + self.light * 0.57) * 1.22)
        dark = mix("111c36", "577e88", moon)
        pale = mix("625572", "ffefd1", moon)
        fog = Image.new("RGB", (78, 54))
        brush = ImageDraw.Draw(fog)
        for j in range(54):
            t = j / 53
            c = mix(dark, pale, 0.29 + 0.36 * math.sin(t * math.pi) + 0.10 * (1 - t))
            brush.line((0, j, 77, j), fill=c)
        soft = signal.point(lambda a: clamp(0.48 + (a - level) / 92) * 255)
        fog = Image.blend(fog, ImageOps.colorize(soft, dark, pale), 0.51)
        for cutoff, ink in [(-10, dark), (-22, dark), (9, pale), (19, pale)]:
            edges = signal.point(lambda a: 36 if (a - level - cutoff) * cutoff > 0 else 0)
            fog.paste(ink, (0, 0, *fog.size), edges)
        # A bank that ends below the crest leaves the upper sky intact.
        opacity = Image.new("L", (1, 54))
        for j in range(54):
            t = j / 53
            a = clamp(strength * 1.18) * clamp(1.6 * strength - 0.36 + math.sin(t * math.pi) * 0.63)
            # Retain storm structure in the upper sky when only the
            # horizon, middle and foreground are hidden.
            a *= 1 - 0.78 * self.p["sky_variation"] * clamp((0.5 - t) / 0.28)
            opacity.putpixel((0, j), round(255 * a))
        canvas.paste(
            fog.resize(canvas.size, R.BICUBIC), (0, 0), opacity.resize(canvas.size, R.BILINEAR)
        )
        # Restore only the part of the foreground pine drawn by the final
        # four branch passes, scaled by detail in that area of the frame.
        if self.pine_patch:
            before, after = self.pine_patch
            mask = ImageChops.difference(before, after).convert("L")
            amount = self.p["pine_detail"] * strength
            mask = mask.point(lambda a: amount * min(196, 6 * a))
            canvas.paste(after, scaled(0, T + 835), mask)

    def reflected_glow(self):
        """Warm and cool light pools according to bright patches in the valley."""
        amount = self.p["valley_glow"]
        if amount < 0.07:
            return
        zone = self.src.crop((0, 58, 324, 100))
        lum = zone.convert("L").resize((55, 24), R.BILINEAR)
        lum = lum.point(lambda a: clamp((a - 99) / 132) * amount * 165)
        lum = lum.filter(ImageFilter.GaussianBlur(1.7))
        fade = Image.new("L", lum.size)
        pen = ImageDraw.Draw(fade)
        for y in range(lum.height):
            pen.line((0, y, 55, y), fill=round(255 * math.sin(math.pi * y / 23) ** 1.4))
        mask = ImageChops.multiply(lum, fade)
        band = zone.resize((55, 24))
        red, _, blue = band.split()
        hue = ImageChops.subtract(red, blue, offset=122).point(lambda a: 128 + (a - 125) * 3.8)
        ink = ImageOps.colorize(hue, "#587ea6", "#ffae54")
        shape = scaled(W, 336)
        self.im.paste(
            ink.resize(shape, R.BICUBIC), scaled(0, T + 464), mask.resize(shape, R.BICUBIC)
        )

    def finish(self):
        # Feed area light and shadow back onto the cut-paper forms, preserving
        # their edges. Contrast is very gently compressed to a few broad zones.
        src = self.src.convert("L").crop((0, 0, 324, 170))
        soft = src.filter(ImageFilter.GaussianBlur(1.4))
        light = soft.point(
            lambda a: 0 if a < 47 else 4 if a < 88 else 12 if a < 109 else 25 if a < 135 else 48
        )
        light = light.filter(ImageFilter.GaussianBlur(0.8))
        light.paste(0, (0, 0, 324, 75))
        fade = Image.linear_gradient("L").resize((324, 30))
        light.paste(0, (0, 75, 324, 105), ImageOps.invert(fade))
        self.im.paste(
            mix("193348", "f7bf5a", self.light),
            scaled(0, T, W, H + T),
            light.resize(scaled(W, H), R.BILINEAR),
        )
        self.reflected_glow()
        # Muted highlights and warm points over the valley after dark.
        if self.light < 0.33 and self.fog < 0.7 and self.p["cloud_bank"] < 0.3:
            lum = self.src.convert("L")
            dim = ImageStat.Stat(lum.crop((15, 82, 93, 90))).mean[0]
            rng = random.Random(715)
            twinkle = clamp((0.33 - self.light) / 0.28) * max(
                self.p["valley_glow"] * 0.95, clamp((dim - 42) / 72)
            )
            # A bright Moon can raise the camera's apparent daylight. Use
            # observed valley brightness after dark to retain individual lights
            # without increasing the diffuse halo.
            points = self.p.get("darkness", 0) * clamp((dim - 70) / 110)
            twinkle = max(twinkle, points)
            glow = Image.new("L", (324, 46))
            gp = ImageDraw.Draw(glow)
            gp.ellipse((-55, 14, 192, 24), fill=int(89 * self.p["valley_glow"]))
            self.im.paste(
                (228, 134, 86),
                scaled(0, T + 535, W, T + 903),
                glow.filter(ImageFilter.GaussianBlur(6)).resize(scaled(W, 368)),
            )
            for i in range(2140):
                x = rng.randrange(0, 1600)
                y = round(
                    728
                    - x * 0.058
                    + rng.gauss(0, 14 + 11 * (1 - x / 1600))
                    + math.sin(x * 0.02) * 5
                )
                val = lum.getpixel((x // 8, y // 8))
                threshold = rng.uniform(15, 205)
                ink = mix("ee9557", "ffdf9c", rng.random())
                ink = mix(ink, "fffbec", 0.6 * points)
                width = rng.choice([1, 2, 3])
                length = rng.randrange(1, 6)
                if twinkle > 0.08 and val > max(18, dim * 0.66, threshold):
                    self.pen.line(
                        scaled(x, y + T, x + length, y + T),
                        fill=mix(
                            self.im.getpixel(scaled(x, y + T)),
                            ink,
                            twinkle * clamp((1600 - x) / 425),
                        ),
                        width=width * SCALE,
                    )
        self.mist()
        im = self.im.resize(SIZE, R.LANCZOS)
        # Fine stable lithographic tooth; no per-frame shimmer.
        noise = random.Random(336).randbytes(384 * 320)
        tile = Image.frombytes("L", (384, 320), noise).point(lambda a: 128 + (a - 128) * 0.058)
        field = Image.new("L", SIZE)
        for y in range(0, SIZE[1], tile.height):
            for x in range(0, SIZE[0], tile.width):
                field.paste(tile, (x, y))
        im = ImageChops.add(im, field.convert("RGB"), offset=-128)
        im.info["parameters"] = self.p
        return im


def render(source, *, stamp=None):
    """Return an RGB PIL image, with the estimated parameters in image.info."""
    if abs(source.width / source.height - W / 1520) > 0.035:
        raise ValueError("Unexpected HamCam 1 aspect ratio; check the camera framing.")
    if source.mode != "RGB":
        source = source.convert("RGB")
    canvas = Landscape(source, stamp=stamp)
    canvas.distance()
    canvas.middle()
    canvas.foothills()
    canvas.near()
    canvas.snow()
    canvas.stipple()
    canvas.detail()
    return canvas.finish()


if __name__ == "__main__":
    from sky_context import capture_time

    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--captured-at", type=capture_time, help="ISO 8601 source time with Z or offset")
    ap.add_argument("source", type=Path, help="Local west-facing Cam1.ts.JPG")
    ap.add_argument("output", type=Path, help="New .png or .jpg")
    args = ap.parse_args()
    if args.output.resolve() == args.source.resolve():
        ap.error("Choose a separate output file.")
    with Image.open(args.source) as frame:
        picture = render(frame, stamp=args.captured_at)
    picture.save(args.output, quality=94, subsampling=0)
    print(json.dumps(picture.info.get("parameters", {}), indent=2))
