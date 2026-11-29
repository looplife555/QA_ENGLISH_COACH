"""Local Panchang computation for AstroTrade.

Derives the traditional Vedic daily calendar elements - **tithi,
nakshatra, yoga, karana** and moon-phase flags - from the Sun/Moon
longitudes already computed by `ephemeris.py`. Because these are
deterministic astronomical calculations, they work offline for *any*
historical date in a backtest: no API rate limits and no network
dependency.

This is what makes the panchang-based strategies possible: every bar of
a backtest gets a real panchang snapshot, computed locally. The live
Nitya Panchangam API (see `live.py`) remains a reference layer for
cross-checking today's panchang on the dashboard.

Note on ayanamsa: nakshatra and yoga are Vedic sidereal elements, so
the local computation subtracts the Lahiri ayanamsa (~24 deg) from the
tropical ecliptic longitudes before indexing. Tithi and karana depend
only on the Moon-Sun elongation, which is ayanamsa-invariant. The live
API also uses the Lahiri ayanamsa, so local and API values now agree.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone

from .ephemeris import NAKSHATRAS

# 30 Tithis, indexed by tithi_number = int(elongation // 12) (0-based).
# Index 0 = Shukla Pratipada (first tithi after new moon), 14 = Shukla
# Poornima (full moon), 15 = Krishna Pratipada, 29 = Amavasya (new moon).
TITHIS: tuple[str, ...] = (
    "Shukla Pratipada", "Shukla Dwitiya", "Shukla Tritiya",
    "Shukla Chaturthi", "Shukla Panchami", "Shukla Shashthi",
    "Shukla Saptami", "Shukla Ashtami", "Shukla Navami",
    "Shukla Dashami", "Shukla Ekadashi", "Shukla Dwadashi",
    "Shukla Trayodashi", "Shukla Chaturdashi",
    "Shukla Poornima",              # 14 - full moon
    "Krishna Pratipada", "Krishna Dwitiya", "Krishna Tritiya",
    "Krishna Chaturthi", "Krishna Panchami", "Krishna Shashthi",
    "Krishna Saptami", "Krishna Ashtami", "Krishna Navami",
    "Krishna Dashami", "Krishna Ekadashi", "Krishna Dwadashi",
    "Krishna Trayodashi", "Krishna Chaturdashi",
    "Amavasya",                      # 29 - new moon
)

# 27 Nitya Yogas (index 0-26), derived from (Sun + Moon) / 13.333 deg.
# The nine traditionally inauspicious ones (avoid for new ventures).
INAUSPICIOUS_YOGAS = frozenset({
    "Vishkambha", "Atiganda", "Shula", "Ganda", "Vyaghata",
    "Vajra", "Vyatipata", "Parigha", "Vaidhriti",
})

YOGAS: tuple[str, ...] = (
    "Vishkambha", "Priti", "Ayushman", "Saubhagya", "Shobhana",
    "Atiganda", "Sukarma", "Dhriti", "Shula", "Ganda", "Vriddhi",
    "Dhruva", "Vyaghata", "Harshana", "Vajra", "Siddhi", "Vyatipata",
    "Variyana", "Parigha", "Shiva", "Siddha", "Sadhya", "Shubha",
    "Shukla", "Brahma", "Indra", "Vaidhriti",
)

# 11 Karanas (7 moveable repeating + 4 fixed), derived from
# (Moon - Sun) / 6 deg. Vanija is the commerce/trade karana.
TRADE_KARANAS = frozenset({"Bava", "Balava", "Vanija", "Chatushpada"})
INAUSPICIOUS_KARANAS = frozenset({"Vishti", "Shakuni", "Naga", "Kimstughna"})

KARANAS: tuple[str, ...] = (
    "Bava", "Balava", "Kaulava", "Taitila", "Gara", "Vanija", "Vishti",
    "Shakuni", "Chatushpada", "Naga", "Kimstughna",
)

WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday",
            "Friday", "Saturday", "Sunday")

# ---------------------------------------------------------------------------
# Tithi Gaṇa (the five-fold tithi classification).
#
# Each paksha's 15 tithis are grouped into five gaṇas repeated three
# times: Nanda (1,6,11), Bhadra (2,7,12), Jaya (3,8,13), Rikta (4,9,14),
# Purna (15). The gaṇa NAME is fixed by position in both pakshas, but
# the FAVORABILITY of each cycle reverses: in Shukla the last cycle is
# most favourable, in Krishna the first cycle is most favourable.
# Positions here are 1-based within the paksha.
NANDA = (1, 6, 11)
BHADRA = (2, 7, 12)
JAYA = (3, 8, 13)
RIKATA = (4, 9, 14)          # "empty" - avoid for new ventures/investments
PURNA = (15,)                # Poornima - full moon

# Nakshatras classed as auspicious for BUYING / accumulation (classical
# investment-muhurta lists, Banerjee "Investment Muhurtas" + ZODIAQ).
BUY_NAKSHATRAS = frozenset({
    "Ashwini", "Pushya", "Hastha", "Chitra", "Swati", "Anuradha",
    "Shravana", "Dhanishta", "Satabhisha", "Revati",
})

# Nakshatras classed as auspicious for SELLING / distribution.
SELL_NAKSHATRAS = frozenset({
    "Bharani", "Purva Phalguni", "Purva Ashadha", "Purva Bhadrapada",
})

# Panchak Nakshatras - the five nakshatras with "five defects"
# (Panchak Dosha); avoided for major undertakings.
PANCHAK_NAKSHATRAS = frozenset({
    "Dhanishta", "Satabhisha", "Purva Bhadrapada",
    "Uttara Bhadrapada", "Revati",
})

# Nakshatras of the Sun and Jupiter - used for Tripushkar Yoga.
SUN_NAKSHATRAS = frozenset({"Krittika", "Uttara Phalguni", "Uttara Ashadha"})
JUPITER_NAKSHATRAS = frozenset({"Punarvasu", "Vishakha", "Purva Bhadrapada"})

# Tripushkar Yoga tithi positions (1-based within paksha): Dwitiya,
# Saptami, Dwadashi.
TRIPOUSHKAR_TITHIS = (2, 7, 12)
TRIPOUSHKAR_VARAS = ("Tuesday", "Saturday", "Sunday")

# Weekday favourability for trading (classical auspicious trading days).
CONSTRUCTIVE_VARAS = frozenset({"Monday", "Wednesday", "Thursday", "Friday"})
AVOID_VARAS = frozenset({"Tuesday", "Saturday"})

# The eight hora lords from sunrise, and the Choghadiya quality of each
# segment. Good segments (Amrit/Labha/Shubh) favour action; bad segments
# (Udveg/Rog/Kaal/Rahu) are avoided.
HORA_LORDS = ("Sun", "Mars", "Jupiter", "Saturn", "Mercury", "Venus",
              "Moon", "Rahu")
CHOGHADIYA_QUALITY = {
    "Sun": "Udveg",     # anxiety - avoid
    "Mars": "Rog",      # sickness/conflict - avoid
    "Jupiter": "Shubh", # fortune - good
    "Saturn": "Kaal",   # delay/obstruction - avoid
    "Mercury": "Labha", # profit - good
    "Venus": "Shubh",   # harmony - good
    "Moon": "Amrit",    # nectar - best
    "Rahu": "Rahu",     # shadow - avoid (Rahu Kalam)
}
CHOGHADIYA_GOOD = frozenset({"Shubh", "Labha", "Amrit"})


@dataclass
class PanchangDay:
    """Traditional Vedic daily calendar for one day."""

    date: datetime
    tithi: str               # e.g. "Shukla Panchami"
    tithi_number: int        # 0-29 (0=Amavasya, 15=Poornima)
    tithi_phase: str         # "Shukla" (waxing) or "Krishna" (waning)
    nakshatra: str           # Moon's nakshatra
    nakshatra_pada: int      # 1-4
    yoga: str                # 27 nitya yoga
    karana: str              # 11 karana
    vara: str                # weekday name
    is_new_moon: bool        # Amavasya (tithi 0)
    is_full_moon: bool       # Poornima (tithi 15)

    @property
    def yoga_auspicious(self) -> bool:
        return self.yoga not in INAUSPICIOUS_YOGAS

    @property
    def karana_favorable(self) -> bool:
        return self.karana in TRADE_KARANAS

    @property
    def karana_inauspicious(self) -> bool:
        return self.karana in INAUSPICIOUS_KARANAS

    # --- Tithi gaṇa -------------------------------------------------------
    @property
    def _paksha_pos(self) -> int:
        """1-based tithi position within the paksha (1-15)."""
        if self.tithi_phase == "Shukla":
            return self.tithi_number + 1
        if self.tithi_phase == "Krishna":
            return self.tithi_number - 15 + 1
        return 15  # Amavasya

    @property
    def tithi_gana(self) -> str:
        """Nanda / Bhadra / Jaya / Rikta / Purna / Amavasya."""
        if self.is_new_moon:
            return "Amavasya"
        pos = self._paksha_pos
        if pos in RIKATA:
            return "Rikta"
        if pos in NANDA:
            return "Nanda"
        if pos in BHADRA:
            return "Bhadra"
        if pos in JAYA:
            return "Jaya"
        return "Purna"

    @property
    def is_rikta(self) -> bool:
        return self.tithi_gana == "Rikta"

    @property
    def tithi_favorable(self) -> bool:
        """Constructive for investment: not Rikta, not Amavasya."""
        return not self.is_rikta and not self.is_new_moon

    @property
    def tithi_favorable_score(self) -> int:
        """0-14 composite favourability.

        In Shukla the last cycle is most favourable; in Krishna the
        first cycle is most favourable (cycle favourability reverses).
        Rikta and Amavasya score lowest.
        """
        if self.is_new_moon:
            return 0
        if self.is_rikta:
            return 1
        pos = self._paksha_pos
        cycle = (pos - 1) // 5            # 0, 1, 2
        gana_idx = (pos - 1) % 5           # 0=Nanda .. 4=Purna
        if self.tithi_phase == "Shukla":
            return cycle * 5 + gana_idx
        # Krishna: reverse the cycle order.
        return (2 - cycle) * 5 + (4 - gana_idx)

    # --- Nakshatra direction ---------------------------------------------
    @property
    def nakshatra_buy(self) -> bool:
        return self.nakshatra in BUY_NAKSHATRAS

    @property
    def nakshatra_sell(self) -> bool:
        return self.nakshatra in SELL_NAKSHATRAS

    @property
    def panchak_dosha(self) -> bool:
        return self.nakshatra in PANCHAK_NAKSHATRAS

    # --- Weekday ----------------------------------------------------------
    @property
    def vara_constructive(self) -> bool:
        return self.vara in CONSTRUCTIVE_VARAS

    @property
    def vara_avoid(self) -> bool:
        return self.vara in AVOID_VARAS

    # --- Tripushkar Yoga -------------------------------------------------
    @property
    def is_tripushkar(self) -> bool:
        """Tripushkar Yoga: Tue/Sat/Sun + Dwitiya/Saptami/Dwadashi +
        a Sun- or Jupiter-nakshatra. Rare ultra-auspicious window for
        long-term accumulation."""
        if self.vara not in TRIPOUSHKAR_VARAS:
            return False
        if self._paksha_pos not in TRIPOUSHKAR_TITHIS:
            return False
        return self.nakshatra in (SUN_NAKSHATRAS | JUPITER_NAKSHATRAS)

    def summary(self) -> str:
        return (f"{self.date.date()} {self.vara} - Tithi {self.tithi} "
                f"[{self.tithi_gana}], Nakshatra {self.nakshatra} "
                f"(pada {self.nakshatra_pada}), Yoga {self.yoga}, "
                f"Karana {self.karana}")


def panchang_from_longitudes(sun_lon: float, moon_lon: float,
                             date: datetime | None = None) -> PanchangDay:
    """Compute the daily panchang from Sun/Moon ecliptic longitudes.

    Works with any source of longitudes (the AstroDay snapshot or a
    fresh ephemeris call), so it slots into the existing strategy
    engine without network access.
    """
    if date is None:
        date = datetime.now(timezone.utc)
    elif date.tzinfo is None:
        date = date.replace(tzinfo=timezone.utc)

    # --- Tithi: Moon's elongation from the Sun, 30 tithis of 12 deg ---
    elong = (moon_lon - sun_lon) % 360.0
    tithi_num = int(elong // 12.0) % 30
    # 0-14 Shukla (waxing), 15-28 Krishna (waning), 29 Amavasya (new moon)
    if tithi_num == 29:
        phase = "Amavasya"
    elif tithi_num < 15:
        phase = "Shukla"
    else:
        phase = "Krishna"
    tithi_name = TITHIS[tithi_num]

    # --- Nakshatra: Moon's position, 27 mansions of 13.333 deg ---
    # Vedic nakshatras are sidereal: subtract the Lahiri ayanamsa first.
    from .ephemeris import lahiri_ayanamsa
    ayanamsa = lahiri_ayanamsa(date)
    nakshatra_span = 360.0 / 27.0
    moon_sid = (moon_lon - ayanamsa) % 360.0
    nakshatra_idx = int(moon_sid // nakshatra_span) % 27
    nakshatra_name = NAKSHATRAS[nakshatra_idx]
    offset = moon_sid - nakshatra_idx * nakshatra_span
    nakshatra_pada = int(offset // (nakshatra_span / 4.0)) + 1
    nakshatra_pada = min(nakshatra_pada, 4)

    # --- Yoga: (Sun + Moon) / 13.333 deg, 27 yogas ---
    # Also sidereal: both longitudes shifted by the ayanamsa.
    yoga_sum = ((sun_lon - ayanamsa) + (moon_lon - ayanamsa)) % 360.0
    yoga_idx = int(yoga_sum // nakshatra_span) % 27
    yoga_name = YOGAS[yoga_idx]

    # --- Karana: half-tithi, (Moon - Sun) / 6 deg ---
    # 7 moveable karanas cycle; every 7th position (Vishti slot) is
    # replaced by one of the 4 fixed karanas, cycling in order.
    half_tithi = int(elong // 6.0) % 60
    moveable_idx = half_tithi % 7
    if moveable_idx == 6:
        # Vishti slot -> fixed karana (Shakuni, Chatushpada, Naga, Kimstughna)
        karana_name = KARANAS[7 + (half_tithi // 7) % 4]
    else:
        karana_name = KARANAS[moveable_idx]

    return PanchangDay(
        date=date,
        tithi=tithi_name,
        tithi_number=tithi_num,
        tithi_phase=phase,
        nakshatra=nakshatra_name,
        nakshatra_pada=nakshatra_pada,
        yoga=yoga_name,
        karana=karana_name,
        vara=WEEKDAYS[date.weekday()],
        is_new_moon=(tithi_num == 29),
        is_full_moon=(tithi_num == 14),
    )


def compute_panchang(dt: datetime) -> PanchangDay:
    """Compute the daily panchang for a datetime using the ephemeris."""
    from .ephemeris import planet_longitudes
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    lons = planet_longitudes(dt)
    return panchang_from_longitudes(lons["Sun"], lons["Moon"], date=dt)


def panchang_from_astro(day: "AstroDay") -> PanchangDay:
    """Compute the panchang for an existing AstroDay snapshot.

    This is the bridge that lets any strategy base its decision on the
    panchang: strategies call this with the day snapshot they already
    receive, get a full PanchangDay (tithi/nakshatra/yoga/karana), and
    gate entries/exits on it. No extra ephemeris call is needed because
    the Sun/Moon longitudes are already on the snapshot.
    """
    return panchang_from_longitudes(day.longitudes["Sun"],
                                    day.longitudes["Moon"], date=day.date)


# ---------------------------------------------------------------------------
# Muhurta timing: sunrise/sunset, Rahu Kalam, Yamaganda, Gulika, Abhijit
# and the hourly Choghadiya (hora) windows.
#
# Computed locally with PyEphem for a given location, so the dashboard
# can show the daily auspicious/inauspicious windows and intraday
# strategies can gate entries on the hora quality. Sunrise/sunset are
# cached per date since many strategies query the same day.
# ---------------------------------------------------------------------------
from dataclasses import dataclass as _dataclass
from datetime import timedelta as _timedelta

import ephem as _ephem

# Default location: Mumbai (the user's city).
DEFAULT_LAT = 19.0760
DEFAULT_LON = 72.8777

_sun_cache: dict = {}


@_dataclass
class MuhurtaTimings:
    """Daily muhurta windows for one date/location."""
    date: datetime
    sunrise: datetime | None
    sunset: datetime | None
    rahu_kalam: tuple[datetime, datetime] | None   # inauspicious (8th)
    yamagandam: tuple[datetime, datetime] | None   # inauspicious (4th)
    gulika_kalam: tuple[datetime, datetime] | None  # inauspicious (8th)
    abhijit: tuple[datetime, datetime] | None      # auspicious (solar noon)
    segments: list[tuple]  # [(lord, quality, start, end), ...]

    def to_dict(self) -> dict:
        def fmt(t):
            return t.strftime("%H:%M") if t else None
        def span(s):
            return {"start": fmt(s[0]), "end": fmt(s[1])} if s else None
        return {
            "sunrise": fmt(self.sunrise),
            "sunset": fmt(self.sunset),
            "rahu_kalam": span(self.rahu_kalam),
            "yamagandam": span(self.yamagandam),
            "gulika_kalam": span(self.gulika_kalam),
            "abhijit": span(self.abhijit),
            "segments": [
                {"lord": l, "quality": q, "start": fmt(s), "end": fmt(e)}
                for (l, q, s, e) in self.segments
            ],
        }


def _sun_times(dt: datetime, lat: float, lon: float) -> tuple:
    """Sunrise/sunset (ephem datetimes) for the civil date of dt."""
    key = (dt.date(), lat, lon)
    if key in _sun_cache:
        return _sun_cache[key]
    obs = _ephem.Observer()
    obs.lat = str(lat)
    obs.lon = str(lon)
    obs.elevation = 0
    # Set to the start of the civil date so next_rising/next_setting
    # return that day's sunrise/sunset.
    obs.date = datetime(dt.year, dt.month, dt.day, tzinfo=timezone.utc)
    try:
        sr = obs.next_rising(_ephem.Sun())
        ss = obs.next_setting(_ephem.Sun())
    except Exception:
        sr, ss = None, None
    _sun_cache[key] = (sr, ss)
    return sr, ss


def muhurta_timings(dt: datetime, lat: float = DEFAULT_LAT,
                    lon: float = DEFAULT_LON) -> MuhurtaTimings:
    """Compute the daily muhurta windows for a datetime.

    Divides the daylight period into 8 equal segments ruled by the
    Sun, Mars, Jupiter, Saturn, Mercury, Venus, Moon, Rahu (in order
    from sunrise). Rahu Kalam is the 8th (last) segment, Yamaganda the
    4th, Gulika the 8th, and Abhijit is the ~48-minute window centred
    on solar noon.
    """
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    sr, ss = _sun_times(dt, lat, lon)
    if sr is None or ss is None:
        return MuhurtaTimings(date=dt, sunrise=None, sunset=None,
                               rahu_kalam=None, yamagandam=None,
                               gulika_kalam=None, abhijit=None, segments=[])

    # ephem.Date -> timezone-aware datetime (UTC) for timedelta math.
    sr = sr.datetime().replace(tzinfo=timezone.utc)
    ss = ss.datetime().replace(tzinfo=timezone.utc)

    daylight = (ss - sr).total_seconds()
    seg = daylight / 8.0
    seg_dt = _timedelta(seconds=seg)

    segments = []
    for i, lord in enumerate(HORA_LORDS):
        s = sr + _timedelta(seconds=i * seg)
        e = sr + _timedelta(seconds=(i + 1) * seg)
        segments.append((lord, CHOGHADIYA_QUALITY[lord], s, e))

    rahu = (ss - seg_dt, ss)                       # 8th segment
    yama = (sr + _timedelta(seconds=3 * seg), sr + _timedelta(seconds=4 * seg))  # 4th
    gulika = rahu                                   # 8th (basic system)
    noon = sr + _timedelta(seconds=daylight / 2.0)
    abhijit = (noon - _timedelta(minutes=24), noon + _timedelta(minutes=24))

    return MuhurtaTimings(
        date=dt, sunrise=sr, sunset=ss,
        rahu_kalam=rahu, yamagandam=yama, gulika_kalam=gulika,
        abhijit=abhijit, segments=segments,
    )


def hora_at(dt: datetime, lat: float = DEFAULT_LAT,
            lon: float = DEFAULT_LON) -> tuple:
    """Return (lord, quality) of the Choghadiya segment containing dt.

    Times outside daylight fall back to the segment nearest sunrise.
    """
    t = muhurta_timings(dt, lat, lon)
    if not t.segments:
        return (None, None)
    for lord, quality, s, e in t.segments:
        if s <= dt <= e:
            return (lord, quality)
    # Outside daylight: use the first segment (post-sunrise).
    return t.segments[0][0], t.segments[0][1]
