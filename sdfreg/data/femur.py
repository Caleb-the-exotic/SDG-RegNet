from __future__ import annotations

from dataclasses import dataclass
import io
from pathlib import Path
import struct
from typing import Any
import zipfile
import numpy as np
from skimage.measure import marching_cubes


@dataclass
class FemurReference:
    vertices: np.ndarray       # (V, 3) mm
    faces: np.ndarray          # (F, 3) int
    normals: np.ndarray        # (V, 3) outward unit normals
    targets: np.ndarray        # (T, 3) held-out surgical targets (posterior condyles + shaft)
    target_labels: list[str]
    center: np.ndarray         # (3,) mm
    scale: float               # mm
    source_label: str          # "SIMULATED / SYNTHETIC PHANTOM" or uploaded filename


def _smin(a: np.ndarray, b: np.ndarray, k: float) -> np.ndarray:
    """Smooth minimum (polynomial) for blending signed distance fields."""
    h = np.clip(0.5 + 0.5 * (a - b) / k, 0.0, 1.0)
    return a * (1.0 - h) + b * h - k * h * (1.0 - h)


def _smax(a: np.ndarray, b: np.ndarray, k: float) -> np.ndarray:
    """Smooth maximum (polynomial) for carving signed distance fields."""
    return -_smin(-a, -b, k)


def _sd_capsule(
    px: np.ndarray,
    py: np.ndarray,
    pz: np.ndarray,
    a: tuple[float, float, float],
    b: tuple[float, float, float],
    r: float,
) -> np.ndarray:
    """Signed distance to a 3D capsule between points a and b with radius r."""
    abx, aby, abz = b[0] - a[0], b[1] - a[1], b[2] - a[2]
    apx, apy, apz = px - a[0], py - a[1], pz - a[2]
    ab_len2 = abx * abx + aby * aby + abz * abz + 1e-12
    t = np.clip((apx * abx + apy * aby + apz * abz) / ab_len2, 0.0, 1.0)
    dx = apx - abx * t
    dy = apy - aby * t
    dz = apz - abz * t
    return np.sqrt(dx * dx + dy * dy + dz * dz) - r


