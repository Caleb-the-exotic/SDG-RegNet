from __future__ import annotations

import numpy as np
from sdfreg.data.femur import build_femur_reference
from sdfreg.confidence.monitor import evaluate_confidence


def test_confidence_thresholds() -> None:
    ref = build_femur_reference(shape=(48, 48, 48), voxel_size_mm=3.0, seed=42)
    rep_high = evaluate_confidence(ref.vertices, ref.normals, np.zeros(len(ref.vertices)), ref)
    assert rep_high.status == "HIGH"
    assert not rep_high.alert_re_register

    rep_low = evaluate_confidence(ref.vertices[:10], ref.normals[:10], np.full(10, 8.0), ref)
    assert rep_low.status == "LOW"
    assert rep_low.alert_insufficient_coverage
    assert rep_low.alert_alignment_lost
    assert rep_low.alert_re_register
