from __future__ import annotations

import io
import numpy as np
from fastapi.testclient import TestClient
from pydicom.dataset import FileDataset, FileMetaDataset
from pydicom.uid import ExplicitVRLittleEndian, CTImageStorage, generate_uid

from sdfreg.api.server import create_app


def _make_synthetic_dicom_slice(z_mm: float, instance_num: int, shape: tuple[int, int] = (40, 40)) -> bytes:
    meta = FileMetaDataset()
    meta.MediaStorageSOPClassUID = CTImageStorage
    meta.MediaStorageSOPInstanceUID = generate_uid()
    meta.TransferSyntaxUID = ExplicitVRLittleEndian

    ds = FileDataset("slice.dcm", {}, file_meta=meta, preamble=b"\0" * 128)
    ds.is_little_endian = True
    ds.is_implicit_VR = False
    ds.SOPClassUID = CTImageStorage
    ds.SOPInstanceUID = meta.MediaStorageSOPInstanceUID
    ds.Rows, ds.Columns = shape
    ds.SamplesPerPixel = 1
    ds.PhotometricInterpretation = "MONOCHROME2"
    ds.PixelRepresentation = 1
    ds.BitsAllocated = 16
    ds.BitsStored = 16
    ds.HighBit = 15
    ds.PixelSpacing = [1.5, 1.5]
    ds.SliceThickness = 2.0
    ds.RescaleSlope = 1.0
    ds.RescaleIntercept = -1024.0
    ds.ImageOrientationPatient = [1.0, 0.0, 0.0, 0.0, 1.0, 0.0]
    ds.ImagePositionPatient = [0.0, 0.0, float(z_mm)]
    ds.InstanceNumber = instance_num

    # Cylinder bone phantom in HU -> stored pixel = HU - (-1024)
    yy, xx = np.ogrid[: shape[0], : shape[1]]
    cy, cx = shape[0] / 2.0, shape[1] / 2.0
    dist = np.sqrt((xx - cx) ** 2 + (yy - cy) ** 2)
    hu = np.where((dist <= 8.0) & (abs(z_mm) <= 12.0), 1100.0, -200.0)
    ds.PixelData = (hu + 1024.0).astype(np.int16).tobytes()

    buf = io.BytesIO()
    ds.save_as(buf, write_like_original=False)
    return buf.getvalue()


def test_dicom_series_upload_and_no_stale_eval_export() -> None:
    app = create_app("config.yaml", analytic_only=True)
    client = TestClient(app)

    # Export must return 404 before a live validation run
    r_exp = client.get("/api/eval/export?fmt=json")
    assert r_exp.status_code == 404

    # Upload 12 raw .dcm slices out of order to verify anatomical sorting + HU segmentation
    slices = [(f"s_{i}.dcm", _make_synthetic_dicom_slice(z, i)) for i, z in enumerate(range(-14, 16, 2))]
    files = [("files", (name, data, "application/dicom")) for name, data in reversed(slices)]
    r_up = client.post("/api/upload/dicom", files=files)
    assert r_up.status_code == 200
    body = r_up.json()
    assert body["ok"] is True
    assert "USER DICOM" in body["scene"]["source_label"]
    assert len(body["scene"]["vertices"]) > 100


def test_api_health_and_websocket_contract() -> None:
    app = create_app("config.yaml", analytic_only=True)
    client = TestClient(app)

    r = client.get("/api/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"

    with client.websocket_connect("/ws") as ws:
        ws.send_json({"action": "init"})
        ready = ws.receive_json()
        assert ready["type"] == "ready"
        assert "vertices" in ready["scene"]

        ws.send_json({"action": "run", "occlusion_pct": 20.0, "noise_mm": 0.35})
        iters = []
        step = None
        for _ in range(100):
            msg = ws.receive_json()
            if msg["type"] == "reg_iter":
                iters.append(msg)
            elif msg["type"] == "step_result":
                step = msg
                break
        assert step is not None
        assert len(iters) >= 1
        assert "tre_mm" in step["metrics"]
        assert step["metrics"]["status"] in ("HIGH", "MARGINAL", "LOW")
