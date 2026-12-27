"""The seller's billing details: what every invoice prints about Vhealth's owner.

Admins fill these in under admin → Settings → Billing details. They are stored in one platform
setting (``billing.seller``); the logo and signature images in the ``seller_images`` table.

The images are private and versioned:
    No endpoint returns the image bytes; only the invoice PDF builder reads them, so the only copy that
    ever leaves the server is the one drawn inside a PDF. Uploads are decoded and re-encoded as PNG
    (which drops EXIF data such as a phone photo's location). Each issued invoice and credit note records
    the versions it was issued with and keeps printing them. Replacing or deleting an image removes the
    old version first, unless an issued document uses it: then it is kept, hidden, for those documents.

Readiness (the guardrail):
    :func:`missing` lists what is missing or invalid. Maintenance mode can't be switched off while
    anything is listed (maintenance_service.set_state), and the invoice queue waits until the list is
    empty (invoice_service). Saving accepts partial details, so an admin can fill them in over time.
"""
from __future__ import annotations

import io
import re
from typing import Any

from email_validator import EmailNotValidError, validate_email
from sqlalchemy.orm import Session

from app.core import gst
from app.core.errors import VhealthError
from app.core.security import ensure_utc
from app.models.billing import SellerImage
from app.services import customer_billing_service, settings_service

SETTING_KEY = "billing.seller"

# (field, label shown to admins, required for invoicing)
FIELDS: list[tuple[str, str, bool]] = [
    ("legal_name", "Legal name", True),
    ("trade_name", "Trade name", False),
    ("address_line1", "Address", True),
    ("address_line2", "Address line 2", False),
    ("city", "City", True),
    ("pin", "PIN code", True),
    ("state_code", "State", True),
    ("gstin", "GSTIN", True),
    ("email", "Email on invoices", True),
    ("sac_code", "SAC code", True),
    ("purpose_code", "Purpose code", False),
    ("invoice_prefix", "Invoice number prefix", True),
    ("credit_note_prefix", "Credit note number prefix", True),
    ("signatory_name", "Signatory name", True),
    ("designation", "Signatory designation", True),
    ("lut_arn", "LUT ARN", False),
    ("lut_financial_year", "LUT financial year", False),
]
LABELS = {key: label for key, label, _ in FIELDS}

# Pre-filled values for a first save. The purpose code is the RBI code for foreign payments
# (P0802: software consultancy/implementation); a sole proprietor signs as "Proprietor".
DEFAULTS = {"purpose_code": "P0802", "designation": "Proprietor", "invoice_prefix": "VH", "credit_note_prefix": "VHCN"}

MAX_LENGTHS = {"legal_name": 100, "trade_name": 100, "address_line1": 120, "address_line2": 120, "city": 60,
               "email": 254, "signatory_name": 100, "designation": 60}
UPPERCASE = {"state_code", "gstin", "sac_code", "purpose_code", "invoice_prefix", "credit_note_prefix", "lut_arn"}
PATTERNS = {
    "pin": (re.compile(r"^[1-9][0-9]{5}$"), "is 6 digits"),
    # SAC codes are numbers starting with 99; 4 digits are enough below ₹5 crore turnover (Notification 78/2020).
    "sac_code": (re.compile(r"^99[0-9]{2,6}$"), "is 4 to 8 digits starting with 99, like 998314"),
    "purpose_code": (re.compile(r"^P[0-9]{4}$"), "looks like P0802"),
    # Rule 46(b): numbers use letters, digits, hyphens and slashes, at most 16 characters in all.
    # "PREFIX/26-27/00001" fits 16 with a prefix of up to 4 characters.
    "invoice_prefix": (re.compile(r"^[A-Z0-9-]{1,4}$"), "is 1 to 4 capital letters, digits or hyphens"),
    "credit_note_prefix": (re.compile(r"^[A-Z0-9-]{1,4}$"), "is 1 to 4 capital letters, digits or hyphens"),
    "lut_arn": (re.compile(r"^[A-Z0-9]{10,20}$"), "is the ARN on your LUT acknowledgement (letters and digits)"),
    "lut_financial_year": (re.compile(r"^20[0-9]{2}-[0-9]{2}$"), "looks like 2026-27"),
}

IMAGE_KINDS = {"logo": "Logo", "signature": "Signature image"}
MAX_UPLOAD_BYTES = 1_000_000  # under the API's 1 MiB request body limit (MAX_BODY_BYTES)
MAX_SOURCE_PIXELS = 25_000_000  # refuse huge images before decoding them (decompression bombs)
MAX_SIDE = 1200  # stored images are scaled down to fit this; the PDF draws them small anyway


