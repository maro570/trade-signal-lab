"""Read-only model inventory and AI integration audit endpoints."""
from fastapi import APIRouter

from ai_advisors import provider_status
from ai_integration_audit import ai_integration_audit
from model_registry import model_registry

router = APIRouter(tags=["model-registry"])


@router.get("/models/registry")
def models_registry_endpoint():
    """Report integrated versus research-only model components without loading weights."""
    return model_registry(provider_status())


@router.get("/research/ai-integration-audit")
def ai_integration_audit_endpoint():
    """Offline audit of AI adapters, optional packages, weights and provider configuration."""
    return ai_integration_audit()
