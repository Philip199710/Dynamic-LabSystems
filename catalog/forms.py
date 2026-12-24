from django import forms

from .models import CalibrationRecord


class CalibrationRecordForm(forms.ModelForm):
    class Meta:
        model = CalibrationRecord
        fields = ["performed_at", "next_due_date", "certificate_reference", "notes"]
        widgets = {
            "performed_at": forms.DateInput(attrs={"type": "date"}),
            "next_due_date": forms.DateInput(attrs={"type": "date"}),
            "notes": forms.Textarea(attrs={"rows": 2}),
        }


class InHouseCalibrationForm(forms.ModelForm):
    """Details of a calibration the lab carried out itself (a certificate is issued from it)."""

    class Meta:
        model = CalibrationRecord
        fields = ["performed_at", "next_due_date", "procedure", "reference_standard",
                  "ambient_temperature", "ambient_humidity", "uncertainty_note", "notes"]
        labels = {"performed_at": "Date calibrated", "next_due_date": "Next calibration due",
                  "notes": "Remarks (printed on the certificate)"}
        widgets = {
            "performed_at": forms.DateInput(attrs={"type": "date"}),
            "next_due_date": forms.DateInput(attrs={"type": "date"}),
            "reference_standard": forms.Textarea(attrs={"rows": 2}),
            "notes": forms.Textarea(attrs={"rows": 2}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["procedure"].required = True
        self.fields["reference_standard"].required = True
        self.fields["next_due_date"].help_text = "Usually 6 or 12 months after the calibration date."

    def clean(self):
        cleaned = super().clean()
        done, due = cleaned.get("performed_at"), cleaned.get("next_due_date")
        if done and due and due <= done:
            self.add_error("next_due_date", "The next due date must be after the calibration date.")
        h = cleaned.get("ambient_humidity")
        if h is not None and not 0 <= h <= 100:
            self.add_error("ambient_humidity", "Relative humidity is between 0 and 100 %.")
        return cleaned


class CalibrationPointForm(forms.ModelForm):
    def has_changed(self):
        # A new row with no reference value and no reading is an unused row, even if
        # "what was checked" and the unit were pre-filled for convenience.
        if not self.instance.pk:
            ref = (self.data.get(self.add_prefix("reference_value")) or "").strip()
            got = (self.data.get(self.add_prefix("measured_value")) or "").strip()
            if self.is_bound and not ref and not got:
                return False
        return super().has_changed()


def calibration_point_formset(extra):
    from .models import CalibrationPoint

    return forms.inlineformset_factory(
        CalibrationRecord, CalibrationPoint, form=CalibrationPointForm,
        fields=["quantity", "unit", "reference_value", "measured_value", "tolerance"],
        extra=extra, can_delete=True, min_num=0,
        widgets={"quantity": forms.TextInput(attrs={"placeholder": "e.g. Density"}),
                 "unit": forms.TextInput(attrs={"placeholder": "kg/m\u00b3"})},
    )
