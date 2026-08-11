from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
import pytest

from factor_grouped_wrapper.dag_adapter import build_snapshot_envelopes


def _write(path: Path, value: dict) -> None:
    path.write_text(json.dumps(value), encoding="utf-8")


def _envelope(profile: str, records: list[dict], native: dict) -> dict:
    return {"$contract": {"envelope": "quantskills-envelope", "envelope_version": "1.0.0", "profile": profile, "profile_version": "1.0.0"}, "meta": {"dataset_id": profile, "producer": "test", "generated_at": "2026-01-04T00:00:00Z", "provenance": [{"provider": "test", "dataset": "x", "raw_ref": "artifact://x", "raw_sha256": "sha256:" + "0" * 64}]}, "schema": {"primary_key": [], "fields": {}}, "payload": {"native": native, "records": records}, "quality": {"status": "pass", "checks": [], "warnings": []}}


def _inputs(tmp_path: Path) -> tuple[Path, Path, Path]:
    panel = tmp_path / "panel.json"; bars = tmp_path / "bars.json"; run = tmp_path / "run"
    _write(panel, _envelope("factor-panel", [], {"raw_ref": "artifact://panel", "ticker_to_instrument_id": {"1": "000001.SZ"}, "frequency": "1d", "descriptor": {"universe": "test"}}))
    _write(bars, _envelope("market-bar", [{"instrument_id": "000001.SZ", "timestamp": "2026-01-04T00:00:00Z", "open": 1, "high": 1, "low": 1, "close": 1, "volume": 1, "frequency": "1d", "adjustment": "none", "calendar": "X"}], {"raw_ref": "artifact://bars"}))
    snapshot = run / "oos" / "original_a"; snapshot.mkdir(parents=True)
    pd.DataFrame({"date": ["2026-01-04"], "ticker": [1], "prediction": [0.25]}).to_parquet(snapshot / "predictions.parquet")
    _write(snapshot / "evaluation.json", {"status": "complete", "name": "original_a", "phase": "original", "factors": ["alpha_a", "alpha_b"], "refit_period": ["2025-01-01", "2025-12-31"], "oos_period": ["2026-01-04", "2026-01-04"], "config_fingerprint": "c", "cache_fingerprint": "d", "completed_at": "2026-01-05T00:00:00Z", "metrics": {"sharpe": 1.0, "skip": "x"}})
    return panel, bars, run


def test_exports_real_snapshot_with_stable_descriptor(tmp_path: Path) -> None:
    panel, bars, run = _inputs(tmp_path)
    paths = build_snapshot_envelopes(factor_panel=panel, market_bar=bars, run_dir=run, snapshot="original_a", output_dir=tmp_path / "out", factor_panel_ref="artifact://panel", market_bar_ref="artifact://bars")
    factor = json.loads(paths["factor-panel"].read_text())
    result = json.loads(paths["evaluation-result"].read_text())
    assert factor["payload"]["records"][0]["factor_id"] == result["payload"]["records"][0]["subject_id"]
    assert factor["payload"]["records"][0]["direction"] == "higher-is-better"
    assert result["payload"]["records"][0]["metrics"] == {"sharpe": 1.0}


@pytest.mark.parametrize("column,value,match", [("prediction", float("nan"), "finite"), ("ticker", 2, "mapping")])
def test_rejects_invalid_prediction_inputs(tmp_path: Path, column: str, value: object, match: str) -> None:
    panel, bars, run = _inputs(tmp_path)
    path = run / "oos" / "original_a" / "predictions.parquet"
    frame = pd.read_parquet(path); frame.loc[0, column] = value; frame.to_parquet(path)
    with pytest.raises(ValueError, match=match):
        build_snapshot_envelopes(factor_panel=panel, market_bar=bars, run_dir=run, snapshot="original_a", output_dir=tmp_path / "out", factor_panel_ref="artifact://panel", market_bar_ref="artifact://bars")


def test_optional_panel_requires_matching_descriptor_and_is_consumed(tmp_path: Path) -> None:
    panel, bars, run = _inputs(tmp_path)
    external = tmp_path / "external.json"
    _write(external, _envelope("factor-panel", [], {"raw_ref": "artifact://external", "ticker_to_instrument_id": {"2": "000002.SZ"}, "frequency": "1d", "descriptor": {"universe": "test"}}))
    paths = build_snapshot_envelopes(factor_panel=panel, market_bar=bars, run_dir=run, snapshot="original_a", output_dir=tmp_path / "out", factor_panel_ref="artifact://panel", market_bar_ref="artifact://bars", external_factor_panel=external, external_factor_panel_ref="artifact://external")
    assert len(json.loads(paths["evaluation-result"].read_text())["payload"]["records"][0]["lineage"]["sources"]) == 3
    external_data = json.loads(external.read_text()); external_data["payload"]["native"]["descriptor"] = {"universe": "other"}; _write(external, external_data)
    with pytest.raises(ValueError, match="descriptors must match"):
        build_snapshot_envelopes(factor_panel=panel, market_bar=bars, run_dir=run, snapshot="original_a", output_dir=tmp_path / "again", factor_panel_ref="artifact://panel", market_bar_ref="artifact://bars", external_factor_panel=external, external_factor_panel_ref="artifact://external")
