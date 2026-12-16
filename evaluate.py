from __future__ import annotations

from pathlib import Path
from sdfreg.config import load_config
from sdfreg.data.femur import build_femur_reference
from sdfreg.sdf.model import SDFModel
from sdfreg.confidence.monitor import load_calibrated_thresholds
from sdfreg.eval.harness import run_evaluation_suite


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
    thresh = load_calibrated_thresholds(Path(cfg["cache_dir"]) / "calibrated_thresholds.json", defaults=cfg["confidence"])

    summary = run_evaluation_suite(ref, sdf, thresh, out_dir=cfg["output_dir"], n_trials=50)
    print("Evaluation complete (N=50/condition). Summary written to outputs/eval_summary.json")
    print("Alert precision:", summary["alert_precision"], "Alert recall:", summary["alert_recall"])


if __name__ == "__main__":
    main()
