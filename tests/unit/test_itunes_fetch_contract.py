"""ItunesSearchAdapter.fetch returns the empty MetadataProvider result without a request."""

from __future__ import annotations

import inspect
from typing import Any

import pytest

from infiniteprep.adapters.catalog.itunes import ItunesSearchAdapter, RequestLimiter
from infiniteprep.domain.enums import EntityType
from infiniteprep.domain.ports import MetadataProvider
from tests.fixtures.memory_repository import build_memory_repository

FILE_ID = "file-1"
ENTITY_ID = "123456789"


class RecordingGet:
    """Stands in for the HTTP GET seam and records every call."""

    def __init__(self) -> None:
        """Start with no recorded call."""
        self.calls: list[tuple[str, dict[str, str]]] = []

    def __call__(self, url: str, params: dict[str, str]) -> dict[str, Any]:
        """Record the call and return an empty search response."""
        self.calls.append((url, params))
        return {"resultCount": 0, "results": []}


def _adapter(http_get: RecordingGet) -> ItunesSearchAdapter:
    """Return an adapter on a fresh repository with the recording GET seam."""
    return ItunesSearchAdapter(
        build_memory_repository(), http_get_json=http_get, limiter=RequestLimiter(0.0)
    )


@pytest.mark.parametrize("entity_type", list(EntityType))
def test_fetch_returns_empty_list(entity_type: EntityType) -> None:
    """Every entity type returns an empty candidate list."""
    result = _adapter(RecordingGet()).fetch(ENTITY_ID, entity_type, file_id=FILE_ID)

    assert isinstance(result, list)
    assert result == []


def test_fetch_sends_no_request() -> None:
    """A fetch with default and explicit arguments never calls the HTTP seam."""
    http_get = RecordingGet()
    adapter = _adapter(http_get)

    adapter.fetch(ENTITY_ID)
    adapter.fetch(ENTITY_ID, EntityType.RECORDING, file_id=FILE_ID)

    assert http_get.calls == []


def test_fetch_signature_matches_port() -> None:
    """The fetch parameters and defaults equal the MetadataProvider fetch contract."""
    adapter_parameters = inspect.signature(ItunesSearchAdapter.fetch).parameters
    port_parameters = inspect.signature(MetadataProvider.fetch).parameters

    assert list(adapter_parameters) == list(port_parameters)
    for name, port_parameter in port_parameters.items():
        assert adapter_parameters[name].default == port_parameter.default
        assert adapter_parameters[name].kind == port_parameter.kind
