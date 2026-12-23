from django import forms

from .models import Sample


class SampleForm(forms.ModelForm):
    test_package = forms.ModelChoiceField(
        queryset=None, required=False, empty_label="— assign tests later —", label="Assign a test package (optional)",
        help_text="Assigns all of the package's tests as soon as the sample is registered.",
    )

    class Meta:
        model = Sample
        fields = [
            "fuel_type",
            "source",
            "source_type",
            "tank_or_tanker_id",
            "tanker_plate_number",
            "origin",
            "destination_port",
            "client",
            "date_received",
            "storage_location",
            "retain_until",
            "notes",
        ]
        widgets = {
            "date_received": forms.DateInput(attrs={"type": "date"}),
            "retain_until": forms.DateInput(attrs={"type": "date"}),
            "notes": forms.Textarea(attrs={"rows": 3}),
        }
        labels = {"client": "Client portal account (optional)"}
        help_texts = {
            "client": "Link this sample to a client-portal account so they can see its status and download the certificate once complete.",
        }

    def __init__(self, *args, lab=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["client"].required = False
        if lab is not None:
            self.fields["client"].queryset = self.fields["client"].queryset.filter(lab=lab)
        self.fields["client"].empty_label = "— not linked to a portal account —"
        from django.db.models import Q

        from catalog.models import TestPackage

        packages = TestPackage.objects.filter(active=True)
        packages = packages.filter(Q(lab=lab) | Q(lab__isnull=True)) if lab is not None else packages.filter(lab__isnull=True)
        self.fields["test_package"].queryset = packages
        self.fields["test_package"].label_from_instance = (
            lambda p: f"{p.name}{f' · {p.fuel_type.name}' if p.fuel_type else ''} ({p.methods.count()} tests)"
        )
        self.fields["retain_until"].required = False
        self.fields["retain_until"].help_text = "Leave blank to use the lab's standard retention period."
        for name in ("source_type", "tank_or_tanker_id", "tanker_plate_number", "origin", "destination_port"):
            self.fields[name].required = False

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("source_type") == Sample.SOURCE_TYPE_ROAD_TANKER and not cleaned.get("tanker_plate_number"):
            self.add_error("tanker_plate_number", "Required when the sample is drawn from a road tanker.")
        return cleaned
