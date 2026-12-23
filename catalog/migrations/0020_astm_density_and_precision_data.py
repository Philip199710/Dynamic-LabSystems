"""Fill in density conversion settings and published repeatability limits.

Only empty fields are filled, so values a lab manager has already set stay.

Repeatability (r), from the precision sections of the standards:
  ASTM D2386  r = 1.5 degC
  ASTM D1298  r = 0.5 kg/m3 (transparent, low-viscosity samples; opaque 0.6)
  ASTM D473   r = 0.017 + 0.255 S        (S = average, % mass)
  ASTM D2624  r ~= 0.089 X^0.879 pS/m    (fitted to Table 1 of the standard:
              1 pS/m at 15, 5 at 100, 21 at 500, 55 at 1500 pS/m)
  ASTM D93    r = 0.029 X                (set in migration 0018)
"""

import re

from django.db import migrations

# standard: (a, b, c)  ->  r = a + b * X**c
REPEATABILITY = {
    "D2386": (1.5, None, None),
    "D1298": (0.5, None, None),
    "D473": (0.017, 0.255, 1.0),
    "D2624": (None, 0.089, 0.879),
}

TABLE_BY_FUEL = {"CRUDE": "A", "SAE50": "D", "20W50": "D", "HYD68": "D", "DOT4": "NONE", "B100": "NONE", "LPG": "NONE"}


def standard_of(reference):
    m = re.search(r"\bASTM\s+(D\d+)\b", reference or "", re.I)
    return m.group(1).upper() if m else None


def fill(apps, schema_editor):
    TestMethod = apps.get_model("catalog", "TestMethod")
    FuelType = apps.get_model("catalog", "FuelType")
    for code, table in TABLE_BY_FUEL.items():
        FuelType.objects.filter(code=code, density_table="B").update(density_table=table)
    for m in TestMethod.objects.all():
        std = standard_of(m.standard_reference)
        changed = []
        if std == "D1298":
            if m.calculation in ("", "TEMP_RECORD"):
                m.calculation = "D1298_HYDROMETER"
                changed.append("calculation")
            if m.reference_temperature is None:
                t = re.search(r"at\s*(15|20)\s*\u00b0?\s*C", m.name or "")
                m.reference_temperature = float(t.group(1)) if t else 15.0
                changed.append("reference_temperature")
        if std in REPEATABILITY and m.repeatability_limit is None and m.repeatability_slope is None:
            a, b, c = REPEATABILITY[std]
            m.repeatability_limit, m.repeatability_slope, m.repeatability_power = a, b, c
            changed += ["repeatability_limit", "repeatability_slope", "repeatability_power"]
        if changed:
            m.save(update_fields=changed)


class Migration(migrations.Migration):
    dependencies = [("catalog", "0019_astm_density_and_precision")]
    operations = [migrations.RunPython(fill, migrations.RunPython.noop)]
