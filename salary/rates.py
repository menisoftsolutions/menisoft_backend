"""How a gross salary splits, and what PF, ESI and TDS take from it. The salary form shows the
same figures (salary/_components/rates.ts in the frontend), so change them together."""

from decimal import ROUND_HALF_UP, Decimal

CENT = Decimal('0.01')
# what a salary starts with, in percent of the gross; the special allowance is the rest. Each
# salary can set its own.
BASIC_PERCENT = Decimal(50)
HRA_PERCENT = Decimal(15)

PF_RATE = Decimal('0.12')
# the most PF takes when it is limited
PF_LIMIT = Decimal(1800)
ESI_RATE = Decimal('0.0075')
# ESI is only for gross salaries up to this
ESI_UP_TO = Decimal(21000)
# TDS is charged on those with neither PF nor ESI, once the year's pay crosses this
TDS_RATE = Decimal('0.01')
TDS_OVER = Decimal(100000)


def money(value):
    return value.quantize(CENT, ROUND_HALF_UP)


def split(gross, basic_percent, hra_percent):
    """(basic, house rent allowance, special allowance), which add up to the gross."""
    basic, hra = money(gross * basic_percent / 100), money(gross * hra_percent / 100)
    return basic, hra, gross - basic - hra


def provident_fund(pf_type, capped, earned_gross, basic_percent, hra_percent):
    """PF on what was earned of the gross: 12% of its basic, or of all but its HRA."""
    if pf_type == 'none':
        return Decimal(0)
    basic, hra, _ = split(earned_gross, basic_percent, hra_percent)
    taken = money((basic if pf_type == 'basic' else earned_gross - hra) * PF_RATE)
    return min(taken, PF_LIMIT) if capped else taken


def state_insurance(esi, gross, earned_gross):
    """ESI on what was earned of the gross, for those it is on for and may have it."""
    return money(earned_gross * ESI_RATE) if esi and gross <= ESI_UP_TO else Decimal(0)


def financial_year(year, month):
    """The year its April to March began in."""
    return year if month >= 4 else year - 1
