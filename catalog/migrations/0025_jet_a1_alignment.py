"""Align Jet A-1 with ASTM D1655 / DEF STAN 91-091 and the SSCAA fuel-quality SOP.

* Flash point: Jet A-1 is tested by ASTM D56 (Tag) or ASTM D3828 (small scale),
  not D93. The D93 limit for Jet A-1 is kept but retired, so earlier results
  keep their verdict while new samples are no longer offered D93.
* Sediment (D473) is not a jet fuel test: retired for Jet A-1; particulate
  contamination (D5452) gets the 1.0 mg/L limit instead.
* Density is reported at 15 °C for jet fuel: a new "Density at 15°C
  (Hydrometer)" test with 775.0–840.0 kg/m³; the 20 °C limit is retired.
* New Jet A-1 tests: distillation residue and loss (max 1.5 % vol each),
  viscosity at -20 °C (max 8.0 mm²/s), appearance (D4176, clear and bright),
  free water (D3240), microbial contamination (D7978, banded).
* Recertification tolerances (EI/JIG 1530) on density, distillation, flash
  point and freezing point, so results can be checked against the supplier's
  certificate of quality.

Only adds or retires; nothing is deleted, and limits already set by hand on
the new tests are left alone.
"""

from django.db import migrations

NEW_METHODS = {
    # code: (name, standard, unit, extra fields)
    "FLASH-D56": ("Flash Point (Tag Closed Cup)", "ASTM D56", "°C",
                  {"report_step": 0.5, "repeatability_limit": 1.2, "plausible_min": 0, "plausible_max": 120,
                   "recert_tolerance": 3.0}),
    "FLASH-D3828": ("Flash Point (Small Scale Closed Cup)", "ASTM D3828", "°C",
                    {"report_step": 0.5, "plausible_min": 0, "plausible_max": 120, "recert_tolerance": 3.0}),
    "DIST-RES-D86": ("Distillation, Residue", "ASTM D86", "% vol",
                     {"report_step": 0.1, "plausible_min": 0, "plausible_max": 10}),
    "DIST-LOSS-D86": ("Distillation, Loss", "ASTM D86", "% vol",
                      {"report_step": 0.1, "plausible_min": 0, "plausible_max": 10}),
    "APPEAR-D4176": ("Appearance (Clear and Bright)", "ASTM D4176", "",
                     {"result_options": "1 = Clear and bright\n0 = Not clear and bright", "needs_instrument": False}),
    "FREEWATER-D3240": ("Undissolved (Free) Water", "ASTM D3240", "ppm",
                        {"report_step": 1, "plausible_min": 0, "plausible_max": 200}),
    "MICRO-D7978": ("Microbial Contamination", "ASTM D7978", "",
                    {"result_options": "1 = Negligible\n2 = Moderate\n3 = Heavy", "needs_instrument": False}),
}

# Jet A-1 limits: code -> (min, max)
JET_LIMITS = {
    "FLASH-D56": (38.0, None),
    "FLASH-D3828": (38.0, None),
    "DENS15-D1298": (775.0, 840.0),
    "DIST-RES-D86": (None, 1.5),
    "DIST-LOSS-D86": (None, 1.5),
    "SED-D5452": (None, 1.0),
    "VISC-D445-LOW": (None, 8.0),
    "APPEAR-D4176": (1.0, None),        # clear and bright
    "FREEWATER-D3240": (None, 30.0),    # into-plane free-water limit; confirm in the site quality plan
    "MICRO-D7978": (None, 2.0),         # heavy growth fails; moderate is reported for action
}

RETIRE_FOR_JET = ["FLASH-D93", "SED-D473", "DENS-D1298"]

# EI/JIG 1530 recertification: allowed difference from the supplier's certificate
RECERT = {"DENS-D1298": 3.0, "DIST10-D86": 8.0, "DISTFBP-D86": 8.0, "FREEZE-D2386": 3.0}


def forwards(apps, schema_editor):
    TestMethod = apps.get_model("catalog", "TestMethod")
    SpecLimit = apps.get_model("catalog", "SpecLimit")
    FuelType = apps.get_model("catalog", "FuelType")
    Instrument = apps.get_model("catalog", "Instrument")

    methods = {}
    for code, (name, std, unit, extra) in NEW_METHODS.items():
        tm, created = TestMethod.objects.get_or_create(
            code=code, defaults={"name": name, "standard_reference": std, "unit": unit, "active": True, **extra})
        methods[code] = tm

    # Density at 15 °C: a copy of the 20 °C hydrometer test, reported at 15 °C.
    dens20 = TestMethod.objects.filter(code="DENS-D1298").first()
    if dens20 is not None:
        dens15 = TestMethod.objects.filter(code="DENS15-D1298").first()
        if dens15 is None:
            fields = {f.name: getattr(dens20, f.name) for f in TestMethod._meta.concrete_fields
                      if f.name not in ("id", "code", "name", "description", "reference_temperature")}
            dens15 = TestMethod.objects.create(
                code="DENS15-D1298", name="Density at 15°C (Hydrometer)", reference_temperature=15.0,
                description="Density by hydrometer (ASTM D1298), reported at 15 °C as jet fuel specifications require.",
                **fields)
            dens15.recert_tolerance = 3.0
            dens15.save(update_fields=["recert_tolerance"])
            for inst in Instrument.objects.filter(test_methods=dens20):
                inst.test_methods.add(dens15)
        methods["DENS15-D1298"] = dens15

    # Residue and loss are read on the same distillation run as the D86 points.
    dist = TestMethod.objects.filter(code="DIST10-D86").first()
    if dist is not None:
        for inst in Instrument.objects.filter(test_methods=dist):
            inst.test_methods.add(methods["DIST-RES-D86"], methods["DIST-LOSS-D86"])

    for code in ("SED-D5452", "VISC-D445-LOW"):
        tm = TestMethod.objects.filter(code=code).first()
        if tm is not None:
            methods[code] = tm

    for code, tol in RECERT.items():
        TestMethod.objects.filter(code=code, recert_tolerance__isnull=True).update(recert_tolerance=tol)

    jet = FuelType.objects.filter(code="JETA1").first()
    if jet is None:
        return
    for code, (lo, hi) in JET_LIMITS.items():
        tm = methods.get(code)
        if tm is None:
            continue
        limit, created = SpecLimit.objects.get_or_create(
            test_method=tm, fuel_type=jet, defaults={"min_value": lo, "max_value": hi})
        if not created and limit.min_value is None and limit.max_value is None:
            limit.min_value, limit.max_value = lo, hi
            limit.save(update_fields=["min_value", "max_value"])
    SpecLimit.objects.filter(fuel_type=jet, test_method__code__in=RETIRE_FOR_JET).update(retired=True)


class Migration(migrations.Migration):
    dependencies = [("catalog", "0024_jet_fuel_method_options")]
    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
