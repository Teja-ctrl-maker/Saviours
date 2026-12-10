"""Validated intake payloads and receipts."""

import binascii
from base64 import b64decode, b64encode
from datetime import date
from decimal import Decimal
from io import BytesIO
from typing import Annotated, Literal
from uuid import UUID

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_serializer,
    field_validator,
    model_validator,
)
from pypdf import PdfReader
from pypdf.errors import PyPdfError

NonBlank = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
Units = Annotated[int, Field(ge=0, strict=True)]
Quantity = Annotated[int, Field(gt=0, strict=True)]
Money = Annotated[Decimal, Field(ge=0, max_digits=18, decimal_places=2)]
Currency = Annotated[str, StringConstraints(pattern=r"^[A-Z]{3}$")]
MAX_PDF_BYTES = 5 * 1024 * 1024
MAX_BASE64_LENGTH = 4 * ((MAX_PDF_BYTES + 2) // 3)


class IntakeModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class TextNotice(IntakeModel):
    notice_id: NonBlank
    format: Literal["text"]
    text: Annotated[str, Field(min_length=1, max_length=250_000)]

    @field_validator("text")
    @classmethod
    def validate_text(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("notice text must contain a non-whitespace character")
        return value


class PdfNotice(IntakeModel):
    notice_id: NonBlank
    format: Literal["pdf"]
    pdf_base64: Annotated[str, Field(min_length=1, max_length=MAX_BASE64_LENGTH)]

    @field_validator("pdf_base64")
    @classmethod
    def validate_pdf(cls, value: str) -> str:
        try:
            content = b64decode(value, validate=True)
        except (ValueError, binascii.Error) as error:
            raise ValueError("pdf_base64 must be a valid base64 string") from error
        if len(content) > MAX_PDF_BYTES:
            raise ValueError("PDF exceeds the 5 MiB size limit")
        if not content.startswith(b"%PDF-"):
            raise ValueError("uploaded content must be a PDF")
        try:
            reader = PdfReader(BytesIO(content), strict=True)
            if reader.is_encrypted:
                raise ValueError("encrypted PDFs are unsupported")
            if not reader.pages:
                raise ValueError("PDF must contain at least one page")
        except (PyPdfError, RecursionError) as error:
            raise ValueError("PDF structure could not be read") from error
        return b64encode(content).decode("ascii")


Notice = Annotated[TextNotice | PdfNotice, Field(discriminator="format")]


class PurchaseOrder(IntakeModel):
    po_id: NonBlank
    status: NonBlank
    item_id: NonBlank
    item_description: NonBlank
    quantity: Quantity
    order_value: Money
    currency: Currency
    site: NonBlank
    route: NonBlank
    destination_id: NonBlank
    msa_id: NonBlank
    msa_version: NonBlank
    accepted_on: date
    promised_arrival: date
    backup_deadline: date

    @field_serializer("order_value", when_used="json")
    def serialize_order_value(self, value: Decimal) -> str:
        return f"{value:.2f}"


class WarehouseStock(IntakeModel):
    item_id: NonBlank
    destination_id: NonBlank
    units: Units


class VendorOffer(IntakeModel):
    vendor_id: NonBlank
    item_id: NonBlank
    destination_id: NonBlank
    available_units: Units
    arrival_date: date
    unit_price: Money
    fixed_freight: Money
    currency: Currency

    @field_serializer("unit_price", "fixed_freight", when_used="json")
    def serialize_cost(self, value: Decimal) -> str:
        return f"{value:.2f}"


class ErpSnapshot(IntakeModel):
    as_of_utc: AwareDatetime
    warehouse_stock: list[WarehouseStock]
    vendor_offers: list[VendorOffer]


class IngestRequest(IntakeModel):
    notices: Annotated[list[Notice], Field(min_length=1)]
    purchase_orders: list[PurchaseOrder]
    erp_snapshot: ErpSnapshot

    @model_validator(mode="after")
    def validate_unique_ids(self) -> "IngestRequest":
        if len({notice.notice_id for notice in self.notices}) != len(self.notices):
            raise ValueError("notice_id values must be unique within an incident")
        if len({order.po_id for order in self.purchase_orders}) != len(self.purchase_orders):
            raise ValueError("po_id values must be unique within an incident")
        return self


class IngestReceipt(BaseModel):
    incident_id: UUID
    status: Literal["ACCEPTED"] = "ACCEPTED"
