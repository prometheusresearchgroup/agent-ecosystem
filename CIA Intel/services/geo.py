"""
CIA Intel — Geocoding: resolve location text to lat/lon.

Uses Gemini CLI ($0) for geocoding. Falls back to a small built-in lookup.
"""
import json
import os
import re
import subprocess
from typing import Optional


GEMINI_CLI = "/usr/bin/gemini"

# Common locations for instant lookup (avoids LLM call)
_KNOWN_LOCATIONS = {
    "washington": (38.9072, -77.0369),
    "washington dc": (38.9072, -77.0369),
    "new york": (40.7128, -74.0060),
    "london": (51.5074, -0.1278),
    "paris": (48.8566, 2.3522),
    "moscow": (55.7558, 37.6173),
    "beijing": (39.9042, 116.4074),
    "tokyo": (35.6762, 139.6503),
    "berlin": (52.5200, 13.4050),
    "jerusalem": (31.7683, 35.2137),
    "kyiv": (50.4501, 30.5234),
    "taipei": (25.0330, 121.5654),
    "gaza": (31.3547, 34.3088),
    "tel aviv": (32.0853, 34.7818),
    "brussels": (50.8503, 4.3517),
    "geneva": (46.2044, 6.1432),
    "cairo": (30.0444, 31.2357),
    "riyadh": (24.7136, 46.6753),
    "tehran": (35.6892, 51.3890),
    "islamabad": (33.6844, 73.0479),
    "new delhi": (28.6139, 77.2090),
    "mumbai": (19.0760, 72.8777),
    "bangkok": (13.7563, 100.5018),
    "singapore": (1.3521, 103.8198),
    "sydney": (33.8688, 151.2093),
    "nairobi": (1.2921, 36.8219),
    "lagos": (6.5244, 3.3792),
    "johannesburg": (-26.2041, 28.0473),
    "mexico city": (19.4326, -99.1332),
    "buenos aires": (-34.6037, -58.3816),
    "brasilia": (-15.7975, -47.8919),
    "sao paulo": (-23.5505, -46.6333),
    "ottawa": (45.4215, -75.6972),
    "rome": (41.9028, 12.4964),
    "madrid": (40.4168, -3.7038),
    "ankara": (39.9334, 32.8597),
    "kabul": (34.5553, 69.2075),
    "baghdad": (33.3152, 44.3661),
    "damascus": (33.5138, 36.2765),
    "seoul": (37.5665, 126.9780),
    "pyongyang": (39.0392, 125.7625),
    "ukraine": (48.3794, 31.1656),
    "russia": (61.5240, 105.3188),
    "china": (35.8617, 104.1954),
    "united states": (37.0902, -95.7129),
    "india": (20.5937, 78.9629),
    "iran": (32.4279, 53.6880),
    "israel": (31.0461, 34.8516),
    "turkey": (38.9637, 35.2433),
    "germany": (51.1657, 10.4515),
    "france": (46.2276, 2.2137),
    "united kingdom": (55.3781, -3.4360),
    "japan": (36.2048, 138.2529),
    "south korea": (35.9078, 127.7669),
    "north korea": (40.3399, 127.5101),
    "taiwan": (23.6978, 120.9605),
    "pakistan": (30.3753, 69.3451),
    "afghanistan": (33.9391, 67.7100),
    "iraq": (33.2232, 43.6793),
    "syria": (34.8021, 38.9968),
    "saudi arabia": (23.8859, 45.0792),
    "egypt": (26.8206, 30.8025),
    "nigeria": (9.0820, 8.6753),
    "south africa": (-30.5595, 22.9375),
    "brazil": (-14.2350, -51.9253),
    "mexico": (23.6345, -102.5528),
    "canada": (56.1304, -106.3468),
    "australia": (-25.2744, 133.7751),
}


def geocode(location_text: Optional[str]) -> tuple[Optional[float], Optional[float]]:
    """
    Resolve location text to (lat, lon) or (None, None).
    """
    if not location_text:
        return None, None

    # Check built-in lookup first
    key = location_text.strip().lower()
    if key in _KNOWN_LOCATIONS:
        return _KNOWN_LOCATIONS[key]

    # Try Gemini CLI
    if os.path.exists(GEMINI_CLI):
        prompt = (
            f'What are the latitude and longitude of "{location_text}"? '
            'Return ONLY a JSON object: {"lat": number, "lon": number}. '
            'If unknown, return {"lat": null, "lon": null}.'
        )
        try:
            result = subprocess.run(
                [GEMINI_CLI, "-p", prompt],
                capture_output=True, text=True, timeout=15,
                env={**os.environ, "TERM": "dumb"},
            )
            if result.returncode == 0 and result.stdout.strip():
                text = result.stdout.strip()
                match = re.search(r'\{[^{}]*\}', text)
                if match:
                    data = json.loads(match.group(0))
                    lat = data.get("lat")
                    lon = data.get("lon")
                    if lat is not None and lon is not None:
                        return float(lat), float(lon)
        except (subprocess.TimeoutExpired, json.JSONDecodeError, Exception):
            pass

    return None, None
