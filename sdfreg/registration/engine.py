from __future__ import annotations

from typing import Any
import numpy as np
from scipy.spatial.transform import Rotation

from sdfreg.data.femur import FemurReference
from sdfreg.sdf.model import SDFModel


def _se3_exp(xi: np.ndarray) -> np.ndarray:
    T = np.eye(4, dtype=np.float64)
    T[:3, :3] = Rotation.from_rotvec(xi[:3]).as_matrix()
    T[:3, 3] = xi[3:]
    return T


def _huber_weights(r: np.ndarray, delta: float) -> np.ndarray:
    abs_r = np.abs(r)
    return np.where(abs_r <= delta, 1.0, delta / (abs_r + 1e-8))


def _so3_and_pca_candidates(pts_cam: np.ndarray, nrm_cam: np.ndarray, ref: FemurReference) -> list[np.ndarray]:
    """Generate PCA and viewpoint-shell coarse pose candidates using outward patch normals."""
    c_src = pts_cam.mean(axis=0)
    n_src = nrm_cam.mean(axis=0)
    n_src = n_src / (np.linalg.norm(n_src) + 1e-8)

    _, _, vh_src = np.linalg.svd(pts_cam - c_src, full_matrices=False)
    _, _, vh_tgt = np.linalg.svd(ref.vertices - ref.center, full_matrices=False)
    U_src = vh_src.T
    U_tgt = vh_tgt.T

    candidates: list[np.ndarray] = []
    for s0 in (1.0, -1.0):
        for s1 in (1.0, -1.0):
            S = np.diag([s0, s1, 1.0])
            R = U_tgt @ S @ U_src.T
            if np.linalg.det(R) < 0:
                S[2, 2] = -1.0
                R = U_tgt @ S @ U_src.T
            n_rot = R @ n_src
            for offset in (0.0, 14.0):
                T = np.eye(4, dtype=np.float64)
                T[:3, :3] = R
                T[:3, 3] = (ref.center + offset * n_rot) - R @ c_src
                candidates.append(T)

    # Multi-view coarse SO(3) shell aligned with patch outward normal
    for az_deg in range(0, 360, 45):
        for el_deg in (-10.0, 20.0, 50.0):
            az, el = np.deg2rad(az_deg), np.deg2rad(el_deg)
            dir_ct = np.array([np.cos(el) * np.sin(az), -np.cos(el) * np.cos(az), np.sin(el)])
            R_align = Rotation.align_vectors([dir_ct], [n_src])[0].as_matrix()
            for roll_deg in (0.0, 90.0, 180.0, 270.0):
                R_roll = Rotation.from_rotvec(np.deg2rad(roll_deg) * dir_ct).as_matrix()
                R = R_roll @ R_align
                T = np.eye(4, dtype=np.float64)
                T[:3, :3] = R
                T[:3, 3] = (ref.center + 14.0 * dir_ct) - R @ c_src
                candidates.append(T)
    return candidates


