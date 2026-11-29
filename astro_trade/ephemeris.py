"""Astronomy core for AstroTrade.

Computes the astrologically relevant sky data from real astronomical math:
geocentric ecliptic longitudes of the 7 classical planets (Sun, Moon,
Mercury, Venus, Mars, Jupiter, Saturn), Moon phase, retrogrades, angular
aspects, eclipses and event natal charts.

Uses PyEphem, which carries its own built-in orbital data, so the whole
system works fully offline - no ephemeris file downloads required.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

import ephem

# The 7 classical bodies of Western astrology.
PLANETS = ("Sun", "Moon", "Mercury", "Venus", "Mars", "Jupiter", "Saturn")

_PLANET_CLASSES = {
    "Sun": ephem.Sun,
    "Moon": ephem.Moon,
    "Mercury": ephem.Mercury,
    "Venus": ephem.Venus,
    "Mars": ephem.Mars,
    "Jupiter": ephem.Jupiter,
    "Saturn": ephem.Saturn,
}

# Aspect patterns (angle in degrees).
ASPECTS = {
    "conjunction": 0,
    "sextile": 60,
    "square": 90,
    "trine": 120,
    "opposition": 180,
}


@dataclass(frozen=True)
class Aspect:
    """An angular relationship between two planets as seen from Earth."""

    planet_a: str
    planet_b: str
    kind: str
    separation: float  # exact angular distance in degrees

    def __str__(self) -> str:
        return f"{self.planet_a} {self.kind} {self.planet_b} ({self.separation:.1f}°)"


def _to_ecliptic_lon(cls, dt: datetime) -> tuple[float, float]:
    """Geocentric ecliptic longitude/latitude (degrees) of a body at UTC dt."""
    body = cls()
    body.compute(ephem.Date(dt.replace(tzinfo=timezone.utc)))
    ecl = ephem.Ecliptic(body)
    return math.degrees(float(ecl.lon)) % 360.0, math.degrees(float(ecl.lat))


def planet_longitudes(dt: datetime) -> dict[str, float]:
    """Geocentric ecliptic longitude (0-360 deg) for all 7 classical bodies."""
    return {name: _to_ecliptic_lon(cls, dt)[0] for name, cls in _PLANET_CLASSES.items()}


def retrograde_status(dt: datetime) -> dict[str, bool]:
    """True if a planet is moving backwards (retrograde) at dt.

    PyEphem exposes no retrograde flag, so direction of motion is derived
    from the change in ecliptic longitude over a 12-hour window.
    """
    out: dict[str, bool] = {}
    for name in ("Mercury", "Venus", "Mars", "Jupiter", "Saturn"):
        cls = _PLANET_CLASSES[name]
        a = _to_ecliptic_lon(cls, dt)[0]
        b = _to_ecliptic_lon(cls, dt + timedelta(hours=12))[0]
        delta = (b - a + 180.0) % 360.0 - 180.0
        # Any backward motion in ecliptic longitude = retrograde. A small
        # negative epsilon guards against floating-point noise at stations.
        out[name] = delta < -1e-6
    return out


def lahiri_ayanamsa(dt: datetime) -> float:
    """Lahiri ayanamsa (degrees) for a datetime.

    The offset between the tropical and sidereal zero points. At J2000.0
    it is ~23.87 deg and increases ~0.014 deg/year. Used to convert
    tropical ecliptic longitudes to sidereal for Vedic nakshatra/yoga.
    """
    y = dt.year + (dt.month - 1) / 12.0 + (dt.day - 1) / 365.25
    return (23.8665 + 0.013972 * (y - 2000.0)) % 360.0


def sidereal_longitude(tropical_lon: float, dt: datetime) -> float:
    """Convert a tropical ecliptic longitude to sidereal (Lahiri)."""
    return (tropical_lon - lahiri_ayanamsa(dt)) % 360.0


def declinations(dt: datetime) -> dict[str, float]:
    """Geocentric apparent declination (degrees) of every classical body."""
    out: dict[str, float] = {}
    for name, cls in _PLANET_CLASSES.items():
        body = cls()
        body.compute(ephem.Date(dt.replace(tzinfo=timezone.utc)))
        out[name] = math.degrees(float(body.a_dec))
    return out


# Vedic lunar mansions (nakshatras) - 27 segments of 13.333 deg starting
# at 0 deg Aries (Ashwini). Used by the Vedic timing strategy.
NAKSHATRAS = (
    "Ashwini", "Bharani", "Krittika", "Rohini", "Mrigashira", "Ardra",
    "Punarvasu", "Pushya", "Ashlesha", "Magha", "Purva Phalguni",
    "Uttara Phalguni", "Hastha", "Chitra", "Swati", "Vishakha",
    "Anuradha", "Jyeshtha", "Moola", "Purva Ashadha", "Uttara Ashadha",
    "Shravana", "Dhanishta", "Satabhisha", "Purva Bhadrapada",
    "Uttara Bhadrapada", "Revati",
)

# Nakshatra names treated as blocked for trading (per BHRAMHA-Trading-System).
BLOCKED_NAKSHATRAS = frozenset({
    "Ashwini", "Dhanishta", "Bharani", "Mrigashira", "Punarvasu",
})


def nakshatra_of(longitude: float) -> tuple[str, int]:
    """Nakshatra (name, 0-26 index) for an ecliptic longitude."""
    idx = int(longitude // (360.0 / 27.0)) % 27
    return NAKSHATRAS[idx], idx


def moon_nakshatra(dt: datetime) -> tuple[str, int]:
    """The Moon's nakshatra (name, 0-26 index) at dt, from ecliptic longitude."""
    return nakshatra_of(_to_ecliptic_lon(ephem.Moon, dt)[0])


