from django import forms

from catalog.astm import (CALC_D86, CALC_D93, CALC_D1298, CALC_KF, CALC_TEMP, DENSITY_RANGES, TABLE_NONE,
                          TEMPERATURE_RANGE_C, d86_correction, d93_correction, d1298_density, format_value,
                          kf_mg_per_kg)
from catalog.models import Instrument

from .models import SampleTest, TestResult


# Brake fluid and lubricants: only the tests linked to them in the catalog.
NON_FUEL_PRODUCTS = {"DOT4", "SAE50", "HYD68", "20W50"}


def assignable_methods(fuel_type, lab=None):
    from catalog.models import TestMethod

    # Only tests the lab can actually run: methods linked to an active
    # instrument. Falls back to the spec-limit rule if no instruments are
    # registered (e.g. a fresh install).
    instruments = Instrument.objects.filter(status=Instrument.STATUS_ACTIVE)
    if lab is not None:
        instruments = instruments.filter(lab=lab)
    from django.db.models import Q

    methods = TestMethod.objects.filter(Q(instruments__in=instruments) | Q(needs_instrument=False), active=True)
    if not methods.filter(instruments__in=instruments).exists():
        methods = TestMethod.objects.filter(active=True, spec_limits__fuel_type=fuel_type)
    # Products whose relevant tests are on file (e.g. brake fluid, oils) only
    # offer those — no distillation or freezing point on a lubricant.
    if fuel_type.code in NON_FUEL_PRODUCTS:
        methods = methods.filter(spec_limits__fuel_type=fuel_type)
    # Tests the specification no longer uses for this product (kept only so old results keep their verdict).
    from catalog.models import SpecLimit

    retired = SpecLimit.objects.filter(fuel_type=fuel_type, retired=True).values("test_method_id")
    methods = methods.exclude(id__in=retired)
    return methods.distinct().order_by("name")


class AssignTestForm(forms.ModelForm):
    class Meta:
        model = SampleTest
        fields = ["test_method", "assigned_to", "due_date"]
        widgets = {"due_date": forms.DateInput(attrs={"type": "date"})}

    def __init__(self, *args, sample=None, **kwargs):
        super().__init__(*args, **kwargs)
        self._sample = sample
        if sample is not None:
            existing = sample.tests.values_list("test_method_id", flat=True)
            # Offer the tests the lab's instruments run. Where the product
            # spec has no limit for a test, the result is reported without a
            # pass/fail verdict — the label says so.
            if "assigned_to" in self.fields:
                self.fields["assigned_to"].queryset = self.fields["assigned_to"].queryset.filter(
                    lab_membership__lab=sample.lab, is_active=True
                )
            fuel = sample.fuel_type
            field = self.fields["test_method"]
            field.queryset = assignable_methods(fuel, sample.lab).exclude(id__in=existing)
            limits = {
                sl.test_method_id: sl.range_display()
                for sl in fuel.spec_limits.all()
                if sl.min_value is not None or sl.max_value is not None
            }
            instruments = {}
            for inst in Instrument.objects.filter(status=Instrument.STATUS_ACTIVE, lab=sample.lab).prefetch_related("test_methods"):
                for tm in inst.test_methods.all():
                    instruments.setdefault(tm.id, []).append(inst.name)

            def label(m):
                text = f"{m.name} · {m.standard_reference}"
                if m.id in instruments:
                    text += f" · {', '.join(instruments[m.id])}"
                return text + (f" — spec {limits[m.id]} {m.unit}" if m.id in limits else " — report only")

            field.label_from_instance = label

    def save(self, commit=True):
        instance = super().save(commit=False)
        if self._sample is not None:
            instance.sample = self._sample
        if commit:
            instance.save()
        return instance


