from pydantic import BaseModel, Field
from typing import Literal
from uuid import UUID
class Source(BaseModel):
    text:str
    source_name:str="additional.txt"
    source_type:Literal["OFFICIAL","ERP","SUPPLIER","UNVERIFIED"]="UNVERIFIED"
    source_date:str|None=None
    supplier_id:str|None=None
    product_id:str|None=None
    delay_days:int|None=None
class IncidentIn(BaseModel):
    notice_text:str=Field(min_length=5)
    source_name:str="incoming_notice.txt"
    source_type:Literal["OFFICIAL","ERP","SUPPLIER","UNVERIFIED"]="UNVERIFIED"
    source_date:str|None=None
    supplier_id:str|None=None
    product_id:str|None=None
    delay_days:int|None=None
    required_delivery_days:int=30
    additional_sources:list[Source]=[]
class ApprovalIn(BaseModel):
    comment:str="Approved by reviewer"
    backup_plan_id: str | None = Field(default=None, pattern=r"^(?:[0-9a-f]{64}|keep-original)$")


class IncidentLookup(BaseModel):
    incident_ids: list[UUID] = Field(min_length=1, max_length=100)
