import base64
import io
import uuid

from labtests.models import prime_spec_limits
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required, permission_required
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render

from labs.context import scoped
from django.template.loader import render_to_string
from django.utils import timezone
from xhtml2pdf import pisa

from samples.models import Sample

from .charts import build_trend_charts
from .models import Certificate


def _num(value, decimals=None):
    """Show a measured value without float noise: 925.65, 40.0, 0.0012."""
    if value is None:
        return ""
    if decimals is not None:
        return f"{value:.{decimals}f}"
    text = f"{value:.6f}".rstrip("0")
    return text + "0" if text.endswith(".") else text


def _decimals(value):
    text = _num(value)
    return len(text.split(".", 1)[1]) if "." in text else 0


def _png_data_uri(path):
    try:
        with open(path, "rb") as f:
            return "data:image/png;base64," + base64.b64encode(f.read()).decode("ascii")
    except FileNotFoundError:
        return ""


def coa_context(sample):
    """Build the template context for a Certificate of Analysis.

    Shared by the staff-facing reports views below and the client-portal
    views in accounts.views, so both render the exact same certificate.
    """
    tests = prime_spec_limits(
        sample.tests.select_related("sample", "test_method", "assigned_to", "testresult", "testresult__instrument",
                                    "testresult__entered_by").all()
    )
    rows = []
    testers, tested_dates = [], []
    for t in tests:
        result = t.result
        limit = t.spec_limit
        method = t.test_method
        u = method.uncertainty
        row = {
            "test_method": method,
            "result": result,
            "limit": limit,
            "verdict": result.pass_fail if result else None,
            "instrument": result.instrument if result else None,
            "instrument_in_calibration": result.instrument_in_calibration if result else None,
            "value_display": "",
            "uncertainty_display": "",
        }
        if result:
            # Report the uncertainty to sensible precision and the result to match it.
            if method.is_choice:
                row["value_display"] = method.format_value(result.value)  # e.g. "Clear and bright"
            elif method.report_step:
                # The reported value, at the method's reporting precision (the
                # same rounded figure the verdict was based on).
                row["value_display"] = method.format_value(result.value)
                if u:
                    row["uncertainty_display"] = _num(u, max(_decimals(u), 0))
            elif u:
                u_dec = min(4, max(_decimals(u), 0))
                row["uncertainty_display"] = _num(u, u_dec)
                row["value_display"] = _num(result.value, max(u_dec, 0))
            else:
                row["value_display"] = _num(result.value)
            if result.entered_by:
                name = result.entered_by.get_full_name() or result.entered_by.get_username()
                if name not in testers:
                    testers.append(name)
            if result.entered_at:
                tested_dates.append(timezone.localtime(result.entered_at).date())
        rows.append(row)
    rows = build_trend_charts(rows)

    with_result = [r for r in rows if r["result"]]
    summary = {
        "within": sum(1 for r in with_result if r["verdict"] is True),
        "out": sum(1 for r in with_result if r["verdict"] is False),
        "reported": sum(1 for r in with_result if r["verdict"] is None),
        "pending": sum(1 for r in rows if not r["result"]),
    }
    charted = [r for r in rows if r.get("chart")]
    chart_pairs = [charted[i:i + 2] + [None] * (2 - len(charted[i:i + 2])) for i in range(0, len(charted), 2)]

    certificate = getattr(sample, "certificate", None)
    issuer = certificate.issued_by if certificate else None
    from .verify import qr_png_data_uri, verify_url

    v_url = verify_url(certificate) if certificate else ""
    lab = sample.lab
    bases = {r["test_method"].uncertainty_basis for r in rows if r["uncertainty_display"]}
    return {
        "sample": sample,
        "rows": rows,
        "summary": summary,
        "has_trend_charts": bool(charted),
        "chart_pairs": chart_pairs,
        "certificate": certificate,
        "issuer_name": (issuer.get_full_name() or issuer.get_username()) if issuer else "",
        "issuer_role": ", ".join(g.name for g in issuer.groups.exclude(name="Dynamic Admin")) if issuer else "",
        "testers": testers,
        "tested_from": min(tested_dates) if tested_dates else None,
        "tested_to": max(tested_dates) if tested_dates else None,
        "any_uncertainty": any(r["uncertainty_display"] for r in rows),
        "uncertainty_basis": "; ".join(sorted(b for b in bases if b)) or "k = 2, approx. 95% confidence",
        "generated_at": timezone.localtime(),
        "verify_url": v_url,
        "verify_qr": qr_png_data_uri(v_url) if v_url.startswith("http") else "",
        "site_name": settings.SITE_NAME,
        "lab": lab,
        "lab_name": lab.name if lab else settings.SITE_NAME,
        "company": getattr(settings, "COMPANY", {}),
        "logo_data_uri": (lab.logo_data_uri if lab and lab.logo_data else "")
        or _png_data_uri(settings.BASE_DIR / "static" / "img" / "lab-mark-256.png"),
        # Small Dynamic LabSystems mark for the "Powered by" line in the footer.
        "dls_mark_uri": _png_data_uri(settings.BASE_DIR / "static" / "img" / "lab-mark-256.png"),
    }


