"""Indian GST reference data and checks shared by seller and buyer details.

* ``STATES``: the two-digit GST state codes. They are the first two characters of every GSTIN and
  the "place of supply" printed on invoices.
* ``UTGST_CODES``: union territories without a legislature. Inside them the state half of GST is
  UTGST instead of SGST (CGST + UTGST); Delhi, Puducherry and Jammu and Kashmir have legislatures and
  use SGST.
* ``gstin_problem``: format and check-digit validation of a GSTIN (15 characters: state code, PAN,
  entity number, "Z", check character).
* ``india_now`` / ``financial_year``: invoices are dated and numbered in India time; the financial
  year runs 1 April to 31 March, so an invoice issued at 23:30 IST on 31 March is in the old year.
"""
from __future__ import annotations

import re
from datetime import datetime
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")

STATES: dict[str, str] = {
    "01": "Jammu and Kashmir", "02": "Himachal Pradesh", "03": "Punjab", "04": "Chandigarh",
    "05": "Uttarakhand", "06": "Haryana", "07": "Delhi", "08": "Rajasthan", "09": "Uttar Pradesh",
    "10": "Bihar", "11": "Sikkim", "12": "Arunachal Pradesh", "13": "Nagaland", "14": "Manipur",
    "15": "Mizoram", "16": "Tripura", "17": "Meghalaya", "18": "Assam", "19": "West Bengal",
    "20": "Jharkhand", "21": "Odisha", "22": "Chhattisgarh", "23": "Madhya Pradesh", "24": "Gujarat",
    "26": "Dadra and Nagar Haveli and Daman and Diu", "27": "Maharashtra", "29": "Karnataka", "30": "Goa",
    "31": "Lakshadweep", "32": "Kerala", "33": "Tamil Nadu", "34": "Puducherry",
    "35": "Andaman and Nicobar Islands", "36": "Telangana", "37": "Andhra Pradesh", "38": "Ladakh",
    "97": "Other Territory",
}
UTGST_CODES = frozenset({"04", "26", "31", "35", "38"})

GSTIN_RE = re.compile(r"^[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z]$")
_CHARS = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"


def gstin_check_char(first14: str) -> str:
    """The 15th (check) character for the first 14 characters of a GSTIN (GSTN's base-36 checksum)."""
    total = 0
    for i, ch in enumerate(first14):
        product = _CHARS.index(ch) * (2 if i % 2 else 1)
        total += product // 36 + product % 36
    return _CHARS[(36 - total % 36) % 36]


def gstin_problem(gstin: str) -> str | None:
    """Why a GSTIN is invalid ("format", "check digit" or "state code"), or None when it is valid.

    Expects the value already trimmed and upper-cased.
    """
    if not GSTIN_RE.match(gstin):
        return "format"
    if gstin_check_char(gstin[:14]) != gstin[14]:
        return "check digit"
    if gstin[:2] not in STATES:
        return "state code"
    return None


def state_label(code: str) -> str:
    """``"Jharkhand (20)"``: how a state is printed as the place of supply."""
    return f"{STATES.get(code, 'Unknown')} ({code})"


def india_now() -> datetime:
    """The current time in India (invoice dates and financial years use it)."""
    return datetime.now(IST)


def financial_year(when: datetime) -> str:
    """The Indian financial year of a moment, e.g. ``"2026-27"`` for any time from 1 Apr 2026 to 31 Mar 2027 IST."""
    local = when.astimezone(IST)
    start = local.year if local.month >= 4 else local.year - 1
    return f"{start}-{str(start + 1)[-2:]}"
