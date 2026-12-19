"""Regression tests for project isolation, protected gate coordinates, and source contamination."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pytest

from core.business_contract import (
    IST,
    GateConfig,
    GatePointConfig,
    MovementPoint,
    ProcessingStatus,
    get_project_root,
    load_gate_config,
)
from fleet_edge.source_validator import validate_movement_source


def test_protected_gate_coordinates_cannot_be_mutated():
    cfg = load_gate_config()
    cfg.verify_protected_coordinates()

    bad = GateConfig(
        gate_out=GatePointConfig(latitude=17.0000, longitude=77.0000),
        gate_in=cfg.gate_in,
    )
    with pytest.raises(ValueError, match="Gate OUT coordinates deviate"):
        bad.verify_protected_coordinates()


def test_cross_vehicle_contamination_rejected():
    pts = [
        MovementPoint(
            vehicle_registration="KA32AC5520",
            timestamp=datetime(2026, 12, 16, 10, 0, tzinfo=IST),
            latitude=17.1204,
            longitude=77.1257,
        )
    ]
    res = validate_movement_source(pts, expected_registration="KA32AC5208")
    assert not res.valid
    assert res.status == ProcessingStatus.VEHICLE_IDENTITY_MISMATCH


def test_project_isolation_paths():
    root = get_project_root()
    assert root.name == "DieselGuard"
    assert "DieselTrack_Pro" not in str(root)
