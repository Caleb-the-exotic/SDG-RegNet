from __future__ import annotations

import json
from pathlib import Path
import numpy as np

from sdfreg.config import load_config
from sdfreg.data.femur import build_femur_reference
from sdfreg.sdf.model import SDFModel
from sdfreg.sim.camera import simulate_depth_scan
from sdfreg.registration.engine import coarse_init, register_sdf_lm, compute_tre_mm
from sdfreg.confidence.monitor import evaluate_confidence


def main() -> None:
    cfg = load_config("config.yaml")
    ref = build_femur_reference(
        shape=tuple(cfg["data"]["volume_shape"]),
        voxel_size_mm=cfg["data"]["voxel_size_mm"],
        ct_noise_hu=cfg["data"]["ct_noise_hu"],
        hu_threshold=cfg["data"]["hu_threshold"],
        num_targets=cfg["data"]["num_targets"],
        seed=cfg["seed"],
    )
    sdf = SDFModel(
        ref,
        hidden_dim=cfg["sdf"]["hidden_dim"],
        num_layers=cfg["sdf"]["num_layers"],
        omega_0=cfg["sdf"]["omega_0"],
    )
    sdf.train_or_load(Path(cfg["cache_dir"]) / "femur_sdf.pt", epochs=cfg["sdf"]["epochs"], seed=cfg["seed"])

    records: list[dict[str, float]] = []
    rng = np.random.default_rng(cfg["seed"] + 999)
    for i in range(40):
        occl = float(rng.uniform(0.0, 82.0))
        noise = float(rng.uniform(0.1, 1.8))
        az = float(rng.uniform(-180.0, 180.0))
        shift = float(rng.choice([0.0, 0.0, 0.0, 12.0]))
        scan = simulate_depth_scan(
            ref, azimuth_deg=az, occlusion_pct=occl, noise_mm=noise,
            phantom_shift_mm=np.array([shift, 0.0, 0.0]), seed=200 + i,
        )
        T_init = coarse_init(scan.points_cam, ref, sdf, seed=200 + i, nrm_cam=scan.normals_cam)
        if shift > 0.0:
            # Evaluate stale pose after uncompensated phantom shift
            T_est = T_init
            pts_ct = (T_est[:3, :3] @ scan.points_cam.T).T + T_est[:3, 3]
            sdf_v, _ = sdf.query_sdf_and_grad(pts_ct)
            abs_sdf = np.abs(sdf_v)
            # Re-register on unshifted scan first so T_est is genuinely stale
            s0 = simulate_depth_scan(ref, azimuth_deg=az, occlusion_pct=occl, noise_mm=noise, seed=200 + i)
            T0, _, _ = register_sdf_lm(s0.points_cam, s0.normals_cam, sdf, coarse_init(s0.points_cam, ref, sdf, seed=200 + i, nrm_cam=s0.normals_cam))
            T_est = T0
            pts_ct = (T_est[:3, :3] @ scan.points_cam.T).T + T_est[:3, 3]
            sdf_v, _ = sdf.query_sdf_and_grad(pts_ct)
            abs_sdf = np.abs(sdf_v)
        else:
            T_est, abs_sdf, _ = register_sdf_lm(scan.points_cam, scan.normals_cam, sdf, T_init)
            pts_ct = (T_est[:3, :3] @ scan.points_cam.T).T + T_est[:3, 3]
        nrm_ct = (T_est[:3, :3] @ scan.normals_cam.T).T
        rep = evaluate_confidence(pts_ct, nrm_ct, abs_sdf, ref)
        tre = compute_tre_mm(T_est, scan.T_gt_ct_cam, ref.targets)
        records.append({"conf": rep.confidence, "cov": rep.coverage, "tre_mm": tre})

    good = [r for r in records if r["tre_mm"] < 2.0]
    bad = [r for r in records if r["tre_mm"] >= 5.0]
    high_t = round(float(np.percentile([r["conf"] for r in good], 15)), 3) if good else 0.78
    marg_t = round(float(np.percentile([r["conf"] for r in bad], 75)), 3) if bad else 0.55
    marg_t = min(marg_t, round(high_t - 0.12, 3))
    min_cov = round(min(0.22, float(np.percentile([r["cov"] for r in good], 5))), 3) if good else 0.18
    out = {
        "high_threshold": high_t,
        "marginal_threshold": marg_t,
        "min_coverage": min_cov,
        "n_good": len(good),
        "n_bad": len(bad),
    }
    Path(cfg["cache_dir"]).mkdir(parents=True, exist_ok=True)
    Path(cfg["cache_dir"], "calibrated_thresholds.json").write_text(json.dumps(out, indent=2), encoding="utf-8")
    print("Calibrated thresholds (SIMULATED / SYNTHETIC PHANTOM):", out)


if __name__ == "__main__":
    main()
