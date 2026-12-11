"""GET /api/stats (PRD section 5 F6)."""

from fastapi import APIRouter

from app.db import DbSession
from app.schemas.incident import IncidentStats
from app.services.stats import incident_stats

router = APIRouter(prefix="/api", tags=["stats"])


@router.get("/stats", response_model=IncidentStats)
def get_stats(db: DbSession) -> IncidentStats:
    return incident_stats(db)
