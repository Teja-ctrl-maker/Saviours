"""Analyze staged notice, purchase order, contract and ERP files."""

import json

from .mitigation import evaluate_incident, parse_notice, parse_pdf_notice, resolve_incident


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def read_notice(path, expected_id):
    if path.suffix == ".pdf":
        with path.open("rb") as pdf:
            return parse_pdf_notice(pdf, expected_id, path.name)
    return parse_notice(path.read_text(encoding="utf-8"), expected_id, path.name)


def run_case(request_path, contracts_dir):
    request = load(request_path)
    notices = [
        read_notice(request_path.parent / notice["path"], notice["notice_id"])
        for notice in request["notices"]
    ]
    erp = load(request_path.parent / request["erp_snapshot"])
    incident = resolve_incident(notices, request["purchase_orders"], erp, contracts_dir)
    report = evaluate_incident(incident, incident.arrival, incident.sourcing)
    return {"case_id": request_path.parent.name, **report}
