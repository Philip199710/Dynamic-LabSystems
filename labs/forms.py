from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.contrib.auth.password_validation import validate_password

from accounts.roles import DYNAMIC_ADMIN_GROUP

from .models import Lab, LabLocation


class LabForm(forms.ModelForm):
    class Meta:
        model = Lab
        fields = ["name", "code", "location", "country", "contact_email", "max_logins", "devices_per_login",
                  "auto_approve_first_device", "location_lock", "calibration_addon", "licence_expires", "is_active", "notes"]
        widgets = {"licence_expires": forms.DateInput(attrs={"type": "date"}), "notes": forms.Textarea(attrs={"rows": 2})}
        labels = {"max_logins": "Licensed logins", "devices_per_login": "PCs per login", "is_active": "Licence active"}


class NewLabForm(LabForm):
    copy_instruments_from = forms.ModelChoiceField(
        queryset=Lab.objects.all(), required=False, empty_label="— start with no instruments —",
        label="Copy instrument list from",
    )

    class Meta(LabForm.Meta):
        fields = ["name", "code", "location", "country", "contact_email", "max_logins", "devices_per_login", "licence_expires"]


class LabUserForm(forms.Form):
    username = forms.CharField(max_length=150)
    full_name = forms.CharField(max_length=150)
    email = forms.EmailField(required=False)
    role = forms.ModelChoiceField(queryset=Group.objects.none(), required=False, empty_label="— no role —")
    password = forms.CharField(widget=forms.PasswordInput, help_text="Give this to the user; they can change it later.")

    def __init__(self, *args, lab=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.lab = lab
        self.fields["role"].queryset = Group.objects.exclude(name=DYNAMIC_ADMIN_GROUP).order_by("name")

    def clean_username(self):
        username = self.cleaned_data["username"].strip()
        if get_user_model().objects.filter(username__iexact=username).exists():
            raise forms.ValidationError("That username is already taken.")
        return username

    def clean_password(self):
        password = self.cleaned_data["password"]
        validate_password(password)
        return password

    def clean(self):
        cleaned = super().clean()
        if self.lab is not None and self.lab.seats_left() <= 0:
            raise forms.ValidationError(
                f"{self.lab.name} has used all {self.lab.max_logins} licensed logins. "
                "Raise the licence or deactivate a login first."
            )
        return cleaned


class LabLocationForm(forms.ModelForm):
    """Add a licensed location by hand: an IP range, and/or city + provider."""

    class Meta:
        model = LabLocation
        fields = ["label", "network", "city", "country", "asn"]
        labels = {"network": "IP range", "asn": "Internet provider number (ASN)"}
        help_texts = {
            "network": "e.g. 41.79.12.0/24 (or a single address). Leave blank to allow by city and provider only.",
            "country": "Two-letter code, e.g. SS, TH",
        }

    def clean_network(self):
        import ipaddress

        value = self.cleaned_data["network"].strip()
        if not value:
            return ""
        try:
            return str(ipaddress.ip_network(value, strict=False))
        except ValueError:
            raise forms.ValidationError("Enter an IP address or range, e.g. 41.79.12.0/24.")

    def clean_asn(self):
        value = self.cleaned_data["asn"].strip().upper()
        if value and not value.startswith("AS"):
            value = "AS" + value
        return value

    def clean(self):
        cleaned = super().clean()
        if not cleaned.get("network") and not (cleaned.get("asn") and cleaned.get("country")):
            raise forms.ValidationError("Give an IP range, or a country and internet provider number.")
        return cleaned
