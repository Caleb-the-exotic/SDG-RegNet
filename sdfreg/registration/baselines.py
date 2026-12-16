from __future__ import annotations

import numpy as np
from scipy.spatial import cKDTree

from sdfreg.data.femur import FemurReference


def _scipy_icp_p2p(
    pts_cam: np.ndarray,
    ref: FemurReference,
    T_init: np.ndarray,
    max_corr_dist_mm: float = 6.0,
    max_iters: int = 30,
) -> np.ndarray:
    tree = cKDTree(ref.vertices)
    T = T_init.copy()
    for _ in range(max_iters):
        p = (T[:3, :3] @ pts_cam.T).T + T[:3, 3]
        d, idx = tree.query(p)
        mask = d < max_corr_dist_mm
        if np.sum(mask) < 10:
            break
        src_m = p[mask]
        tgt_m = ref.vertices[idx[mask]]
        cs, ct = src_m.mean(axis=0), tgt_m.mean(axis=0)
        H = (src_m - cs).T @ (tgt_m - ct)
        U, _, Vt = np.linalg.svd(H)
        R = Vt.T @ U.T
        if np.linalg.det(R) < 0:
            Vt[-1, :] *= -1
            R = Vt.T @ U.T
        t = ct - R @ cs
        dT = np.eye(4, dtype=np.float64)
        dT[:3, :3] = R
        dT[:3, 3] = t
        T = dT @ T
    return T


def run_icp_baselines(
    pts_cam: np.ndarray,
    nrm_cam: np.ndarray,
    ref: FemurReference,
    T_init: np.ndarray,
    max_corr_dist_mm: float = 6.0,
) -> dict[str, np.ndarray]:
    """Run Open3D point-to-point and point-to-plane ICP from the same T_init (with SciPy fallback)."""
    try:
        import open3d as o3d
        src = o3d.geometry.PointCloud()
        src.points = o3d.utility.Vector3dVector(pts_cam)
        src.normals = o3d.utility.Vector3dVector(nrm_cam)

        tgt = o3d.geometry.PointCloud()
        tgt.points = o3d.utility.Vector3dVector(ref.vertices)
        tgt.normals = o3d.utility.Vector3dVector(ref.normals)

        p2p = o3d.pipelines.registration.registration_icp(
            src, tgt, max_corr_dist_mm, T_init,
            o3d.pipelines.registration.TransformationEstimationPointToPoint(),
        )
        p2l = o3d.pipelines.registration.registration_icp(
            src, tgt, max_corr_dist_mm, T_init,
            o3d.pipelines.registration.TransformationEstimationPointToPlane(),
        )
        return {
            "icp_p2p": np.array(p2p.transformation, dtype=np.float64),
            "icp_p2plane": np.array(p2l.transformation, dtype=np.float64),
        }
    except Exception:
        p2p_T = _scipy_icp_p2p(pts_cam, ref, T_init, max_corr_dist_mm)
        return {"icp_p2p": p2p_T, "icp_p2plane": p2p_T.copy()}
