"""HTTP response models for the persisted incident workflow."""

from datetime import datetime
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class ApprovalRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: Annotated[int, Field(strict=True, gt=0)]


class ApprovalReceipt(BaseModel):
    revision: int
    approved_by: str
    approved_at_utc: datetime


class FinancialBreakdown(BaseModel):
    currency: Literal["INR"]
    base_penalty: Decimal
    backup_cost: Decimal | None
    total_exposure: Decimal
    exposure_is_lower_bound: bool


class ClauseCitation(BaseModel):
    doc_name: str
    section: str
    page: int
    quote: str


class ReportMetrics(BaseModel):
    latency_ms: float
    total_tokens: int
    estimated_cost_usd: Decimal


class MitigationReport(BaseModel):
    model_config = ConfigDict(extra="allow")
    case_id: str
    confidence_score: Decimal
    affected_pos: list[str]
    financial_breakdown: FinancialBreakdown
    recommended_plan: dict
    citations: list[ClauseCitation]
    conflict_alerts: list[dict]
    metrics: ReportMetrics


class IncidentResponse(BaseModel):
    incident_id: UUID
    status: Literal["PROCESSING", "PAUSED_HITL_REQUIRED", "COMPLETED", "FAILED"]
    revision: int | None
    report: MitigationReport | None
    approval_reasons: list[str]
    approval: ApprovalReceipt | None
    error_code: str | None
