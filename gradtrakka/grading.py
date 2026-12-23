"""Degree classes across grading systems: the Nigerian 5-point CGPA (NUC) and UK classes
by percentage. Mirrors the grading_scales table (migration 0011).

Used to show and check requirements such as "a UK 2:1 or equivalent" against a Nigerian
CGPA. Conversions are a guide: the class printed on the applicant's transcript, and each
funder's own equivalence table, always win.
"""
from __future__ import annotations

CLASSES = ("first", "upper_second", "lower_second", "third", "pass")
CLASS_TEXT = {"first": "First class", "upper_second": "Second class upper (2:1)",
              "lower_second": "Second class lower (2:2)", "third": "Third class", "pass": "Pass"}

# (class, lowest value) from best to worst.
SCALES = {
    # NUC 5-point scale. Some universities start a 2:2 at 2.50 and no longer award a pass.
    "ng_cgpa_5": (("first", 4.50), ("upper_second", 3.50), ("lower_second", 2.40),
                  ("third", 1.50), ("pass", 1.00)),
    "uk_percent": (("first", 70), ("upper_second", 60), ("lower_second", 50), ("third", 40)),
}


def class_for(value: float, scale: str) -> str | None:
    for cls, low in SCALES[scale]:
        if value >= low:
            return cls
    return None


def min_value(cls: str, scale: str) -> float | None:
    """The lowest value on `scale` that reaches `cls`, e.g. upper_second on ng_cgpa_5 is 3.50."""
    return dict(SCALES[scale]).get(cls)


def meets_class(have: str, need: str) -> bool:
    return CLASSES.index(have) <= CLASSES.index(need)


def cgpa_meets(cgpa: float, scale: float, min_cgpa: float, min_scale: float) -> bool | None:
    """A CGPA against a minimum stated on the same scale. Different scales are not
    converted (the result would be a guess), so the answer is unknown (None)."""
    if scale != min_scale:
        return None
    return cgpa >= min_cgpa


def nigerian_equivalent(cls: str) -> str | None:
    """'CGPA 3.50 or higher on the 5-point scale' for a class requirement."""
    low = min_value(cls, "ng_cgpa_5")
    return None if low is None else f"CGPA {low:.2f} or higher on the 5-point scale"