# --- Details ---

def get_details(platform_db: Session) -> dict[str, str]:
    """The saved details with every field present (blank when not set), defaults filled in for a first save."""
    saved = settings_service.get_setting(platform_db, SETTING_KEY) or {}
    out = {key: str(saved.get(key) or "") for key in LABELS}
    if not saved:
        out.update(DEFAULTS)
    return out


def _problem(key: str, value: str, details: dict[str, str]) -> str | None:
    """Why one non-blank value is invalid (a sentence fragment after the field label), or None."""
    if key in MAX_LENGTHS and len(value) > MAX_LENGTHS[key]:
        return f"is longer than {MAX_LENGTHS[key]} characters"
    bad = customer_billing_service.unprintable(value)
    if bad:
        return f"has “{bad}”, which invoices can't print (use English letters)"
    if key in PATTERNS:
        pattern, rule = PATTERNS[key]
        if not pattern.match(value):
            return rule
    if key == "state_code" and value not in gst.STATES:
        return "isn't a GST state code"
    if key == "gstin":
        problem = gst.gstin_problem(value)
        if problem:
            return f"isn't valid ({problem})"
        if details.get("state_code") and value[:2] != details["state_code"]:
            return f"starts with {value[:2]} but the state is {gst.state_label(details['state_code'])}"
    if key == "email":
        try:
            validate_email(value, check_deliverability=False)
        except EmailNotValidError:
            return "isn't a valid email address"
    if key == "lut_financial_year" and int(value[5:7]) != (int(value[2:4]) + 1) % 100:
        return "should be two consecutive years, like 2026-27"
    if key == "credit_note_prefix" and value == details.get("invoice_prefix"):
        return "must differ from the invoice prefix (each document type has its own number series)"
    return None


def save_details(platform_db: Session, payload: dict[str, Any], actor_id: int) -> dict[str, str]:
    """Validate and store the details (every field; blanks allowed, so they can be filled in over time).

    Raises:
        VhealthError(422, "invalid_billing_details"): a value is malformed; ``details.fields`` maps each
        bad field to its message.
    """
    details = {key: " ".join(str(payload.get(key) or "").split()) for key in LABELS}
    for key in UPPERCASE:
        details[key] = details[key].upper().replace(" ", "")
    errors = {key: f"{LABELS[key]} {problem}" for key, value in details.items()
              if value and (problem := _problem(key, value, details))}
    if errors:
        raise VhealthError(422, "invalid_billing_details", next(iter(errors.values())), details={"fields": errors})
    settings_service.set_setting(platform_db, SETTING_KEY, details, value_type="json", category="billing",
                                 description="Seller details printed on invoices", changed_by=actor_id)
    return details


def lut_needed(platform_db: Session) -> bool:
    """Whether exports are on sale: a USD payment method (PayPal) is switched on and set up, so invoices
    may need the LUT (exports without IGST are allowed only under a Letter of Undertaking)."""
    from app.payments import registry
    return bool(registry.available(platform_db, "usd"))


def missing(platform_db: Session) -> list[str]:
    """What stops invoices from being issued: labels of required details that are blank or invalid, a
    missing signature image, and an LUT that doesn't cover this financial year while exports are on sale.

    An empty list means invoices can be issued and maintenance mode may be switched off.
    """
    saved = settings_service.get_setting(platform_db, SETTING_KEY) or {}
    details = {key: str(saved.get(key) or "") for key in LABELS}
    out = []
    for key, label, required in FIELDS:
        value = details[key]
        if value and _problem(key, value, details):
            out.append(f"{label} (invalid)")
        elif required and not value:
            out.append(label)
    if current_image(platform_db, "signature") is None:
        out.append(IMAGE_KINDS["signature"])
    if lut_needed(platform_db):
        year = gst.financial_year(gst.india_now())
        if not details["lut_arn"] or details["lut_financial_year"] != year:
            out.append(f"LUT for {year} (PayPal is on, so export invoices need it)")
    return out


# --- Private images ---

def current_image(db: Session, kind: str) -> SellerImage | None:
    """The version of ``kind`` ("logo" or "signature") new documents use, or None when none is uploaded."""
    return db.query(SellerImage).filter(SellerImage.kind == kind, SellerImage.current.is_(True)) \
        .order_by(SellerImage.id.desc()).first()


