"""Turns a point on the map into a postal address, for the branch form.

Uses OpenStreetMap's Nominatim, which needs no key. Its usage policy allows
about one request a second and asks for a User-Agent that names the app:
https://operations.osmfoundation.org/policies/nominatim/
"""

import json
import logging
from urllib.parse import urlencode
from urllib.request import Request, urlopen

logger = logging.getLogger(__name__)

REVERSE_URL = 'https://nominatim.openstreetmap.org/reverse'
USER_AGENT = 'MenisoftAdmin/1.0 (branch address lookup)'
TIMEOUT_SECONDS = 8


class LookupFailed(Exception):
    """The address service could not be reached or sent back junk."""


def _first(parts, *keys):
    return next((parts[key] for key in keys if parts.get(key)), '')


def _format(place):
    """Door no, street, area, city, state pincode."""
    parts = place.get('address') or {}
    state_pin = ' '.join(filter(None, [parts.get('state'), parts.get('postcode')]))
    pieces = [
        parts.get('house_number', ''),
        _first(parts, 'road', 'pedestrian', 'footway'),
        _first(parts, 'neighbourhood', 'suburb', 'quarter', 'hamlet'),
        _first(parts, 'city', 'town', 'village', 'municipality', 'county'),
        state_pin,
    ]
    # the area and the city are often the same name
    lines = list(dict.fromkeys(piece.strip() for piece in pieces if piece.strip()))
    return ', '.join(lines) or place.get('display_name', '')


def find_address(latitude, longitude, timeout=TIMEOUT_SECONDS):
    """The address at this point, or '' when there is none (open sea, say)."""
    query = urlencode({
        'format': 'jsonv2',
        'lat': f'{latitude:.6f}',
        'lon': f'{longitude:.6f}',
        'addressdetails': 1,
        'zoom': 18,
        'accept-language': 'en',
    })
    request = Request(f'{REVERSE_URL}?{query}', headers={'User-Agent': USER_AGENT})
    try:
        with urlopen(request, timeout=timeout) as response:
            place = json.load(response)
    except (OSError, ValueError) as exc:
        # URLError, HTTPError and timeouts are all OSErrors
        logger.warning('Address lookup failed: %s', exc)
        raise LookupFailed from exc

    if not isinstance(place, dict) or place.get('error'):
        return ''
    return _format(place)[:500]