def letterhead_context(lab):
    """Lab name, logo and details for the header of any PDF the lab issues."""
    return {
        "lab": lab,
        "lab_name": lab.name if lab else settings.SITE_NAME,
        "company": getattr(settings, "COMPANY", {}),
        "logo_data_uri": (lab.logo_data_uri if lab and lab.logo_data else "")
        or _png_data_uri(settings.BASE_DIR / "static" / "img" / "lab-mark-256.png"),
        # Small Dynamic LabSystems mark for the "Powered by" line in the footer.
        "dls_mark_uri": _png_data_uri(settings.BASE_DIR / "static" / "img" / "lab-mark-256.png"),
    }


def render_pdf(template, ctx):
    """Render a template to PDF bytes with xhtml2pdf (None on failure)."""
    _give_pdf_images_unique_names()
    html = _pdf_safe_html(render_to_string(template, ctx))
    out = io.BytesIO()
    if pisa.CreatePDF(html, dest=out).err:
        return None
    return out.getvalue()


def _pdf_safe_html(html):
    """Adjust the certificate HTML for the PDF engine (xhtml2pdf).

    Its built-in fonts have no ≥ / ≤ glyphs, so spec limits read "min" /
    "max" instead of printing as empty boxes.
    """
    for symbol, word in (("\u2265", "min"), ("\u2264", "max")):
        html = html.replace(symbol + " ", word + " ").replace(symbol, word + " ")
    # Nor superscript digits: kg/m³ would print as "kg/m". Use real superscripts.
    for symbol, digit in (("\u00b3", "3"), ("\u00b2", "2"), ("\u00b9", "1")):
        html = html.replace(symbol, f"<sup>{digit}</sup>")
    return html


def _give_pdf_images_unique_names():
    """Work around an xhtml2pdf/reportlab image mix-up.

    reportlab names each embedded image after str(image). xhtml2pdf's image
    wrapper doesn't define one, so the name is its memory address, which
    Python reuses once an image has been drawn. Later images then matched
    an earlier one's name and the PDF repeated it: every trend chart on the
    COA came out as the Dynamic logo. A unique id per image fixes that.
    """
    from xhtml2pdf.xhtml2pdf_reportlab import PmlImageReader

    if getattr(PmlImageReader, "_dl_unique_names", False):
        return

    def _name(self):
        uid = self.__dict__.get("_dl_uid")
        if uid is None:
            uid = self.__dict__["_dl_uid"] = uuid.uuid4().hex
        return f"PmlImageReader-{uid}"

    PmlImageReader.__str__ = _name
    PmlImageReader.__repr__ = _name
    PmlImageReader._dl_unique_names = True


def build_coa_pdf_bytes(sample):
    """Render a sample's Certificate of Analysis to PDF bytes (None on failure)."""
    _give_pdf_images_unique_names()
    ctx = coa_context(sample)
    # The PDF engine reads the watermark straight from disk (only drafts get it).
    ctx["draft_watermark"] = str(settings.BASE_DIR / "static" / "img" / "coa-draft-watermark.png")
    html = _pdf_safe_html(render_to_string("reports/coa_pdf.html", ctx))
    out = io.BytesIO()
    status = pisa.CreatePDF(html, dest=out)
    if status.err:
        return None
    return out.getvalue()


def render_coa_pdf(sample):
    """Render a sample's Certificate of Analysis as a downloadable PDF response."""
    pdf = build_coa_pdf_bytes(sample)
    if pdf is None:
        return HttpResponse("Error generating PDF", status=500)
    response = HttpResponse(pdf, content_type="application/pdf")
    response["Content-Disposition"] = f'attachment; filename="COA_{sample.sample_id}.pdf"'
    return response


@login_required
def sample_coa_pdf(request, pk):
    sample = get_object_or_404(scoped(Sample.objects.select_related("fuel_type", "received_by"), request), pk=pk)
    return render_coa_pdf(sample)


@login_required
def sample_coa_preview(request, pk):
    sample = get_object_or_404(scoped(Sample.objects.select_related("fuel_type", "received_by"), request), pk=pk)
    return render(request, "reports/coa_pdf.html", coa_context(sample))