class ResultEntryForm(forms.ModelForm):
    class Meta:
        model = TestResult
        fields = ["value", "instrument", "replicate_values", "supplier_value", "notes"]
        widgets = {"notes": forms.Textarea(attrs={"rows": 2})}

    def __init__(self, *args, sample_test=None, **kwargs):
        super().__init__(*args, **kwargs)
        # No strict test-method-to-instrument mapping exists in the catalog
        # (instrument_type is a free-text hint, not a formal link), so this
        # offers every active instrument rather than guessing a match —
        # the analyst picks the one they actually used. Out-of-service
        # instruments are excluded since a result shouldn't be attributed
        # to equipment that's flagged as unusable.
        field = self.fields["instrument"]
        if sample_test is None and self.instance.sample_test_id:
            sample_test = self.instance.sample_test
        active = Instrument.objects.filter(status=Instrument.STATUS_ACTIVE).order_by("name")
        if sample_test is not None:
            active = active.filter(lab=sample_test.sample.lab)
        # Offer the instruments registered for this test's ASTM method first;
        # fall back to every active instrument if none are linked yet.
        if sample_test is None and self.instance.sample_test_id:
            sample_test = self.instance.sample_test
        linked = active.filter(test_methods=sample_test.test_method_id) if sample_test else active.none()
        field.queryset = linked if linked.exists() else active
        if linked.count() == 1 and not self.instance.pk and not self.is_bound:
            self.initial.setdefault("instrument", linked.first().pk)
        field.required = False
        field.empty_label = "— not recorded —"
        field.label_from_instance = lambda i: f"{i.name} ({i.instrument_type})" if i.instrument_type else i.name
        self._method = sample_test.test_method if sample_test else None
        self._fuel = sample_test.sample.fuel_type if sample_test else None
        if self._method is not None:
            self._setup_calculation_fields()

    record_anyway = forms.BooleanField(
        required=False, label="Record anyway (replicates disagree)",
        help_text="Only if a retest isn't possible. The result is flagged on the sample and the certificate.",
    )
    override_reason = forms.CharField(required=False, max_length=200, label="Reason for recording anyway")
    pressure_kpa = forms.FloatField(
        required=False, label="Barometric pressure during the test (kPa)",
        help_text="The system corrects the reading(s) to 101.3 kPa as the standard requires. "
                  "Leave blank if your analyser already reports corrected values.",
    )
    water_ug = forms.FloatField(required=False, min_value=0, label="Water found (µg)",
                                help_text="From the titrator display.")
    sample_g = forms.FloatField(required=False, label="Sample mass (g)",
                                help_text="Mass injected, by weighing the syringe before and after.")
    test_temperature_c = forms.FloatField(required=False, label="Test temperature (°C)")
    hydrometer_base_c = forms.TypedChoiceField(
        required=False, coerce=float, empty_value=15.0, initial="15", choices=[("15", "15 °C"), ("20", "20 °C")],
        label="Hydrometer calibrated at", help_text="Reference temperature marked on the hydrometer (ISO 649 / ASTM E100).",
    )
    meniscus_correction = forms.FloatField(
        required=False,
        label="Meniscus correction (kg/m³), opaque samples only",
        help_text="With its sign, from ASTM D1298 Table 1 or the hydrometer certificate. Added to the reading. "
                  "Leave blank for transparent samples.",
    )
    confirm_value = forms.BooleanField(
        required=False, label="The value is correct (not a typing error)",
        help_text="Needed only when a result is outside the usual range for this test.",
    )

    CALC_FIELDS = {
        "pressure_kpa": {CALC_D86, CALC_D93},
        "water_ug": {CALC_KF},
        "sample_g": {CALC_KF},
        "test_temperature_c": {CALC_TEMP, CALC_D1298},
        "hydrometer_base_c": {CALC_D1298},
        "meniscus_correction": {CALC_D1298},
    }

    def _setup_calculation_fields(self):
        if not getattr(self._method, "recert_tolerance", None):
            self.fields.pop("supplier_value", None)
        else:
            self.fields["supplier_value"].help_text = (
                f"Optional. From the supplier's certificate of quality for this batch. The result is flagged if it "
                f"differs by more than {self._method.recert_tolerance:g} {self._method.unit}.")
        options = self._method.option_map() if hasattr(self._method, "option_map") else {}
        if options:
            # A test answered by choosing (e.g. appearance): a list instead of a number box.
            for name in list(self.CALC_FIELDS) + ["replicate_values", "supplier_value", "record_anyway", "override_reason"]:
                self.fields.pop(name, None)
            self.fields["value"] = forms.TypedChoiceField(
                label="Result", coerce=float, empty_value=None, required=True,
                choices=[("", "— choose —")] + [(f"{num:g}", label) for num, label in sorted(options.items())],
            )
            if self.instance.pk and self.instance.value is not None and not self.is_bound:
                self.initial["value"] = f"{self.instance.value:g}"
            return
        calc = getattr(self._method, "calculation", "") or ""
        for name, calcs in self.CALC_FIELDS.items():
            if calc not in calcs:
                del self.fields[name]
        if calc in (CALC_TEMP, CALC_D1298):
            self.fields["test_temperature_c"].required = True
            self.fields["test_temperature_c"].help_text = "Temperature of the sample when the reading was taken."
        if calc == CALC_D1298:
            if "hydrometer_base_c" in self.fields and not self.is_bound:
                self.initial.setdefault("hydrometer_base_c", f"{self._method.hydrometer_base_c or 15:g}")
            ref = self._method.reference_temperature or 15
            fuel = self._fuel
            self.fields["value"].label = "Hydrometer reading"
            self.fields["test_temperature_c"].label = "Sample temperature"
            self.fields["test_temperature_c"].help_text = "Read the thermometer in the cylinder at the same time."
            if fuel is not None and fuel.density_table == TABLE_NONE:
                self.fields["value"].label = "Density"
                self.fields["value"].help_text = (f"{fuel.name} isn't covered by the ASTM D1250 tables: enter the density "
                                                  f"already converted to {ref:g} °C.")
                for name in ("hydrometer_base_c", "meniscus_correction"):
                    del self.fields[name]
            else:
                self.fields["value"].help_text = (f"The number on the scale where the liquid surface crosses it. The system "
                                                  f"converts it to {ref:g} °C for you.")
        if calc == CALC_KF:
            self.fields["value"].label = "Water content shown on the titrator"
            self.fields["value"].help_text = ("Or leave this blank and enter the water found and the sample mass under "
                                              "More options.")
        elif calc in (CALC_D86, CALC_D93):
            self.fields["value"].label = "Observed reading"
        self.fields["value"].required = False
        self.fields["replicate_values"].help_text = (
            "Optional: two or more readings separated by commas. The result is then their average; "
            "leave the box above blank.")
        self.order_fields(["value", "pressure_kpa", "water_ug", "sample_g", "test_temperature_c", "hydrometer_base_c",
                           "meniscus_correction", "replicate_values", "supplier_value",
                           "confirm_value", "record_anyway", "override_reason", "instrument", "notes"])
        raw = (self.instance.raw_inputs or {}) if self.instance.pk else {}
        if raw and not self.is_bound:
            readings = raw.get("readings") or []
            # Show what the technician typed, not the corrected/rounded figure.
            self.initial["value"] = readings[0] if len(readings) == 1 and raw.get("water_ug") is None else None
            for key in ("pressure_kpa", "water_ug", "sample_g", "test_temperature_c", "hydrometer_base_c",
                        "meniscus_correction"):
                if key in self.fields and raw.get(key) is not None:
                    self.initial[key] = f"{raw[key]:g}" if key == "hydrometer_base_c" else raw[key]

    # Fields a technician fills in every time; everything else sits under "More options".
    PRIMARY = ("value", "test_temperature_c")
    OVERRIDES = ("confirm_value", "record_anyway", "override_reason")

    def _instrument_is_primary(self):
        return not self.initial.get("instrument") and not getattr(self.instance, "instrument_id", None)

    def primary_fields(self):
        names = list(self.PRIMARY) + (["instrument"] if self._instrument_is_primary() else [])
        return [self[n] for n in self.fields if n in names]

    def override_fields(self):
        return [self[n] for n in self.fields if n in self.OVERRIDES]

    def advanced_fields(self):
        skip = set(self.PRIMARY) | set(self.OVERRIDES) | ({"instrument"} if self._instrument_is_primary() else set())
        return [self[n] for n in self.fields if n not in skip]

    def advanced_open(self):
        """Open "More options" when something in it needs attention or was filled in."""
        fields = self.advanced_fields()
        if any(f.errors for f in fields):
            return True
        if self.is_bound:
            return any((self.data.get(f.html_name) or "").strip() for f in fields
                       if f.name in ("pressure_kpa", "meniscus_correction", "replicate_values", "water_ug", "sample_g"))
        raw = (self.instance.raw_inputs or {}) if self.instance.pk else {}
        return bool(raw.get("meniscus_correction") or raw.get("pressure_kpa") or len(raw.get("readings") or []) > 1
                    or raw.get("water_ug") is not None)

    def replicate_readings(self):
        raw = self.cleaned_data.get("replicate_values") or ""
        values = []
        for part in raw.replace(";", ",").split(","):
            part = part.strip()
            if not part:
                continue
            try:
                values.append(float(part))
            except ValueError:
                raise forms.ValidationError(f"\u201c{part}\u201d isn't a number. Separate replicate readings with commas.")
        return values

    def clean(self):
        cleaned = super().clean()
        self.repeatability_exceeded = False
        self.raw_value = None
        self.raw_inputs = {}
        method = self._method
        if method is None:
            return cleaned
        calc = method.calculation or ""
        step = method.report_step
        unit = method.unit
        tol = (step / 2 if step else 0) + 1e-9
        try:
            readings = self.replicate_readings()
        except forms.ValidationError as e:
            self.add_error("replicate_values", e)
            return cleaned
        typed = cleaned.get("value")
        inputs = {}

        water, mass = cleaned.get("water_ug"), cleaned.get("sample_g")
        if calc == CALC_KF and (water is not None or mass is not None):
            if water is None or not mass or mass <= 0:
                self.add_error("sample_g" if water is not None else "water_ug",
                               "Enter both the water found and the sample mass, or leave both blank.")
                return cleaned
            if readings:
                self.add_error("replicate_values", "Enter one determination per result when calculating from \u00b5g and grams.")
                return cleaned
            calculated = kf_mg_per_kg(water, mass)
            if typed is not None and abs(typed - calculated) > max(tol, 0.005 * abs(calculated)):
                self.add_error("value", f"{format_value(calculated, step)} {unit} is what the water found and sample mass give. "
                                        "Leave the result blank to use it, or correct the inputs.")
                return cleaned
            readings = [calculated]
            inputs.update(water_ug=water, sample_g=mass)
        elif readings:
            avg = sum(readings) / len(readings)
            if typed is not None and abs(typed - avg) > tol:
                self.add_error("value", f"This doesn't match the average of the replicates ({format_value(avg, None)} {unit}). "
                                        "Leave it blank to use the average, or correct the readings.")
                return cleaned
        else:
            if typed is None:
                self.add_error("value", "Enter the result.")
                return cleaned
            readings = [typed]
        inputs["readings"] = readings

        corrected = list(readings)
        pressure = cleaned.get("pressure_kpa")
        if calc in (CALC_D86, CALC_D93) and pressure is not None:
            if not 50 <= pressure <= 110:
                self.add_error("pressure_kpa", "Barometric pressure is normally 80\u2013106 kPa. Check the units (kPa, not hPa or mmHg).")
                return cleaned
            fn = d86_correction if calc == CALC_D86 else d93_correction
            corrected = [r + fn(r, pressure) for r in readings]
            mean_obs = sum(readings) / len(readings)
            inputs.update(pressure_kpa=pressure, correction=round(fn(mean_obs, pressure), 4),
                          standard="ASTM D86" if calc == CALC_D86 else "ASTM D93")
        if cleaned.get("test_temperature_c") is not None:
            inputs["test_temperature_c"] = cleaned["test_temperature_c"]

        if calc == CALC_D1298 and "hydrometer_base_c" in self.fields:
            t = cleaned.get("test_temperature_c")
            if t is None:
                return cleaned  # the required-field error is already shown
            lo_t, hi_t = TEMPERATURE_RANGE_C
            if not lo_t <= t <= hi_t:
                self.add_error("test_temperature_c", f"The ASTM D1250 conversion covers {lo_t:g} to {hi_t:g} °C.")
                return cleaned
            base = cleaned.get("hydrometer_base_c") or 15.0
            men = cleaned.get("meniscus_correction") or 0.0
            confirmed = bool(cleaned.get("confirm_value"))
            if abs(men) > 5 and not confirmed:
                self.add_error("meniscus_correction",
                               f"{men:g} kg/m³ is far larger than a meniscus correction (usually -2 to +2). Leave this "
                               "blank for clear samples such as jet fuel, diesel or petrol, or tick “The value is "
                               "correct” to keep it.")
                return cleaned
            ref = method.reference_temperature or 15.0
            table = self._fuel.density_table if self._fuel else "B"
            results = [d1298_density(r, t, base, ref, table, men) for r in readings]
            rho15 = sum(x[1] for x in results) / len(results)
            lo_d, hi_d = DENSITY_RANGES.get(table, (0, 1e9))
            out_of_table = not lo_d <= rho15 <= hi_d
            if out_of_table and confirmed:
                # The technician insists: record the reading (plus any meniscus correction) as the
                # density, unconverted, and say so on the record.
                results = [(r + men, None, r + men) for r in readings]
            if out_of_table and not confirmed:
                self.add_error("value", f"This works out to {rho15:.1f} kg/m³ at 15 °C, which is outside what the "
                                        f"ASTM D1250 table covers for this product ({lo_d:g}–{hi_d:g} kg/m³). "
                                        "Check the hydrometer reading: type the number on the scale where the liquid "
                                        "surface crosses it."
                                        + (f" The meniscus correction ({men:+g}) is also added to the reading." if men else "")
                                        + " To save it anyway, without the conversion, tick “The value is correct”.")
                return cleaned
            corrected = [x[0] for x in results]
            if out_of_table:
                inputs.update(hydrometer_base_c=base, reference_c=ref, table=table, not_converted=True,
                              plausibility_confirmed=True)
            else:
                inputs.update(hydrometer_base_c=base, reference_c=ref, table=table, density_15=round(rho15, 3),
                              glass_corrected=round(sum(x[2] for x in results) / len(results), 3))
            if men:
                inputs["meniscus_correction"] = men

        raw = sum(corrected) / len(corrected)
        if len(corrected) >= 2:
            r = method.repeatability_at(raw)
            spread = max(corrected) - min(corrected)
            if r and spread > r + 1e-9:
                self.repeatability_exceeded = True
                if not cleaned.get("record_anyway"):
                    self.add_error(
                        "replicate_values",
                        f"The readings differ by {spread:.3g} {unit}, more than this method allows at this level "
                        f"(repeatability r = {r:.3g} {unit}). Repeat the test, or tick \u201cRecord anyway\u201d with a reason.",
                    )
                elif not cleaned.get("override_reason"):
                    self.add_error("override_reason", "Say why the result is being recorded without a retest.")

        reported = method.round_result(raw)
        lo, hi = method.plausible_min, method.plausible_max
        if (lo is not None and reported < lo) or (hi is not None and reported > hi):
            if not cleaned.get("confirm_value"):
                rng = f"{lo:g} to {hi:g}" if lo is not None and hi is not None else (f"above {lo:g}" if lo is not None else f"below {hi:g}")
                self.add_error("value", f"{format_value(reported, step)} {unit} is outside the usual range for this test ({rng} {unit}). "
                                        "Check for a typing error (decimal point, units), or tick \u201cThe value is correct\u201d.")
                return cleaned
            inputs["plausibility_confirmed"] = True
        if inputs.get("meniscus_correction") is not None and abs(inputs["meniscus_correction"]) > 5:
            inputs["plausibility_confirmed"] = True

        cleaned["value"] = reported
        self.raw_value = raw
        self.raw_inputs = inputs
        return cleaned
        r = getattr(method, "repeatability_limit", None)
        if r and len(values) >= 2:
            spread = max(values) - min(values)
            if spread > r + 1e-12:
                self.repeatability_exceeded = True
                if not cleaned.get("record_anyway"):
                    self.add_error(
                        "replicate_values",
                        f"The readings differ by {spread:g} {method.unit}, more than this method allows "
                        f"(repeatability limit r = {r:g}). Repeat the test, or tick \u201cRecord anyway\u201d with a reason.",
                    )
                elif not cleaned.get("override_reason"):
                    self.add_error("override_reason", "Say why the result is being recorded without a retest.")
        return cleaned
