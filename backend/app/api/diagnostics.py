from datetime import UTC, datetime
from time import perf_counter

from fastapi import APIRouter, Depends, Request
from sqlalchemy import select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db.session import get_db
from app.models import SyncRun
from app.services.auth import require_admin
from app.services.jira_rovo import jira_integration_status

router = APIRouter(prefix="/admin/diagnostics", tags=["admin diagnostics"], dependencies=[Depends(require_admin)])


@router.get("")
def get_diagnostics(request: Request, db: Session = Depends(get_db)) -> dict[str, object]:
    settings = get_settings()
    checked_at = datetime.now(UTC)

    database_started = perf_counter()
    database_status = "ok"
    try:
        db.execute(text("select 1"))
    except SQLAlchemyError:
        db.rollback()
        database_status = "error"
    database_latency_ms = round((perf_counter() - database_started) * 1000, 1)

    recent_syncs: list[dict[str, object]] = []
    if database_status == "ok":
        try:
            runs = db.scalars(
                select(SyncRun)
                .where(SyncRun.source == "jira")
                .order_by(SyncRun.started_at.desc())
                .limit(5)
            ).all()
            recent_syncs = [
                {
                    "status": run.status,
                    "started_at": run.started_at,
                    "completed_at": run.completed_at,
                    "imported_count": run.imported_count,
                    "skipped_count": run.skipped_count,
                    "duration_seconds": _duration_seconds(run.started_at, run.completed_at),
                }
                for run in runs
            ]
        except SQLAlchemyError:
            db.rollback()
            database_status = "error"

    jira_status = jira_integration_status()
    sync_task = getattr(request.app.state, "jira_auto_sync_task", None)
    if not settings.jira_auto_sync_enabled:
        scheduler_status = "disabled"
    elif sync_task is None:
        scheduler_status = "not started"
    elif sync_task.done():
        scheduler_status = "stopped"
    else:
        scheduler_status = "running"
    return {
        "checked_at": checked_at,
        "app": {
            "status": "ok",
            "environment": settings.environment,
            "version": settings.build_version,
        },
        "database": {
            "status": database_status,
            "latency_ms": database_latency_ms,
        },
        "jira": {
            "configuration_status": "configured" if jira_status["configured"] else "incomplete",
            "missing_settings": jira_status["missing"],
            "automatic_sync_enabled": settings.jira_auto_sync_enabled,
            "automatic_sync_time": settings.jira_auto_sync_time,
            "automatic_sync_timezone": settings.jira_auto_sync_timezone,
            "scheduler_status": scheduler_status,
            "recent_syncs": recent_syncs,
        },
    }


def _duration_seconds(started_at: datetime, completed_at: datetime | None) -> float | None:
    if completed_at is None:
        return None
    try:
        return round((completed_at - started_at).total_seconds(), 1)
    except TypeError:
        # SQLite may return naive timestamps while PostgreSQL returns timezone-aware ones.
        return round((completed_at.replace(tzinfo=UTC) - started_at.replace(tzinfo=UTC)).total_seconds(), 1)