@login_required
@permission_required("reports.add_certificate", raise_exception=True)
def issue_certificate(request, pk):
    """Formally issue a Certificate of Analysis for a completed sample.

    Distinct from the always-available "download COA" export: this stamps a
    permanent certificate number and is what makes the certificate appear
    in the client portal. Gated on reports.add_certificate (Lab Manager/QA
    by default) so Analysts can enter results but not sign off on them.
    """
    sample = get_object_or_404(scoped(Sample.objects, request), pk=pk)
    if request.method == "POST":
        if sample.status != Sample.STATUS_COMPLETE:
            messages.error(
                request,
                f"{sample.sample_id} isn't marked Complete yet — finish and review all tests before issuing a certificate.",
            )
        elif hasattr(sample, "certificate"):
            messages.info(
                request,
                f"Certificate {sample.certificate.certificate_number} was already issued for {sample.sample_id}.",
            )
        else:
            certificate = Certificate.objects.create(sample=sample, issued_by=request.user)
            sample.log(request.user, "Certificate issued", notes=certificate.certificate_number)
            from samples import dms

            dms.certificate_issued(certificate)
            from accounts.emails import send_certificate_issued_notification

            emailed = send_certificate_issued_notification(certificate, request)
            messages.success(
                request, f"Certificate {certificate.certificate_number} issued for {sample.sample_id}."
                + (f" The client has been emailed ({emailed} address{'es' if emailed != 1 else ''})." if emailed else "")
            )
    return redirect("samples:detail", pk=pk)


def verify_certificate(request, number, token):
    """Public page (no sign-in): confirms a certificate is genuine and shows its key details."""
    from .verify import is_valid

    if number.startswith("CAL-"):
        return _verify_calibration(request, number, token)
    certificate = None
    if is_valid(number, token):
        certificate = (Certificate.objects.select_related("sample", "sample__lab", "sample__fuel_type", "sample__client", "issued_by")
                       .filter(certificate_number=number).first())
    if certificate is None:
        return render(request, "reports/verify.html", {"valid": False, "number": number}, status=404)
    ctx = coa_context(certificate.sample)
    ctx["valid"] = True
    return render(request, "reports/verify.html", ctx)


def _verify_calibration(request, number, token):
    """Public check of an issued calibration certificate (same signed-link scheme as certificates of analysis)."""
    from catalog.models import CalibrationRecord
    from catalog.views import _point_rows

    from .verify import is_valid

    record = None
    if is_valid(number, token):
        record = (CalibrationRecord.objects.select_related("instrument", "instrument__lab", "issued_by")
                  .filter(certificate_number=number).first())
    if record is None:
        from catalog.models import CalibrationCertificateLog

        gone = (CalibrationCertificateLog.objects.filter(certificate_number=number, action=CalibrationCertificateLog.DELETED)
                .select_related("lab").first() if is_valid(number, token) else None)
        if gone:
            return render(request, "reports/verify_calibration.html", {
                "withdrawn": gone, "number": number, "lab": gone.lab,
                "lab_name": gone.lab.name if gone.lab else settings.SITE_NAME})
        return render(request, "reports/verify.html", {"valid": False, "number": number}, status=404)
    lab = record.instrument.lab
    who = (record.issued_by.get_full_name() or record.issued_by.get_username()) if record.issued_by else ""
    return render(request, "reports/verify_calibration.html", {
        "valid": True, "record": record, "instrument": record.instrument, "points": _point_rows(record),
        "lab": lab, "lab_name": lab.name if lab else settings.SITE_NAME, "issuer_name": who,
        "today": timezone.localdate(),
    })


def label_certificate(request, sample_pk, token):
    """Public link printed as the QR code on sample labels (no sign-in).

    Opens the issued certificate PDF once there is one; before that it says the
    certificate is not issued yet and shows no results. The link carries a
    signature made with the site's secret key, so it can't be guessed.
    """
    from samples.models import Sample

    from .verify import label_token_ok, verify_url

    sample = None
    if label_token_ok(sample_pk, token):
        sample = Sample.objects.select_related("lab", "fuel_type").filter(pk=sample_pk).first()
    if sample is None:
        return render(request, "reports/label_coa.html", {"valid": False}, status=404)
    certificate = Certificate.objects.filter(sample=sample).first()
    if certificate is None:
        return render(request, "reports/label_coa.html", {"valid": True, "sample": sample})
    pdf = build_coa_pdf_bytes(sample)
    if pdf is None:
        return HttpResponse("The certificate could not be generated. Please contact the laboratory.", status=500)
    response = HttpResponse(pdf, content_type="application/pdf")
    response["Content-Disposition"] = f'inline; filename="{certificate.certificate_number}.pdf"'
    response["X-Robots-Tag"] = "noindex"
    return response
