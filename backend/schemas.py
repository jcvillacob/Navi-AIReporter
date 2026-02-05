from enum import Enum
from typing import Optional

from pydantic import BaseModel, Field, field_validator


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
