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
CALC_D1298 = "D1298_HYDROMETER"

CALC_CHOICES = [
    (CALC_NONE, "None: technician types the final result"),
    (CALC_D86, "ASTM D86: barometric pressure correction of distillation temperatures"),
    (CALC_D93, "ASTM D93: barometric pressure correction of flash point"),
    (CALC_KF, "ASTM D6304: water (mg/kg) from water found (\u00b5g) and sample mass (g)"),
    (CALC_TEMP, "Record test temperature with the result"),
    (CALC_D1298, "ASTM D1298: hydrometer reading corrected for glass expansion and converted to the "
                 "reference temperature (ASTM D1250 / API 2540 Tables 53/54)"),
]

# ---- ASTM D1298 / D1250 density conversion -------------------------------
# Volume correction to 15 degC per API Standard 2540 (1980), Tables 53/54
# (ASTM D1250 Adjunct, 1980 edition):
#   VCF = exp(-a dt (1 + 0.8 a dt)),  dt = t - 15,  a = K0/rho15^2 + K1/rho15
# Table A = generalized crude oils, B = generalized products, D = lubricating oils.
TABLE_CRUDE = "A"
TABLE_PRODUCTS = "B"
TABLE_LUBES = "D"
TABLE_NONE = "NONE"
DENSITY_TABLE_CHOICES = [
    (TABLE_PRODUCTS, "Refined products (ASTM D1250 Table 54B): gasoline, kerosene, jet, diesel, fuel oil"),
    (TABLE_CRUDE, "Crude oil (Table 54A)"),
    (TABLE_LUBES, "Lubricating oils (Table 54D)"),
    (TABLE_NONE, "Not covered by ASTM D1250 (e.g. biodiesel, brake fluid, LPG): enter converted density"),
]
DENSITY_RANGES = {TABLE_CRUDE: (610.5, 1075.0), TABLE_PRODUCTS: (653.0, 1075.0), TABLE_LUBES: (800.0, 1164.0)}
TEMPERATURE_RANGE_C = (-18.0, 95.0)


def hydrometer_glass_correction(t, base):
    """ASTM D1298 HYC factor for a soda-lime glass hydrometer calibrated at `base` degC."""
    d = t - base
    return 1.0 - 0.000023 * d - 0.00000002 * d * d


def thermal_expansion_15(rho15, table):
    if table == TABLE_CRUDE:
        return 613.9723 / rho15 ** 2
    if table == TABLE_LUBES:
        return 0.6278 / rho15
    # refined products: the group follows the density at 15 degC
    if rho15 < 770.0:
        return 346.4228 / rho15 ** 2 + 0.4388 / rho15  # gasolines
    if rho15 < 787.5:
        return -0.00336312 + 2680.3206 / rho15 ** 2  # transition zone
    if rho15 < 838.5:
        return 594.5418 / rho15 ** 2  # jet fuels, kerosene
    return 186.9696 / rho15 ** 2 + 0.4862 / rho15  # fuel oils, diesel


def vcf_15(rho15, t, table):
    """Volume correction factor from 15 degC to t degC (volume at t x VCF = volume at 15)."""
    import math

    a = thermal_expansion_15(rho15, table)
    dt = t - 15.0
    return math.exp(-a * dt * (1.0 + 0.8 * a * dt))


def density_15_from_observed(rho_t, t, table):
    """Density at 15 degC from a (glass-corrected) density observed at t degC (Table 53 by iteration)."""
    rho15 = rho_t
    for _ in range(100):
        nxt = rho_t / vcf_15(rho15, t, table)
        if abs(nxt - rho15) < 1e-7:
            return nxt
        rho15 = nxt
    return rho15


def d1298_density(reading, t, base, ref, table, meniscus=0.0):
    """Hydrometer reading (kg/m3) at t degC -> density at the reference temperature, kg/m3.

    Returns (density_at_ref, density_15, corrected_reading).
    """
    corrected = (reading + (meniscus or 0.0)) * hydrometer_glass_correction(t, base)
    rho15 = density_15_from_observed(corrected, t, table)
    rho_ref = rho15 if ref == 15 else rho15 * vcf_15(rho15, ref, table)
    return rho_ref, rho15, corrected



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
    r = a + b * (abs(level) ** c if level is not None else 0.0)
    # Readings can't disagree by less than one reporting step, so r is never tighter than that.
    return max(r, method.report_step or 0.0)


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
