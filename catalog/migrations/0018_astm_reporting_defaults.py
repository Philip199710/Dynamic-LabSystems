"""Fill in ASTM reporting steps, typo-check ranges and entry calculations.

Only empty fields are filled, so anything a lab manager has already set
is kept. Values follow the reporting clauses of each standard; the lab
manager should confirm them against the lab's own copies.
"""

import re

from django.db import migrations

# standard: (reporting step, plausible min, plausible max, calculation)
DEFAULTS = {
    "D86": (0.5, 0, 420, "D86_PRESSURE"),
    "D93": (0.5, 30, 400, "D93_PRESSURE"),
    "D56": (0.5, -20, 100, ""),
    "D2386": (0.5, -80, 0, ""),
    "D2500": (1, -60, 40, ""),
    "D97": (None, -60, 50, ""),
    "D1298": (0.1, 600, 1100, "TEMP_RECORD"),
    "D4052": (0.1, 600, 1100, ""),
    "D287": (0.1, 0, 90, ""),
    "D2699": (0.1, 40, 120, ""),
    "D2700": (0.1, 40, 120, ""),
    "D613": (0.1, 20, 80, ""),
    "D4737": (0.1, 20, 80, ""),
    "D5191": (0.1, 0, 200, ""),
    "D473": (0.01, 0, 5, ""),
    "D6304": (1, 0, 100000, "KF_MASS"),
    "D2624": (1, 0, 5000, "TEMP_RECORD"),
    "D445": (None, 0.2, 20000, ""),
    "D664": (0.01, 0, 50, ""),
    "D95": (None, 0, 100, ""),
    "D4007": (None, 0, 100, ""),
    "D2892": (None, 0, 600, ""),
}

# ASTM D93 Procedure A repeatability: r = 0.029 X
SLOPES = {"D93": 0.029}


def standard_of(reference):
    m = re.search(r"\bASTM\s+(D\d+)\b", reference or "", re.I)
    return m.group(1).upper() if m else None


def fill(apps, schema_editor):
    TestMethod = apps.get_model("catalog", "TestMethod")
    for m in TestMethod.objects.all():
        std = standard_of(m.standard_reference)
        if std not in DEFAULTS:
            continue
        step, lo, hi, calc = DEFAULTS[std]
        changed = []
        if m.report_step is None and step is not None:
            m.report_step = step
            changed.append("report_step")
        if m.plausible_min is None and m.plausible_max is None:
            m.plausible_min, m.plausible_max = lo, hi
            changed += ["plausible_min", "plausible_max"]
        if not m.calculation and calc:
            m.calculation = calc
            changed.append("calculation")
        if std in SLOPES and m.repeatability_limit is None and m.repeatability_slope is None:
            m.repeatability_slope = SLOPES[std]
            changed.append("repeatability_slope")
        if changed:
            m.save(update_fields=changed)


class Migration(migrations.Migration):
    dependencies = [("catalog", "0017_testmethod_calculation_testmethod_plausible_max_and_more")]
    operations = [migrations.RunPython(fill, migrations.RunPython.noop)]
