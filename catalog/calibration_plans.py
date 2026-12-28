"""Suggested in-house calibration check points for each kind of instrument.

These pre-fill a new calibration so the technician only types the reference
value and the instrument reading for each point. Where a point has a fixed
physical value (ice point, pure water, sodium tartrate) or a nominal standard,
that reference value is pre-filled too; the instrument reading never is. Every value stays editable:
the lab's own procedure and the reference standard's certificate decide the
final numbers. Tolerances are acceptance limits chosen by the laboratory.
"""

PLANS = {
    "flash point": {
        "procedure": "Temperature sensor checked against a calibrated reference thermometer at three points "
                     "(ASTM D93). Add a certified reference material check as an extra point if one is run.",
        "points": [("Temperature at 40 \u00b0C", "\u00b0C", 0.5),
                   ("Temperature at 70 \u00b0C", "\u00b0C", 0.5),
                   ("Temperature at 100 \u00b0C", "\u00b0C", 0.5)],
    },
    "distillation range": {
        "procedure": "Temperature sensor checked against a calibrated reference thermometer at three points, "
                     "and barometer checked against a reference barometer (ASTM D86).",
        "points": [("Boiling pure water (100.0 \u00b0C at 101.3 kPa; correct for pressure)", "\u00b0C", 0.5),
                   ("Temperature at 200 \u00b0C", "\u00b0C", 0.5),
                   ("Temperature at 300 \u00b0C", "\u00b0C", 0.5),
                   ("Barometric pressure", "kPa", 0.1)],
    },
    "freezing point": {
        "procedure": "Thermometer / temperature sensor checked against a calibrated reference thermometer "
                     "at three points across the working range (ASTM D2386).",
        "points": [("Ice point, crushed ice and pure water (0 \u00b0C)", "\u00b0C", 0.5, 0.0),
                   ("Temperature at -40 \u00b0C", "\u00b0C", 0.5),
                   ("Temperature at -60 \u00b0C", "\u00b0C", 0.5)],
    },
    "density": {
        "procedure": "Hydrometers checked against certified reference hydrometers, and the thermometer against "
                     "a calibrated reference thermometer (ASTM D1298).",
        "points": [("Density, check 1 (low range)", "kg/m\u00b3", 0.5),
                   ("Density, check 2 (mid range)", "kg/m\u00b3", 0.5),
                   ("Density, check 3 (high range)", "kg/m\u00b3", 0.5),
                   ("Temperature at 20 \u00b0C", "\u00b0C", 0.2),
                   ("Pure water at 20 \u00b0C (hydrometer covering 1000)", "kg/m\u00b3", 0.5, 998.2),
                   ("Thermometer at ice point (0 \u00b0C)", "\u00b0C", 0.2, 0.0)],
    },
    "sediment": {
        "procedure": "Heater temperature checked against a calibrated reference thermometer at the working "
                     "temperature (ASTM D473).",
        "points": [("Temperature at working temperature", "\u00b0C", 2.0)],
    },
    "water content": {
        "procedure": "Titrator checked with certified water standards at two levels (ASTM D6304).",
        "points": [("Water standard 0.1 mg/g (enter certificate value)", "mg/kg", 10, 100.0),
                   ("Water standard 1.0 mg/g (enter certificate value)", "mg/kg", 30, 1000.0),
                   ("Sodium tartrate dihydrate (theoretical)", "% mass", 0.10, 15.66)],
    },
    "conductivity": {
        "procedure": "Meter checked against conductivity calibration standards at two levels (ASTM D2624).",
        "points": [("Conductivity standard 100 pS/m (enter certificate value)", "pS/m", 5, 100.0),
                   ("Conductivity standard 1000 pS/m (enter certificate value)", "pS/m", 50, 1000.0)],
    },
}


def plan_for(instrument):
    """The suggested plan for an instrument, matched on its type, or None."""
    kind = (instrument.instrument_type or "").strip().lower()
    return PLANS.get(kind)
