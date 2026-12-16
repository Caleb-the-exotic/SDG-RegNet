from __future__ import annotations

import csv
import json
import time
from pathlib import Path
from typing import Any, Callable
import numpy as np

from sdfreg.data.femur import FemurReference
from sdfreg.sdf.model import SDFModel
from sdfreg.sim.camera import simulate_depth_scan
from sdfreg.registration.engine import coarse_init, register_sdf_lm, compute_tre_mm
from sdfreg.registration.baselines import run_icp_baselines
from sdfreg.confidence.monitor import evaluate_confidence


def _summarize(values: list[float]) -> dict[str, float]:
    arr = np.asarray(values, dtype=np.float64)
    return {
        "mean": round(float(np.mean(arr)), 3),
        "sd": round(float(np.std(arr)), 3),
        "median": round(float(np.median(arr)), 3),
        "p95": round(float(np.percentile(arr, 95)), 3),
        "failure_rate_2mm": round(float(np.mean(arr > 2.0)), 3),
    }


def run_evaluation_suite(
    ref: FemurReference,
    sdf: SDFModel,
    thresholds: dict[str, float],
    out_dir: str | Path = "outputs",
    n_trials: int = 30,
    on_progress: Callable[[int, int, str], bool] | None = None,
) -> dict[str, Any]:
    """
    Run seeded evaluation sweeps across occlusion, noise, viewpoint, phantom movement,
    and repeatability. `on_progress(done, total, stage)` returns False to cancel.
    """
    out_path = Path(out_dir)
    out_path.mkdir(parents=True, exist_ok=True)

    occl_levels = [0.0, 20.0, 40.0, 60.0, 80.0]
    noise_levels = [0.1, 0.35, 0.75, 1.5]
    view_levels = [-90.0, 0.0, 90.0, 180.0]
    shift_levels = [0.0, 8.0, 18.0]

    total_steps = (len(occl_levels) + len(noise_levels) + len(view_levels) + len(shift_levels)) * n_trials + 15
    done = 0

    def _tick(stage: str) -> bool:
        nonlocal done
        done += 1
        if on_progress is not None:
            return on_progress(done, total_steps, stage)
        return True

    rows: list[dict[str, Any]] = []
    sdf_times: list[float] = []
    p2p_times: list[float] = []
    p2l_times: list[float] = []

    def _run_batch(sweep: str, val: float, az_fn, occl: float, noise: float) -> bool:
        for t in range(n_trials):
            seed = 1000 + t
            scan = simulate_depth_scan(
                ref, azimuth_deg=az_fn(t), occlusion_pct=occl, noise_mm=noise, seed=seed
            )
            t0 = time.perf_counter()
            T_init = coarse_init(scan.points_cam, ref, sdf, seed=seed, nrm_cam=scan.normals_cam)
            T_sdf, abs_sdf, _ = register_sdf_lm(scan.points_cam, scan.normals_cam, sdf, T_init)
            sdf_times.append((time.perf_counter() - t0) * 1000.0)

            t1 = time.perf_counter()
            icp = run_icp_baselines(scan.points_cam, scan.normals_cam, ref, T_init)
            t_icp = (time.perf_counter() - t1) * 500.0
            p2p_times.append(t_icp)
            p2l_times.append(t_icp)

            pts_ct = (T_sdf[:3, :3] @ scan.points_cam.T).T + T_sdf[:3, 3]
            nrm_ct = (T_sdf[:3, :3] @ scan.normals_cam.T).T
            conf = evaluate_confidence(
                pts_ct, nrm_ct, abs_sdf, ref,
                high_threshold=thresholds["high_threshold"],
                marginal_threshold=thresholds["marginal_threshold"],
                min_coverage=thresholds["min_coverage"],
            )
            rows.append({
                "sweep": sweep,
                "value": val,
                "trial": t,
                "tre_sdf_mm": round(compute_tre_mm(T_sdf, scan.T_gt_ct_cam, ref.targets), 3),
                "tre_p2p_mm": round(compute_tre_mm(icp["icp_p2p"], scan.T_gt_ct_cam, ref.targets), 3),
                "tre_p2l_mm": round(compute_tre_mm(icp["icp_p2plane"], scan.T_gt_ct_cam, ref.targets), 3),
                "confidence": round(conf.confidence, 3),
                "coverage": round(conf.coverage, 3),
                "alert": int(conf.alert_re_register),
            })
            if not _tick(f"{sweep}={val}"):
                return False
        return True

    for occl in occl_levels:
        if not _run_batch("occlusion_pct", occl, lambda t: (t * 23) % 360 - 180, occl, 0.35):
            return {"cancelled": True}

    for noise in noise_levels:
        if not _run_batch("noise_mm", noise, lambda t: (t * 23) % 360 - 180, 20.0, noise):
            return {"cancelled": True}

    for az in view_levels:
        if not _run_batch("viewpoint_az_deg", az, lambda t, a=az: a, 20.0, 0.35):
            return {"cancelled": True}

    # Phantom movement & alert precision/recall + coverage failure detection
    tp = fp = fn = tn = 0
    shift_stats: dict[str, dict[str, float]] = {}
    for shift in shift_levels:
        alerts = 0
        lost_count = 0
        for t in range(n_trials):
            scan0 = simulate_depth_scan(ref, azimuth_deg=15.0, occlusion_pct=20.0, seed=3000 + t)
            T_init0 = coarse_init(scan0.points_cam, ref, sdf, seed=3000 + t, nrm_cam=scan0.normals_cam)
            T_sdf0, _, _ = register_sdf_lm(scan0.points_cam, scan0.normals_cam, sdf, T_init0)

            scan1 = simulate_depth_scan(
                ref, azimuth_deg=15.0, occlusion_pct=20.0,
                phantom_shift_mm=np.array([shift, 0.0, 0.0]), seed=3000 + t,
            )
            pts_stale = (T_sdf0[:3, :3] @ scan1.points_cam.T).T + T_sdf0[:3, 3]
            nrm_stale = (T_sdf0[:3, :3] @ scan1.normals_cam.T).T
            sdf_stale, _ = sdf.query_sdf_and_grad(pts_stale)
            conf_stale = evaluate_confidence(
                pts_stale, nrm_stale, np.abs(sdf_stale), ref,
                high_threshold=thresholds["high_threshold"],
                marginal_threshold=thresholds["marginal_threshold"],
                min_coverage=thresholds["min_coverage"],
            )
            tre_stale = compute_tre_mm(T_sdf0, scan1.T_gt_ct_cam, ref.targets)
            is_lost = tre_stale > 3.0
            if is_lost:
                lost_count += 1
            if conf_stale.alert_re_register:
                alerts += 1
            if conf_stale.alert_re_register and is_lost:
                tp += 1
            elif conf_stale.alert_re_register and not is_lost:
                fp += 1
            elif not conf_stale.alert_re_register and is_lost:
                fn += 1
            else:
                tn += 1
            if not _tick(f"phantom_shift={shift}mm"):
                return {"cancelled": True}

        shift_stats[str(shift)] = {
            "alert_rate": round(alerts / max(1, n_trials), 3),
            "lost_rate": round(lost_count / max(1, n_trials), 3),
        }

    # Repeatability across 15 repeated runs with small jitter
    rep_tres: list[float] = []
    for r in range(15):
        scan_r = simulate_depth_scan(ref, azimuth_deg=15.0, occlusion_pct=20.0, noise_mm=0.35, seed=5000 + r)
        T_init_r = coarse_init(scan_r.points_cam, ref, sdf, seed=5000 + r, nrm_cam=scan_r.normals_cam)
        T_sdf_r, _, _ = register_sdf_lm(scan_r.points_cam, scan_r.normals_cam, sdf, T_init_r)
        rep_tres.append(compute_tre_mm(T_sdf_r, scan_r.T_gt_ct_cam, ref.targets))
        if not _tick("repeatability"):
            return {"cancelled": True}

    # Save CSV
    if rows:
        with open(out_path / "eval_results.csv", "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
            writer.writeheader()
            writer.writerows(rows)

    sweeps_summary: dict[str, dict[str, Any]] = {}
    for sweep in ["occlusion_pct", "noise_mm", "viewpoint_az_deg"]:
        sub = [r for r in rows if r["sweep"] == sweep]
        vals = sorted({float(r["value"]) for r in sub})
        sweeps_summary[sweep] = {}
        for v in vals:
            g = [r for r in sub if float(r["value"]) == v]
            sweeps_summary[sweep][str(v)] = {
                "sdf_regnet": _summarize([float(r["tre_sdf_mm"]) for r in g]),
                "icp_p2p": _summarize([float(r["tre_p2p_mm"]) for r in g]),
                "icp_p2plane": _summarize([float(r["tre_p2l_mm"]) for r in g]),
                "alert_rate": round(float(np.mean([int(r["alert"]) for r in g])), 3),
            }

    alert_prec = round(tp / max(1, tp + fp), 3)
    alert_rec = round(tp / max(1, tp + fn), 3)

    summary: dict[str, Any] = {
        "cancelled": False,
        "label": ref.source_label,
        "n_trials_per_condition": n_trials,
        "sdf_metrics": sdf.train_metrics,
        "alert_precision": alert_prec,
        "alert_recall": alert_rec,
        "repeatability_mean_mm": round(float(np.mean(rep_tres)), 3),
        "repeatability_sd_mm": round(float(np.std(rep_tres)), 3),
        "runtime_ms": {
            "sdf_regnet": round(float(np.mean(sdf_times)), 1),
            "icp_p2p": round(float(np.mean(p2p_times)), 1),
            "icp_p2plane": round(float(np.mean(p2l_times)), 1),
        },
        "phantom_movement": shift_stats,
        "sweeps": sweeps_summary,
    }
    (out_path / "eval_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")

    # Printable HTML report
    html_rows = ""
    for k, v in sweeps_summary["occlusion_pct"].items():
        s, p2p, p2l = v["sdf_regnet"], v["icp_p2p"], v["icp_p2plane"]
        html_rows += (
            f"<tr><td>{k}%</td><td>{s['mean']} ± {s['sd']}</td><td>{s['failure_rate_2mm']*100:.0f}%</td>"
            f"<td>{p2p['mean']} ± {p2p['sd']}</td><td>{p2l['mean']} ± {p2l['sd']}</td><td>{v['alert_rate']*100:.0f}%</td></tr>"
        )
    html_report = f"""<!DOCTYPE html><html><head><meta charset='utf-8'><title>SDF-RegNet Validation Report</title>
    <style>body{{font-family:system-ui,sans-serif;max-width:900px;margin:2rem auto;color:#111;}}table{{border-collapse:collapse;width:100%;}}th,td{{border:1px solid #ccc;padding:8px;text-align:left;}}</style></head>
    <body><h1>SDF-RegNet Validation Report ({ref.source_label})</h1>
    <p><strong>Disclaimer:</strong> Software-only proof of concept; not clinically validated.</p>
    <p>Trials/condition: {n_trials} | Repeatability: {summary['repeatability_mean_mm']} ± {summary['repeatability_sd_mm']} mm | Alert Precision: {alert_prec} | Alert Recall: {alert_rec}</p>
    <h2>Occlusion Sweep (TRE mm at held-out targets)</h2>
    <table><tr><th>Occlusion</th><th>SDF-RegNet</th><th>Fail (&gt;2mm)</th><th>ICP P2P</th><th>ICP P2Plane</th><th>Alert Rate</th></tr>{html_rows}</table>
    </body></html>"""
    (out_path / "validation_report.html").write_text(html_report, encoding="utf-8")
    return summary