# Cardinal points (Aries 0, Cancer 90, Libra 180, Capricorn 270) - the
# equinox/solstice anchors used for ingress windows.
CARDINAL_POINTS = (0.0, 90.0, 180.0, 270.0)


def in_cardinal_window(longitude: float, width: float = 3.0) -> bool:
    """True if a longitude is within `width` degrees of a cardinal point."""
    for c in CARDINAL_POINTS:
        d = abs(longitude - c)
        if min(d, 360.0 - d) <= width:
            return True
    return False


def moon_elongation(dt: datetime) -> float:
    """Moon's angular distance from the Sun (0 = new, 180 = full)."""
    lons = planet_longitudes(dt)
    return (lons["Moon"] - lons["Sun"] + 180.0) % 360.0 - 180.0


def moon_phase_name(elong: float) -> str:
    """Name the Moon phase from its elongation.

    Eight phases of 45 deg each, centred on the cardinal points:
    0=New, 90=First Quarter, 180=Full, 270=Last Quarter.
    """
    e = (elong + 360.0) % 360.0
    if e < 22.5 or e >= 337.5:
        return "New Moon"
    if e < 67.5:
        return "Waxing Crescent"
    if e < 112.5:
        return "First Quarter"
    if e < 157.5:
        return "Waxing Gibbous"
    if e < 202.5:
        return "Full Moon"
    if e < 247.5:
        return "Waning Gibbous"
    if e < 292.5:
        return "Last Quarter"
    return "Waning Crescent"


def aspect_between(lon_a: float, lon_b: float, orb: float = 8.0) -> str | None:
    """Return the tightest aspect name between two longitudes, or None."""
    sep = abs((lon_a - lon_b + 180.0) % 360.0 - 180.0)
    best: tuple[float, str] | None = None
    for name, angle in ASPECTS.items():
        d = abs(sep - angle)
        if d <= orb and (best is None or d < best[0]):
            best = (d, name)
    return best[1] if best else None


def compute_aspects(longitudes: dict[str, float], orb: float = 8.0) -> list[Aspect]:
    """All aspects between the classical bodies at one moment."""
    found: list[Aspect] = []
    names = sorted(longitudes)
    for i, a in enumerate(names):
        for b in names[i + 1:]:
            kind = aspect_between(longitudes[a], longitudes[b], orb)
            if kind:
                sep = abs((longitudes[a] - longitudes[b] + 180.0) % 360.0 - 180.0)
                found.append(Aspect(a, b, kind, sep))
    return sorted(found, key=lambda s: s.separation)


@dataclass
class AstroDay:
    """All astrologically relevant data for a single trading day."""

    date: datetime
    longitudes: dict[str, float]
    moon_elongation: float
    moon_phase: str
    moon_illumination: float
    retrogrades: dict[str, bool]
    aspects: list[Aspect]
    declinations: dict[str, float]
    is_new_moon: bool
    is_full_moon: bool
    is_eclipse: bool
    moon_latitude: float

    def aspect(self, planet_a: str, planet_b: str) -> Aspect | None:
        for s in self.aspects:
            if {s.planet_a, s.planet_b} == {planet_a, planet_b}:
                return s
        return None


def compute_moon_day(dt: datetime) -> AstroDay:
    """Minimal AstroDay snapshot with Moon + Sun data only.

    For intraday strategies that only need lunar data (nakshatra, phase,
    eclipse gate) at each bar - much cheaper than a full ephemeris pass.
    """
    sun_lon, _ = _to_ecliptic_lon(ephem.Sun, dt)
    moon_lon, moon_lat = _to_ecliptic_lon(ephem.Moon, dt)
    elong = (moon_lon - sun_lon + 180.0) % 360.0 - 180.0
    e = (elong + 360.0) % 360.0
    is_new = e < 6.5 or e >= 353.5
    is_full = 173.5 <= e < 186.5
    is_eclipse = (is_new or is_full) and abs(moon_lat) < 1.2
    return AstroDay(
        date=dt.replace(tzinfo=timezone.utc),
        longitudes={"Sun": sun_lon, "Moon": moon_lon},
        moon_elongation=elong,
        moon_phase=moon_phase_name(elong),
        moon_illumination=(1.0 - math.cos(math.radians(elong))) / 2.0,
        retrogrades={},
        aspects=[],
        declinations={},
        is_new_moon=is_new,
        is_full_moon=is_full,
        is_eclipse=is_eclipse,
        moon_latitude=moon_lat,
    )


