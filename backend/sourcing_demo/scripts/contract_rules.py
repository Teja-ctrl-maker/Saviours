"""Offline synthetic terms. All amounts in INR paise, dates in IST calendar days."""

from decimal import Decimal, ROUND_HALF_UP
from datetime import date, timedelta
from hashlib import sha256

END = "2027-06-30"
METHODS = (
    "fixed_daily",
    "percentage_daily",
    "weekly",
    "progressive",
    "per_unit",
    "one_time",
)
EXTRAS = ("quality", "sla", "procurement", "freight", "warranty", "minimum_volume")


def draw(key, n):
    return int(sha256(key.encode()).hexdigest()[:12], 16) % n


def day(d, n):
    return (date.fromisoformat(d) + timedelta(days=n)).isoformat()


def diff(a, b):
    return (date.fromisoformat(a) - date.fromisoformat(b)).days


def money(x):
    return int(Decimal(x).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def charge(method, rate, days=0, units=0, value=0, documented=None):
    """Unrounded value. Missing proof stays unknown."""
    if min(rate, days, units, value) < 0:
        raise ValueError("negative basis")
    if method == "fixed_daily":
        return rate * days
    if method == "percentage_daily":
        return Decimal(value) * rate * days / 10000
    if method == "weekly":
        return Decimal(value) * rate * ((days + 6) // 7) / 10000
    if method == "progressive":
        return rate * (min(days, 2) + 3 * max(0, days - 2))
    if method == "per_unit":
        return rate * units * int(days > 0)
    if method == "one_time":
        return rate * int(days > 0)
    if method in ("quality", "minimum_volume"):
        return rate * units
    if method == "sla":
        return Decimal(value) * rate / 10000
    if method in ("procurement", "freight", "warranty"):
        if documented is None:
            return None
        if documented < 0:
            raise ValueError("negative expenses")
        return min(documented, value)
    raise ValueError(method)


def resolve(due, amend, as_of, valid_on):
    if (
        not amend
        or amend["status"] != "APPROVED"
        or amend["known"] > as_of
        or amend["effective"] > valid_on
    ):
        return due, False
    if amend["old_value"] != due or not amend["approver"]:
        raise ValueError("conflicting approval")
    return amend["new_value"], amend["kind"] == "WAIVER"


def overlap(onset, duration, placed, due):
    return max(0, diff(min(day(onset, duration), day(due, 1)), max(placed, onset)))


def decide(cause, issuer, onset, notice, window, days, late, mitigation):
    if days == 0 or cause != "GRID_OUTAGE":
        return "DENIED", 0
    if None in (issuer, notice, days, mitigation):
        return "MISSING", None
    if issuer != "UTILITY" or not 0 <= diff(notice, onset) <= window or not mitigation:
        return "DENIED", 0
    return ("PARTIAL" if days < late else "APPROVED"), min(days, late)


def damages(v, qty, price, due, parts, excused, partial):
    """Charge delivered tranches separately for variable bases, once for fixed amounts."""
    threshold = day(due, v["grace"] + excused)
    last = parts[-1][0]
    days = max(0, diff(last, threshold))
    method = v["method"]
    if partial and method in ("percentage_daily", "weekly", "per_unit"):
        raw = sum(
            charge(method, v["rate"], max(0, diff(d, threshold)), n, n * price)
            for d, n in parts
        )
    else:
        raw = charge(method, v["rate"], days, qty, qty * price)
    limit = Decimal(qty * price) * v["cap_bp"] / 10000
    return days, money(raw), money(limit), money(min(raw, limit))


def gate(action, side, partial):
    if action == "PARTIAL" and partial:
        return "CONDITIONAL", "Operations", "Minimum first tranche under 2.1"
    if action == "PARTIAL":
        return "PROHIBITED", "Counterparty", "Signed amendment required"
    return {
        "BACKUP": (
            "REVIEW",
            "Procurement",
            "Valid site, certificate, capacity and price",
        ),
        "TRANSFER": ("REVIEW", "Plant planner", "Stock floor and destination approval"),
        "FACTORY": ("REVIEW", "Quality", "Active transfer qualification"),
        "SUBSTITUTE": (
            "REVIEW",
            "Customer" if side == "SALE" else "Quality",
            "Approved BOM revision and testing",
        ),
        "EXPEDITE": ("REVIEW", "Finance", "Documented incremental cost"),
        "RESCHEDULE": ("REVIEW", "Counterparty", "Signed change to deadline"),
    }[action]


def order_terms(db, ref, as_of):
    """Return only order-relevant clauses visible at the requested decision date."""
    date.fromisoformat(as_of)
    if as_of > END:
        raise ValueError("Outside the simulation")
    rows = db.execute(
        """select o.doc,o.due from main.orders o join versions v using(doc)
        where ref=? and placed<=? and known<=placed and placed between valid_from and valid_to""",
        (ref, as_of),
    ).fetchall()
    if len(rows) != 1:
        raise LookupError("Unknown or conflicting contract")
    doc, due = rows[0]
    change = db.execute(
        "select * from amendments where ref=? and known<=?", (ref, as_of)
    ).fetchone()
    deadline, waiver = resolve(due, change, as_of, as_of)
    clauses = db.execute(
        """select section,title,body,page,path from citations
        where ref=? and visible_from<=? order by page,section""",
        (ref, as_of),
    )
    return dict(
        doc=doc,
        deadline=deadline,
        waiver=waiver,
        clauses=[dict(row) for row in clauses],
    )
