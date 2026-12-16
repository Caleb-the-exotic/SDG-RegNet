from __future__ import annotations

from dataclasses import dataclass
import numpy as np

from sdfreg.data.femur import FemurReference


@dataclass
class SimulatedScan:
    points_cam: np.ndarray              # (N, 3) observed depth cloud in camera coords (mm)
    normals_cam: np.ndarray             # (N, 3) observed unit normals in camera coords
    T_gt_ct_cam: np.ndarray             # (4, 4) ground-truth transform mapping cam -> CT
    T_cam_pose_ct: np.ndarray           # (4, 4) virtual camera pose in CT frame
    frustum_corners_ct: np.ndarray      # (5, 3) [eye, tl, tr, br, bl] in CT coords
    occlusion_blobs_ct: list[dict[str, object]]  # blocker spheres in CT frame


def _look_at(eye: np.ndarray, target: np.ndarray) -> np.ndarray:
    z_cam = target - eye
    z_cam = z_cam / (np.linalg.norm(z_cam) + 1e-8)
    up = np.array([0.0, 0.0, 1.0])
    if abs(np.dot(z_cam, up)) > 0.98:
        up = np.array([0.0, 1.0, 0.0])
    x_cam = np.cross(up, z_cam)
    x_cam = x_cam / (np.linalg.norm(x_cam) + 1e-8)
    y_cam = np.cross(z_cam, x_cam)

    T = np.eye(4, dtype=np.float64)
    T[:3, 0] = x_cam
    T[:3, 1] = y_cam
    T[:3, 2] = z_cam
    T[:3, 3] = eye
    return T


