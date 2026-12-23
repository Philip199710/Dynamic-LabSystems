"""How a typed reading becomes a reported result (ASTM practice).

1. Corrections the method requires (only when the technician gives the
   input; many automatic analysers already apply them internally):
   - ASTM D86  barometric correction, Sydney Young equation:
       Cc = 0.0009 x (101.3 - Pk) x (273 + tc)        [Pk in kPa, tc in degC]
   - ASTM D93  barometric correction of the observed flash point:
       corrected = C + 0.25 x (101.3 - K)              [K in kPa]
   - ASTM D6304 coulometric Karl Fischer:
       water, mg/kg = water found (ug) / sample mass (g)
2. Replicates are averaged; their spread is checked against the method's
   repeatability r, which may depend on the level: r = a + b x |X|^c.
3. The average is rounded to the method's reporting step using ASTM E29
   (round half up), and THAT rounded value is compared with the
   specification limits (ASTM D3244 / E29 "rounding method").
"""

from decimal import ROUND_HALF_UP, Decimal

STANDARD_PRESSURE_KPA = 101.3

CALC_NONE = ""
CALC_D86 = "D86_PRESSURE"
CALC_D93 = "D93_PRESSURE"
CALC_KF = "KF_MASS"
CALC_TEMP = "TEMP_RECORD"

CALC_CHOICES = [
    (CALC_NONE, "None: technician types the final result"),
    (CALC_D86, "ASTM D86: barometric pressure correction of distillation temperatures"),
    (CALC_D93, "ASTM D93: barometric pressure correction of flash point"),
    (CALC_KF, "ASTM D6304: water (mg/kg) from water found (\u00b5g) and sample mass (g)"),
    (CALC_TEMP, "Record test temperature with the result"),
]


def d86_correction(observed_c, pressure_kpa):
    return 0.0009 * (STANDARD_PRESSURE_KPA - pressure_kpa) * (273 + observed_c)


def d93_correction(observed_c, pressure_kpa):
    return 0.25 * (STANDARD_PRESSURE_KPA - pressure_kpa)


def kf_mg_per_kg(water_ug, sample_g):
    return water_ug / sample_g


def round_to_step(value, step):
    """ASTM E29 rounding to a step such as 0.5, 0.1 or 1 (halves round up, away from zero)."""
    if value is None or not step:
        return value
    q = (Decimal(repr(value)) / Decimal(repr(step))).quantize(Decimal(1), rounding=ROUND_HALF_UP)
    return float(q * Decimal(repr(step)))


def step_decimals(step):
    if not step:
        return None
    exp = Decimal(repr(step)).normalize().as_tuple().exponent
    return max(0, -exp)


def format_value(value, step):
    """A reported value written with the method's reporting precision (0.5 -> one decimal)."""
    if value is None:
        return ""
    d = step_decimals(step)
    if d is None:
        text = f"{value:.6f}".rstrip("0")
        return text + "0" if text.endswith(".") else text
    return f"{value:.{d}f}"


def repeatability_at(method, level):
    """r for this method at this result level: a + b x |level|^c (None if not set)."""
    a = method.repeatability_limit or 0.0
    b = method.repeatability_slope or 0.0
    c = method.repeatability_power if method.repeatability_power is not None else 1.0
    if not a and not b:
        return None
    return a + b * (abs(level) ** c if level is not None else 0.0)


def describe_repeatability(method):
    a, b = method.repeatability_limit, method.repeatability_slope
    c = method.repeatability_power if method.repeatability_power is not None else 1.0
    if not a and not b:
        return ""
    parts = []
    if a:
        parts.append(f"{a:g}")
    if b:
        parts.append(f"{b:g}\u00b7X" + ("" if c == 1 else f"^{c:g}"))
    return " + ".join(parts)
