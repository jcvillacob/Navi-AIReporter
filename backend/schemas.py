from enum import Enum
from typing import Any, Optional

from pydantic import BaseModel, Field, field_validator, model_validator
from datetime_utils import normalize_reported_at


class SystemCategory(str, Enum):
    ENGINE = "Engine"
    TYRES = "Tyres"
    LIGHTS = "Lights"
    BRAKES = "Brakes"
    TRANSMISSION = "Transmission"
    SUSPENSION = "Suspension"
    ELECTRICAL = "Electrical"
    OTHER = "Other"


class MaintenanceReport(BaseModel):
    plate: str = Field(..., min_length=4, max_length=16, description="Vehicle plate or license")
    issue_description: str = Field(..., min_length=5, max_length=1000)
    severity_level: int = Field(..., ge=1, le=5)
    system_category: SystemCategory
    missing_info: Optional[str] = Field(None, max_length=200)

    @field_validator("plate")
    @classmethod
    def normalize_plate(cls, value: str) -> str:
        return value.strip().upper().replace(" ", "")


class ReportCreate(BaseModel):
    raw_text: str = Field(..., min_length=3, max_length=2000)


class ReportResult(BaseModel):
    status: str
    report: MaintenanceReport
    recovery_used: bool = False


class CloudfleetIssueDraft(BaseModel):
    vehicleCode: Optional[str] = Field(None, max_length=20)
    reportedAt: Optional[str] = None
    reportedById: Optional[int] = Field(None, ge=1)
    priority: Optional[str] = None
    odometer: Optional[float] = Field(None, ge=0)
    responsibleId: Optional[int] = Field(None, ge=1)
    associatedLaborId: Optional[int] = Field(None, ge=1)
    comment: Optional[str] = Field(None, max_length=1000)
    sendMail: Optional[bool] = None

    @field_validator("vehicleCode")
    @classmethod
    def normalize_vehicle_code(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return value
        normalized = value.strip().upper().replace(" ", "")
        return normalized or None

    @field_validator("reportedAt")
    @classmethod
    def validate_reported_at_iso8601(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return value
        raw = value.strip()
        if not raw:
            return None
        normalized = normalize_reported_at(raw)
        if normalized is None:
            raise ValueError("reportedAt must be a valid datetime")
        return normalized

    @field_validator("priority")
    @classmethod
    def normalize_priority(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return value
        normalized = value.strip().lower()
        mapping = {"alta": "high", "media": "medium", "baja": "low"}
        normalized = mapping.get(normalized, normalized)
        if normalized not in {"low", "medium", "high"}:
            raise ValueError("priority must be low, medium or high")
        return normalized

    @field_validator("comment")
    @classmethod
    def normalize_comment(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return value
        normalized = value.strip()
        return normalized or None


class CloudfleetIssuePayload(CloudfleetIssueDraft):
    vehicleCode: str = Field(..., max_length=20)
    reportedAt: str
    reportedById: int = Field(..., ge=1)
    priority: str

    @model_validator(mode="after")
    def ensure_comment_or_labor(self) -> "CloudfleetIssuePayload":
        if not self.associatedLaborId and not self.comment:
            raise ValueError("Either associatedLaborId or comment must be provided")
        return self


class IssueChatRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=2000)
    session_id: Optional[str] = Field(None, min_length=8, max_length=128)


class IssueChatResponse(BaseModel):
    session_id: str
    stage: str
    assistant_message: str
    draft: CloudfleetIssueDraft
    missing_fields: list[str] = Field(default_factory=list)
    requires_approval: bool = False
    simulated_response: Optional[dict[str, Any]] = None
