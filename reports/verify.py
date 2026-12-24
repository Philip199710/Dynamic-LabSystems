"""Public certificate verification.

Each issued certificate carries a QR code and a short link to a public page
that shows the certificate's genuine details, so anyone handed a copy can
check it hasn't been altered. The link includes a signature made with the
site's secret key, so certificate numbers can't simply be guessed.
"""

import base64
import io

from django.conf import settings
from django.core import signing
from django.urls import reverse

SALT = "dynamic-labsystems.coa-verify"


def token(number):
    return signing.Signer(salt=SALT).signature(number)[:16]


def is_valid(number, tok):
    return signing.constant_time_compare(token(number), tok or "")


def verify_path(certificate):
    return reverse("verify_certificate", args=[certificate.certificate_number, token(certificate.certificate_number)])


def verify_url(certificate, request=None):
    path = verify_path(certificate)
    if request is not None:
        return request.build_absolute_uri(path)
    base = (getattr(settings, "SITE_URL", "") or "").rstrip("/")
    return base + path


def qr_png_data_uri(text):
    import qrcode

    img = qrcode.make(text, box_size=8, border=1, error_correction=qrcode.constants.ERROR_CORRECT_M)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


# ---- Sample label QR: opens the sample's certificate PDF ----
LABEL_SALT = "dynamic-labsystems.label-coa"


def label_token(sample_pk):
    return signing.Signer(salt=LABEL_SALT).signature(f"sample:{sample_pk}")[:16]


def label_token_ok(sample_pk, tok):
    return signing.constant_time_compare(label_token(sample_pk), tok or "")


def label_coa_url(sample, request=None):
    path = reverse("label_certificate", args=[sample.pk, label_token(sample.pk)])
    if request is not None:
        return request.build_absolute_uri(path)
    return (getattr(settings, "SITE_URL", "") or "").rstrip("/") + path
