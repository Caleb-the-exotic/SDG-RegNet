from __future__ import annotations

import asyncio
from pathlib import Path
import time
from typing import Any
import numpy as np
from fastapi import FastAPI, File, Request, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles

from sdfreg.config import load_config
from sdfreg.data.femur import FemurReference, build_femur_reference, load_dicom_series, load_mesh_from_bytes
from sdfreg.sdf.model import SDFModel
from sdfreg.sim.camera import simulate_depth_scan
from sdfreg.registration.engine import coarse_init, compute_tre_mm, register_sdf_lm
from sdfreg.registration.baselines import run_icp_baselines
from sdfreg.confidence.monitor import evaluate_confidence, load_calibrated_thresholds
from sdfreg.eval.harness import run_evaluation_suite


def _build_scene_payload(ref: FemurReference, max_verts: int = 2400) -> dict[str, Any]:
    """Return compact mesh vertices/faces (decimated by vertex stride if needed) for 60 fps Three.js."""
    # Send triangle soup or indexed mesh capped cleanly
    step = max(1, len(ref.faces) // 3500)
    faces_sub = ref.faces[::step]
    used_idx, inverse = np.unique(faces_sub.ravel(), return_inverse=True)
    verts_sub = ref.vertices[used_idx]
    norms_sub = ref.normals[used_idx]
    faces_reidx = inverse.reshape(-1, 3)
    return {
        "vertices": np.round(verts_sub, 2).ravel().tolist(),
        "normals": np.round(norms_sub, 3).ravel().tolist(),
        "faces": faces_reidx.ravel().tolist(),
        "targets": np.round(ref.targets, 2).tolist(),
        "target_labels": ref.target_labels,
        "center": np.round(ref.center, 2).tolist(),
        "scale": round(ref.scale, 2),
        "source_label": ref.source_label,
    }


def create_app(config_path: str | Path = "config.yaml", analytic_only: bool = False) -> FastAPI:
    cfg = load_config(config_path)
    ref_holder: dict[str, Any] = {
        "ref": build_femur_reference(
            shape=tuple(cfg["data"]["volume_shape"]),
            voxel_size_mm=cfg["data"]["voxel_size_mm"],
            ct_noise_hu=cfg["data"]["ct_noise_hu"],
            hu_threshold=cfg["data"]["hu_threshold"],
            num_targets=cfg["data"]["num_targets"],
            seed=cfg["seed"],
        )
    }
    sdf_holder: dict[str, SDFModel] = {
        "sdf": SDFModel(
            ref=ref_holder["ref"],
            hidden_dim=cfg["sdf"]["hidden_dim"],
            num_layers=cfg["sdf"]["num_layers"],
            omega_0=cfg["sdf"]["omega_0"],
            analytic_only=analytic_only,
        )
    }
    thresholds = load_calibrated_thresholds(
        Path(cfg["cache_dir"]) / "calibrated_thresholds.json",
        defaults=cfg["confidence"],
    )
    eval_state: dict[str, bool] = {"has_live_eval": False}

    def _activate_new_reference(new_ref: FemurReference) -> dict[str, Any]:
        ref_holder["ref"] = new_ref
        sdf_holder["sdf"] = SDFModel(
            ref=new_ref,
            hidden_dim=cfg["sdf"]["hidden_dim"],
            num_layers=cfg["sdf"]["num_layers"],
            omega_0=cfg["sdf"]["omega_0"],
            analytic_only=analytic_only,
        )
        eval_state["has_live_eval"] = False
        metrics = sdf_holder["sdf"].train_or_load(None, epochs=cfg["sdf"]["epochs"], seed=cfg["seed"])
        return {"ok": True, "scene": _build_scene_payload(new_ref), "sdf_metrics": metrics}

    app = FastAPI(title="SDF-RegNet")
    dist_dir = Path("web/dist")
    if (dist_dir / "assets").exists():
        app.mount("/assets", StaticFiles(directory=str(dist_dir / "assets")), name="assets")

    @app.get("/", response_class=HTMLResponse)
    def index() -> str:
        idx_file = dist_dir / "index.html"
        if idx_file.exists():
            return idx_file.read_text(encoding="utf-8")
        return "<h1>SDF-RegNet</h1><p>Build frontend via <code>cd web && npm run build</code>.</p>"

    @app.get("/api/health")
    def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "source_label": ref_holder["ref"].source_label,
            "sdf_ready": bool(sdf_holder["sdf"].train_metrics),
            "sdf_metrics": sdf_holder["sdf"].train_metrics,
        }

    @app.post("/api/upload")
    async def upload_mesh(request: Request, filename: str = "upload.stl") -> JSONResponse:
        raw = await request.body()
        try:
            lower = filename.lower()
            if lower.endswith(".nii") or lower.endswith(".nii.gz"):
                tmp = Path(cfg["cache_dir"]) / Path(filename).name
                tmp.parent.mkdir(parents=True, exist_ok=True)
                tmp.write_bytes(raw)
                new_ref = build_femur_reference(nifti_path=tmp, num_targets=cfg["data"]["num_targets"], seed=cfg["seed"])
            elif lower.endswith(".dcm") or lower.endswith(".zip"):
                new_ref = load_dicom_series(
                    [(filename, raw)],
                    hu_threshold=cfg["data"]["hu_threshold"],
                    num_targets=cfg["data"]["num_targets"],
                    seed=cfg["seed"],
                )
            else:
                new_ref = load_mesh_from_bytes(raw, filename, num_targets=cfg["data"]["num_targets"], seed=cfg["seed"])
            return JSONResponse(_activate_new_reference(new_ref))
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)

    @app.post("/api/upload/dicom")
    async def upload_dicom_series(files: list[UploadFile] = File(...)) -> JSONResponse:
        try:
            dicom_inputs: list[tuple[str, bytes]] = []
            for f in files:
                dicom_inputs.append((f.filename or "slice.dcm", await f.read()))
            new_ref = load_dicom_series(
                dicom_inputs,
                hu_threshold=cfg["data"]["hu_threshold"],
                num_targets=cfg["data"]["num_targets"],
                seed=cfg["seed"],
            )
            return JSONResponse(_activate_new_reference(new_ref))
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)

    @app.get("/api/eval/export")
    def export_eval(fmt: str = "json"):
        if not eval_state["has_live_eval"]:
            return JSONResponse({"error": "No live evaluation results yet. Run validation first."}, status_code=404)
        out_dir = Path(cfg["output_dir"])
        if fmt == "csv" and (out_dir / "eval_results.csv").exists():
            return FileResponse(str(out_dir / "eval_results.csv"), media_type="text/csv", filename="eval_results.csv")
        if fmt == "html" and (out_dir / "validation_report.html").exists():
            return HTMLResponse((out_dir / "validation_report.html").read_text(encoding="utf-8"))
        if (out_dir / "eval_summary.json").exists():
            return PlainTextResponse((out_dir / "eval_summary.json").read_text(encoding="utf-8"), media_type="application/json")
        return JSONResponse({"error": "No live evaluation results yet. Run validation first."}, status_code=404)

    @app.websocket("/ws")
    async def ws_endpoint(ws: WebSocket) -> None:
        await ws.accept()
        state: dict[str, Any] = {"T_est": None, "eval_cancel": False}
        loop = asyncio.get_running_loop()

        try:
            while True:
                msg = await ws.receive_json()
                action = msg.get("action", "run")

                if action == "init":
                    sdf_model = sdf_holder["sdf"]
                    ref = ref_holder["ref"]
                    cache_file = Path(cfg["cache_dir"]) / "femur_sdf.pt"

                    if not sdf_model.train_metrics:
                        def _on_epoch(ep: int, total: int, loss: float, surf_err: float) -> None:
                            sl = sdf_model.query_slice_2d(0.0, res=36)
                            fut = asyncio.run_coroutine_threadsafe(
                                ws.send_json({
                                    "type": "training_progress",
                                    "epoch": ep,
                                    "total_epochs": total,
                                    "loss": round(loss, 5),
                                    "surface_error_mm": round(surf_err, 4),
                                    "loss_history": sdf_model.loss_history,
                                    "slice": sl,
                                }),
                                loop,
                            )
                            fut.result(timeout=5.0)

                        metrics = await asyncio.to_thread(
                            sdf_model.train_or_load,
                            cache_file,
                            cfg["sdf"]["epochs"],
                            cfg["sdf"]["batch_size"],
                            cfg["sdf"]["lr"],
                            cfg["sdf"]["eikonal_weight"],
                            cfg["sdf"]["normal_weight"],
                            cfg["seed"],
                            bool(msg.get("force_retrain", False)),
                            _on_epoch,
                        )
                    else:
                        metrics = sdf_model.train_metrics

                    sl = sdf_model.query_slice_2d(0.0, res=44)
                    await ws.send_json({
                        "type": "ready",
                        "scene": _build_scene_payload(ref),
                        "sdf_metrics": metrics,
                        "loss_history": sdf_model.loss_history,
                        "slice": sl,
                    })

                elif action == "sdf_slice":
                    z_off = float(msg.get("z_offset_mm", 0.0))
                    sl = sdf_holder["sdf"].query_slice_2d(z_off, res=44)
                    await ws.send_json({"type": "sdf_slice", "slice": sl})

                elif action == "run":
                    ref = ref_holder["ref"]
                    sdf_model = sdf_holder["sdf"]
                    az = float(msg.get("azimuth_deg", cfg["simulator"]["default_azimuth_deg"]))
                    el = float(msg.get("elevation_deg", cfg["simulator"]["default_elevation_deg"]))
                    occl = float(msg.get("occlusion_pct", cfg["simulator"]["default_occlusion_pct"]))
                    noise = float(msg.get("noise_mm", cfg["simulator"]["default_noise_mm"]))
                    outliers = float(msg.get("outlier_ratio", cfg["simulator"]["default_outlier_ratio"]))
                    cartilage = float(msg.get("cartilage_offset_mm", cfg["simulator"]["default_cartilage_offset_mm"]))
                    shift = float(msg.get("phantom_shift_mm", 0.0))
                    method = str(msg.get("method", "sdf"))
                    re_reg = bool(msg.get("re_register", False))
                    seed = int(msg.get("seed", cfg["seed"]))
                    tip_offset = float(msg.get("tip_offset_mm", 4.0))

                    t_start = time.perf_counter()
                    scan = simulate_depth_scan(
                        ref,
                        azimuth_deg=az,
                        elevation_deg=el,
                        distance_mm=cfg["simulator"]["camera_distance_mm"],
                        noise_mm=noise,
                        cartilage_offset_mm=cartilage,
                        outlier_ratio=outliers,
                        occlusion_pct=occl,
                        phantom_shift_mm=np.array([shift, 0.0, 0.0]),
                        seed=seed,
                    )

                    # If phantom shifted without explicit re_register, evaluate stale pose to surface alignment loss!
                    if state["T_est"] is not None and not re_reg and abs(shift) > 2.5:
                        T_est = state["T_est"]
                        pts_ct = (T_est[:3, :3] @ scan.points_cam.T).T + T_est[:3, 3]
                        sdf_vals, _ = sdf_model.query_sdf_and_grad(pts_ct)
                        abs_sdf = np.abs(sdf_vals)
                        history = [{
                            "iter": 0,
                            "T": T_est.tolist(),
                            "residual_mm": round(float(np.median(abs_sdf)), 3),
                            "inlier_ratio": round(float(np.mean(abs_sdf < 2.0)), 3),
                            "tre_mm": round(compute_tre_mm(T_est, scan.T_gt_ct_cam, ref.targets), 3),
                        }]
                        T_init = T_est
                    else:
                        if state["T_est"] is None or re_reg:
                            T_init = await asyncio.to_thread(
                                coarse_init,
                                scan.points_cam, ref, sdf_model,
                                cfg["registration"]["voxel_size_fpfh_mm"], seed, scan.normals_cam,
                            )
                        else:
                            T_init = state["T_est"]

                        def _on_iter(entry: dict[str, Any]) -> None:
                            fut = asyncio.run_coroutine_threadsafe(
                                ws.send_json({"type": "reg_iter", **entry}),
                                loop,
                            )
                            fut.result(timeout=5.0)

                        T_est, abs_sdf, history = await asyncio.to_thread(
                            register_sdf_lm,
                            scan.points_cam, scan.normals_cam, sdf_model, T_init, scan.T_gt_ct_cam,
                            cfg["registration"]["huber_delta_mm"],
                            cfg["registration"]["normal_weight"],
                            cfg["registration"]["max_iters"],
                            cfg["registration"]["lm_damping"],
                            True,
                            _on_iter,
                        )
                        # Global fallback if warm-started re-register still has poor fit
                        if re_reg and float(np.median(abs_sdf)) > 2.8:
                            T_glob = await asyncio.to_thread(
                                coarse_init,
                                scan.points_cam, ref, sdf_model,
                                cfg["registration"]["voxel_size_fpfh_mm"], seed + 7, scan.normals_cam,
                            )
                            T_est2, abs_sdf2, hist2 = await asyncio.to_thread(
                                register_sdf_lm,
                                scan.points_cam, scan.normals_cam, sdf_model, T_glob, scan.T_gt_ct_cam,
                                cfg["registration"]["huber_delta_mm"],
                                cfg["registration"]["normal_weight"],
                                cfg["registration"]["max_iters"],
                                cfg["registration"]["lm_damping"],
                                True,
                            )
                            if float(np.median(abs_sdf2)) < float(np.median(abs_sdf)):
                                T_est, abs_sdf, history = T_est2, abs_sdf2, hist2

                        state["T_est"] = T_est

                    pts_ct = (T_est[:3, :3] @ scan.points_cam.T).T + T_est[:3, 3]
                    nrm_ct = (T_est[:3, :3] @ scan.normals_cam.T).T
                    conf = evaluate_confidence(
                        pts_ct, nrm_ct, abs_sdf, ref,
                        high_threshold=thresholds["high_threshold"],
                        marginal_threshold=thresholds["marginal_threshold"],
                        min_coverage=thresholds["min_coverage"],
                        inlier_thresh_mm=cfg["confidence"]["inlier_thresh_mm"],
                        residual_scale_mm=cfg["confidence"]["residual_scale_mm"],
                    )
                    tre_sdf = compute_tre_mm(T_est, scan.T_gt_ct_cam, ref.targets)
                    runtime_ms = (time.perf_counter() - t_start) * 1000.0

                    # Optional baselines for Split View or baseline comparison
                    baselines_out: dict[str, Any] = {}
                    if method in ("icp_p2p", "icp_p2plane", "split"):
                        icp = await asyncio.to_thread(run_icp_baselines, scan.points_cam, scan.normals_cam, ref, T_init)
                        for b_key, b_T in icp.items():
                            b_pts = (b_T[:3, :3] @ scan.points_cam.T).T + b_T[:3, 3]
                            b_sdf, _ = sdf_model.query_sdf_and_grad(b_pts)
                            baselines_out[b_key] = {
                                "tre_mm": round(compute_tre_mm(b_T, scan.T_gt_ct_cam, ref.targets), 3),
                                "T": b_T.tolist(),
                                "residuals": np.round(np.abs(b_sdf), 2).tolist(),
                            }

                    # Virtual tracked instrument tip positioned near observed patch centroid
                    tip_cam = scan.points_cam.mean(axis=0) + np.array([0.0, 0.0, -tip_offset])
                    tip_ct = (T_est[:3, :3] @ tip_cam) + T_est[:3, 3]
                    tip_sdf, _ = sdf_model.query_sdf_and_grad(tip_ct[None, :])

                    await ws.send_json({
                        "type": "step_result",
                        "label": ref.source_label,
                        "method": method,
                        "obs_points_cam": np.round(scan.points_cam, 2).tolist(),
                        "frustum_ct": np.round(scan.frustum_corners_ct, 2).tolist(),
                        "occlusion_blobs": scan.occlusion_blobs_ct,
                        "phantom_shift_mm": shift,
                        "T_est": T_est.tolist(),
                        "T_gt": scan.T_gt_ct_cam.tolist(),
                        "residuals": np.round(abs_sdf, 2).tolist(),
                        "history": history,
                        "baselines": baselines_out,
                        "metrics": {
                            "tre_mm": round(tre_sdf, 3),
                            "confidence": round(conf.confidence, 3),
                            "status": conf.status,
                            "coverage": round(conf.coverage, 3),
                            "normal_entropy": round(conf.normal_entropy, 3),
                            "robust_residual_mm": round(conf.robust_residual_mm, 3),
                            "inlier_ratio": round(conf.inlier_ratio, 3),
                            "iterations": max(1, len(history) - 1),
                            "runtime_ms": round(runtime_ms, 1),
                            "alert_insufficient_coverage": conf.alert_insufficient_coverage,
                            "alert_alignment_lost": conf.alert_alignment_lost,
                            "alert_re_register": conf.alert_re_register,
                        },
                        "tip": {
                            "tip_ct_mm": np.round(tip_ct, 2).tolist(),
                            "signed_distance_mm": round(float(tip_sdf[0]), 2),
                        },
                    })

                elif action == "start_eval":
                    state["eval_cancel"] = False
                    n_trials = max(10, int(msg.get("n_trials", 30)))

                    def _on_prog(done: int, total: int, stage: str) -> bool:
                        fut = asyncio.run_coroutine_threadsafe(
                            ws.send_json({"type": "eval_progress", "done": done, "total": total, "stage": stage}),
                            loop,
                        )
                        fut.result(timeout=5.0)
                        return not state["eval_cancel"]

                    summary = await asyncio.to_thread(
                        run_evaluation_suite,
                        ref_holder["ref"],
                        sdf_holder["sdf"],
                        thresholds,
                        cfg["output_dir"],
                        n_trials,
                        _on_prog,
                    )
                    if not summary.get("cancelled", False):
                        eval_state["has_live_eval"] = True
                    await ws.send_json({"type": "eval_done", "summary": summary})

                elif action == "cancel_eval":
                    state["eval_cancel"] = True

        except WebSocketDisconnect:
            pass

    return app
