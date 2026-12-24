"""Fixed-charge, pack-constrained emergency sourcing. All costs are INR paise."""

from itertools import product
from math import ceil, prod
from random import Random


def shortfall(offers, allocation, needs):
    return max(
        [0]
        + [
            n - sum(x for o, x in zip(offers, allocation) if o["usable"] <= day)
            for day, n in needs
        ]
    )


def score(offers, allocation, needs):
    return shortfall(offers, allocation, needs), sum(
        x * o["price"] + o["freight"] for o, x in zip(offers, allocation) if x
    )


def greedy(offers, needs, fast=False):
    result = [0] * len(offers)
    for day, demand in needs:
        left = demand - sum(x for o, x in zip(offers, result) if o["usable"] <= day)
        while left > 0:
            choices = []
            for i, o in enumerate(offers):
                if o["usable"] > day:
                    continue
                n = (
                    min(
                        o["qty"],
                        ceil(max(result[i] + left, o["moq"]) / o["pack"]) * o["pack"],
                    )
                    - result[i]
                )
                if n <= 0:
                    continue
                avg = (n * o["price"] + (not result[i]) * o["freight"]) / min(n, left)
                choices.append((o["usable"] if fast else "", avg, i, n))
            if not choices:
                break
            _, _, i, n = min(choices)
            result[i] += n
            left -= n
    return result


def brute(offers, needs, limit=20000):
    ranges = [
        range(ceil(o["moq"] / o["pack"]) * o["pack"], o["qty"] + 1, o["pack"])
        for o in offers
    ]
    if prod(len(r) + 1 for r in ranges) > limit:
        return None
    best = tuple(o["qty"] for o in offers)
    return min(
        (
            score(offers, x, needs)
            for x in product(*[[0, *r] for r in ranges])
            if all(
                shortfall(offers, x, [d]) == shortfall(offers, best, [d]) for d in needs
            )
        )
    )


def solve(offers, needs, risk=False):
    """Best attainable coverage at every deadline, then minimum cost for the peak gap."""
    if not offers:
        return [], 0
    import numpy as np
    from scipy.optimize import Bounds, LinearConstraint, milp

    size = len(offers)
    minimum = shortfall(offers, [o["qty"] for o in offers], needs)
    rows = []
    bounds = []
    obj = []
    upper = []
    for i, o in enumerate(offers):
        maxpacks = o["qty"] // o["pack"]
        minpacks = ceil(o["moq"] / o["pack"])
        if maxpacks < minpacks:
            raise ValueError("Empty offer")
        for sign, lim in ((1, maxpacks), (-1, minpacks)):
            row = [0] * (2 * size)
            row[2 * i] = sign
            row[2 * i + 1] = -sign * lim
            rows.append(row)
            bounds.append(0)
        factor = 1 + (1 - o["reliability"]) * 2 if risk else 1
        obj.extend([o["price"] * o["pack"] * factor, o["freight"]])
        upper.extend([maxpacks, 1])
    for day, n in needs:
        rows.append(
            [x for o in offers for x in (-o["pack"] if o["usable"] <= day else 0, 0)]
        )
        bounds.append(-min(n, sum(o["qty"] for o in offers if o["usable"] <= day)))
    result = milp(
        np.array(obj, dtype=float),
        integrality=np.ones(2 * size),
        bounds=Bounds(0, upper),
        constraints=LinearConstraint(rows, -np.inf, bounds),
        options={"mip_rel_gap": 0.0},
    )
    if not result.success:
        raise RuntimeError(result.message)
    allocation = [int(round(x)) * o["pack"] for x, o in zip(result.x[::2], offers)]
    if shortfall(offers, allocation, needs) != minimum:
        raise ValueError("Unverified coverage")
    return allocation, float(result.mip_gap)


def simulate(offers, allocation, needs, seed, runs=100):
    """Same random draws per candidate across strategies. Correlated zone shocks."""
    rng = Random(seed)
    from datetime import date, timedelta

    for trial in range(runs):
        delays = []
        effective = []
        cost = accepted = 0
        zones = {z: rng.random() < 0.04 for z in sorted({o["zone"] for o in offers})}
        shared = False
        for o, n in zip(offers, allocation):
            fail = rng.random() < 0.02
            late = rng.random() > o["reliability"]
            days = (rng.randint(1, 5) if late else 0) + 3 * int(zones[o["zone"]])
            reject = rng.random() < min(0.5, o["reject_bp"] / 1000)
            good = 0 if fail else max(0, n - (ceil(n * 0.1) if reject else 0))
            if n:
                shared |= zones[o["zone"]]
                cost += n * o["price"] + o["freight"]
                delays.append(days)
            accepted += good
            effective.append(
                (str(date.fromisoformat(o["usable"]) + timedelta(days=days)), good)
            )
        gap = max(
            [0] + [n - sum(q for d, q in effective if d <= day) for day, n in needs]
        )
        yield trial, accepted, gap, max(delays, default=0), cost, int(shared)
