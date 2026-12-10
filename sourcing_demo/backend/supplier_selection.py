"""Optimize landed cost across up to two eligible suppliers."""

from itertools import combinations


def cheapest_plan(eligible, demand):
    best = None
    for supplier_count in (1, 2):
        for group in combinations(eligible, supplier_count):
            a = group[0]
            if supplier_count == 1:
                if a["confirmed_units"] < demand:
                    continue
                quantities = (demand,)
            else:
                b = group[1]
                if a["supplier_id"] == b["supplier_id"]:
                    continue
                low = max(1, demand - b["confirmed_units"])
                high = min(a["confirmed_units"], demand - 1)
                if low > high:
                    continue
                # With fixed shipment charges, the minimum for a pair is at one end of this interval.
                units_a = high if a["unit_price_paise"] < b["unit_price_paise"] else low
                quantities = (units_a, demand - units_a)
            cost = sum(q["unit_price_paise"] * n + q["fixed_freight_paise"] for q, n in zip(group, quantities))
            arrival = max(q["promised_arrival"] for q in group)
            quote_key = tuple((q["supplier_id"], q["quote_id"]) for q in group)
            rank = (cost, arrival, supplier_count, quote_key, quantities)
            if best is None or rank < best[0]:
                best = (rank, group, quantities)
    return best
