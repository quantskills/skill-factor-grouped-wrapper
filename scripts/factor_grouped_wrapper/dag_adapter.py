"""Fail-closed adapter from a completed grouped-wrapper OOS snapshot to DAG envelopes."""
from __future__ import annotations

import math
from datetime import date
from pathlib import Path
from typing import Any

import pandas as pd

from .serialization import atomic_write_json, fingerprint, read_json, sha256_file


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


def _contract(document: dict[str, Any], profile: str) -> None:
    value = document.get("$contract", {})
    _require(value.get("profile") == profile and value.get("profile_version") == "1.0.0", f"expected {profile}@1.0.0")


def _source(path: Path, ref: str, declared_hash: str | None) -> tuple[dict[str, Any], dict[str, str]]:
    _require(path.is_file(), f"input artifact missing: {path}")
    actual = "sha256:" + sha256_file(path)
    _require(declared_hash in (None, actual), f"input artifact hash mismatch: {path.name}")
    _require(bool(ref), f"input artifact ref missing: {path.name}")
    return read_json(path), {"artifact_ref": ref, "sha256": actual}


def _iso_day(value: object) -> str:
    parsed = pd.Timestamp(value)
    _require(not pd.isna(parsed), "prediction date is invalid")
    return parsed.date().isoformat()


def _descriptor(evaluation: dict[str, Any]) -> dict[str, Any]:
    required = ("name", "phase", "factors", "refit_period", "config_fingerprint", "cache_fingerprint")
    _require(evaluation.get("status") == "complete", "evaluation status must be complete")
    _require(all(key in evaluation for key in required), "evaluation has required fields missing")
    factors = evaluation["factors"]
    _require(isinstance(factors, list) and factors and all(isinstance(item, str) and item for item in factors), "evaluation factors invalid")
    _require(isinstance(evaluation["refit_period"], list) and len(evaluation["refit_period"]) == 2, "evaluation refit_period invalid")
    _require(isinstance(evaluation["oos_period"], list) and len(evaluation["oos_period"]) == 2, "evaluation oos_period invalid")
    _require(str(evaluation["refit_period"][1]) < str(evaluation["oos_period"][0]), "refit must end before OOS")
    return {
        "mapping": "grouped-oos-factor-panel-v1", "snapshot_name": evaluation["name"],
        "phase": evaluation["phase"], "factors": factors, "refit_period": evaluation["refit_period"],
        "config_fingerprint": evaluation["config_fingerprint"], "cache_fingerprint": evaluation["cache_fingerprint"],
    }


def _panel_mapping(panel: dict[str, Any]) -> dict[str, str]:
    native = panel.get("payload", {}).get("native", {})
    _require(native.get("frequency", "1d") == "1d", "factor-panel frequency must be 1d")
    mapping = native.get("ticker_to_instrument_id")
    _require(isinstance(mapping, dict) and mapping, "factor-panel native ticker_to_instrument_id is required")
    _require(len(mapping) == len(set(mapping.values())) and all(isinstance(k, str) and isinstance(v, str) and v for k, v in mapping.items()), "ticker mapping must be one-to-one")
    return mapping


def _panel_record_keys(panel: dict[str, Any]) -> set[tuple[object, object, object]]:
    keys = {(row.get("instrument_id"), row.get("timestamp"), row.get("factor_id")) for row in panel.get("payload", {}).get("records", [])}
    _require(len(keys) == len(panel.get("payload", {}).get("records", [])), "factor-panel record set has duplicate keys")
    return keys


