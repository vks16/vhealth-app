"""Seller billing details: validation, private logo/signature images, and the go-live guardrail
that keeps maintenance on until the details are complete."""
from __future__ import annotations

import io

from app.core import gst
from tests.conftest import auth_headers

URL = "/api/v1/platform/billing/seller"
SELLER = {
    "legal_name": "Asha Example", "trade_name": "Example Studio", "address_line1": "12 Main Road",
    "address_line2": "", "city": "Ranchi", "pin": "834001", "state_code": "20",
    "gstin": "20ABCDE1234F1Z" + gst.gstin_check_char("20ABCDE1234F1Z"), "email": "billing@example.com",
    "sac_code": "998314", "purpose_code": "P0802", "invoice_prefix": "VH", "credit_note_prefix": "VHCN",
    "signatory_name": "Asha Example", "designation": "Proprietor", "lut_arn": "", "lut_financial_year": "",
}


def png(size=(40, 20), color=(0, 0, 0)) -> bytes:
    """A small PNG for uploads."""
    from PIL import Image
    out = io.BytesIO()
    Image.new("RGB", size, color).save(out, format="PNG")
    return out.getvalue()


def make_ready(client, admin_h) -> None:
    """Fill in complete seller details and upload a signature, so invoices can be issued and maintenance switched off."""
    assert client.put(URL, headers=admin_h, json=SELLER).status_code == 200
    assert client.put(f"{URL}/images/signature", headers=admin_h,
                      files={"file": ("sig.png", png(), "image/png")}).status_code == 200


def test_details_are_validated_and_partial_saves_are_allowed(client, admin_token):
    h = auth_headers(admin_token)
    first = client.get(URL, headers=h).json()
    assert first["details"]["purpose_code"] == "P0802" and first["details"]["designation"] == "Proprietor"
    assert first["details"]["sac_code"] == "" and "SAC code" in first["missing"] and "Signature image" in first["missing"]

    bad = client.put(URL, headers=h, json={**SELLER, "gstin": "20ABCDE1234F1Z9", "pin": "12", "sac_code": "P0802",
                                           "invoice_prefix": "TOOLONG", "credit_note_prefix": "VH"})
    assert bad.status_code == 422 and bad.json()["error"]["code"] == "invalid_billing_details"
    fields = bad.json()["error"]["details"]["fields"]
    assert set(fields) == {"gstin", "pin", "sac_code", "invoice_prefix"}
    assert "check digit" in fields["gstin"]
    wrong_state = client.put(URL, headers=h, json={**SELLER, "state_code": "27"})
    assert "starts with 20" in wrong_state.json()["error"]["details"]["fields"]["gstin"]
    same_prefix = client.put(URL, headers=h, json={**SELLER, "credit_note_prefix": "vh"})
    assert "differ" in same_prefix.json()["error"]["details"]["fields"]["credit_note_prefix"]

    partial = client.put(URL, headers=h, json={"legal_name": "  Asha   Example ", "gstin": SELLER["gstin"].lower()})
    assert partial.status_code == 200, partial.text
    assert partial.json()["details"]["legal_name"] == "Asha Example"
    assert partial.json()["details"]["gstin"] == SELLER["gstin"]
    assert "Legal name" not in partial.json()["missing"] and "City" in partial.json()["missing"]


def test_images_are_private_replaced_and_deleted(client, admin_token, db_session):
    from PIL import Image

    from app.models.billing import SellerImage

    h = auth_headers(admin_token)
    assert client.put(f"{URL}/images/signature", headers=h,
                      files={"file": ("x.txt", b"not an image", "text/plain")}).json()["error"]["code"] == "invalid_image"
    assert client.put(f"{URL}/images/photo", headers=h, files={"file": ("a.png", png(), "image/png")}).status_code == 404

    # A phone photo: JPEG with EXIF. It is stored as PNG, scaled down, without the EXIF.
    src = io.BytesIO()
    exif = Image.Exif()
    exif[0x010F] = "PhoneMaker"
    Image.new("RGB", (2400, 800), (10, 10, 10)).save(src, format="JPEG", exif=exif.tobytes())
    up = client.put(f"{URL}/images/signature", headers=h, files={"file": ("sig.jpg", src.getvalue(), "image/jpeg")})
    assert up.status_code == 200, up.text
    assert up.json()["images"]["signature"]["bytes"] > 0 and up.json()["images"]["logo"] is None
    stored = db_session.query(SellerImage).one()
    with Image.open(io.BytesIO(stored.png)) as img:
        assert img.format == "PNG" and max(img.size) == 1200 and not img.getexif()

    # Replacing deletes the old version first when no invoice uses it (test_invoices covers kept versions).
    client.put(f"{URL}/images/signature", headers=h, files={"file": ("s.png", png((30, 10)), "image/png")})
    db_session.expire_all()
    stored = db_session.query(SellerImage).one()
    with Image.open(io.BytesIO(stored.png)) as img:
        assert img.size == (30, 10)

    # No endpoint returns the image itself: the admin view only has size and time.
    view = client.get(URL, headers=h).json()
    assert set(view["images"]["signature"]) == {"bytes", "uploaded_at"}
    for path in ("/data/private/billing/signature.png", "/private/billing/signature.png", "/api/v1/platform/billing/seller/images/signature"):
        assert client.get(path, headers=h).status_code in (404, 405)

    gone = client.delete(f"{URL}/images/signature", headers=h)
    assert gone.json()["images"]["signature"] is None and db_session.query(SellerImage).count() == 0
    actions = [e["action"] for e in client.get("/api/v1/platform/system/audit?limit=10", headers=h).json()["items"]]
    assert {"billing_image_uploaded", "billing_image_deleted"} <= set(actions)