def generate_synthetic_ct_volume(
    shape: tuple[int, int, int] = (88, 88, 88),
    voxel_size_mm: float = 1.6,
    ct_noise_hu: float = 25.0,
    seed: int = 42,
) -> tuple[np.ndarray, np.ndarray]:
    """
    Generate a full anatomical human femur CT volume (HU):
    - Proximal femoral head, angled femoral neck, greater & lesser trochanters (+Z)
    - Slender diaphysis (shaft) with physiological valgus inclination, anterior bow, and linea aspera
    - Distal supracondylar flare, anterior trochlear groove, asymmetric condyles, and posterior intercondylar notch (-Z)
    """
    rng = np.random.default_rng(seed)
    nx, ny, nz = shape
    origin = -0.5 * np.array([nx, ny, nz], dtype=np.float64) * voxel_size_mm
    xs = origin[0] + np.arange(nx) * voxel_size_mm
    ys = origin[1] + np.arange(ny) * voxel_size_mm
    zs = origin[2] + np.arange(nz) * voxel_size_mm
    X, Y, Z = np.meshgrid(xs, ys, zs, indexing="ij")

    # --- 1. Diaphysis / Shaft (Z from -50 to +44) ---
    # Physiological valgus tilt (proximal shaft slightly lateral +X) and gentle anterior bow (+Y)
    cx = 0.055 * (Z + 40.0)
    cy = 2.2 - 0.0009 * (Z - 2.0) ** 2
    dx = X - cx
    dy = Y - cy

    # Proximal intertrochanteric flare (Z > 26) and distal supracondylar flare (Z < -26)
    prox_flare = np.clip((Z - 24.0) / 22.0, 0.0, 1.0) ** 1.5
    dist_flare = np.clip((-24.0 - Z) / 26.0, 0.0, 1.0) ** 1.65
    rx = 6.2 + 4.5 * prox_flare + 11.5 * dist_flare
    ry = 6.4 + 2.5 * prox_flare + 3.0 * dist_flare

    # Subtle posterior linea aspera ridge along mid-shaft
    mid_mask = (1.0 - prox_flare) * (1.0 - dist_flare)
    linea = 1.1 * np.exp(-((dx / 2.8) ** 2)) * np.clip(-dy / 6.0, 0.0, 1.0) * mid_mask
    shaft_ell = np.sqrt((dx / rx) ** 2 + (dy / (ry + linea)) ** 2) - 1.0
    d_shaft = shaft_ell * np.minimum(rx, ry)
    d_shaft = _smax(d_shaft, Z - 44.0, k=3.0)
    d_shaft = _smax(d_shaft, -51.0 - Z, k=3.5)

    # --- 2. Proximal Femur: Head, Neck, Greater & Lesser Trochanters (+Z) ---
    # Femoral Head (medial -X, superior +Z, slightly anterior +Y)
    d_head = np.sqrt((X + 18.0) ** 2 + (Y - 1.8) ** 2 + (Z - 54.0) ** 2) - 9.8

    # Femoral Neck (~130 deg neck-shaft angle connecting head to intertrochanteric shaft)
    d_neck = _sd_capsule(X, Y, Z, (-16.5, 1.5, 52.5), (2.5, 0.5, 35.5), 5.4)

    # Greater Trochanter (prominent lateral bony process)
    d_gt1 = _sd_capsule(X, Y, Z, (6.0, -0.5, 35.0), (11.2, -1.5, 49.0), 7.0)
    d_gt2 = np.sqrt(((X - 10.2) / 5.8) ** 2 + ((Y + 1.5) / 6.8) ** 2 + ((Z - 50.0) / 6.2) ** 2) - 1.0
    d_gt = _smin(d_gt1, d_gt2 * 5.8, k=3.0)

    # Lesser Trochanter (subtle posteromedial prominence below neck)
    d_lt = (
        np.sqrt(((X + 4.5) / 4.2) ** 2 + ((Y + 4.8) / 4.8) ** 2 + ((Z - 30.0) / 4.8) ** 2) - 1.0
    ) * 4.2

    d_prox = _smin(d_neck, d_head, k=2.2)
    d_prox = _smin(d_prox, d_gt, k=4.0)
    d_prox = _smin(d_prox, d_lt, k=3.2)

    # --- 3. Distal Femur: Trochlea, Medial & Lateral Condyles (-Z) ---
    # Anterior trochlear / patellar bridge
    d_troch_bridge = (
        np.sqrt((X / 15.0) ** 2 + ((Y - 3.5) / 8.0) ** 2 + ((Z + 51.5) / 9.5) ** 2) - 1.0
    ) * 8.0

    # Lateral (+X) & Medial (-X) condyles (medial extends slightly further distally)
    d_lat = (
        np.sqrt(((X - 9.8) / 8.0) ** 2 + ((Y + 4.5) / 14.5) ** 2 + ((Z + 50.0) / 10.0) ** 2) - 1.0
    ) * 8.0
    d_med = (
        np.sqrt(((X + 10.2) / 8.2) ** 2 + ((Y + 5.0) / 15.0) ** 2 + ((Z + 51.8) / 10.5) ** 2) - 1.0
    ) * 8.2

    d_dist = _smin(d_lat, d_med, k=3.5)
    d_dist = _smin(d_dist, d_troch_bridge, k=3.5)

    # Combine proximal, shaft, and distal
    sdf = _smin(d_shaft, d_prox, k=4.5)
    sdf = _smin(sdf, d_dist, k=4.5)

    # Anterior trochlear (patellar) groove
    trochlea = np.exp(-((X / 5.2) ** 2 + ((Z + 49.0) / 9.0) ** 2)) * np.clip((Y - 1.0) / 7.0, 0.0, 1.0)
    sdf = sdf + 3.8 * trochlea

    # Deep posterior intercondylar notch/fossa
    d_notch = -(
        np.sqrt((X / 5.2) ** 2 + ((Y + 13.0) / 11.0) ** 2 + ((Z + 53.0) / 8.5) ** 2) - 1.0
    ) * 5.2
    sdf = _smax(sdf, d_notch, k=2.5)

    # Cortical shell (~1250 HU), cancellous core (~600 HU), soft tissue (-220 HU)
    hu = np.where(sdf <= 0.0, 1250.0 - 650.0 * np.clip(-sdf / 7.0, 0.0, 1.0), -220.0)
    if ct_noise_hu > 0.0:
        hu = hu + rng.normal(0.0, ct_noise_hu, size=hu.shape)
    return hu.astype(np.float32), origin


