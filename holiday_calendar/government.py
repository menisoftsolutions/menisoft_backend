"""Government holidays, from the state's own order or free sources that need no key.

Tamil Nadu's list comes from the India Calendar API, which takes it from the national
portal. It is a community project that has only some years, so a year it lacks can be
written into ORDERS from the government's order. With neither, the Government of India's
holidays come from Google's public "Holidays in India" calendar.
"""

import datetime
import json
import logging
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

logger = logging.getLogger(__name__)

TAMIL_NADU_URL = 'https://calendar-api-d7a8.onrender.com/v1/holidays'
INDIA_URL = ('https://calendar.google.com/calendar/ical/'
             'en.indian%23holiday%40group.v.calendar.google.com/public/basic.ics')
# nothing about who is asking goes to these services
USER_AGENT = 'holiday-calendar/1.0'


# {year: {(month, day): name}} as Tamil Nadu's order lists them, without the day for banks alone
ORDERS = {
    # G.O. (Ms.) No. 613, Public (Miscellaneous) Department, 6 October 2026
    2027: {
        (1, 1): "New Year's Day",
        (1, 15): 'Pongal',
        (1, 16): 'Thiruvalluvar Day',
        (1, 17): 'Uzhavar Thirunal',
        (1, 22): 'Thai Poosam',
        (1, 26): 'Republic Day',
        (3, 10): "Ramzan (Idu'l Fitr)",
        (3, 26): 'Good Friday',
        (4, 7): "Telugu New Year's Day",
        (4, 14): "Tamil New Year's Day / Dr. B.R. Ambedkar's Birthday",
        (4, 19): 'Mahaveer Jayanthi',
        (5, 1): 'May Day',
        (5, 17): 'Bakrid (Idul Zuha)',
        (6, 15): 'Muharram (Yaom-E-Shahadath)',
        (8, 15): "Independence Day / Milad-un-Nabi (Prophet's Birthday)",
        (8, 25): 'Krishna Jayanthi',
        (9, 4): 'Vinayakar Chathurthi',
        (10, 2): 'Gandhi Jayanthi',
        (10, 8): 'Ayutha Pooja',
        (10, 9): 'Vijaya Dasami',
        (10, 28): 'Deepavali',
        (12, 25): 'Christmas',
    },
}
# Tamil Nadu closes on these every year, though the national list leaves them out
EVERY_YEAR = {(1, 1): "New Year's Day", (4, 14): "Dr. B.R. Ambedkar's Birthday", (5, 1): 'May Day'}


class FetchFailed(Exception):
    """A holiday source could not be reached or sent back junk."""


class NotPublished(Exception):
    """The source has no list for that year."""


def _get(url, timeout):
    try:
        with urlopen(Request(url, headers={'User-Agent': USER_AGENT}), timeout=timeout) as response:
            return response.read().decode('utf-8')
    except (OSError, ValueError) as exc:
        # URLError, HTTPError and timeouts are all OSErrors
        if isinstance(exc, HTTPError) and exc.code == 404:
            raise NotPublished from exc
        logger.warning('Holiday fetch failed: %s', exc)
        raise FetchFailed from exc


def _by_date(holidays):
    """{date: name}, the names joined on a day that has more than one."""
    days = {}
    for date, name in holidays:
        days.setdefault(date, {})[name.strip()] = None
    if not days:
        raise NotPublished
    return {date: ' / '.join(names)[:150] for date, names in days.items()}


def _in(year, days):
    return {datetime.date(year, month, day): name for (month, day), name in days.items()}


def tamil_nadu(year):
    """The state government's holidays that year, {date: name}."""
    if year in ORDERS:
        return _in(year, ORDERS[year])
    query = urlencode({'country': 'IN', 'region': 'TN', 'year': year})
    # its free server sleeps when idle, so the first call after a while is slow
    text = _get(f'{TAMIL_NADU_URL}?{query}', timeout=45)
    try:
        return _by_date(
            (datetime.date.fromisoformat(row['date']), row['name'])
            for row in json.loads(text)['data']
            if row['type'] == 'gazetted_holiday' and row['level'] == 'state'
            # that one is for banks alone
            and 'closing of accounts' not in row['name'].lower())
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        logger.warning('Holiday list not understood: %s', exc)
        raise FetchFailed from exc


def india(year):
    """The Government of India's holidays that year and EVERY_YEAR's, {date: name}."""
    text = _get(INDIA_URL, timeout=15)
    if 'BEGIN:VCALENDAR' not in text:
        raise FetchFailed
    # a long line is folded onto the next, which starts with a space
    text = text.replace('\r\n', '\n').replace('\n ', '')
    holidays = []
    try:
        for event in text.split('BEGIN:VEVENT')[1:]:
            fields = dict(line.split(':', 1) for line in event.split('\n') if ':' in line)
            start = fields.get('DTSTART;VALUE=DATE', '')
            # the calendar has observances too, which are working days
            if start.startswith(str(year)) and fields.get('DESCRIPTION', '').startswith('Public holiday'):
                date = datetime.datetime.strptime(start, '%Y%m%d').date()
                holidays.append((date, fields['SUMMARY'].replace('\\,', ',')))
    except (ValueError, KeyError) as exc:
        logger.warning('Holiday calendar not understood: %s', exc)
        raise FetchFailed from exc
    # where both have a day, the calendar's name for it stands
    national = _by_date(holidays)
    return {**_in(year, EVERY_YEAR), **national}