def test_only_finance_admins_see_the_details(client, admin_token):
    client.post("/api/v1/account/signup", json={"email": "dev@example.com", "password": "StrongPass123!", "full_name": "D"})
    token = client.post("/api/v1/account/login", json={"email": "dev@example.com", "password": "StrongPass123!"}).json()
    user_h = auth_headers(token["access_token"])
    assert client.get(URL, headers=user_h).status_code == 403
    assert client.put(f"{URL}/images/logo", headers=user_h, files={"file": ("a.png", png(), "image/png")}).status_code == 403


def test_maintenance_stays_on_until_billing_details_are_complete(client, admin_token, db_session):
    from app.cli import main as cli_main

    h = auth_headers(admin_token)
    assert client.put("/api/v1/platform/maintenance", headers=h, json={"enabled": True}).status_code == 200
    view = client.get("/api/v1/platform/maintenance", headers=h).json()
    assert "GSTIN" in view["billing_missing"]

    refused = client.put("/api/v1/platform/maintenance", headers=h, json={"enabled": False})
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "billing_details_missing"
    assert "Signature image" in refused.json()["error"]["details"]["missing"]
    assert "before switching off maintenance mode" in refused.json()["error"]["message"]
    assert cli_main(["maintenance", "off"]) == 1  # the command line obeys the same rule
    # The generic settings endpoint can't be used to get around it.
    sneaky = client.put("/api/v1/platform/settings/maintenance.enabled", headers=h, json={"value": {"value": False}})
    assert sneaky.status_code == 409 and sneaky.json()["error"]["code"] == "use_dedicated_endpoint"
    assert client.put("/api/v1/platform/settings/billing.seller", headers=h, json={"value": {}}).status_code == 409
    assert client.get("/api/v1/public/status").json()["maintenance"] is True

    # Editing the note while on is never blocked.
    assert client.put("/api/v1/platform/maintenance", headers=h, json={"enabled": True, "note": "Soon"}).status_code == 200

    make_ready(client, h)
    assert client.put("/api/v1/platform/maintenance", headers=h, json={"enabled": False}).status_code == 200

    # Live already: deleting the signature doesn't touch the live site, but switching off again is
    # checked only on the next on → off.
    client.delete(f"{URL}/images/signature", headers=h)
    assert client.get("/api/v1/public/status").json()["maintenance"] is False
    assert client.put("/api/v1/platform/maintenance", headers=h, json={"enabled": True}).status_code == 200
    assert client.put("/api/v1/platform/maintenance", headers=h, json={"enabled": False}).status_code == 409


def test_lut_is_needed_only_while_paypal_is_on(client, admin_token):
    h = auth_headers(admin_token)
    make_ready(client, h)
    assert client.get(URL, headers=h).json()["missing"] == []
    client.put("/api/v1/platform/billing/payment-methods/paypal", headers=h,
               json={"values": {"link": "https://paypal.me/example"}})
    year = gst.financial_year(gst.india_now())
    assert client.get(URL, headers=h).json()["missing"] == [f"LUT for {year} (PayPal is on, so export invoices need it)"]
    last_year = f"{int(year[:4]) - 1}-{year[2:4]}"
    client.put(URL, headers=h, json={**SELLER, "lut_arn": "AD2003260012345", "lut_financial_year": last_year})
    assert client.get(URL, headers=h).json()["missing"] != []  # an old LUT doesn't count
    client.put(URL, headers=h, json={**SELLER, "lut_arn": "AD2003260012345", "lut_financial_year": year})
    assert client.get(URL, headers=h).json()["missing"] == []


def test_financial_year_turns_over_at_midnight_india_time():
    from datetime import datetime, timezone
    assert gst.financial_year(datetime(2027, 3, 31, 18, 29, tzinfo=timezone.utc)) == "2026-27"  # 23:59 IST
    assert gst.financial_year(datetime(2027, 3, 31, 18, 30, tzinfo=timezone.utc)) == "2027-28"  # 00:00 IST, 1 April
    assert gst.gstin_problem("27AAPFU0939F1ZV") is None and gst.gstin_problem("27AAPFU0939F1ZW") == "check digit"
