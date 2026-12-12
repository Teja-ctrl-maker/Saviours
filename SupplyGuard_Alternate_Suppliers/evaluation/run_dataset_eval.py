import csv
import json
import sys
from pathlib import Path
from collections import defaultdict, Counter

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data" / "alternate_suppliers"
sys.path.insert(0, str(ROOT.parent))

from backend.sourcing_demo.scripts.select_alternate_supplier import read_jsonl, select_plan

def allocation_key(rows):
    return sorted(
        (r["quote_id"], r["supplier_id"], r["units"])
        for r in rows
    )

def validate_scenario_ids(scenarios, expected):
    scenario_ids = [row["scenario_id"] for row in scenarios]
    expected_ids = [row["scenario_id"] for row in expected]
    if not scenario_ids:
        raise ValueError("The evaluation requires at least one scenario.")
    for label, ids in (("scenario", scenario_ids), ("expected plan", expected_ids)):
        duplicates = sorted(key for key, count in Counter(ids).items() if count > 1)
        if duplicates:
            raise ValueError(f"Duplicate {label} IDs: {', '.join(duplicates[:5])}")
    missing = sorted(set(scenario_ids) - set(expected_ids))
    extra = sorted(set(expected_ids) - set(scenario_ids))
    if missing or extra:
        raise ValueError(f"Scenario IDs and expected plan IDs differ. Missing: {missing[:5]}. Extra: {extra[:5]}.")


def main():
    scenarios = read_jsonl(DATA / "scenarios.jsonl")
    offers = read_jsonl(DATA / "offers.jsonl")
    expected = read_jsonl(DATA / "expected_plans.jsonl")
    validate_scenario_ids(scenarios, expected)

    offers_by_scenario = defaultdict(list)
    for offer in offers:
        offers_by_scenario[offer["scenario_id"]].append(offer)

    expected_by_scenario = {
        row["scenario_id"]: row for row in expected
    }

    results = []
    status_counts = Counter()
    exact_pass = 0
    failures = []

    for scenario in scenarios:
        sid = scenario["scenario_id"]
        actual = select_plan(
            scenario,
            offers_by_scenario.get(sid, [])
        )
        target = expected_by_scenario[sid]

        checks = {
            "status": actual["plan_status"] == target["plan_status"],
            "allocations": allocation_key(actual["allocations"]) ==
                           allocation_key(target["allocations"]),
            "landed_cost": actual["landed_cost_paise"] ==
                           target["landed_cost_paise"],
            "arrival": actual["full_arrival_date"] ==
                       target["full_arrival_date"],
            "unfilled_units": actual["unfilled_units"] ==
                              target["unfilled_units"],
        }

        passed = all(checks.values())
        exact_pass += int(passed)
        status_counts[actual["plan_status"]] += 1

        row = {
            "scenario_id": sid,
            "po_id": scenario["po_id"],
            "actual_status": actual["plan_status"],
            "expected_status": target["plan_status"],
            "actual_cost_paise": actual["landed_cost_paise"],
            "expected_cost_paise": target["landed_cost_paise"],
            "actual_unfilled_units": actual["unfilled_units"],
            "expected_unfilled_units": target["unfilled_units"],
            "exact_match": passed,
            "failed_checks": ",".join(name for name, ok in checks.items() if not ok),
            "actual_plan_json": json.dumps({
                field: actual[field] for field in (
                    "plan_status", "landed_cost_paise", "full_arrival_date", "unfilled_units",
                    "maximum_on_time_units_up_to_two_suppliers", "allocations",
                )
            }, ensure_ascii=False, separators=(",", ":")),
        }
        results.append(row)

        if not passed:
            failures.append(row)

    total = len(scenarios)

    output = ROOT / "evaluation_results"
    output.mkdir(exist_ok=True)

    with (output / "all_results.csv").open(
        "w", newline="", encoding="utf-8-sig"
    ) as f:
        writer = csv.DictWriter(f, fieldnames=results[0].keys())
        writer.writeheader()
        writer.writerows(results)

    with (output / "failed_cases.csv").open(
        "w", newline="", encoding="utf-8-sig"
    ) as f:
        writer = csv.DictWriter(f, fieldnames=results[0].keys())
        writer.writeheader()
        writer.writerows(failures)

    summary = {
        "total_scenarios": total,
        "exact_matches": exact_pass,
        "failed_scenarios": len(failures),
        "accuracy_percent": round(exact_pass / total * 100, 2),
        "actual_outcome_counts": dict(status_counts),
        "comparison_fields": [
            "plan_status",
            "supplier allocations",
            "landed cost",
            "full arrival date",
            "unfilled units"
        ]
    }

    with (output / "summary.json").open(
        "w", encoding="utf-8"
    ) as f:
        json.dump(summary, f, indent=2)

    print("\n========== SUPPLYGUARD DATASET EVALUATION ==========")
    print(f"Total scenarios : {total}")
    print(f"Exact matches   : {exact_pass}")
    print(f"Failed cases    : {len(failures)}")
    print(f"Accuracy        : {summary['accuracy_percent']}%")
    print("\nOutcome counts:")
    for name, count in sorted(status_counts.items()):
        print(f"  {name}: {count}")

    print("\nReports saved in:", output)
    print("  summary.json")
    print("  all_results.csv")
    print("  failed_cases.csv")

if __name__ == "__main__":
    main()
