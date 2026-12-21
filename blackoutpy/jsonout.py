"""Deterministic ASCII JSON formatting for check --json and replay --json."""

import json


SCHEMA_VERSION = 1


def encode_json(payload):
    """Serialize payload as one sorted-key ASCII JSON object with one trailing newline."""
    return json.dumps(payload, ensure_ascii=True, sort_keys=True) + "\n"


def report_to_json(report):
    """Convert a Report into the schema-1 JSON dictionary."""
    return {
        "schema": SCHEMA_VERSION,
        "exit_code": report.exit_code,
        "verdicts": {
            prop: {"status": rec.status, "text": rec.text}
            for prop, rec in sorted(report.verdicts.items())
        },
        "failures": dict(sorted(report.failing_details.items())),
        "barriers": None if report.barriers is None else list(report.barriers),
        "report": report.text,
    }


def error_to_json(message, exit_code=2):
    """Build the schema-1 JSON error dictionary."""
    return {
        "schema": SCHEMA_VERSION,
        "exit_code": exit_code,
        "error": message,
    }


def format_report(report):
    """Format a Report as one sorted-key ASCII JSON line."""
    return encode_json(report_to_json(report))


def format_error(message, exit_code=2):
    """Format a CLI error message as one sorted-key ASCII JSON line."""
    return encode_json(error_to_json(message, exit_code=exit_code))
