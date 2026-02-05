import enum
import uuid

from sqlalchemy import Column, DateTime, Enum, String, Text, func
from sqlalchemy.dialects.postgresql import JSONB, UUID

from database import Base


class ReportStatus(str, enum.Enum):
    PENDING = "PENDING"
    SUCCESS = "SUCCESS"
    FAILED = "FAILED"
    RECOVERED = "RECOVERED"


class ReportLog(Base):
    __tablename__ = "report_logs"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    raw_text = Column(Text, nullable=False)
    vehicle_id = Column(String(32), nullable=True)
    json_l1 = Column(JSONB, nullable=True)
    status = Column(Enum(ReportStatus, name="report_status"), nullable=False, default=ReportStatus.PENDING)
    error_log = Column(Text, nullable=True)
    json_l2 = Column(JSONB, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
