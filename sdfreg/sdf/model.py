from __future__ import annotations

from pathlib import Path
from typing import Callable
import numpy as np
import torch
import torch.nn as nn
from scipy.spatial import cKDTree

from sdfreg.data.femur import FemurReference


class SirenLayer(nn.Module):
    def __init__(self, in_f: int, out_f: int, omega_0: float = 30.0, is_first: bool = False) -> None:
        super().__init__()
        self.omega_0 = omega_0
        self.linear = nn.Linear(in_f, out_f)
        with torch.no_grad():
            bound = 1.0 / in_f if is_first else np.sqrt(6.0 / in_f) / omega_0
            self.linear.weight.uniform_(-bound, bound)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        return torch.sin(self.omega_0 * self.linear(x))


class NeuralSDF(nn.Module):
    """SIREN coordinate MLP predicting signed distance in normalized coordinates."""

    def __init__(self, hidden_dim: int = 96, num_layers: int = 4, omega_0: float = 30.0) -> None:
        super().__init__()
        layers: list[nn.Module] = [SirenLayer(3, hidden_dim, omega_0=omega_0, is_first=True)]
        for _ in range(max(1, num_layers - 2)):
            layers.append(SirenLayer(hidden_dim, hidden_dim, omega_0=omega_0))
        self.net = nn.Sequential(*layers)
        self.head = nn.Linear(hidden_dim, 1)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        return self.head(self.net(x)).squeeze(-1)


