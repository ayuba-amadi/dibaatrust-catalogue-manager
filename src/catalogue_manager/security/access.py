"""Batch 01 access gate. Hosted authentication is intentionally unavailable."""
from catalogue_manager.config import AppConfig


def access_allowed(config: AppConfig) -> bool:
    return config.environment == "local"
