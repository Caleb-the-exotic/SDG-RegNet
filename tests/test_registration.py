from __future__ import annotations

import numpy as np
from sdfreg.data.femur import build_femur_reference
from sdfreg.sdf.model import SDFModel
from sdfreg.sim.camera import simulate_depth_scan
from sdfreg.registration.engine import register_sdf_lm, compute_tre_mm


def test_known_transform_recovery() -> None:
    ref = build_femur_reference(shape=(48, 48, 48), voxel_size_mm=3.0, seed=42)
    sdf = SDFModel(ref, analytic_only=True)
    scan = simulate_depth_scan(
        ref, noise_mm=0.0, cartilage_offset_mm=0.0, outlier_ratio=0.0, occlusion_pct=0.0, seed=42
    )
    T_pert = scan.T_gt_ct_cam.copy()
    T_pert[:3, 3] += np.array([4.0, -3.0, 2.5])
    T_est, _, hist = register_sdf_lm(
        scan.points_cam, scan.normals_cam, sdf, T_pert, scan.T_gt_ct_cam, record_history=True
    )
    tre = compute_tre_mm(T_est, scan.T_gt_ct_cam, ref.targets)
    assert tre < 1.5
    assert len(hist) >= 2


def test_occlusion_handling_removes_points() -> None:
    ref = build_femur_reference(shape=(48, 48, 48), voxel_size_mm=3.0, seed=42)
    s0 = simulate_depth_scan(ref, occlusion_pct=0.0, seed=42)
    s40 = simulate_depth_scan(ref, occlusion_pct=40.0, seed=42)
    assert len(s40.points_cam) < len(s0.points_cam)
    assert len(s40.occlusion_blobs_ct) == 1
