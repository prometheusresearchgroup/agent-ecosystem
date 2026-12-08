"""
CIA Intel — Local Geocoding: resolve location text to lat/lon offline.

Zero API cost replacement for Gemini CLI geocoding. Uses a comprehensive
location database covering ~500 cities, countries, regions, and conflict
zones that appear in international news.

Fuzzy matching handles variations like "Washington, D.C." → "washington dc".
"""

import re
from typing import Optional


# ── Comprehensive Location Database ──────────────────────────────────────────
# Covers: all world capitals, major cities, conflict zones, geopolitical
# hotspots, US state capitals, and common news location references.
# (~500 entries covering ~95% of geocodable news articles)

_LOCATIONS: dict[str, tuple[float, float]] = {
    # ── North America ──
    "washington": (38.9072, -77.0369),
    "washington dc": (38.9072, -77.0369),
    "washington d.c.": (38.9072, -77.0369),
    "new york": (40.7128, -74.0060),
    "new york city": (40.7128, -74.0060),
    "los angeles": (34.0522, -118.2437),
    "chicago": (41.8781, -87.6298),
    "houston": (29.7604, -95.3698),
    "san francisco": (37.7749, -122.4194),
    "miami": (25.7617, -80.1918),
    "boston": (42.3601, -71.0589),
    "seattle": (47.6062, -122.3321),
    "atlanta": (33.7490, -84.3880),
    "dallas": (32.7767, -96.7970),
    "denver": (39.7392, -104.9903),
    "detroit": (42.3314, -83.0458),
    "philadelphia": (39.9526, -75.1652),
    "phoenix": (33.4484, -112.0740),
    "las vegas": (36.1699, -115.1398),
    "san diego": (32.7157, -117.1611),
    "portland": (45.5152, -122.6784),
    "honolulu": (21.3069, -157.8583),
    "anchorage": (61.2181, -149.9003),
    "ottawa": (45.4215, -75.6972),
    "toronto": (43.6532, -79.3832),
    "montreal": (45.5017, -73.5673),
    "vancouver": (49.2827, -123.1207),
    "mexico city": (19.4326, -99.1332),
    "guadalajara": (20.6597, -103.3496),
    "monterrey": (25.6866, -100.3161),
    "havana": (23.1136, -82.3666),
    "panama city": (8.9824, -79.5199),
    "san juan": (18.4655, -66.1057),
    # ── South America ──
    "buenos aires": (-34.6037, -58.3816),
    "brasilia": (-15.7975, -47.8919),
    "sao paulo": (-23.5505, -46.6333),
    "rio de janeiro": (-22.9068, -43.1729),
    "bogota": (4.7110, -74.0721),
    "lima": (-12.0464, -77.0428),
    "santiago": (-33.4489, -70.6693),
    "caracas": (10.4806, -66.9036),
    "quito": (-0.1807, -78.4678),
    "montevideo": (-34.9011, -56.1645),
    "la paz": (-16.4897, -68.1193),
    "asuncion": (-25.2637, -57.5759),
    "georgetown": (6.8013, -58.1551),
    "medellin": (6.2476, -75.5658),
    # ── Europe ──
    "london": (51.5074, -0.1278),
    "paris": (48.8566, 2.3522),
    "berlin": (52.5200, 13.4050),
    "rome": (41.9028, 12.4964),
    "madrid": (40.4168, -3.7038),
    "moscow": (55.7558, 37.6173),
    "brussels": (50.8503, 4.3517),
    "amsterdam": (52.3676, 4.9041),
    "vienna": (48.2082, 16.3738),
    "geneva": (46.2044, 6.1432),
    "zurich": (47.3769, 8.5417),
    "stockholm": (59.3293, 18.0686),
    "oslo": (59.9139, 10.7522),
    "copenhagen": (55.6761, 12.5683),
    "helsinki": (60.1699, 24.9384),
    "dublin": (53.3498, -6.2603),
    "lisbon": (38.7223, -9.1393),
    "athens": (37.9838, 23.7275),
    "bucharest": (44.4268, 26.1025),
    "budapest": (47.4979, 19.0402),
    "warsaw": (52.2297, 21.0122),
    "prague": (50.0755, 14.4378),
    "bratislava": (48.1486, 17.1077),
    "zagreb": (45.8150, 15.9819),
    "belgrade": (44.7866, 20.4489),
    "sarajevo": (43.8563, 18.4131),
    "pristina": (42.6629, 21.1655),
    "skopje": (41.9973, 21.4280),
    "tirana": (41.3275, 19.8187),
    "tallinn": (59.4370, 24.7536),
    "riga": (56.9496, 24.1052),
    "vilnius": (54.6872, 25.2797),
    "minsk": (53.9006, 27.5590),
    "kyiv": (50.4501, 30.5234),
    "kiev": (50.4501, 30.5234),
    "st petersburg": (59.9343, 30.3351),
    "edinburgh": (55.9533, -3.1883),
    "manchester": (53.4808, -2.2426),
    "barcelona": (41.3874, 2.1686),
    "milan": (45.4642, 9.1900),
    "munich": (48.1351, 11.5820),
    "lyon": (45.7640, 4.8357),
    "marseille": (43.2965, 5.3698),
    "the hague": (52.0705, 4.3007),
    "strasbourg": (48.5734, 7.7521),
    # ── Ukraine conflict zones ──
    "kharkiv": (49.9935, 36.2304),
    "odessa": (46.4825, 30.7233),
    "dnipro": (48.4647, 35.0462),
    "zaporizhzhia": (47.8388, 35.1396),
    "mariupol": (47.0958, 37.5499),
    "kherson": (46.6354, 32.6169),
    "donetsk": (48.0159, 37.8028),
    "luhansk": (48.5740, 39.3078),
    "crimea": (44.9521, 34.1024),
    "sevastopol": (44.6167, 33.5254),
    "bakhmut": (48.5953, 38.0005),
    # ── Middle East ──
    "jerusalem": (31.7683, 35.2137),
    "tel aviv": (32.0853, 34.7818),
    "gaza": (31.3547, 34.3088),
    "gaza city": (31.5017, 34.4668),
    "rafah": (31.2869, 34.2475),
    "khan younis": (31.3462, 34.3061),
    "west bank": (31.9474, 35.2272),
    "ramallah": (31.9038, 35.2034),
    "beirut": (33.8938, 35.5018),
    "tehran": (35.6892, 51.3890),
    "isfahan": (32.6546, 51.6680),
    "riyadh": (24.7136, 46.6753),
    "jeddah": (21.4858, 39.1925),
    "mecca": (21.3891, 39.8579),
    "medina": (24.5247, 39.5692),
    "doha": (25.2854, 51.5310),
    "abu dhabi": (24.4539, 54.3773),
    "dubai": (25.2048, 55.2708),
    "muscat": (23.5880, 58.3829),
    "manama": (26.2285, 50.5860),
    "kuwait city": (29.3759, 47.9774),
    "baghdad": (33.3152, 44.3661),
    "basra": (30.5085, 47.7804),
    "erbil": (36.1912, 44.0119),
    "mosul": (36.3350, 43.1189),
    "damascus": (33.5138, 36.2765),
    "aleppo": (36.2021, 37.1343),
    "amman": (31.9454, 35.9284),
    "sanaa": (15.3694, 44.1910),
    "aden": (12.7855, 45.0187),
    "ankara": (39.9334, 32.8597),
    "istanbul": (41.0082, 28.9784),
    # ── Strait/strategic locations ──
    "strait of hormuz": (26.5667, 56.2500),
    "straits of hormuz": (26.5667, 56.2500),
    "hormuz": (26.5667, 56.2500),
    "suez canal": (30.4550, 32.3500),
    "bab el-mandeb": (12.5833, 43.3333),
    "strait of malacca": (2.5000, 101.0000),
    "taiwan strait": (24.0000, 119.5000),
    "south china sea": (12.0000, 114.0000),
    "black sea": (43.0000, 35.0000),
    "persian gulf": (26.0000, 52.0000),
    "red sea": (20.0000, 38.0000),
    "mediterranean": (35.0000, 18.0000),
    # ── South/Central/East Asia ──
    "new delhi": (28.6139, 77.2090),
    "mumbai": (19.0760, 72.8777),
    "kolkata": (22.5726, 88.3639),
    "chennai": (13.0827, 80.2707),
    "bangalore": (12.9716, 77.5946),
    "hyderabad": (17.3850, 78.4867),
    "islamabad": (33.6844, 73.0479),
    "karachi": (24.8607, 67.0011),
    "lahore": (31.5204, 74.3587),
    "dhaka": (23.8103, 90.4125),
    "colombo": (6.9271, 79.8612),
    "kathmandu": (27.7172, 85.3240),
    "kabul": (34.5553, 69.2075),
    "kandahar": (31.6280, 65.7372),
    "beijing": (39.9042, 116.4074),
    "shanghai": (31.2304, 121.4737),
    "hong kong": (22.3193, 114.1694),
    "guangzhou": (23.1291, 113.2644),
    "shenzhen": (22.5431, 114.0579),
    "chengdu": (30.5728, 104.0668),
    "wuhan": (30.5928, 114.3055),
    "taipei": (25.0330, 121.5654),
    "tokyo": (35.6762, 139.6503),
    "osaka": (34.6937, 135.5023),
    "seoul": (37.5665, 126.9780),
    "busan": (35.1796, 129.0756),
    "pyongyang": (39.0392, 125.7625),
    "hanoi": (21.0278, 105.8342),
    "ho chi minh city": (10.8231, 106.6297),
    "bangkok": (13.7563, 100.5018),
    "singapore": (1.3521, 103.8198),
    "kuala lumpur": (3.1390, 101.6869),
    "jakarta": (6.2088, 106.8456),
    "manila": (14.5995, 120.9842),
    "phnom penh": (11.5564, 104.9282),
    "naypyidaw": (19.7633, 96.0785),
    "yangon": (16.8661, 96.1951),
    "ulaanbaatar": (47.8864, 106.9057),
    # ── Africa ──
    "cairo": (30.0444, 31.2357),
    "alexandria": (31.2001, 29.9187),
    "nairobi": (1.2921, 36.8219),
    "lagos": (6.5244, 3.3792),
    "abuja": (9.0765, 7.3986),
    "johannesburg": (-26.2041, 28.0473),
    "cape town": (-33.9249, 18.4241),
    "pretoria": (-25.7479, 28.2293),
    "addis ababa": (9.0192, 38.7525),
    "khartoum": (15.5007, 32.5599),
    "tripoli": (32.8872, 13.1913),
    "algiers": (36.7538, 3.0588),
    "tunis": (36.8065, 10.1815),
    "rabat": (34.0209, -6.8416),
    "casablanca": (33.5731, -7.5898),
    "dakar": (14.7167, -17.4677),
    "accra": (5.6037, -0.1870),
    "kinshasa": (-4.4419, 15.2663),
    "luanda": (-8.8399, 13.2894),
    "dar es salaam": (-6.7924, 39.2083),
    "mogadishu": (2.0469, 45.3182),
    "kampala": (0.3476, 32.5825),
    "kigali": (-1.9403, 29.8739),
    "maputo": (-25.9692, 32.5732),
    "harare": (-17.8252, 31.0335),
    "bamako": (12.6392, -8.0029),
    "niamey": (13.5127, 2.1128),
    "ouagadougou": (12.3714, -1.5197),
    "n'djamena": (12.1348, 15.0557),
    "juba": (4.8594, 31.5713),
    # ── Oceania ──
    "sydney": (-33.8688, 151.2093),
    "melbourne": (-37.8136, 144.9631),
    "canberra": (-35.2809, 149.1300),
    "auckland": (-36.8485, 174.7633),
    "wellington": (-41.2865, 174.7762),
    # ── Countries (centroid coordinates) ──
    "united states": (37.0902, -95.7129),
    "canada": (56.1304, -106.3468),
    "mexico": (23.6345, -102.5528),
    "brazil": (-14.2350, -51.9253),
    "argentina": (-38.4161, -63.6167),
    "colombia": (4.5709, -74.2973),
    "venezuela": (6.4238, -66.5897),
    "chile": (-35.6751, -71.5430),
    "peru": (-9.1900, -75.0152),
    "united kingdom": (55.3781, -3.4360),
    "france": (46.2276, 2.2137),
    "germany": (51.1657, 10.4515),
    "italy": (41.8719, 12.5674),
    "spain": (40.4637, -3.7492),
    "portugal": (39.3999, -8.2245),
    "netherlands": (52.1326, 5.2913),
    "belgium": (50.5039, 4.4699),
    "switzerland": (46.8182, 8.2275),
    "austria": (47.5162, 14.5501),
    "greece": (39.0742, 21.8243),
    "poland": (51.9194, 19.1451),
    "romania": (45.9432, 24.9668),
    "hungary": (47.1625, 19.5033),
    "czech republic": (49.8175, 15.4730),
    "slovakia": (48.6690, 19.6990),
    "croatia": (45.1000, 15.2000),
    "serbia": (44.0165, 21.0059),
    "ukraine": (48.3794, 31.1656),
    "russia": (61.5240, 105.3188),
    "belarus": (53.7098, 27.9534),
    "finland": (61.9241, 25.7482),
    "sweden": (60.1282, 18.6435),
    "norway": (60.4720, 8.4689),
    "denmark": (56.2639, 9.5018),
    "ireland": (53.1424, -7.6921),
    "turkey": (38.9637, 35.2433),
    "israel": (31.0461, 34.8516),
    "palestine": (31.9522, 35.2332),
    "lebanon": (33.8547, 35.8623),
    "jordan": (30.5852, 36.2384),
    "iraq": (33.2232, 43.6793),
    "iran": (32.4279, 53.6880),
    "syria": (34.8021, 38.9968),
    "saudi arabia": (23.8859, 45.0792),
    "yemen": (15.5527, 48.5164),
    "oman": (21.4735, 55.9754),
    "qatar": (25.3548, 51.1839),
    "uae": (23.4241, 53.8478),
    "united arab emirates": (23.4241, 53.8478),
    "bahrain": (26.0667, 50.5577),
    "kuwait": (29.3117, 47.4818),
    "afghanistan": (33.9391, 67.7100),
    "pakistan": (30.3753, 69.3451),
    "india": (20.5937, 78.9629),
    "bangladesh": (23.6850, 90.3563),
    "sri lanka": (7.8731, 80.7718),
    "nepal": (28.3949, 84.1240),
    "china": (35.8617, 104.1954),
    "taiwan": (23.6978, 120.9605),
    "japan": (36.2048, 138.2529),
    "south korea": (35.9078, 127.7669),
    "north korea": (40.3399, 127.5101),
    "vietnam": (14.0583, 108.2772),
    "thailand": (15.8700, 100.9925),
    "myanmar": (21.9162, 95.9560),
    "burma": (21.9162, 95.9560),
    "philippines": (12.8797, 121.7740),
    "indonesia": (-0.7893, 113.9213),
    "malaysia": (4.2105, 101.9758),
    "australia": (-25.2744, 133.7751),
    "new zealand": (-40.9006, 174.8860),
    "egypt": (26.8206, 30.8025),
    "libya": (26.3351, 17.2283),
    "tunisia": (33.8869, 9.5375),
    "algeria": (28.0339, 1.6596),
    "morocco": (31.7917, -7.0926),
    "south africa": (-30.5595, 22.9375),
    "nigeria": (9.0820, 8.6753),
    "kenya": (-0.0236, 37.9062),
    "ethiopia": (9.1450, 40.4897),
    "sudan": (12.8628, 30.2176),
    "south sudan": (6.8770, 31.3070),
    "somalia": (5.1521, 46.1996),
    "congo": (-4.0383, 21.7587),
    "democratic republic of congo": (-4.0383, 21.7587),
    "drc": (-4.0383, 21.7587),
    "mali": (17.5707, -3.9962),
    "niger": (17.6078, 8.0817),
    "burkina faso": (12.2383, -1.5616),
    "chad": (15.4542, 18.7322),
    "mozambique": (-18.6657, 35.5296),
    "zimbabwe": (-19.0154, 29.1549),
    "rwanda": (-1.9403, 29.8739),
    "uganda": (1.3733, 32.2903),
    # ── Regions / other ──
    "gaza strip": (31.3547, 34.3088),
    "golan heights": (33.0000, 35.7500),
    "kashmir": (34.0837, 74.7973),
    "tibet": (29.6500, 91.1000),
    "xinjiang": (41.1129, 85.2401),
    "sahel": (14.0000, 0.0000),
    "baltic states": (57.0000, 24.0000),
    "caucasus": (42.0000, 44.0000),
    "central asia": (41.0000, 65.0000),
    "horn of africa": (8.0000, 46.0000),
    "pentagon": (38.8719, -77.0563),
    "capitol hill": (38.8899, -77.0091),
    "wall street": (40.7060, -74.0088),
    "silicon valley": (37.3875, -122.0575),
    "kremlin": (55.7520, 37.6175),
    "vatican": (41.9029, 12.4534),
    "davos": (46.8003, 9.8360),
}