class SDFModel:
    """Wrapper handling normalization, weight caching, slice evaluation, and analytic fallback."""

    def __init__(
        self,
        ref: FemurReference,
        device: str | None = None,
        hidden_dim: int = 96,
        num_layers: int = 4,
        omega_0: float = 30.0,
        analytic_only: bool = False,
    ) -> None:
        self.ref = ref
        if device is None:
            device = "cuda" if torch.cuda.is_available() else "cpu"
        self.device = torch.device(device)
        self.center = ref.center
        self.scale = ref.scale
        self.analytic_only = analytic_only
        self.tree = cKDTree(ref.vertices)
        self.net = NeuralSDF(hidden_dim, num_layers, omega_0).to(self.device)
        self.train_metrics: dict[str, float] = {}
        self.loss_history: list[float] = []

    def train_or_load(
        self,
        cache_path: str | Path | None,
        epochs: int = 32,
        batch_size: int = 2048,
        lr: float = 1.2e-3,
        eikonal_weight: float = 0.12,
        normal_weight: float = 0.45,
        seed: int = 42,
        force_retrain: bool = False,
        on_epoch: Callable[[int, int, float, float], None] | None = None,
    ) -> dict[str, float]:
        if self.analytic_only:
            self.train_metrics = {"loss": 0.0, "surface_error_mm": 0.0, "eikonal_err": 0.0}
            return self.train_metrics

        if cache_path is not None and not force_retrain:
            cp = Path(cache_path)
            if cp.exists():
                ckpt = torch.load(cp, map_location=self.device, weights_only=True)
                self.net.load_state_dict(ckpt["state_dict"])
                self.train_metrics = ckpt.get("metrics", {})
                self.loss_history = ckpt.get("loss_history", [])
                self.net.eval()
                return self.train_metrics

        torch.manual_seed(seed)
        rng = np.random.default_rng(seed)

        surf_pts = (self.ref.vertices - self.center) / self.scale
        surf_nrm = self.ref.normals

        # Cap surface points for fast <30s CPU training while preserving geometry
        if len(surf_pts) > 6500:
            sub_idx = rng.choice(len(surf_pts), size=6500, replace=False)
            surf_pts = surf_pts[sub_idx]
            surf_nrm = surf_nrm[sub_idx]

        near_pts = surf_pts + rng.normal(0.0, 0.07, size=surf_pts.shape)
        far_pts = surf_pts + rng.normal(0.0, 0.28, size=surf_pts.shape)
        off_pts = np.vstack([near_pts, far_pts])

        dists, idx = self.tree.query(off_pts * self.scale + self.center)
        vec = (off_pts * self.scale + self.center) - self.ref.vertices[idx]
        signs = np.sign(np.sum(vec * self.ref.normals[idx], axis=1))
        signs[signs == 0] = 1.0
        off_sdf = (dists * signs) / self.scale

        all_pts = np.vstack([surf_pts, off_pts]).astype(np.float32)
        all_sdf = np.concatenate([np.zeros(len(surf_pts)), off_sdf]).astype(np.float32)
        all_nrm = np.vstack([surf_nrm, self.ref.normals[idx]]).astype(np.float32)

        opt = torch.optim.Adam(self.net.parameters(), lr=lr)
        scheduler = torch.optim.lr_scheduler.CosineAnnealingLR(opt, T_max=max(1, epochs))
        n_total = len(all_pts)
        self.loss_history = []
        last_loss = 0.0
        last_eik = 0.0

        for ep in range(1, epochs + 1):
            self.net.train()
            perm = rng.permutation(n_total)
            ep_losses: list[float] = []
            for i in range(0, n_total, batch_size):
                b = perm[i : i + batch_size]
                x = torch.from_numpy(all_pts[b]).to(self.device).requires_grad_(True)
                y_sdf = torch.from_numpy(all_sdf[b]).to(self.device)
                y_nrm = torch.from_numpy(all_nrm[b]).to(self.device)

                pred = self.net(x)
                grad = torch.autograd.grad(pred.sum(), x, create_graph=True)[0]

                sdf_loss = torch.mean(torch.abs(pred - y_sdf))
                eik_loss = torch.mean((torch.norm(grad, dim=-1) - 1.0) ** 2)
                g_unit = grad / (torch.norm(grad, dim=-1, keepdim=True) + 1e-8)
                nrm_loss = torch.mean(1.0 - torch.sum(g_unit * y_nrm, dim=-1))
                loss = sdf_loss + eikonal_weight * eik_loss + normal_weight * nrm_loss

                opt.zero_grad()
                loss.backward()
                opt.step()
                ep_losses.append(float(loss.item()))
                last_eik = float(eik_loss.item())

            scheduler.step()
            last_loss = float(np.mean(ep_losses))
            self.loss_history.append(round(last_loss, 5))

            if on_epoch is not None and (ep == 1 or ep % 2 == 0 or ep == epochs):
                self.net.eval()
                with torch.no_grad():
                    x_s = torch.from_numpy(surf_pts[:1000].astype(np.float32)).to(self.device)
                    s_err = float(torch.mean(torch.abs(self.net(x_s))).item() * self.scale)
                on_epoch(ep, epochs, last_loss, s_err)

        self.net.eval()
        with torch.no_grad():
            x_surf = torch.from_numpy(surf_pts.astype(np.float32)).to(self.device)
            surf_err = float(torch.mean(torch.abs(self.net(x_surf))).item() * self.scale)

        self.train_metrics = {
            "loss": round(last_loss, 5),
            "surface_error_mm": round(surf_err, 4),
            "eikonal_err": round(last_eik, 4),
        }
        if cache_path is not None:
            cp = Path(cache_path)
            cp.parent.mkdir(parents=True, exist_ok=True)
            torch.save(
                {"state_dict": self.net.state_dict(), "metrics": self.train_metrics, "loss_history": self.loss_history},
                cp,
            )
        return self.train_metrics

    def query_sdf_and_grad(self, pts_ct: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """Return (sdf_mm, grad_unit) at CT-frame points (N, 3)."""
        if self.analytic_only:
            dists, idx = self.tree.query(pts_ct)
            vec = pts_ct - self.ref.vertices[idx]
            signs = np.sign(np.sum(vec * self.ref.normals[idx], axis=1))
            signs[signs == 0] = 1.0
            return (dists * signs).astype(np.float64), self.ref.normals[idx].astype(np.float64)

        x_norm = ((pts_ct - self.center) / self.scale).astype(np.float32)
        x_t = torch.from_numpy(x_norm).to(self.device).requires_grad_(True)
        pred = self.net(x_t)
        grad = torch.autograd.grad(pred.sum(), x_t)[0]
        sdf_mm = pred.detach().cpu().numpy() * self.scale
        g_np = grad.detach().cpu().numpy()
        g_np = g_np / (np.linalg.norm(g_np, axis=1, keepdims=True) + 1e-8)
        return sdf_mm.astype(np.float64), g_np.astype(np.float64)

    def query_slice_2d(self, z_offset_mm: float = 0.0, res: int = 44) -> dict[str, object]:
        """Evaluate an XY SDF slice at z = center.z + z_offset_mm for visualization."""
        half = self.scale * 0.95
        xs = np.linspace(self.center[0] - half, self.center[0] + half, res)
        ys = np.linspace(self.center[1] - half, self.center[1] + half, res)
        gx, gy = np.meshgrid(xs, ys, indexing="xy")
        gz = np.full_like(gx, self.center[2] + z_offset_mm)
        pts = np.stack([gx.ravel(), gy.ravel(), gz.ravel()], axis=1)

        if self.analytic_only:
            vals, _ = self.query_sdf_and_grad(pts)
        else:
            x_norm = ((pts - self.center) / self.scale).astype(np.float32)
            with torch.no_grad():
                vals = self.net(torch.from_numpy(x_norm).to(self.device)).cpu().numpy() * self.scale

        return {
            "res": res,
            "z_mm": round(float(self.center[2] + z_offset_mm), 2),
            "half_extent_mm": round(float(half), 2),
            "values": np.round(vals.reshape(res, res), 2).tolist(),
        }
