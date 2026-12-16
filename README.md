# SDF-RegNet — Neural Implicit Signed Distance Field Alignment for Orthopedic Femoral Surface Registration

**Pinless / markerless CT-to-depth registration proof of concept** for the distal femur in navigated knee/hip arthroplasty. Aligns a pre-operative CT-derived bone model to partial intraoperative depth observations without optical tracker pins, fiducial markers, or manual point correspondences.

> **Disclaimer:** **SIMULATED / SYNTHETIC PHANTOM** unless real NIfTI/STL data is uploaded. Software-only proof of concept; not clinically validated and not intended for surgical use.

---

## Architecture

```mermaid
flowchart LR
    CT["Synthetic Distal Femur CT / NIfTI / STL"] --> MC["Marching Cubes Reference Mesh + Held-Out Targets"]
    MC --> SDF["SIREN Neural SDF + Eikonal Loss (Cached PyTorch)"]
    Cam["Virtual Structured-Light Camera (Visibility, Noise, Cartilage, Outliers, Occlusion Blobs)"] --> Init["Coarse Init (PCA + FPFH+RANSAC)"]
    Init --> LM["Huber-Robust SDF + Surface Normal LM (Streamed via WS)"]
    SDF --> LM
    LM --> Conf["Confidence Monitor (Coverage, Normal Entropy, Residual, Inliers -> HIGH / MARGINAL / LOW)"]
    Conf --> Web["FastAPI + WebSocket + Vite/TypeScript/Three.js HUD + Bloom"]
```

---

## Exact Commands to Run, Test & Evaluate

### 1. Run Live Demo (one command, offline-ready using pre-built `web/dist/`)
```powershell
python run.py
```
Opens `http://localhost:8000` (trains and caches the SIREN Neural SDF on first launch with live loss curve and SDF slice progress, then runs the Guided Demo, Lab, and Validation modes).

### 2. Run Unit & API Tests
```powershell
pytest -q
```

### 3. Calibrate Confidence Thresholds on Held-Out Simulated Runs
```powershell
python calibrate_confidence.py
```

### 4. Run Full CLI Evaluation Harness (`N=50` seeded trials/condition)
```powershell
python evaluate.py
```
Generates `outputs/eval_results.csv`, `outputs/eval_summary.json`, and `outputs/validation_report.html`.

### Optional Frontend Rebuild (if modifying `web/src/`)
```powershell
cd web && npm install && npm run build
```

---

## Assumptions
1. **Coordinate units & conventions:** All spatial coordinates, residuals, and Target Registration Errors (TRE) are in millimeters (`mm`). Transforms `T_ct_cam` map camera-frame points into the CT reference frame.
2. **Held-out surgical targets:** TRE is computed exclusively at held-out anatomical points on the **posterior condyles and proximal shaft**, never on the anterior observed patch.
3. **Cartilage/soft-tissue modeling:** Residual articular cartilage is modeled as a uniform outward normal offset rather than spatially varying deformable tissue.
4. **CPU-first execution:** Default SIREN capacity (`hidden_dim=96`, `epochs=32`) and point subsampling are tuned to train in under ~60s on a laptop CPU and render at 60 fps.

## Known Limitations & What Real-Phantom Data Would Change
1. **Synthetic-to-real gap:** Procedural distal femur CT and analytical sensor noise/occlusion do not capture patient osteophytes, bone defects, specular reflections, or camera calibration drift.
2. **No physical phantom validation yet:** Ground truth comes from the simulator rather than a 3D-printed/cadaveric femur tracked by an optical navigation camera.
3. **High occlusion & geometric symmetry:** Above ~60% occlusion or on nearly planar bone patches, coarse PCA/FPFH+RANSAC initialization can fall into local minima.
4. **Uniform cartilage bias:** Real femoral condyles have variable cartilage thickness (0.5–3 mm); real phantom/cadaveric data would require spatially adaptive offset handling or CT-MR fusion.
5. **Single anatomy:** Configured for the distal femur; tibia, acetabulum, or spine require separate SDF models and exposure priors.