def compute_day(dt: datetime) -> AstroDay:
    """Build the full AstroDay snapshot for one day (computed at 00:00 UTC)."""
    lons = planet_longitudes(dt)
    decl = declinations(dt)
    elong = moon_elongation(dt)
    e = (elong + 360.0) % 360.0
    is_new = e < 6.5 or e >= 353.5
    is_full = 173.5 <= e < 186.5
    _, moon_lat = _to_ecliptic_lon(ephem.Moon, dt)
    # An eclipse can only occur at new/full moon when the Moon is close to
    # the ecliptic (its orbital nodes) - |latitude| under ~1.2 deg.
    is_eclipse = (is_new or is_full) and abs(moon_lat) < 1.2
    return AstroDay(
        date=dt.replace(tzinfo=timezone.utc),
        longitudes=lons,
        moon_elongation=elong,
        moon_phase=moon_phase_name(elong),
        moon_illumination=(1.0 - math.cos(math.radians(elong))) / 2.0,
        retrogrades=retrograde_status(dt),
        aspects=compute_aspects(lons),
        declinations=decl,
        is_new_moon=is_new,
        is_full_moon=is_full,
        is_eclipse=is_eclipse,
        moon_latitude=moon_lat,
    )


@dataclass
class NatalChart:
    """A natal (event) chart - planet positions at a specific moment.

    Financial astrology casts the chart of an event (a launch, an
    inflection point) and watches transits moving across it.
    """

    moment: datetime
    longitudes: dict[str, float] = field(default_factory=dict)

    @classmethod
    def for_event(cls, moment: datetime) -> "NatalChart":
        return cls(moment=moment, longitudes=planet_longitudes(moment))

    def aspect_to(self, planet: str, target_lon: float, orb: float = 6.0) -> str | None:
        return aspect_between(self.longitudes[planet], target_lon, orb)

    def describe(self) -> str:
        return ", ".join(f"{p} {lon:.1f}°" for p, lon in self.longitudes.items())


def next_events(start: datetime, days: int = 60) -> list[dict]:
    """Scan forward from `start` and list astrological events (for a calendar).

    Each entry: {date, kind, detail}.
    Kinds: new_moon, full_moon, eclipse, mercury_retrograde_start,
    mercury_retrograde_end, venus_retrograde_start, venus_retrograde_end,
    jupi_sat_conjunction.
    """
    events: list[dict] = []
    prev_phase = None
    prev_merc = prev_ven = None
    for i in range(days):
        day = (start + timedelta(days=i)).replace(hour=0, minute=0, second=0)
        a = compute_day(day)

        # Moon phase crossings - detect entering New/Full Moon phases.
        if prev_phase is not None and a.moon_phase != prev_phase:
            if a.moon_phase == "New Moon":
                kind = "eclipse" if a.is_eclipse else "new_moon"
                events.append({"date": day, "kind": kind, "detail": "New Moon / eclipse window"})
            elif a.moon_phase == "Full Moon":
                kind = "eclipse" if a.is_eclipse else "full_moon"
                events.append({"date": day, "kind": kind, "detail": "Full Moon / eclipse window"})
        prev_phase = a.moon_phase

        # Retrograde station crossings.
        merc, ven = a.retrogrades["Mercury"], a.retrogrades["Venus"]
        if prev_merc is not None and merc and not prev_merc:
            events.append({"date": day, "kind": "mercury_retrograde_start", "detail": "Mercury turns retrograde"})
        if prev_merc is not None and not merc and prev_merc:
            events.append({"date": day, "kind": "mercury_retrograde_end", "detail": "Mercury turns direct"})
        if prev_ven is not None and ven and not prev_ven:
            events.append({"date": day, "kind": "venus_retrograde_start", "detail": "Venus turns retrograde"})
        if prev_ven is not None and not ven and prev_ven:
            events.append({"date": day, "kind": "venus_retrograde_end", "detail": "Venus turns direct"})
        prev_merc, prev_ven = merc, ven

        # Jupiter-Saturn conjunction (long-cycle regime marker).
        js = a.aspect("Jupiter", "Saturn")
        if js and js.kind == "conjunction" and js.separation < 2.5:
            events.append({"date": day, "kind": "jupi_sat_conjunction", "detail": f"Jupiter conjunct Saturn ({js.separation:.1f}°)"})

    events.sort(key=lambda x: x["date"])
    return events