def image_info(db: Session, kind: str) -> dict[str, Any] | None:
    """What the admin page shows about the current image (size and upload time; never the image itself)."""
    row = current_image(db, kind)
    if row is None:
        return None
    return {"bytes": len(row.png), "uploaded_at": ensure_utc(row.created_at).isoformat()}


def current_image_ids(db: Session) -> dict[str, int | None]:
    """``{"logo": id, "signature": id}`` (None when not uploaded): what a document being issued records."""
    return {kind: getattr(current_image(db, kind), "id", None) for kind in IMAGE_KINDS}


def mark_used(db: Session, ids: dict[str, int | None]) -> None:
    """Keep these versions for good: an issued document prints them. Part of the caller's transaction."""
    wanted = [i for i in ids.values() if i]
    if wanted:
        db.query(SellerImage).filter(SellerImage.id.in_(wanted)).update({"used": True}, synchronize_session=False)


def images_for(db: Session, doc: dict[str, Any]) -> dict[str, bytes | None]:
    """The PNGs a document was issued with (``doc["images"]``), for drawing its PDF."""
    ids = doc.get("images") or {}
    rows = {r.id: r.png for r in db.query(SellerImage).filter(SellerImage.id.in_([i for i in ids.values() if i]))}
    return {kind: rows.get(ids.get(kind)) for kind in IMAGE_KINDS}


def _retire(db: Session, kind: str) -> bool:
    """Take the current ``kind`` out of use: delete it, or hide it if issued documents print it. Returns whether there was one."""
    rows = db.query(SellerImage).filter(SellerImage.kind == kind, SellerImage.current.is_(True)).all()
    for row in rows:
        if row.used:
            row.current = False
        else:
            db.delete(row)
    db.flush()
    return bool(rows)


def _normalized_png(data: bytes) -> bytes:
    """Decode an uploaded PNG or JPEG, scale it to fit MAX_SIDE and re-encode it as PNG (no EXIF).

    Raises:
        VhealthError(422, "invalid_image"): not a PNG or JPEG, unreadable, or too large.
    """
    from PIL import Image, UnidentifiedImageError

    if len(data) > MAX_UPLOAD_BYTES:
        raise VhealthError(422, "invalid_image", "The image is larger than 1 MB")
    try:
        with Image.open(io.BytesIO(data)) as probe:
            if probe.format not in ("PNG", "JPEG"):
                raise VhealthError(422, "invalid_image", "Upload a PNG or JPEG image")
            if probe.width * probe.height > MAX_SOURCE_PIXELS:
                raise VhealthError(422, "invalid_image", "The image has too many pixels; use a smaller picture")
            probe.verify()
        with Image.open(io.BytesIO(data)) as img:
            img.load()
            img = img.convert("RGBA") if img.mode in ("RGBA", "LA", "P") else img.convert("RGB")
            img.thumbnail((MAX_SIDE, MAX_SIDE))
            out = io.BytesIO()
            img.save(out, format="PNG", optimize=True)
            return out.getvalue()
    except VhealthError:
        raise
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError):
        raise VhealthError(422, "invalid_image", "That file isn't a readable PNG or JPEG image") from None


def save_image(db: Session, kind: str, data: bytes) -> dict[str, Any]:
    """Store an uploaded logo or signature: validate and re-encode it, retire the old version first, then add the new one."""
    if kind not in IMAGE_KINDS:
        raise VhealthError(404, "not_found", "Unknown image")
    png = _normalized_png(data)
    _retire(db, kind)
    db.add(SellerImage(kind=kind, png=png))
    db.commit()
    return image_info(db, kind) or {}


def delete_image(db: Session, kind: str) -> bool:
    """Take the logo or signature out of use (kept hidden only if issued documents print it); returns whether there was one."""
    if kind not in IMAGE_KINDS:
        raise VhealthError(404, "not_found", "Unknown image")
    existed = _retire(db, kind)
    db.commit()
    return existed


def admin_view(platform_db: Session) -> dict[str, Any]:
    """Everything the admin settings card needs: the details, the state list, image info and what's missing."""
    return {
        "details": get_details(platform_db),
        "labels": LABELS,
        "required": [key for key, _, required in FIELDS if required],
        "states": [{"code": code, "name": name} for code, name in gst.STATES.items()],
        "images": {kind: image_info(platform_db, kind) for kind in IMAGE_KINDS},
        "lut_needed": lut_needed(platform_db),
        "financial_year": gst.financial_year(gst.india_now()),
        "missing": missing(platform_db),
    }
