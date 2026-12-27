"""The customer's billing details printed on their invoices.

Kept on the owner's billing account: ``address_json`` holds name and address, ``tax_id`` the GSTIN.

* **India (INR orders):** name, address, city, PIN and state are required, because the state decides
  CGST + SGST or IGST and is printed as the place of supply for every online sale (Circular
  242/36/2024-GST). A GSTIN is optional (B2B); when given, its first two digits must be that state.
* **Outside India (USD orders, exports):** name, address, city and country name are required (Rule
  46(f): name and address of the recipient). State/region and postal code are optional.

Details are required before paying (``require_complete``), and the invoice worker checks them again
when it issues the invoice. Text must be printable in the invoice font (Latin letters,
:func:`unprintable`), so "名前" is refused with a clear message rather than printed as boxes.
"""
from __future__ import annotations

import re
from typing import Any

from sqlalchemy.orm import Session

from app.core import gst
from app.core.errors import VhealthError
from app.models.billing import BillingAccount

LABELS = {
    "name": "Name on invoices", "line1": "Address", "line2": "Address line 2", "city": "City",
    "postal_code": "PIN / postal code", "state_code": "State", "region": "State / region",
    "country_name": "Country", "gstin": "GSTIN",
}
ADDRESS_FIELDS = ("name", "line1", "line2", "city", "postal_code", "state_code", "region", "country_name")
MAX_LEN = 120
PIN_RE = re.compile(r"^[1-9][0-9]{5}$")
POSTAL_RE = re.compile(r"^[A-Za-z0-9 -]{2,12}$")


def unprintable(text: str) -> str | None:
    """The first character the invoice font (Helvetica, Windows-1252) can't print, or None when all can."""
    for ch in text:
        try:
            ch.encode("cp1252")
        except UnicodeEncodeError:
            return ch
    return None


def account(db: Session, owner_type: str, owner_id: int) -> BillingAccount | None:
    """The owner's billing account (the oldest, if several)."""
    return db.query(BillingAccount).filter(
        BillingAccount.owner_type == owner_type, BillingAccount.owner_id == owner_id
    ).order_by(BillingAccount.id).first()


def problems(address: dict[str, Any], gstin: str | None, india: bool) -> list[str]:
    """What's missing or wrong for an invoice to this buyer; ``[]`` when it can be issued.

    Args:
        address: the billing account's ``address_json`` (``country`` is the code it was entered for).
        india: the order is in INR (Indian customer), so an Indian address and state are needed.
    """
    if address.get("country") and (address["country"] == "IN") != india:
        return ["An address in India" if india else "An address outside India"]
    need = ["name", "line1", "city"] + (["postal_code", "state_code"] if india else ["country_name"])
    out = [LABELS[key] for key in need if not address.get(key)]
    if india and gstin and address.get("state_code") and gstin[:2] != address["state_code"]:
        out.append(f"State (your GSTIN is registered in {gst.state_label(gstin[:2])})")
    return out


def view(db: Session, owner_type: str, owner_id: int, country: str) -> dict[str, Any]:
    """The form's values (blank when not set) and what's still missing, for the owner's billing country."""
    ba = account(db, owner_type, owner_id)
    address = dict(ba.address_json or {}) if ba else {}
    if address.get("country") not in (None, country):
        address = {}  # entered for another billing country; ask again
    return {
        "country": country,
        "details": {**{key: address.get(key, "") for key in ADDRESS_FIELDS}, "gstin": (ba.tax_id if ba else None) or ""},
        "labels": LABELS,
        "states": [{"code": code, "name": name} for code, name in gst.STATES.items()],
        "missing": problems({**address, "country": country}, ba.tax_id if ba else None, country == "IN"),
    }


def save(db: Session, owner_type: str, owner_id: int, country: str, payload: dict[str, Any]) -> dict[str, Any]:
    """Validate and store the billing details for an owner billed in ``country``; blanks are allowed (shown as missing).

    Raises:
        VhealthError(422, "invalid_billing_details"): ``details.fields`` maps each bad field to the reason.
    """
    from app.services import billing_service
    india = country == "IN"
    clean = {key: " ".join(str(payload.get(key) or "").split()) for key in (*ADDRESS_FIELDS, "gstin")}
    clean["gstin"] = clean["gstin"].upper().replace(" ", "")
    if india:
        clean["region"] = clean["country_name"] = ""
    else:
        clean["state_code"] = clean["gstin"] = ""
    errors: dict[str, str] = {}
    for key, value in clean.items():
        bad = unprintable(value)
        if len(value) > MAX_LEN:
            errors[key] = f"At most {MAX_LEN} characters"
        elif bad:
            errors[key] = f"Use English letters: invoices can't print “{bad}”"
    if india:
        if clean["postal_code"] and not PIN_RE.match(clean["postal_code"]):
            errors["postal_code"] = "A 6-digit PIN code"
        if clean["state_code"] and clean["state_code"] not in gst.STATES:
            errors["state_code"] = "Choose a state"
        problem = gst.gstin_problem(clean["gstin"]) if clean["gstin"] else None
        if problem:
            errors["gstin"] = f"That GSTIN isn't valid ({problem}). It is 15 characters, like 27ABCDE1234F1Z0"
        elif clean["gstin"] and clean["state_code"] and clean["gstin"][:2] != clean["state_code"]:
            errors["gstin"] = f"This GSTIN is registered in {gst.state_label(clean['gstin'][:2])}; choose that state"
    elif clean["postal_code"] and not POSTAL_RE.match(clean["postal_code"]):
        errors["postal_code"] = "Letters, digits, spaces and dashes only"
    if errors:
        raise VhealthError(422, "invalid_billing_details", "Some billing details need fixing", details={"fields": errors})

    ba = account(db, owner_type, owner_id) or billing_service.create_billing_account(
        db, owner_type, owner_id, "manual", country=country)
    ba.address_json = {**{key: clean[key] for key in ADDRESS_FIELDS}, "country": country}
    ba.tax_id = clean["gstin"] or None
    ba.country = country
    db.commit()
    return view(db, owner_type, owner_id, country)


def require_complete(db: Session, owner_type: str, owner_id: int, india: bool) -> None:
    """Refuse to take a payment until the invoice can be issued to this buyer.

    Raises:
        VhealthError(409, "billing_details_required"): ``details.missing`` lists what to fill in.
    """
    ba = account(db, owner_type, owner_id)
    gaps = problems(dict(ba.address_json or {}) if ba else {}, ba.tax_id if ba else None, india)
    if gaps:
        raise VhealthError(409, "billing_details_required",
                           f"Add your billing details before paying (they're printed on your invoice): {', '.join(gaps)}. "
                           "Billing → Billing details.", details={"missing": gaps})
