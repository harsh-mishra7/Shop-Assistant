"""Builds the connector for one tenant from that tenant's own connection settings."""

from app.connectors.base import StoreConnector
from app.connectors.support_api import SupportApiConnector
from app.tenants.secrets import decrypt

# Tests replace this to put a fake store behind every address.
_factory = None


def set_connector_factory(factory) -> None:
    global _factory
    _factory = factory


def build_connector(connector_type: str, base_url: str, api_key: str) -> StoreConnector:
    if _factory is not None:
        return _factory(base_url, api_key)
    if connector_type == "support-api":
        return SupportApiConnector(base_url, api_key)
    raise ValueError(f"unknown connector type {connector_type}")


def connector_for(tenant: dict) -> StoreConnector:
    return build_connector(
        tenant["connector_type"], tenant["api_base_url"], decrypt(tenant["api_key_encrypted"])
    )
