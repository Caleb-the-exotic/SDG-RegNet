from __future__ import annotations

from sdfreg.data.femur import build_femur_reference
from sdfreg.sdf.model import SDFModel


def test_analytic_sdf_accuracy() -> None:
    ref = build_femur_reference(shape=(48, 48, 48), voxel_size_mm=3.0, seed=42)
    sdf = SDFModel(ref, analytic_only=True)
    vals, grads = sdf.query_sdf_and_grad(ref.vertices[:100])
    assert abs(vals).max() < 1e-6
    assert grads.shape == (100, 3)


def test_neural_sdf_trains_and_caches(tmp_path) -> None:
    ref = build_femur_reference(shape=(48, 48, 48), voxel_size_mm=3.0, seed=42)
    sdf = SDFModel(ref, hidden_dim=64, num_layers=3, analytic_only=False)
    cache_file = tmp_path / "femur_sdf.pt"
    metrics = sdf.train_or_load(cache_file, epochs=6, batch_size=1024, seed=42)
    assert cache_file.exists()
    assert metrics["surface_error_mm"] < 5.0
    sl = sdf.query_slice_2d(0.0, res=16)
    assert len(sl["values"]) == 16