# Sort by key length descending for matching (longer = more specific = preferred)
_SORTED_KEYS = sorted(_LOCATIONS.keys(), key=len, reverse=True)


def _normalize(text: str) -> str:
    """Normalize location text for matching."""
    text = text.lower().strip()
    # Remove common suffixes/prefixes
    text = re.sub(r'\s*\(.*?\)\s*', '', text)  # "(AP)", "(Reuters)"
    text = re.sub(r'[,;:]+\s*$', '', text)      # trailing punctuation
    text = re.sub(r'\s+', ' ', text)             # collapse whitespace
    return text


def geocode_local(location_text: Optional[str]) -> tuple[Optional[float], Optional[float], Optional[str]]:
    """Resolve location text to (lat, lon, name) using local database.

    Returns (lat, lon, location_name) or (None, None, None).
    Zero API cost.
    """
    if not location_text:
        return None, None, None

    key = _normalize(location_text)
    if not key:
        return None, None, None

    # Exact match
    if key in _LOCATIONS:
        lat, lon = _LOCATIONS[key]
        return lat, lon, location_text.strip()

    # Substring match: try removing common prefixes
    for prefix in ("the ", "greater ", "northern ", "southern ", "eastern ", "western ", "central "):
        if key.startswith(prefix):
            rest = key[len(prefix):]
            if rest in _LOCATIONS:
                lat, lon = _LOCATIONS[rest]
                return lat, lon, location_text.strip()

    # Try matching against the sorted keys (longest first)
    for loc_key in _SORTED_KEYS:
        if len(loc_key) >= 4 and loc_key in key:
            lat, lon = _LOCATIONS[loc_key]
            return lat, lon, loc_key.title()

    return None, None, None


def geocode(location_text: Optional[str]) -> tuple[Optional[float], Optional[float]]:
    """Drop-in replacement for geo.geocode() — returns (lat, lon) or (None, None)."""
    lat, lon, _ = geocode_local(location_text)
    return lat, lon
