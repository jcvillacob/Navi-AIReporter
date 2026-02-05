import os
from typing import Optional

from fastapi import Depends, FastAPI, File, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from database import Base, engine, get_session
from models import ReportLog, ReportStatus
from schemas import MaintenanceReport, ReportCreate, ReportResult
from services import ai_engine
from services.fleet_api import CloudfleetError, send_report

app = FastAPI(title="Navitrans AI-Agentic Reporter")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"]
)


@app.on_event("startup")
async def startup() -> None:
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)


@app.get("/health")
async def health() -> dict:
    return {"status": "ok"}


def _mock_plate_exists(plate: str) -> bool:
    allowed = os.getenv("MOCK_VALID_PLATES", "").strip()
    if not allowed:
        return True
    allowed_set = {item.strip().upper() for item in allowed.split(",") if item.strip()}
    return plate.upper() in allowed_set


def _validate_report(data: dict) -> MaintenanceReport:
    report = MaintenanceReport.model_validate(data)
    if not _mock_plate_exists(report.plate):
        raise ValueError(f"Plate {report.plate} not found in system")
    return report


async def _send_to_cloudfleet(report: MaintenanceReport) -> None:
    await send_report(report.model_dump())


@app.post("/reports", response_model=ReportResult)
async def create_report(
    payload: ReportCreate,
    session: AsyncSession = Depends(get_session)
) -> ReportResult:
    raw_text = payload.raw_text
    json_l1 = None
    json_l2 = None
    status = ReportStatus.PENDING
    error_log: Optional[str] = None
    recovery_used = False
    vehicle_id: Optional[str] = None
    validated_report: Optional[MaintenanceReport] = None

    try:
        json_l1 = ai_engine.extract_report_l1(raw_text)
        validated_report = _validate_report(json_l1)
        vehicle_id = validated_report.plate
        await _send_to_cloudfleet(validated_report)
        status = ReportStatus.SUCCESS
    except (ValidationError, ValueError, CloudfleetError, RuntimeError) as exc:
        error_log = str(exc)
        try:
            json_l2 = ai_engine.recover_report_l2(raw_text, error_log, json_l1 or {})
            validated_report = _validate_report(json_l2)
            vehicle_id = validated_report.plate
            await _send_to_cloudfleet(validated_report)
            status = ReportStatus.RECOVERED
            recovery_used = True
        except (ValidationError, ValueError, CloudfleetError, RuntimeError) as exc2:
            status = ReportStatus.FAILED
            error_log = f"{error_log} | L2: {exc2}"
            raise HTTPException(status_code=400, detail={"message": "Report failed", "error": error_log})
    finally:
        log = ReportLog(
            raw_text=raw_text,
            vehicle_id=vehicle_id,
            json_l1=json_l1,
            status=status,
            error_log=error_log,
            json_l2=json_l2,
        )
        session.add(log)
        await session.commit()

    return ReportResult(status=status.value, report=validated_report, recovery_used=recovery_used)


@app.post("/reports/audio", response_model=ReportResult)
async def create_report_from_audio(
    audio: UploadFile = File(...),
    session: AsyncSession = Depends(get_session),
) -> ReportResult:
    audio_bytes = await audio.read()
    mime_type = audio.content_type or "audio/webm"
    raw_text = f"[audio:{audio.filename or 'recording'}]"
    json_l1 = None
    json_l2 = None
    status = ReportStatus.PENDING
    error_log: Optional[str] = None
    recovery_used = False
    vehicle_id: Optional[str] = None
    validated_report: Optional[MaintenanceReport] = None

    try:
        json_l1 = ai_engine.extract_report_from_audio(audio_bytes, mime_type)
        validated_report = _validate_report(json_l1)
        vehicle_id = validated_report.plate
        await _send_to_cloudfleet(validated_report)
        status = ReportStatus.SUCCESS
    except (ValidationError, ValueError, CloudfleetError, RuntimeError) as exc:
        error_log = str(exc)
        try:
            json_l2 = ai_engine.recover_report_l2(raw_text, error_log, json_l1 or {})
            validated_report = _validate_report(json_l2)
            vehicle_id = validated_report.plate
            await _send_to_cloudfleet(validated_report)
            status = ReportStatus.RECOVERED
            recovery_used = True
        except (ValidationError, ValueError, CloudfleetError, RuntimeError) as exc2:
            status = ReportStatus.FAILED
            error_log = f"{error_log} | L2: {exc2}"
            raise HTTPException(status_code=400, detail={"message": "Report failed", "error": error_log})
    finally:
        log = ReportLog(
            raw_text=raw_text,
            vehicle_id=vehicle_id,
            json_l1=json_l1,
            status=status,
            error_log=error_log,
            json_l2=json_l2,
        )
        session.add(log)
        await session.commit()

    return ReportResult(status=status.value, report=validated_report, recovery_used=recovery_used)


@app.get("/reports")
async def list_reports(session: AsyncSession = Depends(get_session)) -> list[dict]:
    result = await session.execute(select(ReportLog).order_by(ReportLog.created_at.desc()).limit(50))
    logs = result.scalars().all()
    return [
        {
            "id": str(log.id),
            "raw_text": log.raw_text,
            "vehicle_id": log.vehicle_id,
            "status": log.status.value,
            "error_log": log.error_log,
            "created_at": log.created_at.isoformat(),
        }
        for log in logs
    ]
