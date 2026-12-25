"""Cron-Ausdrücke für APScheduler. from_crontab() zählt Wochentage ab Montag = 0, crontab ab Sonntag = 0 (7 = Sonntag);
ungewandelt liefe „0 3 * * 0“ montags. Deshalb werden Wochentage hier in Namen übersetzt."""
import re

from apscheduler.triggers.cron import CronTrigger

DAYS = ["sun", "mon", "tue", "wed", "thu", "fri", "sat"]
_PART = re.compile(r"(\*|[a-z]{3}|\d)(?:-([a-z]{3}|\d))?(?:/(\d+))?")


def _day(v: str) -> int:
    if v in DAYS:
        return DAYS.index(v)
    if v.isdigit() and int(v) <= 7:
        return int(v) % 7
    raise ValueError(f"Unbekannter Wochentag „{v}“")


def _weekdays(field: str) -> str:
    if field == "*":
        return field
    days = set()
    for part in field.lower().split(","):
        m = _PART.fullmatch(part)
        if not m or (m[1] == "*" and m[2]) or m[3] and int(m[3]) == 0:
            raise ValueError(f"Wochentag „{part}“ nicht verstanden")
        step = int(m[3] or 1)
        if m[1] == "*":
            span = range(7)
        else:
            first = _day(m[1])
            last = _day(m[2]) if m[2] else 6 if m[3] else first
            # über das Wochenende hinweg (fri-mon, 5-7) weiterzählen; 0-7 ist die ganze Woche
            span = range(7) if (m[1], m[2]) == ("0", "7") else range(first, last + (7 if last < first else 0) + 1)
        days |= {d % 7 for d in span[::step]}
    return ",".join(DAYS[d] for d in sorted(days))


def cron_trigger(expr: str) -> CronTrigger:
    """Wirft ValueError, wenn der Ausdruck ungültig ist."""
    fields = expr.split()
    if len(fields) == 5:
        fields[4] = _weekdays(fields[4])
    return CronTrigger.from_crontab(" ".join(fields), timezone="Europe/Berlin")
