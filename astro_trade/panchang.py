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

Note on convention: the local elements are computed from the ephemeris
longitudes (tropical, the same convention the existing Vedic
strategies use). The live API uses the Lahiri ayanamsa (sidereal), so
absolute values can differ by the ayanamsa offset (~24 deg) - the
local computation is self-consistent for backtesting, the API is a
live reference.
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

    def summary(self) -> str:
        return (f"{self.date.date()} {self.vara} - Tithi {self.tithi}, "
                f"Nakshatra {self.nakshatra} (pada {self.nakshatra_pada}), "
                f"Yoga {self.yoga}, Karana {self.karana}")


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
    nakshatra_span = 360.0 / 27.0
    nakshatra_idx = int(moon_lon // nakshatra_span) % 27
    nakshatra_name = NAKSHATRAS[nakshatra_idx]
    offset = moon_lon - nakshatra_idx * nakshatra_span
    nakshatra_pada = int(offset // (nakshatra_span / 4.0)) + 1
    nakshatra_pada = min(nakshatra_pada, 4)

    # --- Yoga: (Sun + Moon) / 13.333 deg, 27 yogas ---
    yoga_sum = (sun_lon + moon_lon) % 360.0
    yoga_idx = int(yoga_sum // nakshatra_span) % 27
    yoga_name = YOGAS[yoga_idx]

    # --- Karana: half-tithi, (Moon - Sun) / 6 deg, 11 karanas ---
    karana_idx = int(elong // 6.0) % 11
    karana_name = KARANAS[karana_idx]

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
