"""Stage validated request files for the existing deterministic analysis workflow."""

from __future__ import annotations

from base64 import b64decode
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from time import perf_counter

from backend import PROJECT_ROOT

from .notice_analysis import run_case

from .erp_reference import ReferenceCase
from .intake_models import IngestRequest, PdfNotice

CONTRACTS = PROJECT_ROOT / "data" / "what_if" / "contracts"
STAGING = PROJECT_ROOT / "sourcing_demo/outputs/api/staging"


class WorkflowProcessor:
    def __init__(self, contracts: Path = CONTRACTS, staging: Path = STAGING):
        self.contracts = contracts.resolve()
        self.staging = staging.resolve()

    def process(self, request: IngestRequest, reference: ReferenceCase) -> dict:
        if re.fullmatch(r"[A-Za-z0-9_-]{1,100}", reference.case_id) is None:
            raise ValueError("The ERP case ID is unsuitable for local staging.")
        start = perf_counter()
        self.staging.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=self.staging) as directory:
            # The case ID originates in the trusted, built reference and is only a display identifier.
            base = Path(directory) / reference.case_id
            base.mkdir()
            notices = []
            for index, notice in enumerate(request.notices, start=1):
                is_pdf = isinstance(notice, PdfNotice)
                suffix = "pdf" if is_pdf else "txt"
                filename = f"notice_{index}.{suffix}"
                content = b64decode(notice.pdf_base64) if is_pdf else notice.text.encode("utf-8")
                (base / filename).write_bytes(content)
                notices.append({"notice_id": notice.notice_id, "path": filename})
            (base / "erp.json").write_text(json.dumps(reference.erp_snapshot), encoding="utf-8")
            request_path = base / "request.json"
            request_path.write_text(json.dumps({
                "notices": notices, "purchase_orders": reference.purchase_orders, "erp_snapshot": "erp.json",
            }), encoding="utf-8")
            report = run_case(request_path, self.contracts)
        evaluated_gate = report.pop("approval")
        report["confidence_score"] = evaluated_gate["confidence_score"]
        report["metrics"] = {
            "latency_ms": round((perf_counter() - start) * 1000, 3),
            "total_tokens": 0,
            "estimated_cost_usd": "0.00",
        }
        return report