def _select_held_out_targets(verts: np.ndarray, center: np.ndarray, num_targets: int, seed: int) -> tuple[np.ndarray, list[str]]:
    """Pick held-out surgical targets on posterior condyles (Y < center.y - 8) and proximal shaft (Z > center.z + 20)."""
    post_mask = (verts[:, 1] < center[1] - 8.0) & (verts[:, 2] < center[2])
    shaft_mask = verts[:, 2] > center[2] + 18.0
    rng = np.random.default_rng(seed)

    targets: list[np.ndarray] = []
    labels: list[str] = []

    post_pts = verts[post_mask]
    shaft_pts = verts[shaft_mask]
    n_post = max(1, num_targets // 2)
    n_shaft = max(1, num_targets - n_post)

    if len(post_pts) >= n_post:
        idx = rng.choice(len(post_pts), size=n_post, replace=False)
        for p in post_pts[idx]:
            targets.append(p)
            labels.append("Posterior Condyle")
    if len(shaft_pts) >= n_shaft:
        idx = rng.choice(len(shaft_pts), size=n_shaft, replace=False)
        for p in shaft_pts[idx]:
            targets.append(p)
            labels.append("Proximal Shaft")

    if len(targets) < num_targets:
        rem = num_targets - len(targets)
        idx = rng.choice(len(verts), size=rem, replace=False)
        for p in verts[idx]:
            targets.append(p)
            labels.append("Femoral Surface")

    return np.asarray(targets, dtype=np.float64), labels


def _finalize_reference(
    verts: np.ndarray,
    faces: np.ndarray,
    normals: np.ndarray,
    num_targets: int,
    seed: int,
    source_label: str,
) -> FemurReference:
    norms = np.linalg.norm(normals, axis=1, keepdims=True) + 1e-8
    normals = normals / norms
    center = verts.mean(axis=0)
    if np.mean(np.sum((verts - center) * normals, axis=1)) < 0:
        normals = -normals
    scale = float(np.max(np.linalg.norm(verts - center, axis=1)) + 1e-6)
    targets, target_labels = _select_held_out_targets(verts, center, num_targets, seed)
    return FemurReference(
        vertices=verts.astype(np.float64),
        faces=faces.astype(np.int32),
        normals=normals.astype(np.float64),
        targets=targets,
        target_labels=target_labels,
        center=center.astype(np.float64),
        scale=scale,
        source_label=source_label,
    )


def build_femur_reference(
    shape: tuple[int, int, int] = (88, 88, 88),
    voxel_size_mm: float = 1.6,
    ct_noise_hu: float = 25.0,
    hu_threshold: float = 300.0,
    num_targets: int = 8,
    seed: int = 42,
    nifti_path: str | Path | None = None,
) -> FemurReference:
    """Build reference mesh via marching cubes from synthetic CT or optional NIfTI file."""
    source_label = "SIMULATED / SYNTHETIC PHANTOM"
    if nifti_path is not None and Path(nifti_path).exists():
        import nibabel as nib  # type: ignore
        img = nib.load(str(nifti_path))
        vol = img.get_fdata().astype(np.float32)
        zooms = img.header.get_zooms()[:3]
        spacing = (float(zooms[0]), float(zooms[1]), float(zooms[2]))
        origin = -0.5 * np.array(vol.shape[:3], dtype=np.float64) * np.array(spacing)
        source_label = f"USER DATA ({Path(nifti_path).name})"
    else:
        vol, origin = generate_synthetic_ct_volume(shape, voxel_size_mm, ct_noise_hu, seed=seed)
        spacing = (voxel_size_mm, voxel_size_mm, voxel_size_mm)

    verts, faces, normals, _ = marching_cubes(vol, level=hu_threshold, spacing=spacing)
    verts = verts + origin
    return _finalize_reference(verts, faces, normals, num_targets, seed, source_label)


def load_mesh_from_bytes(
    data: bytes,
    filename: str,
    num_targets: int = 8,
    seed: int = 42,
) -> FemurReference:
    """Parse an uploaded binary/ASCII STL file into a FemurReference."""
    if not filename.lower().endswith(".stl"):
        raise ValueError("Only .stl mesh uploads are supported directly without nibabel.")

    # Try binary STL first
    if len(data) >= 84:
        n_tris = struct.unpack("<I", data[80:84])[0]
        if len(data) == 84 + n_tris * 50 and n_tris > 0:
            tri_verts = np.zeros((n_tris * 3, 3), dtype=np.float64)
            tri_norms = np.zeros((n_tris * 3, 3), dtype=np.float64)
            for i in range(n_tris):
                off = 84 + i * 50
                vals = struct.unpack("<12fH", data[off : off + 50])
                n = np.array(vals[0:3], dtype=np.float64)
                for k in range(3):
                    tri_verts[i * 3 + k] = vals[3 + k * 3 : 6 + k * 3]
                    tri_norms[i * 3 + k] = n
            faces = np.arange(n_tris * 3, dtype=np.int32).reshape(-1, 3)
            # Center and scale if units appear to be meters (<1.0)
            span = float(np.ptp(tri_verts, axis=0).max())
            if span < 1.5:
                tri_verts *= 1000.0
            return _finalize_reference(tri_verts, faces, tri_norms, num_targets, seed, f"USER STL ({filename})")

    raise ValueError("Unsupported or malformed STL file.")


def _extract_dicom_datasets(dicom_inputs: list[tuple[str, bytes]]) -> list[Any]:
    """Parse raw .dcm files or .zip archives of .dcm files into pydicom Datasets with pixel data."""
    import pydicom

    datasets: list[Any] = []
    for fname, raw in dicom_inputs:
        lower = fname.lower()
        if lower.endswith(".zip"):
            with zipfile.ZipFile(io.BytesIO(raw)) as zf:
                for member in zf.namelist():
                    if member.endswith("/") or member.startswith("__MACOSX"):
                        continue
                    try:
                        ds = pydicom.dcmread(io.BytesIO(zf.read(member)), force=True)
                        if hasattr(ds, "PixelData"):
                            datasets.append(ds)
                    except Exception:
                        continue
        else:
            ds = pydicom.dcmread(io.BytesIO(raw), force=True)
            if hasattr(ds, "PixelData"):
                datasets.append(ds)
    return datasets


def _slice_sort_key(ds: Any) -> tuple[float, int]:
    """Order DICOM slices anatomically using ImagePositionPatient projected on slice normal, else SliceLocation/InstanceNumber."""
    inst = int(getattr(ds, "InstanceNumber", 0) or 0)
    iop = getattr(ds, "ImageOrientationPatient", None)
    ipp = getattr(ds, "ImagePositionPatient", None)
    if iop is not None and ipp is not None and len(iop) == 6 and len(ipp) == 3:
        row = np.asarray([float(v) for v in iop[:3]], dtype=np.float64)
        col = np.asarray([float(v) for v in iop[3:6]], dtype=np.float64)
        normal = np.cross(row, col)
        pos = np.asarray([float(v) for v in ipp], dtype=np.float64)
        return (float(np.dot(pos, normal)), inst)
    if hasattr(ds, "SliceLocation") and ds.SliceLocation is not None:
        return (float(ds.SliceLocation), inst)
    return (float(inst), inst)


def load_dicom_series(
    dicom_inputs: list[tuple[str, bytes]],
    hu_threshold: float = 300.0,
    num_targets: int = 8,
    seed: int = 42,
) -> FemurReference:
    """
    Reconstruct a 3D bone FemurReference from a raw DICOM (.dcm) series or .zip archive:
    - Parses pixel arrays and converts to Hounsfield Units (RescaleSlope / RescaleIntercept)
    - Sorts slices anatomically and computes 3D voxel spacing (mm)
    - Segments bone via HU threshold and Marching Cubes
    """
    datasets = _extract_dicom_datasets(dicom_inputs)
    if not datasets:
        raise ValueError("No valid DICOM slices with pixel data were found.")

    # Handle single multi-frame DICOM or multi-slice DICOM series
    if len(datasets) == 1 and datasets[0].pixel_array.ndim == 3:
        ds0 = datasets[0]
        arr = ds0.pixel_array.astype(np.float32)
        slope = float(getattr(ds0, "RescaleSlope", 1.0) or 1.0)
        intercept = float(getattr(ds0, "RescaleIntercept", 0.0) or 0.0)
        vol = arr * slope + intercept  # (Z, Y, X)
        vol = np.transpose(vol, (2, 1, 0))  # -> (X, Y, Z)
        ps = getattr(ds0, "PixelSpacing", [1.0, 1.0])
        dy, dx = float(ps[0]), float(ps[1])
        dz = float(getattr(ds0, "SpacingBetweenSlices", getattr(ds0, "SliceThickness", 1.5)) or 1.5)
    else:
        if len(datasets) < 3:
            raise ValueError(f"Need at least 3 DICOM slices for 3D bone reconstruction (got {len(datasets)}).")
        datasets.sort(key=_slice_sort_key)
        slices_hu: list[np.ndarray] = []
        z_positions: list[float] = []
        ref_shape = datasets[0].pixel_array.shape
        for ds in datasets:
            arr = ds.pixel_array
            if arr.shape != ref_shape:
                continue
            slope = float(getattr(ds, "RescaleSlope", 1.0) or 1.0)
            intercept = float(getattr(ds, "RescaleIntercept", 0.0) or 0.0)
            slices_hu.append(arr.astype(np.float32) * slope + intercept)
            z_positions.append(_slice_sort_key(ds)[0])

        if len(slices_hu) < 3:
            raise ValueError("Insufficient matching DICOM slices for 3D reconstruction.")
        vol = np.stack(slices_hu, axis=-1)  # (Y, X, Z)
        vol = np.transpose(vol, (1, 0, 2))  # -> (X, Y, Z)
        ps = getattr(datasets[0], "PixelSpacing", [1.0, 1.0])
        dy, dx = float(ps[0]), float(ps[1])
        diffs = np.diff(z_positions)
        valid_diffs = np.abs(diffs[np.abs(diffs) > 1e-3])
        if len(valid_diffs) > 0:
            dz = float(np.median(valid_diffs))
        else:
            dz = float(getattr(datasets[0], "SliceThickness", 1.5) or 1.5)

    # Downsample high-res clinical CT (>160 in X/Y) so Marching Cubes & Three.js stay fast
    stride_xy = 2 if max(vol.shape[0], vol.shape[1]) > 160 else 1
    stride_z = 2 if vol.shape[2] > 160 else 1
    if stride_xy > 1 or stride_z > 1:
        vol = vol[::stride_xy, ::stride_xy, ::stride_z]
        dx *= stride_xy
        dy *= stride_xy
        dz *= stride_z

    if float(vol.max()) <= hu_threshold or float(vol.min()) >= hu_threshold:
        raise ValueError(
            f"Bone threshold {hu_threshold} HU is outside volume range [{float(vol.min()):.1f}, {float(vol.max()):.1f}] HU."
        )

    verts, faces, normals, _ = marching_cubes(vol, level=hu_threshold, spacing=(dx, dy, dz))
    verts = verts - verts.mean(axis=0)
    return _finalize_reference(
        verts, faces, normals, num_targets, seed, f"USER DICOM ({vol.shape[2]} slices)"
    )


def load_dicom_directory(
    dir_path: str | Path,
    hu_threshold: float = 300.0,
    num_targets: int = 8,
    seed: int = 42,
) -> FemurReference:
    """Load all .dcm files from a directory into a 3D FemurReference."""
    p = Path(dir_path)
    files = sorted(f for f in p.iterdir() if f.is_file() and f.suffix.lower() == ".dcm")
    if not files:
        raise ValueError(f"No .dcm files found in {p}")
    return load_dicom_series([(f.name, f.read_bytes()) for f in files], hu_threshold=hu_threshold, num_targets=num_targets, seed=seed)
