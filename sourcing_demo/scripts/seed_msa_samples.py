"""Run the three fictional contract cases and queue their reusable reply previews."""

from argparse import ArgumentParser
import json
import os

import httpx

from ..linked_erp import DATA


def seed(client, handoff_key: str) -> list[dict]:
    with (DATA / "sample_replies.json").open(encoding="utf-8") as source:
        cases = json.load(source)
    results = []
    for case in cases:
        po, day = case["po"], case["day"]
        data = {
            "po_id": po, "source_name": f"DEMO-RECEIPT-{po}", "source_type": "ERP", "as_of_ist": day,
            "notice_text": f"Synthetic receipt for {po}. The full order arrived on {day}. No force majeure claim was made.",
            "arrival_day": day, "arrival_kind": "REPORTED_RECEIPT", "complete_quantity_confirmed": True,
            "outstanding_units": 0, "no_relief_claim_confirmed": True,
        }
        response = client.post("/api/v1/incidents/ingest-linked", json=data,
                               headers={"Idempotency-Key": f"bundled-msa-v1-{po}"})
        response.raise_for_status()
        report = response.json()
        penalty = report["financial_breakdown"]["per_po_penalties"][0]
        if (penalty["agreement_id"] != case["contract"] or penalty["penalty_inr"] != case["amount"]
                or report["recommended_plan"]["status"] != "NOT_NEEDED"):
            raise RuntimeError(f"The saved MSA calculation no longer matches the sample reply for {po}.")
        incident_id = report["incident_id"]
        response = client.post(f"/api/v1/approval-email/chat/{incident_id}/prepare-sample",
                               headers={"X-Handoff-Key": handoff_key}, json=case["draft"])
        response.raise_for_status()
        results.append({"po_id": po, "incident_id": incident_id, "status": response.json()["status"]})
    return results


def main() -> None:
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:8000")
    args = parser.parse_args()
    handoff_key = os.environ.get("SUPPLYGUARD_CHAT_HANDOFF_API_KEY")
    if not handoff_key:
        parser.error("Set SUPPLYGUARD_CHAT_HANDOFF_API_KEY to match the local service.")
    with httpx.Client(base_url=args.url, timeout=20) as client:
        print(json.dumps(seed(client, handoff_key), indent=2))


if __name__ == "__main__":
    main()
