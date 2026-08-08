from __future__ import annotations

import logging
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from src.ai_client import (
    AIAuthenticationError,
    AIClient,
    AIClientError,
    AIInvalidResponseError,
    AITimeoutError,
)
from src.config import settings
from src.database import get_db, init_db
from src.integration_client import (
    IntegrationAuthenticationError,
    IntegrationClient,
    IntegrationClientError,
    IntegrationTimeoutError,
    MeetingNotFoundError,
)
from src.models import MeetingRecord, MeetingResultResponse, ProcessRequest


logging.basicConfig(
    level=getattr(logging, settings.log_level.upper(), logging.INFO),
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)
logger = logging.getLogger("meeting-assistant")


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    yield


app = FastAPI(
    title="Trợ lý xử lý biên bản cuộc họp",
    version="1.0.0",
    lifespan=lifespan,
)
templates = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))


def get_ai_client() -> AIClient:
    return AIClient()


def get_integration_client() -> IntegrationClient:
    return IntegrationClient()


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/", response_class=HTMLResponse)
def index(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(
        request=request,
        name="index.html",
        context={},
    )


@app.post("/api/process", response_model=MeetingResultResponse)
def process_meeting(
    request: ProcessRequest,
    database: Session = Depends(get_db),
    ai_client: AIClient = Depends(get_ai_client),
    integration_client: IntegrationClient = Depends(get_integration_client),
) -> MeetingResultResponse:
    started_at = time.perf_counter()
    record, already_finished = _begin_processing(database, request.source_id)
    if already_finished:
        return MeetingResultResponse.model_validate(record)

    try:
        meeting = integration_client.fetch_meeting(request.source_id)
        transcript = meeting["transcript"].strip()
        analysis = ai_client.analyze_transcript(transcript)

        synchronized_items: list[dict] = []
        synchronization_errors: list[str] = []
        for action_item in analysis.action_items:
            item_result = action_item.model_dump()
            try:
                external_task = integration_client.create_action_item(
                    request.source_id, action_item
                )
                item_result["sync_status"] = "synced"
                item_result["external_task_id"] = str(
                    external_task.get("id") or external_task.get("task_key") or ""
                )
            except IntegrationClientError as exc:
                item_result["sync_status"] = "failed"
                item_result["external_task_id"] = None
                item_result["sync_error"] = str(exc)
                synchronization_errors.append(str(exc))
            synchronized_items.append(item_result)

        record.input_excerpt = transcript[:2000]
        record.summary = analysis.summary
        record.decisions = analysis.decisions
        record.action_items = synchronized_items
        record.status = "partial" if synchronization_errors else "completed"
        if synchronization_errors:
            successful_count = sum(
                item.get("sync_status") == "synced" for item in synchronized_items
            )
            record.sync_status = "partial" if successful_count else "failed"
            record.error = "; ".join(dict.fromkeys(synchronization_errors))[:2000]
        else:
            record.sync_status = "synced"
            record.error = None
        record.processing_time_ms = _elapsed_ms(started_at)
        database.commit()
        database.refresh(record)
        logger.info(
            "Processed meeting source_id=%s status=%s sync_status=%s",
            request.source_id,
            record.status,
            record.sync_status,
        )
        return MeetingResultResponse.model_validate(record)

    except MeetingNotFoundError as exc:
        _fail_record(database, record, str(exc), started_at)
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (AITimeoutError, IntegrationTimeoutError) as exc:
        _fail_record(database, record, str(exc), started_at)
        raise HTTPException(status_code=504, detail=str(exc)) from exc
    except (AIAuthenticationError, IntegrationAuthenticationError) as exc:
        _fail_record(database, record, str(exc), started_at)
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    except (AIInvalidResponseError, AIClientError, IntegrationClientError) as exc:
        _fail_record(database, record, str(exc), started_at)
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    except Exception as exc:
        database.rollback()
        logger.exception("Unexpected processing error source_id=%s", request.source_id)
        record = database.query(MeetingRecord).filter_by(source_id=request.source_id).first()
        if record is not None:
            _fail_record(
                database,
                record,
                "Lỗi nội bộ trong quá trình xử lý",
                started_at,
            )
        raise HTTPException(
            status_code=500, detail="Lỗi nội bộ trong quá trình xử lý"
        ) from exc


@app.get("/api/results/{source_id}", response_model=MeetingResultResponse)
def get_result(
    source_id: str, database: Session = Depends(get_db)
) -> MeetingResultResponse:
    record = database.query(MeetingRecord).filter_by(source_id=source_id).first()
    if record is None:
        raise HTTPException(status_code=404, detail="Chưa có kết quả cho cuộc họp này")
    return MeetingResultResponse.model_validate(record)


def _begin_processing(
    database: Session, source_id: str
) -> tuple[MeetingRecord, bool]:
    existing = database.query(MeetingRecord).filter_by(source_id=source_id).first()
    if existing is not None:
        if existing.status in {"completed", "partial"}:
            return existing, True
        if existing.status == "processing":
            raise HTTPException(
                status_code=409, detail="Cuộc họp này đang được xử lý"
            )
        existing.status = "processing"
        existing.sync_status = "pending"
        existing.error = None
        existing.processing_time_ms = None
        database.commit()
        database.refresh(existing)
        return existing, False

    record = MeetingRecord(
        source_id=source_id,
        status="processing",
        sync_status="pending",
        decisions=[],
        action_items=[],
    )
    database.add(record)
    try:
        database.commit()
        database.refresh(record)
        return record, False
    except IntegrityError as exc:
        database.rollback()
        concurrent = database.query(MeetingRecord).filter_by(source_id=source_id).first()
        if concurrent is not None:
            if concurrent.status in {"completed", "partial"}:
                return concurrent, True
            raise HTTPException(
                status_code=409, detail="Cuộc họp này đang được xử lý"
            ) from exc
        raise


def _fail_record(
    database: Session,
    record: MeetingRecord,
    message: str,
    started_at: float,
) -> None:
    record.status = "failed"
    record.sync_status = "failed"
    record.error = message[:2000]
    record.processing_time_ms = _elapsed_ms(started_at)
    database.commit()


def _elapsed_ms(started_at: float) -> int:
    return max(0, round((time.perf_counter() - started_at) * 1000))