def coarse_init(
    pts_cam: np.ndarray,
    ref: FemurReference,
    sdf_model: SDFModel,
    voxel_size: float = 4.5,
    seed: int = 42,
    nrm_cam: np.ndarray | None = None,
) -> np.ndarray:
    """Coarse 6-DoF initialization combining FPFH+RANSAC (Open3D) and SO(3)/PCA multi-start scored by SDF + normals."""
    if nrm_cam is None:
        nrm_cam = -pts_cam / (np.linalg.norm(pts_cam, axis=1, keepdims=True) + 1e-8)

    candidates: list[np.ndarray] = _so3_and_pca_candidates(pts_cam, nrm_cam, ref)

    try:
        import open3d as o3d
        o3d.utility.random.seed(seed)

        src = o3d.geometry.PointCloud()
        src.points = o3d.utility.Vector3dVector(pts_cam)
        src_down = src.voxel_down_sample(voxel_size)
        if len(src_down.points) >= 15:
            src_down.estimate_normals(o3d.geometry.KDTreeSearchParamHybrid(radius=voxel_size * 2.5, max_nn=30))
            src_fpfh = o3d.pipelines.registration.compute_fpfh_feature(
                src_down, o3d.geometry.KDTreeSearchParamHybrid(radius=voxel_size * 5.0, max_nn=100)
            )
            tgt = o3d.geometry.PointCloud()
            tgt.points = o3d.utility.Vector3dVector(ref.vertices)
            tgt.normals = o3d.geometry.Vector3dVector(ref.normals)
            tgt_down = tgt.voxel_down_sample(voxel_size)
            tgt_down.estimate_normals(o3d.geometry.KDTreeSearchParamHybrid(radius=voxel_size * 2.5, max_nn=30))
            tgt_fpfh = o3d.pipelines.registration.compute_fpfh_feature(
                tgt_down, o3d.geometry.KDTreeSearchParamHybrid(radius=voxel_size * 5.0, max_nn=100)
            )
            res = o3d.pipelines.registration.registration_ransac_based_on_feature_matching(
                src_down, tgt_down, src_fpfh, tgt_fpfh, False, voxel_size * 2.2,
                o3d.pipelines.registration.TransformationEstimationPointToPoint(False), 3,
                [
                    o3d.pipelines.registration.CorrespondenceCheckerBasedOnEdgeLength(0.9),
                    o3d.pipelines.registration.CorrespondenceCheckerBasedOnDistance(voxel_size * 2.2),
                ],
                o3d.pipelines.registration.RANSACConvergenceCriteria(40000, 0.999),
            )
            candidates.insert(0, np.array(res.transformation, dtype=np.float64))
    except Exception:
        pass

    step = max(1, len(pts_cam) // 60)
    sub_p = pts_cam[::step]
    sub_n = nrm_cam[::step]
    m = len(sub_p)

    # Batch all candidates in a single SDF query for speed
    batch_p = np.vstack([(T[:3, :3] @ sub_p.T).T + T[:3, 3] for T in candidates])
    batch_n = np.vstack([(T[:3, :3] @ sub_n.T).T for T in candidates])
    sdf_all, grads_all = sdf_model.query_sdf_and_grad(batch_p)

    scored: list[tuple[float, np.ndarray]] = []
    for i, T in enumerate(candidates):
        s_i = sdf_all[i * m : (i + 1) * m]
        g_i = grads_all[i * m : (i + 1) * m]
        n_i = batch_n[i * m : (i + 1) * m]
        n_err = 1.0 - np.sum(n_i * g_i, axis=1)
        score = float(np.median(np.abs(s_i)) + 6.0 * np.median(n_err))
        scored.append((score, T))

    scored.sort(key=lambda x: x[0])
    # Quick LM screening on top 4 candidates
    step2 = max(1, len(pts_cam) // 160)
    sub2_p, sub2_n = pts_cam[::step2], nrm_cam[::step2]
    best_T = scored[0][1]
    best_cost = float("inf")
    for _, T_cand in scored[:4]:
        T_ref, abs_s, _ = register_sdf_lm(sub2_p, sub2_n, sdf_model, T_cand, max_iters=10)
        pts_ct = (T_ref[:3, :3] @ sub2_p.T).T + T_ref[:3, 3]
        nrm_ct = (T_ref[:3, :3] @ sub2_n.T).T
        _, grads = sdf_model.query_sdf_and_grad(pts_ct)
        c = float(np.median(abs_s) + 5.0 * np.median(1.0 - np.sum(nrm_ct * grads, axis=1)))
        if c < best_cost:
            best_cost = c
            best_T = T_ref
    return best_T


def compute_tre_mm(T_est: np.ndarray, T_gt: np.ndarray, targets_ct: np.ndarray) -> float:
    """Mean Target Registration Error (mm) at held-out surgical targets."""
    T_err = T_est @ np.linalg.inv(T_gt)
    moved = (T_err[:3, :3] @ targets_ct.T).T + T_err[:3, 3]
    return float(np.mean(np.linalg.norm(moved - targets_ct, axis=1)))


def register_sdf_lm(
    pts_cam: np.ndarray,
    nrm_cam: np.ndarray,
    sdf_model: SDFModel,
    T_init: np.ndarray,
    T_gt: np.ndarray | None = None,
    huber_delta: float = 2.0,
    normal_weight: float = 0.35,
    max_iters: int = 30,
    damping: float = 1e-2,
    record_history: bool = False,
    on_iter=None,
) -> tuple[np.ndarray, np.ndarray, list[dict[str, Any]]]:
    """
    Refine 6-DoF rigid transform T_ct_cam via Huber-robust SDF + surface-normal alignment
    using Levenberg-Marquardt in se(3).
    """
    T = T_init.copy()
    lam = damping
    history: list[dict[str, Any]] = []

    def _eval(T_cur: np.ndarray) -> tuple[float, np.ndarray]:
        p = (T_cur[:3, :3] @ pts_cam.T).T + T_cur[:3, 3]
        n = (T_cur[:3, :3] @ nrm_cam.T).T
        s, g = sdf_model.query_sdf_and_grad(p)
        abs_s = np.abs(s)
        huber = np.where(abs_s <= huber_delta, 0.5 * s ** 2, huber_delta * (abs_s - 0.5 * huber_delta))
        n_loss = normal_weight * (1.0 - np.sum(n * g, axis=1)) ** 2
        return float(np.mean(huber + n_loss)), abs_s

    cur_cost, cur_abs = _eval(T)
    if record_history:
        entry = {
            "iter": 0,
            "T": T.tolist(),
            "residual_mm": round(float(np.median(cur_abs)), 3),
            "inlier_ratio": round(float(np.mean(cur_abs < 2.0)), 3),
            "tre_mm": round(compute_tre_mm(T, T_gt, sdf_model.ref.targets), 3) if T_gt is not None else None,
        }
        history.append(entry)
        if on_iter is not None:
            on_iter(entry)

    for it in range(1, max_iters + 1):
        pts_ct = (T[:3, :3] @ pts_cam.T).T + T[:3, 3]
        nrm_ct = (T[:3, :3] @ nrm_cam.T).T
        sdf_vals, grads = sdf_model.query_sdf_and_grad(pts_ct)

        w = _huber_weights(sdf_vals, huber_delta)
        sw = np.sqrt(w)[:, None]

        J_sdf = np.hstack([np.cross(pts_ct, grads), grads])
        n_dot_g = np.sum(nrm_ct * grads, axis=1)
        snw = np.sqrt(normal_weight)
        r_nrm = snw * (1.0 - n_dot_g)
        J_nrm = np.hstack([-snw * np.cross(nrm_ct, grads), np.zeros((len(pts_ct), 3))])

        J = np.vstack([sw * J_sdf, J_nrm])
        r = np.concatenate([np.sqrt(w) * sdf_vals, r_nrm])

        H = J.T @ J
        diag = np.diag(np.diag(H) + 1e-6)
        b = -J.T @ r
        try:
            xi = np.linalg.solve(H + lam * diag, b)
        except np.linalg.LinAlgError:
            break

        T_cand = _se3_exp(xi) @ T
        cand_cost, cand_abs = _eval(T_cand)
        if cand_cost < cur_cost:
            T = T_cand
            cur_cost = cand_cost
            cur_abs = cand_abs
            lam = max(lam * 0.5, 1e-5)
            if record_history:
                entry = {
                    "iter": it,
                    "T": T.tolist(),
                    "residual_mm": round(float(np.median(cur_abs)), 3),
                    "inlier_ratio": round(float(np.mean(cur_abs < 2.0)), 3),
                    "tre_mm": round(compute_tre_mm(T, T_gt, sdf_model.ref.targets), 3) if T_gt is not None else None,
                }
                history.append(entry)
                if on_iter is not None:
                    on_iter(entry)
            if np.linalg.norm(xi) < 1e-4:
                break
        else:
            lam = min(lam * 5.0, 1e4)

    pts_ct = (T[:3, :3] @ pts_cam.T).T + T[:3, 3]
    final_sdf, _ = sdf_model.query_sdf_and_grad(pts_ct)
    return T, np.abs(final_sdf), history
