"""Health and liveness endpoints kept independent from the application module."""
from fastapi import APIRouter

from exness_api import configuration_status

router = APIRouter(tags=["health"])


@router.get("/health")
def health():
    return {
        "status": "ok",
        "provider": "Exness Trader API (account and market-data access)",
        "exness_api_configured": configuration_status()["configured"],
        "execution": "analysis_only",
    }