def build_snapshot_envelopes(
    *, factor_panel: Path, market_bar: Path, run_dir: Path, snapshot: str, output_dir: Path,
    factor_panel_ref: str, market_bar_ref: str, factor_panel_sha256: str | None = None,
    market_bar_sha256: str | None = None,
    external_factor_panel: Path | None = None, external_factor_panel_ref: str | None = None,
    external_factor_panel_sha256: str | None = None,
) -> dict[str, Path]:
    panel, panel_source = _source(factor_panel, factor_panel_ref, factor_panel_sha256)
    bars, bars_source = _source(market_bar, market_bar_ref, market_bar_sha256)
    _contract(panel, "factor-panel"); _contract(bars, "market-bar")
    mapping = _panel_mapping(panel); panel_records = _panel_record_keys(panel)
    sources = [{"profile": "factor-panel", "version": "1.0.0", **panel_source}]
    if external_factor_panel is not None:
        _require(external_factor_panel_ref is not None, "external factor-panel ref is required")
        external, external_source = _source(external_factor_panel, external_factor_panel_ref, external_factor_panel_sha256)
        _contract(external, "factor-panel")
        _require(panel.get("payload", {}).get("native", {}).get("descriptor") == external.get("payload", {}).get("native", {}).get("descriptor") and panel.get("payload", {}).get("native", {}).get("descriptor") is not None, "factor-panel descriptors must match")
        external_mapping = _panel_mapping(external)
        _require(not panel_records.intersection(_panel_record_keys(external)), "factor-panel inputs must have disjoint record sets")
        for ticker, instrument_id in external_mapping.items():
            _require(ticker not in mapping or mapping[ticker] == instrument_id, "factor-panel ticker mappings conflict")
            mapping[ticker] = instrument_id
        _require(len(mapping) == len(set(mapping.values())), "combined factor-panel mapping must be one-to-one")
        sources.append({"profile": "factor-panel", "version": "1.0.0", **external_source})
    evaluation_path = run_dir / "oos" / snapshot / "evaluation.json"
    evaluation = read_json(evaluation_path); descriptor = _descriptor(evaluation)
    prediction_path = run_dir / "oos" / snapshot / "predictions.parquet"
    _require(prediction_path.is_file(), "predictions.parquet is missing")
    predictions = pd.read_parquet(prediction_path)
    _require(list(predictions.columns) == ["date", "ticker", "prediction"], "predictions.parquet must contain exactly date/ticker/prediction")
    _require(not predictions.empty and not predictions.duplicated(["date", "ticker"]).any(), "predictions must be non-empty and unique")
    _require(predictions["prediction"].map(lambda value: isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value))).all(), "prediction values must be finite")
    predictions["ticker"] = predictions["ticker"].astype(str)
    _require(set(predictions["ticker"]).issubset(mapping), "prediction ticker has no input mapping")
    bar_index: dict[tuple[str, str], dict[str, Any]] = {}
    for record in bars.get("payload", {}).get("records", []):
        key = (_iso_day(record.get("timestamp")), record.get("instrument_id"))
        _require(key not in bar_index, "market-bar date/instrument match is non-unique")
        bar_index[key] = record
    records = []
    factor_id = "grouped-oos:" + fingerprint(descriptor)
    for row in predictions.itertuples(index=False):
        day, instrument_id = _iso_day(row.date), mapping[row.ticker]
        bar = bar_index.get((day, instrument_id))
        _require(bar is not None and bar.get("frequency") == "1d", "prediction date must uniquely match a daily market-bar")
        records.append({"instrument_id": instrument_id, "timestamp": bar["timestamp"], "factor_id": factor_id,
                        "value": float(row.prediction), "direction": "higher-is-better", "frequency": "1d",
                        "universe": "input-factor-panel", "missing_policy": "fail", "neutralization": "none"})
    completed_at = evaluation.get("completed_at")
    _require(isinstance(completed_at, str) and (completed_at.endswith("Z") or "+" in completed_at[10:] or "-" in completed_at[10:]), "completed_at must be timezone-aware")
    metrics = {str(key): float(value) for key, value in evaluation.get("metrics", {}).items() if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value))}
    _require(metrics, "evaluation has no finite scalar metrics")
    prediction_hash = "sha256:" + sha256_file(prediction_path)
    evidence = [f"artifact://{prediction_path.name}#{prediction_hash}", f"artifact://{evaluation_path.name}#sha256:{sha256_file(evaluation_path)}"]
    lineage = {"sources": sources + [{"profile": "market-bar", "version": "1.0.0", **bars_source}], "evidence_refs": evidence}
    common = {"dataset_id": factor_id, "producer": "skill-factor-grouped-wrapper", "generated_at": completed_at, "provenance": []}
    factor = {"$contract": {"envelope": "quantskills-envelope", "envelope_version": "1.0.0", "profile": "factor-panel", "profile_version": "1.0.0"}, "meta": common,
              "schema": {"primary_key": ["instrument_id", "timestamp", "factor_id"], "fields": {key: {"type": typ, "nullable": key == "value", **({"format": "date-time"} if key == "timestamp" else {}), **({"unit": "score"} if key == "value" else {})} for key, typ in {"instrument_id":"string","timestamp":"string","factor_id":"string","value":"number","direction":"string","frequency":"string","universe":"string","missing_policy":"string","neutralization":"string"}.items()}},
              "payload": {"native": {"provider": "grouped-wrapper", "raw_ref": evidence[0]}, "records": records}, "quality": {"status": "pass", "checks": ["oos-snapshot"], "warnings": []}}
    evaluation_envelope = {"$contract": {"envelope":"quantskills-envelope","envelope_version":"1.0.0","profile":"evaluation-result","profile_version":"1.0.0"}, "meta": common,
        "schema": {"primary_key":["subject_id"], "fields": {"subject_id":{"type":"string","nullable":False},"evaluated_at":{"type":"string","nullable":False,"format":"date-time"},"sample_start":{"type":"string","nullable":False},"sample_end":{"type":"string","nullable":False},"metrics":{"type":"object","nullable":False},"verdict":{"type":"string","nullable":False},"evidence":{"type":"array","nullable":False},"lineage":{"type":"object","nullable":False}}},
        "payload":{"native":{"provider":"grouped-wrapper","raw_ref":evidence[1]},"records":[{"subject_id":factor_id,"evaluated_at":completed_at,"sample_start":evaluation["oos_period"][0],"sample_end":evaluation["oos_period"][1],"metrics":metrics,"verdict":"inconclusive","evidence":evidence,"lineage":lineage}]},"quality":{"status":"pass","checks":["oos-snapshot"],"warnings":[]}}
    report = {"$contract":{"envelope":"quantskills-envelope","envelope_version":"1.0.0","profile":"report-artifact","profile_version":"1.0.0"},"meta":common,"schema":{"primary_key":["report_id"],"fields":{"report_id":{"type":"string","nullable":False},"as_of":{"type":"string","nullable":False,"format":"date-time"},"media_type":{"type":"string","nullable":False},"artifact_ref":{"type":"string","nullable":False},"source_snapshot_id":{"type":"string","nullable":False},"lineage":{"type":"object","nullable":False}}},"payload":{"native":{"provider":"grouped-wrapper","raw_ref":evidence[1]},"records":[{"report_id":factor_id,"as_of":completed_at,"media_type":"application/json","artifact_ref":evidence[1],"source_snapshot_id":snapshot,"lineage":lineage}]},"quality":{"status":"pass","checks":["oos-snapshot"],"warnings":[]}}
    output_dir.mkdir(parents=True, exist_ok=True)
    paths = {"factor-panel": output_dir / "factor-panel.json", "evaluation-result": output_dir / "evaluation-result.json", "report-artifact": output_dir / "report-artifact.json"}
    for key, value in (("factor-panel", factor), ("evaluation-result", evaluation_envelope), ("report-artifact", report)):
        atomic_write_json(paths[key], value)
    return paths
