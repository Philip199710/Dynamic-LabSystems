from django import forms
from django.contrib.auth import get_user_model

from catalog.models import Instrument, MaintenanceRecord, TestMethod, TestPackage
from labs.models import Lab

from .models import Competence, Nonconformity, QCMaterial, QCRun, StockItem

DATE = forms.DateInput(attrs={"type": "date"})
MAX_LOGO_BYTES = 600 * 1024


def lab_staff(lab):
    return get_user_model().objects.filter(lab_membership__lab=lab, is_active=True).order_by("first_name", "username")


class _NameLabels:
    """Show people by full name in drop-downs."""

    @staticmethod
    def person(u):
        return u.get_full_name() or u.get_username()


class QCMaterialForm(forms.ModelForm):
    class Meta:
        model = QCMaterial
        fields = ["name", "test_method", "target", "sd", "lot_number", "expiry_date", "frequency_days", "active"]
        widgets = {"expiry_date": DATE}
        help_texts = {"sd": "Expected spread (1 SD). From the reference certificate, or from 20+ runs of this check sample."}

    def __init__(self, *args, lab=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["test_method"].queryset = TestMethod.objects.filter(active=True)

    def clean_sd(self):
        sd = self.cleaned_data["sd"]
        if sd is None or sd <= 0:
            raise forms.ValidationError("Must be greater than 0.")
        return sd


class QCRunForm(forms.ModelForm):
    class Meta:
        model = QCRun
        fields = ["value", "instrument", "run_at", "notes"]
        widgets = {"run_at": forms.DateTimeInput(attrs={"type": "datetime-local"}, format="%Y-%m-%dT%H:%M")}
        labels = {"value": "Result", "run_at": "Run at"}

    def __init__(self, *args, material=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["run_at"].input_formats = ["%Y-%m-%dT%H:%M"]
        qs = Instrument.objects.filter(status=Instrument.STATUS_ACTIVE)
        if material is not None:
            qs = qs.filter(lab=material.lab)
        self.fields["instrument"].queryset = qs
        self.fields["instrument"].required = False
        self.fields["instrument"].empty_label = "— not recorded —"


class NonconformityForm(forms.ModelForm):
    class Meta:
        model = Nonconformity
        fields = ["kind", "severity", "title", "description", "sample", "instrument", "client", "correction",
                  "root_cause", "corrective_action", "owner", "due_date", "status", "effectiveness"]
        widgets = {"due_date": DATE, **{f: forms.Textarea(attrs={"rows": 3}) for f in
                                        ["description", "correction", "root_cause", "corrective_action", "effectiveness"]}}

    def __init__(self, *args, lab=None, **kwargs):
        super().__init__(*args, **kwargs)
        from accounts.models import Client
        from samples.models import Sample

        self.fields["sample"].queryset = Sample.objects.filter(lab=lab).order_by("-created_at")
        self.fields["instrument"].queryset = Instrument.objects.filter(lab=lab)
        self.fields["client"].queryset = Client.objects.filter(lab=lab)
        self.fields["owner"].queryset = lab_staff(lab)
        self.fields["owner"].label_from_instance = _NameLabels.person
        for f, empty in (("sample", "— not about one sample —"), ("instrument", "— no instrument —"),
                         ("client", "— no customer —"), ("owner", "— not assigned yet —")):
            self.fields[f].required = False
            self.fields[f].empty_label = empty

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("status") == Nonconformity.STATUS_CLOSED:
            missing = [label for f, label in (("root_cause", "root cause"), ("corrective_action", "corrective action"),
                                              ("effectiveness", "effectiveness check")) if not cleaned.get(f)]
            if missing:
                raise forms.ValidationError("To close it, fill in the " + ", ".join(missing) + ".")
        return cleaned


class CompetenceForm(forms.ModelForm):
    class Meta:
        model = Competence
        fields = ["status", "review_due", "evidence"]
        widgets = {"review_due": DATE, "evidence": forms.Textarea(attrs={"rows": 3})}


class StockItemForm(forms.ModelForm):
    class Meta:
        model = StockItem
        fields = ["name", "category", "supplier", "catalogue_number", "lot_number", "quantity", "unit", "reorder_level",
                  "received_on", "opened_on", "expiry_date", "location", "certificate_ref", "notes", "archived"]
        widgets = {"received_on": DATE, "opened_on": DATE, "expiry_date": DATE, "notes": forms.Textarea(attrs={"rows": 2})}


class StockUseForm(forms.Form):
    ACTIONS = [("use", "Used"), ("receive", "Received more"), ("adjust", "Correct the count to")]
    action = forms.ChoiceField(choices=ACTIONS)
    amount = forms.DecimalField(max_digits=12, decimal_places=3, min_value=0)
    reason = forms.CharField(max_length=200, required=False)


class TestPackageForm(forms.ModelForm):
    class Meta:
        model = TestPackage
        fields = ["name", "fuel_type", "description", "methods", "default_due_days", "active"]
        widgets = {"methods": forms.CheckboxSelectMultiple}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["methods"].queryset = TestMethod.objects.filter(active=True).order_by("name")
        self.fields["methods"].label_from_instance = lambda m: f"{m.name} · {m.standard_reference}"
        self.fields["fuel_type"].required = False


class MaintenanceForm(forms.ModelForm):
    class Meta:
        model = MaintenanceRecord
        fields = ["kind", "performed_at", "description", "performed_by", "next_due_date", "out_of_service"]
        widgets = {"performed_at": DATE, "next_due_date": DATE, "description": forms.Textarea(attrs={"rows": 2})}


class LabSettingsForm(forms.ModelForm):
    logo = forms.ImageField(
        required=False, help_text="PNG or JPEG, ideally square. Printed at the top of every certificate."
    )
    remove_logo = forms.BooleanField(required=False, label="Remove the current logo")
    field_order = ["logo", "remove_logo", "address", "phone", "contact_email", "website", "accreditation",
                   "certificate_note", "retention_days", "require_authorisation"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if not self.instance.logo_data:
            del self.fields["remove_logo"]

    class Meta:
        model = Lab
        fields = ["address", "phone", "contact_email", "website", "accreditation", "certificate_note",
                  "retention_days", "require_authorisation"]
        widgets = {"address": forms.Textarea(attrs={"rows": 3}), "certificate_note": forms.Textarea(attrs={"rows": 2})}
        labels = {"contact_email": "Email on certificates"}

    def clean_logo(self):
        f = self.cleaned_data.get("logo")
        if not f:
            return f
        if f.size > MAX_LOGO_BYTES:
            raise forms.ValidationError("That image is too large. Use one under 600 KB.")
        return f

    def save(self, commit=True):
        import base64
        import io

        from PIL import Image

        lab = super().save(commit=False)
        f = self.cleaned_data.get("logo")
        if self.cleaned_data.get("remove_logo"):
            lab.logo_data, lab.logo_type = "", ""
        elif f:
            img = Image.open(f)
            img.thumbnail((400, 400))
            buf = io.BytesIO()
            if img.mode not in ("RGB", "RGBA"):
                img = img.convert("RGBA")
            img.save(buf, format="PNG")
            lab.logo_data = base64.b64encode(buf.getvalue()).decode("ascii")
            lab.logo_type = "image/png"
        if commit:
            lab.save()
        return lab
