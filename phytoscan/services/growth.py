"""
growth.py — a field's growth stage from its sowing date, and whether a
disease matters at that stage.

The arithmetic follows IRRI's "Growth stages of the rice plant" (quoted in
data/advice_sources.json under "growth"): three stages, with the
reproductive stage about 35 days and ripening about 30 days in the tropics,
and the variety's total duration decided by the vegetative stage. So for a
variety that takes D days from sowing to harvest:

    vegetative    day 0          to D - 65
    reproductive  day D - 65     to D - 30
    ripening      day D - 30     to D

Outside the tropics the vegetative stage stretches, so a grower who saw the
crop flower can enter that date; counting back 35 days and forward 30 from
flowering uses the same IRRI figures without assuming a tropical season.

Which stages each disease matters in is PhytoScan's reading of IRRI's own
sentence about it ("stage_reading" in the same file), labelled as such.
"""

from datetime import date, timedelta


STAGES = ("vegetative", "reproductive", "ripening")
MIN_DURATION, MAX_DURATION = 80, 200       # days from sowing to harvest


def _lengths():
    from phytoscan.services.advice_sources import sources
    g = sources()["growth"]
    return g["reproductive_days"], g["ripening_days"]


def field_stage(sowing: date | None, duration: int | None, today: date | None = None,
                flowering: date | None = None) -> dict | None:
    """Where the crop is today, or None when there is nothing to count from.

    A flowering date the grower saw beats the estimate from sowing: the
    reproductive stage is the ~35 days before flowering and ripening the
    ~30 days after, whatever the variety or climate did before that.
    """
    reproductive, ripening = _lengths()
    today = today or date.today()
    if flowering is not None:
        rep_from, rip_from = flowering - timedelta(days=reproductive), flowering
        harvest, basis = flowering + timedelta(days=ripening), "flowering"
    elif sowing is not None and duration:
        rep_from = sowing + timedelta(days=duration - reproductive - ripening)
        rip_from = sowing + timedelta(days=duration - ripening)
        harvest, basis = sowing + timedelta(days=duration), "sowing"
    else:
        return None
    if sowing is not None and today < sowing:
        key = "not_sown"
    elif today < rep_from:
        key = "vegetative"
    elif today < rip_from:
        key = "reproductive"
    elif today <= harvest:
        key = "ripening"
    else:
        key = "past_harvest"
    return {
        "key": key,
        "basis": basis,
        "day": (today - sowing).days if sowing is not None else None,
        "duration": (harvest - sowing).days if sowing is not None else None,
        "reproductive_from": rep_from.isoformat(),
        "ripening_from": rip_from.isoformat(),
        "harvest_about": harvest.isoformat(),
    }


def relevance(stage_key: str | None, reading: dict | None) -> str | None:
    """now | possible | later | less_now, or None when it can't be said."""
    if not reading or stage_key not in STAGES:
        return None
    if stage_key in reading["most"]:
        return "now"
    if stage_key in reading.get("also", []):
        return "possible"
    here = STAGES.index(stage_key)
    if any(STAGES.index(s) > here for s in reading["most"]):
        return "later"
    return "less_now"