def simulate_depth_scan(
    ref: FemurReference,
    azimuth_deg: float = 15.0,
    elevation_deg: float = 20.0,
    distance_mm: float = 175.0,
    noise_mm: float = 0.35,
    cartilage_offset_mm: float = 0.6,
    outlier_ratio: float = 0.03,
    occlusion_pct: float = 20.0,
    phantom_shift_mm: np.ndarray | None = None,
    phantom_rot_deg: np.ndarray | None = None,
    max_points: int = 1800,
    seed: int = 42,
) -> SimulatedScan:
    """
    Virtual structured-light camera simulator:
    - Hidden-point visibility culling (front-facing + ray-direction angular z-buffer)
    - Blob occlusion simulating surgical retractors/blood
    - Systematic cartilage/soft-tissue normal offset
    - Gaussian sensor noise & gross outliers
    """
    rng = np.random.default_rng(seed)
    az = np.deg2rad(azimuth_deg)
    el = np.deg2rad(elevation_deg)
    eye = ref.center + distance_mm * np.array([
        np.cos(el) * np.sin(az),
        -np.cos(el) * np.cos(az),
        np.sin(el),
    ])
    T_cam_pose_ct = _look_at(eye, ref.center)

    # Frustum geometry in CT frame (for 3D visualizer)
    near_z = 95.0
    half_w = 52.0
    half_h = 40.0
    corners_cam = np.array([
        [0.0, 0.0, 0.0],
        [-half_w, -half_h, near_z],
        [half_w, -half_h, near_z],
        [half_w, half_h, near_z],
        [-half_w, half_h, near_z],
    ], dtype=np.float64)
    frustum_corners_ct = (T_cam_pose_ct[:3, :3] @ corners_cam.T).T + T_cam_pose_ct[:3, 3]

    T_phantom = np.eye(4, dtype=np.float64)
    if phantom_rot_deg is not None:
        rx, ry, rz = np.deg2rad(phantom_rot_deg)
        Rx = np.array([[1, 0, 0], [0, np.cos(rx), -np.sin(rx)], [0, np.sin(rx), np.cos(rx)]])
        Ry = np.array([[np.cos(ry), 0, np.sin(ry)], [0, 1, 0], [-np.sin(ry), 0, np.cos(ry)]])
        Rz = np.array([[np.cos(rz), -np.sin(rz), 0], [np.sin(rz), np.cos(rz), 0], [0, 0, 1]])
        T_phantom[:3, :3] = Rz @ Ry @ Rx
    if phantom_shift_mm is not None:
        T_phantom[:3, 3] = phantom_shift_mm

    T_gt_ct_cam = T_phantom @ T_cam_pose_ct
    T_cam_ct = np.linalg.inv(T_gt_ct_cam)

    verts_cam = (T_cam_ct[:3, :3] @ ref.vertices.T).T + T_cam_ct[:3, 3]
    norms_cam = (T_cam_ct[:3, :3] @ ref.normals.T).T

    # Front-facing & frustum visibility + coarse z-buffer self-occlusion
    view_dirs = -verts_cam / (np.linalg.norm(verts_cam, axis=1, keepdims=True) + 1e-8)
    cos_inc = np.sum(norms_cam * view_dirs, axis=1)
    u = verts_cam[:, 0] / (verts_cam[:, 2] + 1e-6)
    v = verts_cam[:, 1] / (verts_cam[:, 2] + 1e-6)
    visible = (cos_inc > 0.25) & (verts_cam[:, 2] > 40.0) & (np.abs(u) < 0.65) & (np.abs(v) < 0.55)

    vis_idx = np.where(visible)[0]
    if len(vis_idx) > 0:
        # Angular z-buffer to remove back-surface points peeking through
        pts_v = verts_cam[vis_idx]
        bu = np.floor((u[vis_idx] + 0.65) * 45).astype(int)
        bv = np.floor((v[vis_idx] + 0.55) * 45).astype(int)
        order = np.argsort(pts_v[:, 2])
        seen: dict[tuple[int, int], float] = {}
        kept_vis: list[int] = []
        for k in order:
            key = (int(bu[k]), int(bv[k]))
            z_k = float(pts_v[k, 2])
            if key not in seen or z_k < seen[key] + 3.0:
                seen[key] = min(seen.get(key, z_k), z_k)
                kept_vis.append(int(vis_idx[k]))
        vis_idx = np.array(kept_vis, dtype=np.int32)

    pts = verts_cam[vis_idx]
    nrm = norms_cam[vis_idx]

    if len(pts) > max_points:
        idx = rng.choice(len(pts), size=max_points, replace=False)
        pts, nrm = pts[idx], nrm[idx]

    # Blob occlusion simulating surgical retractors/blood
    occlusion_blobs_ct: list[dict[str, object]] = []
    if occlusion_pct > 0.0 and len(pts) > 30:
        occl_center_cam = pts[rng.integers(0, len(pts))]
        dists = np.linalg.norm(pts - occl_center_cam, axis=1)
        radius = float(np.percentile(dists, float(np.clip(occlusion_pct, 0.0, 92.0))))
        keep = dists >= radius
        if np.sum(keep) >= 24:
            pts, nrm = pts[keep], nrm[keep]
            c_ct = (T_gt_ct_cam[:3, :3] @ occl_center_cam) + T_gt_ct_cam[:3, 3]
            occlusion_blobs_ct.append({"center": np.round(c_ct, 2).tolist(), "radius": round(radius, 2)})

    # Systematic cartilage/soft-tissue offset along normal + Gaussian noise
    pts = pts + cartilage_offset_mm * nrm
    pts = pts + rng.normal(0.0, noise_mm, size=pts.shape)

    # Gross outliers
    n_out = int(len(pts) * float(np.clip(outlier_ratio, 0.0, 0.5)))
    if n_out > 0:
        out_idx = rng.choice(len(pts), size=n_out, replace=False)
        pts[out_idx] += rng.normal(0.0, 12.0, size=(n_out, 3))

    return SimulatedScan(
        points_cam=pts.astype(np.float64),
        normals_cam=nrm.astype(np.float64),
        T_gt_ct_cam=T_gt_ct_cam,
        T_cam_pose_ct=T_cam_pose_ct,
        frustum_corners_ct=frustum_corners_ct,
        occlusion_blobs_ct=occlusion_blobs_ct,
    )
