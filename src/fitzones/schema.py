"""Loads the shipped JSON Schema and validates documents against it."""

from __future__ import annotations

import json
from functools import cache
from importlib import resources

from fitzones import SCHEMA_VERSION

SCHEMA_FILE = "activity.schema.json"


def schema_text() -> str:
    return (resources.files("fitzones") / "schema" / SCHEMA_FILE).read_text(
        encoding="utf-8")


@cache
def load_schema() -> dict:
    return json.loads(schema_text())


def have_jsonschema() -> bool:
    try:
        import jsonschema  # noqa: F401
    except ImportError:
        return False
    return True


@cache
def _validator():
    import jsonschema

    return jsonschema.Draft202012Validator(load_schema())


def _structural_errors(document) -> list[str]:
    """A check without the jsonschema package: top-level keys and types."""
    if not isinstance(document, dict):
        return ["document is not an object"]
    schema = load_schema()
    errors = []
    for key in schema["required"]:
        if key not in document:
            errors.append(f"missing member: {key}")
    for key in document:
        if key not in schema["properties"]:
            errors.append(f"unknown member: {key}")
    if document.get("schema_version") != SCHEMA_VERSION:
        errors.append(
            f"schema_version is {document.get('schema_version')!r}, "
            f"expected {SCHEMA_VERSION}")
    expected = {"id": str, "source": dict, "activity": dict, "devices": dict,
                "device_settings": dict, "device_summary": dict,
                "summary": dict, "best_efforts": dict, "histograms": dict,
                "flags": list, "laps": list, "pauses": list, "series": dict}
    for key, kind in expected.items():
        if key in document and not isinstance(document[key], kind):
            errors.append(f"{key} has the wrong type")
    return errors


def validation_errors(document) -> list[str]:
    """Readable error texts; an empty list means the document is valid."""
    if not have_jsonschema():
        return _structural_errors(document)
    errors = []
    for error in sorted(_validator().iter_errors(document),
                        key=lambda e: list(e.absolute_path)):
        where = "/".join(str(part) for part in error.absolute_path) or "(top)"
        errors.append(f"{where}: {error.message[:200]}")
    return errors
