from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
import numpy as np
from scipy.spatial import cKDTree

from sdfreg.data.femur import FemurReference


@dataclass
class ConfidenceReport:
    confidence: float
    status: str  # "HIGH" | "MARGINAL" | "LOW"
    coverage: float
    normal_entropy: float
    robust_residual_mm: float
    inlier_ratio: float
    alert_insufficient_coverage: bool
    alert_alignment_lost: bool
    alert_re_register: bool


def compute_normal_entropy(normals: np.ndarray, n_bins: int = 12) -> float:
    """Normalized Shannon entropy of unit normal directions over spherical bins."""
    if len(normals) < 5:
        return 0.0
    az = np.arctan2(normals[:, 1], normals[:, 0])
    el = np.arcsin(np.clip(normals[:, 2], -1.0, 1.0))
    hist, _, _ = np.histogram2d(az, el, bins=n_bins, range=[[-np.pi, np.pi], [-np.pi / 2, np.pi / 2]])
    p = hist.ravel()
    p = p[p > 0] / np.sum(p)
    ent = -np.sum(p * np.log(p + 1e-12))
    return float(ent / np.log(n_bins * n_bins))


def load_calibrated_thresholds(
    path: str | Path = "cache/calibrated_thresholds.json",
    defaults: dict[str, float] | None = None,
) -> dict[str, float]:
    out = {"high_threshold": 0.72, "marginal_threshold": 0.46, "min_coverage": 0.12}
    if defaults:
        out.update({k: float(v) for k, v in defaults.items() if k in out})
    p = Path(path)
    if p.exists():
        data = json.loads(p.read_text(encoding="utf-8"))
        out.update({k: float(v) for k, v in data.items() if k in out})
    return out


def evaluate_confidence(
    pts_ct: np.ndarray,
    nrm_ct: np.ndarray,
    abs_sdf_mm: np.ndarray,
    ref: FemurReference,
    high_threshold: float = 0.72,
    marginal_threshold: float = 0.46,
    min_coverage: float = 0.12,
    inlier_thresh_mm: float = 2.0,
    residual_scale_mm: float = 2.5,
) -> ConfidenceReport:
    """Compute coverage, normal entropy, robust residual, inlier ratio, and calibrated status."""
    if len(pts_ct) == 0:
        return ConfidenceReport(0.0, "LOW", 0.0, 0.0, 999.0, 0.0, True, True, True)

    tree = cKDTree(pts_ct)
    dists, _ = tree.query(ref.vertices)
    coverage = float(np.mean(dists < 4.5))
    normal_entropy = compute_normal_entropy(nrm_ct)
    inlier_ratio = float(np.mean(abs_sdf_mm < inlier_thresh_mm))
    robust_residual_mm = float(np.median(abs_sdf_mm))

    res_score = float(np.exp(-robust_residual_mm / residual_scale_mm))
    cov_score = float(np.clip(coverage / 0.28, 0.0, 1.0))
    ent_score = float(np.clip(normal_entropy / 0.55, 0.0, 1.0))
    conf = float(np.clip(0.40 * res_score + 0.25 * inlier_ratio + 0.20 * cov_score + 0.15 * ent_score, 0.0, 1.0))

    alert_cov = coverage < min_coverage
    if conf >= high_threshold and not alert_cov:
        status = "HIGH"
    elif conf >= marginal_threshold and not alert_cov:
        status = "MARGINAL"
    else:
        status = "LOW"

    alert_lost = (status == "LOW") or (robust_residual_mm > 3.5) or (inlier_ratio < 0.35)
    return ConfidenceReport(
        confidence=conf,
        status=status,
        coverage=coverage,
        normal_entropy=normal_entropy,
        robust_residual_mm=robust_residual_mm,
        inlier_ratio=inlier_ratio,
        alert_insufficient_coverage=alert_cov,
        alert_alignment_lost=alert_lost,
        alert_re_register=alert_cov or alert_lost,
    )
