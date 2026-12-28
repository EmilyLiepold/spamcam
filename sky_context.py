"""Offline solar and lunar geometry for the west-facing Mount Hamilton view."""

from datetime import datetime, timezone
import math

import ephem


def capture_time(text):
    """Parse an explicit camera time. Local computer time is never a fallback."""
    instant = datetime.fromisoformat(text)
    if instant.utcoffset() is None:
        raise ValueError("Include Z or a UTC offset in the capture time")
    return instant.timestamp()


def geometry(stamp):
    # Approximate summit location (Lick Observatory, Shane dome). Use geometric
    # altitudes so changes in assumed refraction cannot create a horizon jump.
    site = ephem.Observer()
    site.lat, site.lon = "37.3417", "-121.6428"
    site.elevation = 1300
    site.pressure = 0
    site.date = datetime.fromtimestamp(stamp, timezone.utc)
    sun, moon = ephem.Sun(site), ephem.Moon(site)
    solar_lon = ephem.Ecliptic(sun, epoch=site.date).lon
    lunar_lon = ephem.Ecliptic(moon, epoch=site.date).lon
    result = {
        "sun_alt": math.degrees(sun.alt),
        "sun_az": math.degrees(sun.az),
        "moon_alt": math.degrees(moon.alt),
        "moon_az": math.degrees(moon.az),
        "moon_fraction": moon.moon_phase,
    }
    # Local apparent solar noon, new Moon and the March equinox are phase zero.
    for name, angle in (
        ("day", sun.ha),
        ("lunation", lunar_lon - solar_lon),
        ("year", solar_lon),
    ):
        result[name + "_sin"] = math.sin(angle)
        result[name + "_cos"] = math.cos(angle)
    return {k: round(v, 7) for k, v in result.items()}


def clip(x):
    return max(0.0, min(1.0, x))


def apply_light(p, sky):
    """Nudge the palette only. Leave image-based weather estimates intact."""
    p = p.copy()
    alt = sky["sun_alt"]
    clear = (1 - p["fog"]) * (1 - p["cloud_bank"])
    dark = clip((-alt - 6) / 9)
    # Moonlight needs a risen Moon, illumination and some visible ground.
    moon = (
        dark
        * clear
        * sky["moon_fraction"] ** 2
        * max(0, math.sin(math.radians(sky["moon_alt"])))
        * clip(p["daylight"] / 0.18)
    )
    # Keep the photographed sunset's location. Concentrate warmth toward
    # the western horizon when a low Sun and the camera both support it.
    west = max(0, -math.sin(math.radians(sky["sun_az"])))
    dusk = west * clip(1 - abs(alt + 2) / 11) * (1 - p["fog"])
    p["sunset_light"] = round(dusk * p["warmth"], 4)
    p["darkness"] = round(dark * (1 - p["fog"]), 4)
    # A weak spring-green / autumn-gold bias only for ambiguous, visible grass.
    g = p["greenery"]
    visible = clear * (1 - p["snow_tone"]) * clip(alt / 12)
    p["greenery"] = round(
        clip(g + 0.04 * sky["year_cos"] * 4 * g * (1 - g) * visible), 4
    )
    p["moonlight"] = round(moon, 4)
    p["astronomy"] = sky
    return p
