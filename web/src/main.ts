import Chart from "chart.js/auto";
import "./styles.css";
import { FemurScene3D } from "./scene3d";
import type { SlicePayload, StepResultPayload } from "./types";

interface DemoStep {
  stage: string;
  caption: string;
  cam: [number, number, number];
  params: Record<string, number | string | boolean>;
}

const DEMO_STEPS: DemoStep[] = [
  {
    stage: "CT",
    caption: "1/11 Problem & CT Model: Pinless femoral registration avoids optical tracker bone pins. Distal femur CT mesh loaded.",
    cam: [130, -165, 65],
    params: { occlusion_pct: 0, noise_mm: 0.25, azimuth_deg: 15, elevation_deg: 20, outlier_ratio: 0.02, phantom_shift_mm: 0, method: "sdf", re_register: true },
  },
  {
    stage: "SDF",
    caption: "2/11 Neural Implicit SDF: SIREN network trained on CT bone surface with Eikonal regularization (see cyan zero-level slice).",
    cam: [110, -140, 40],
    params: { occlusion_pct: 0, noise_mm: 0.25, azimuth_deg: 15, elevation_deg: 20, outlier_ratio: 0.02, phantom_shift_mm: 0, method: "sdf", re_register: false },
  },
  {
    stage: "Capture",
    caption: "3/11 Partial Intraoperative Capture: Virtual structured-light camera scans only the exposed anterior femoral cortex.",
    cam: [155, -145, 70],
    params: { occlusion_pct: 15, noise_mm: 0.35, azimuth_deg: 15, elevation_deg: 20, outlier_ratio: 0.03, phantom_shift_mm: 0, method: "sdf", re_register: true },
  },
  {
    stage: "Register",
    caption: "4/11 SDF-LM Registration: Huber-robust SDF + normal alignment converges from coarse init without manual landmarks.",
    cam: [120, -155, 55],
    params: { occlusion_pct: 15, noise_mm: 0.35, azimuth_deg: 15, elevation_deg: 20, outlier_ratio: 0.03, phantom_shift_mm: 0, method: "sdf", re_register: true },
  },
  {
    stage: "Assess",
    caption: "5/11 Confidence Assessment: Surface coverage, normal entropy, residual & inlier ratio yield calibrated HIGH confidence.",
    cam: [140, -170, 65],
    params: { occlusion_pct: 15, noise_mm: 0.35, azimuth_deg: 15, elevation_deg: 20, outlier_ratio: 0.03, phantom_shift_mm: 0, method: "sdf", re_register: false },
  },
  {
    stage: "Assess",
    caption: "6/11 40% Blob Occlusion: Retractor/blood blocker sphere removes 40% of points; Huber trimming preserves pose.",
    cam: [125, -175, 75],
    params: { occlusion_pct: 40, noise_mm: 0.35, azimuth_deg: 15, elevation_deg: 20, outlier_ratio: 0.03, phantom_shift_mm: 0, method: "sdf", re_register: true },
  },
  {
    stage: "Capture",
    caption: "7/11 Viewpoint Shift: Camera moves to oblique lateral view (Azimuth 65°); registration adapts to new exposed patch.",
    cam: [170, -70, 65],
    params: { occlusion_pct: 20, noise_mm: 0.35, azimuth_deg: 65, elevation_deg: 25, outlier_ratio: 0.03, phantom_shift_mm: 0, method: "sdf", re_register: true },
  },
  {
    stage: "Assess",
    caption: "8/11 High Sensor Noise (1.2 mm): Confidence monitor reflects elevated residual and reduced inlier ratio.",
    cam: [140, -165, 65],
    params: { occlusion_pct: 20, noise_mm: 1.2, azimuth_deg: 15, elevation_deg: 20, outlier_ratio: 0.05, phantom_shift_mm: 0, method: "sdf", re_register: true },
  },
  {
    stage: "Assess",
    caption: "9/11 Phantom Movement (+18 mm): Bone shifts relative to stale pose -> ALIGNMENT LOST alert & LOW confidence triggered!",
    cam: [140, -175, 70],
    params: { occlusion_pct: 20, noise_mm: 0.35, azimuth_deg: 15, elevation_deg: 20, outlier_ratio: 0.03, phantom_shift_mm: 18, method: "sdf", re_register: false },
  },
  {
    stage: "Re-register",
    caption: "10/11 One-Click Re-Registration: Warm-start + global fallback recovers alignment after phantom movement.",
    cam: [140, -170, 65],
    params: { occlusion_pct: 20, noise_mm: 0.35, azimuth_deg: 15, elevation_deg: 20, outlier_ratio: 0.03, phantom_shift_mm: 18, method: "sdf", re_register: true },
  },
  {
    stage: "Assess",
    caption: "11/11 Baseline Comparison Ready: Select 'Split View: SDF-RegNet vs ICP' in Solver & Data to compare side-by-side.",
    cam: [145, -175, 65],
    params: { occlusion_pct: 30, noise_mm: 0.5, azimuth_deg: 15, elevation_deg: 20, outlier_ratio: 0.04, phantom_shift_mm: 0, re_register: true },
  },
];

const appEl = document.getElementById("app")!;
appEl.innerHTML = `
  <div id="viewport" class="viewport-root"></div>
  <div id="splitLabels" class="split-labels">
    <span class="split-tag">SDF-RegNet (Huber + Normal LM)</span>
    <span class="split-tag">ICP Baseline (Same Init)</span>
  </div>

  <div class="hud-top">
    <div class="brand">
      <span>SDF-RegNet</span>
      <span id="sourcePill" class="pill sim">SIMULATED / SYNTHETIC PHANTOM</span>
      <span class="pill">Non-Clinical POC</span>
    </div>
    <div class="stepper" id="stepper">
      <span class="step-node" data-stage="CT">CT</span>
      <span class="step-node" data-stage="SDF">SDF</span>
      <span class="step-node" data-stage="Capture">Capture</span>
      <span class="step-node" data-stage="Register">Register</span>
      <span class="step-node" data-stage="Assess">Assess</span>
      <span class="step-node" data-stage="Re-register">Re-register</span>
    </div>
    <div class="mode-tabs">
      <button id="modeDemo" class="active-tab">Guided Demo</button>
      <button id="modeLab">Lab</button>
      <button id="modeVal">Validation</button>
      <button id="btnArch">Architecture</button>
      <button id="btnAssump">Assumptions</button>
      <button id="btnHelp">?</button>
    </div>
  </div>

  <div id="alertBanner" class="alert-banner">
    <span id="alertText">ALIGNMENT LOST / INSUFFICIENT COVERAGE</span>
    <button id="bannerRereg" class="pulse-alert">Re-register Now</button>
  </div>

  <div class="hud-left">
    <div class="section-title">Intraoperative Simulator</div>
    <div class="ctrl-row"><div class="ctrl-head"><span>Occlusion</span><span id="occlV" class="num">20%</span></div><input id="occl" type="range" min="0" max="80" value="20" /></div>
    <div class="ctrl-row"><div class="ctrl-head"><span>Sensor Noise σ</span><span id="noiseV" class="num">0.35 mm</span></div><input id="noise" type="range" min="0.05" max="2.0" step="0.05" value="0.35" /></div>
    <div class="ctrl-row"><div class="ctrl-head"><span>View Azimuth</span><span id="azV" class="num">15°</span></div><input id="az" type="range" min="-180" max="180" value="15" /></div>
    <div class="ctrl-row"><div class="ctrl-head"><span>View Elevation</span><span id="elV" class="num">20°</span></div><input id="el" type="range" min="-25" max="65" value="20" /></div>
    <div class="ctrl-row"><div class="ctrl-head"><span>Gross Outliers</span><span id="outV" class="num">3%</span></div><input id="out" type="range" min="0" max="20" value="3" /></div>
    <div class="ctrl-row"><div class="ctrl-head"><span>Move Phantom</span><span id="shiftV" class="num">0 mm</span></div><input id="shift" type="range" min="0" max="28" value="0" /></div>

    <div class="section-title" style="margin-top:4px;">SDF &amp; Instrument</div>
    <div class="ctrl-row"><div class="ctrl-head"><span>SDF Slice Z</span><span id="sliceV" class="num">0 mm</span></div><input id="sliceZ" type="range" min="-35" max="35" value="0" /></div>
    <label style="display:flex;align-items:center;gap:6px;font-size:12px;"><input id="sliceVis" type="checkbox" checked /> Show SDF Slice Plane</label>
    <div class="ctrl-row"><div class="ctrl-head"><span>Instrument Tip Offset</span><span id="tipOffV" class="num">4 mm</span></div><input id="tipOff" type="range" min="-2" max="20" value="4" /></div>

    <div class="section-title" style="margin-top:4px;">Solver &amp; Data</div>
    <select id="methodSel">
      <option value="sdf">SDF-RegNet (Huber + Normal LM)</option>
      <option value="split">Split View: SDF-RegNet vs ICP</option>
      <option value="icp_p2p">Baseline: ICP Point-to-Point</option>
      <option value="icp_p2plane">Baseline: ICP Point-to-Plane</option>
    </select>
    <div style="display:flex;gap:6px;">
      <button id="btnRun" class="primary" style="flex:1;">Run</button>
      <button id="btnRereg" style="flex:1;">Re-register</button>
      <button id="btnReset">Reset</button>
    </div>
    <label style="font-size:11px;color:var(--muted);">CT / DICOM / Mesh Upload (.dcm series, .zip, .nii, .stl):
      <input id="fileUpload" type="file" multiple accept=".stl,.nii,.nii.gz,.dcm,.zip" style="width:100%;margin-top:4px;font-size:11px;" />
    </label>
  </div>

  <div class="hud-right">
    <div class="section-title">Confidence Monitor</div>
    <div id="statusBox" class="status-box status-HIGH">
      <span id="statusText">HIGH</span>
      <span id="confNum" class="num">-</span>
    </div>
    <div class="metric-grid">
      <div class="metric-card"><div class="metric-label">Held-Out TRE</div><div id="mTre" class="metric-value num">-</div></div>
      <div class="metric-card"><div class="metric-label">Coverage</div><div id="mCov" class="metric-value num">-</div></div>
      <div class="metric-card"><div class="metric-label">Inlier Ratio</div><div id="mInl" class="metric-value num">-</div></div>
      <div class="metric-card"><div class="metric-label">Median Residual</div><div id="mRes" class="metric-value num">-</div></div>
      <div class="metric-card"><div class="metric-label">Normal Entropy</div><div id="mEnt" class="metric-value num">-</div></div>
      <div class="metric-card"><div class="metric-label">Iter / Runtime</div><div id="mIter" class="metric-value num">-</div></div>
    </div>
    <div class="metric-card">
      <div class="metric-label">Tracked Instrument Tip (CT SDF)</div>
      <div id="mTip" class="metric-value num" style="font-size:14px;">-</div>
    </div>
    <div id="baselineBox" class="metric-card" style="display:none;">
      <div class="metric-label">ICP Baseline TRE Comparison</div>
      <div id="mBase" class="num" style="font-size:12px;margin-top:4px;">-</div>
    </div>
    <div class="section-title" style="margin-top:4px;">LM Convergence (Residual mm)</div>
    <div style="height:110px;"><canvas id="convChart"></canvas></div>
  </div>

  <div class="hud-bottom">
    <div style="display:flex;gap:6px;">
      <button id="demoPlayPause" class="primary">Play</button>
      <button id="demoNext">Next Step</button>
      <button id="demoSkip">Skip to Lab</button>
    </div>
    <div id="captionText" class="caption-text">Initializing Neural SDF...</div>
    <div id="stepCounter" class="pill num">0 / 11</div>
  </div>

  <div id="trainOverlay" class="training-overlay">
    <div class="training-card">
      <h3 style="margin:0 0 6px;">Training Neural Implicit SDF (CPU/GPU)</h3>
      <div id="trainStatus" style="color:var(--muted);font-size:12px;">Initializing synthetic distal femur CT...</div>
      <div class="progress-bar"><div id="trainFill" class="progress-fill"></div></div>
      <div style="display:flex;gap:12px;align-items:center;margin-top:10px;">
        <div style="flex:1;height:150px;"><canvas id="trainLossChart"></canvas></div>
        <canvas id="trainSliceCanvas" width="120" height="120" style="border:1px solid var(--border);border-radius:8px;"></canvas>
      </div>
    </div>
  </div>

  <div id="valModal" class="modal-overlay">
    <div class="modal-card">
      <div style="display:flex;justify-content:space-between;align-items:center;">
        <h2 style="margin:0;">Validation Harness (SIMULATED / SYNTHETIC PHANTOM)</h2>
        <div style="display:flex;gap:8px;align-items:center;">
          <select id="valTrials" style="width:auto;padding:5px 8px;font-size:12px;">
            <option value="10">N=10 / cond</option>
            <option value="30" selected>N=30 / cond</option>
            <option value="50">N=50 / cond</option>
          </select>
          <button id="valStart" class="primary">Run Validation</button>
          <button id="valCancel" style="display:none;">Cancel</button>
          <button id="expJson" disabled>JSON</button>
          <button id="expCsv" disabled>CSV</button>
          <button id="expHtml" disabled>Printable HTML</button>
          <button id="valClose">Close</button>
        </div>
      </div>
      <div class="progress-bar"><div id="valFill" class="progress-fill"></div></div>
      <div id="valProgText" style="font-size:12px;color:var(--muted);">Ready. Click Run Validation to execute seeded trials.</div>
      <div class="charts-grid">
        <div class="chart-box"><canvas id="valOcclChart"></canvas></div>
        <div class="chart-box"><canvas id="valNoiseChart"></canvas></div>
        <div class="chart-box"><canvas id="valViewChart"></canvas></div>
        <div class="chart-box"><canvas id="valShiftChart"></canvas></div>
      </div>
      <table class="val-table" id="valTable"></table>
    </div>
  </div>

  <div id="infoModal" class="modal-overlay">
    <div class="modal-card" style="max-width:760px;">
      <div style="display:flex;justify-content:space-between;align-items:center;">
        <h2 id="infoTitle" style="margin:0;">Architecture</h2>
        <button id="infoClose">Close</button>
      </div>
      <div id="infoBody" style="margin-top:12px;line-height:1.6;"></div>
    </div>
  </div>
`;

const scene3d = new FemurScene3D(document.getElementById("viewport")!);

// Charts
const convChart = new Chart(document.getElementById("convChart") as HTMLCanvasElement, {
  type: "line",
  data: { labels: [] as string[], datasets: [{ label: "Residual (mm)", data: [] as number[], borderColor: "#22d3ee", tension: 0.25, pointRadius: 2 }] },
  options: { responsive: true, maintainAspectRatio: false, plugins: { legend: { display: false } }, scales: { x: { display: false }, y: { ticks: { color: "#94a3b8" } } } },
});

const trainLossChart = new Chart(document.getElementById("trainLossChart") as HTMLCanvasElement, {
  type: "line",
  data: { labels: [] as string[], datasets: [{ label: "SDF + Eikonal Loss", data: [] as number[], borderColor: "#22d3ee", tension: 0.2, pointRadius: 0 }] },
  options: { responsive: true, maintainAspectRatio: false, plugins: { legend: { display: false } } },
});

let valCharts: Chart[] = [];

// State
let mode: "demo" | "lab" = "demo";
let demoIdx = 0;
let demoPlaying = false;
let demoTimer: number | null = null;
const ws = new WebSocket(`ws://${location.host}/ws`);

function setStage(stage: string): void {
  document.querySelectorAll(".step-node").forEach((el) => {
    el.classList.toggle("active", el.getAttribute("data-stage") === stage);
  });
}

function drawSliceCanvas(canvas: HTMLCanvasElement, slice: SlicePayload): void {
  const ctx = canvas.getContext("2d")!;
  const img = ctx.createImageData(slice.res, slice.res);
  for (let y = 0; y < slice.res; y++) {
    for (let x = 0; x < slice.res; x++) {
      const v = slice.values[y][x];
      const i = (y * slice.res + x) * 4;
      if (Math.abs(v) < 1.5) {
        img.data[i] = 34; img.data[i + 1] = 240; img.data[i + 2] = 255; img.data[i + 3] = 255;
      } else if (v < 0) {
        img.data[i] = 15; img.data[i + 1] = 85; img.data[i + 2] = 200; img.data[i + 3] = 255;
      } else {
        const t = Math.min(1, v / 35);
        img.data[i] = Math.round(180 * t); img.data[i + 1] = 40; img.data[i + 2] = 20; img.data[i + 3] = 255;
      }
    }
  }
  const tmp = document.createElement("canvas");
  tmp.width = slice.res; tmp.height = slice.res;
  tmp.getContext("2d")!.putImageData(img, 0, 0);
  ctx.imageSmoothingEnabled = false;
  ctx.drawImage(tmp, 0, 0, canvas.width, canvas.height);
}

function readControls(re_register = false): Record<string, unknown> {
  const occl = +(document.getElementById("occl") as HTMLInputElement).value;
  const noise = +(document.getElementById("noise") as HTMLInputElement).value;
  const az = +(document.getElementById("az") as HTMLInputElement).value;
  const el = +(document.getElementById("el") as HTMLInputElement).value;
  const out = +(document.getElementById("out") as HTMLInputElement).value / 100.0;
  const shift = +(document.getElementById("shift") as HTMLInputElement).value;
  const tipOff = +(document.getElementById("tipOff") as HTMLInputElement).value;
  const method = (document.getElementById("methodSel") as HTMLSelectElement).value;
  document.getElementById("occlV")!.textContent = `${occl}%`;
  document.getElementById("noiseV")!.textContent = `${noise.toFixed(2)} mm`;
  document.getElementById("azV")!.textContent = `${az}°`;
  document.getElementById("elV")!.textContent = `${el}°`;
  document.getElementById("outV")!.textContent = `${Math.round(out * 100)}%`;
  document.getElementById("shiftV")!.textContent = `${shift} mm`;
  document.getElementById("tipOffV")!.textContent = `${tipOff} mm`;
  scene3d.setSplitMode(method === "split");
  document.getElementById("splitLabels")!.classList.toggle("active", method === "split");
  return {
    action: "run",
    occlusion_pct: occl,
    noise_mm: noise,
    azimuth_deg: az,
    elevation_deg: el,
    outlier_ratio: out,
    phantom_shift_mm: shift,
    tip_offset_mm: tipOff,
    method,
    re_register,
  };
}

function applyParamsToUI(params: Record<string, number | string | boolean>): void {
  const map: Record<string, string> = {
    occlusion_pct: "occl", noise_mm: "noise", azimuth_deg: "az", elevation_deg: "el", phantom_shift_mm: "shift",
  };
  for (const [k, id] of Object.entries(map)) {
    if (k in params) (document.getElementById(id) as HTMLInputElement).value = String(params[k]);
  }
  if ("outlier_ratio" in params) {
    (document.getElementById("out") as HTMLInputElement).value = String(Math.round(Number(params.outlier_ratio) * 100));
  }
  if ("method" in params) {
    (document.getElementById("methodSel") as HTMLSelectElement).value = String(params.method);
  }
}

function runDemoStep(idx: number): void {
  if (ws.readyState !== 1) return;
  demoIdx = idx % DEMO_STEPS.length;
  const s = DEMO_STEPS[demoIdx];
  applyParamsToUI(s.params);
  setStage(s.stage);
  scene3d.flyCameraTo(s.cam);
  document.getElementById("captionText")!.textContent = s.caption;
  document.getElementById("stepCounter")!.textContent = `${demoIdx + 1} / ${DEMO_STEPS.length}`;
  const payload = readControls(Boolean(s.params.re_register));
  ws.send(JSON.stringify(payload));
}

function scheduleDemo(): void {
  if (demoTimer) window.clearInterval(demoTimer);
  demoTimer = window.setInterval(() => {
    if (mode === "demo" && demoPlaying) {
      if (demoIdx + 1 >= DEMO_STEPS.length) {
        demoPlaying = false;
        document.getElementById("demoPlayPause")!.textContent = "Replay";
      } else {
        runDemoStep(demoIdx + 1);
      }
    }
  }, 6200);
}

ws.onopen = () => ws.send(JSON.stringify({ action: "init" }));

ws.onmessage = (ev) => {
  const msg = JSON.parse(ev.data);

  if (msg.type === "training_progress") {
    const pct = Math.round((msg.epoch / msg.total_epochs) * 100);
    (document.getElementById("trainFill") as HTMLElement).style.width = `${pct}%`;
    document.getElementById("trainStatus")!.textContent =
      `Epoch ${msg.epoch}/${msg.total_epochs} | Loss=${msg.loss} | Surface Error=${msg.surface_error_mm} mm`;
    trainLossChart.data.labels = msg.loss_history.map((_: number, i: number) => String(i + 1));
    trainLossChart.data.datasets[0].data = msg.loss_history;
    trainLossChart.update("none");
    drawSliceCanvas(document.getElementById("trainSliceCanvas") as HTMLCanvasElement, msg.slice);
  } else if (msg.type === "ready") {
    document.getElementById("trainOverlay")!.classList.add("hidden");
    document.getElementById("sourcePill")!.textContent = msg.scene.source_label;
    scene3d.setReferenceMesh(msg.scene);
    scene3d.updateSdfSlice(msg.slice, (document.getElementById("sliceVis") as HTMLInputElement).checked);
    runDemoStep(0);
    scheduleDemo();
  } else if (msg.type === "sdf_slice") {
    scene3d.updateSdfSlice(msg.slice, (document.getElementById("sliceVis") as HTMLInputElement).checked);
  } else if (msg.type === "reg_iter") {
    const arr = convChart.data.datasets[0].data as number[];
    if (msg.iter === 0) {
      convChart.data.labels = ["0"];
      convChart.data.datasets[0].data = [msg.residual_mm];
    } else {
      convChart.data.labels!.push(String(msg.iter));
      arr.push(msg.residual_mm);
    }
    convChart.update("none");
  } else if (msg.type === "step_result") {
    const d = msg as StepResultPayload;
    scene3d.applyStepResult(d, true);
    const m = d.metrics;
    const sb = document.getElementById("statusBox")!;
    sb.className = `status-box status-${m.status}`;
    document.getElementById("statusText")!.textContent = m.status;
    document.getElementById("confNum")!.textContent = m.confidence.toFixed(2);
    document.getElementById("mTre")!.textContent = `${m.tre_mm.toFixed(2)} mm`;
    document.getElementById("mCov")!.textContent = `${(m.coverage * 100).toFixed(1)}%`;
    document.getElementById("mInl")!.textContent = `${(m.inlier_ratio * 100).toFixed(0)}%`;
    document.getElementById("mRes")!.textContent = `${m.robust_residual_mm.toFixed(2)} mm`;
    document.getElementById("mEnt")!.textContent = m.normal_entropy.toFixed(2);
    document.getElementById("mIter")!.textContent = `${m.iterations} / ${m.runtime_ms}ms`;
    document.getElementById("mTip")!.textContent = `SDF: ${d.tip.signed_distance_mm} mm`;

    const banner = document.getElementById("alertBanner")!;
    const reregBtn = document.getElementById("btnRereg")!;
    if (m.alert_re_register) {
      banner.classList.add("visible");
      reregBtn.classList.add("pulse-alert");
      document.getElementById("alertText")!.textContent = m.alert_insufficient_coverage
        ? "LOW COVERAGE DETECTED — RE-REGISTRATION REQUIRED"
        : "ALIGNMENT LOST AFTER PHANTOM SHIFT — RE-REGISTER";
    } else {
      banner.classList.remove("visible");
      reregBtn.classList.remove("pulse-alert");
    }

    const baseBox = document.getElementById("baselineBox")!;
    if (Object.keys(d.baselines).length > 0) {
      baseBox.style.display = "block";
      const p2p = d.baselines["icp_p2p"]?.tre_mm ?? "-";
      const p2l = d.baselines["icp_p2plane"]?.tre_mm ?? "-";
      document.getElementById("mBase")!.textContent = `SDF: ${m.tre_mm}mm | P2P: ${p2p}mm | P2L: ${p2l}mm`;
    } else {
      baseBox.style.display = "none";
    }
  } else if (msg.type === "eval_progress") {
    const pct = Math.round((msg.done / Math.max(1, msg.total)) * 100);
    (document.getElementById("valFill") as HTMLElement).style.width = `${pct}%`;
    document.getElementById("valProgText")!.textContent = `Running ${msg.stage} (${msg.done}/${msg.total})...`;
  } else if (msg.type === "eval_done") {
    document.getElementById("valCancel")!.style.display = "none";
    if (!msg.summary.cancelled) {
      ["expJson", "expCsv", "expHtml"].forEach((id) => ((document.getElementById(id) as HTMLButtonElement).disabled = false));
      renderValidationSummary(msg.summary);
    } else {
      document.getElementById("valProgText")!.textContent = "Validation cancelled.";
    }
  }
};

function renderValidationSummary(s: any): void {
  document.getElementById("valProgText")!.textContent =
    `Done (${s.label}, N=${s.n_trials_per_condition}/cond) | Repeatability: ${s.repeatability_mean_mm} ± ${s.repeatability_sd_mm} mm | Alert Prec: ${s.alert_precision}, Recall: ${s.alert_recall}`;

  valCharts.forEach((c) => c.destroy());
  valCharts = [];

  const mkChart = (id: string, title: string, labels: string[], series: { label: string; data: number[]; color: string }[]) => {
    const c = new Chart(document.getElementById(id) as HTMLCanvasElement, {
      type: "line",
      data: {
        labels,
        datasets: series.map((sr) => ({ label: sr.label, data: sr.data, borderColor: sr.color, tension: 0.2 })),
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        plugins: { title: { display: true, text: title, color: "#e2e8f0" }, legend: { labels: { color: "#94a3b8" } } },
        scales: { x: { ticks: { color: "#94a3b8" } }, y: { ticks: { color: "#94a3b8" } } },
      },
    });
    valCharts.push(c);
  };

  const occlKeys = Object.keys(s.sweeps.occlusion_pct).sort((a, b) => +a - +b);
  mkChart("valOcclChart", "TRE vs Occlusion (%)", occlKeys.map((k) => `${k}%`), [
    { label: "SDF-RegNet", data: occlKeys.map((k) => s.sweeps.occlusion_pct[k].sdf_regnet.mean), color: "#22d3ee" },
    { label: "ICP P2P", data: occlKeys.map((k) => s.sweeps.occlusion_pct[k].icp_p2p.mean), color: "#f59e0b" },
    { label: "ICP P2Plane", data: occlKeys.map((k) => s.sweeps.occlusion_pct[k].icp_p2plane.mean), color: "#a855f7" },
  ]);

  const noiseKeys = Object.keys(s.sweeps.noise_mm).sort((a, b) => +a - +b);
  mkChart("valNoiseChart", "TRE vs Noise σ (mm)", noiseKeys, [
    { label: "SDF-RegNet", data: noiseKeys.map((k) => s.sweeps.noise_mm[k].sdf_regnet.mean), color: "#22d3ee" },
    { label: "ICP P2Plane", data: noiseKeys.map((k) => s.sweeps.noise_mm[k].icp_p2plane.mean), color: "#a855f7" },
  ]);

  const viewKeys = Object.keys(s.sweeps.viewpoint_az_deg).sort((a, b) => +a - +b);
  mkChart("valViewChart", "TRE vs Viewpoint Azimuth (°)", viewKeys, [
    { label: "SDF-RegNet", data: viewKeys.map((k) => s.sweeps.viewpoint_az_deg[k].sdf_regnet.mean), color: "#22d3ee" },
    { label: "ICP P2P", data: viewKeys.map((k) => s.sweeps.viewpoint_az_deg[k].icp_p2p.mean), color: "#f59e0b" },
  ]);

  const shiftKeys = Object.keys(s.phantom_movement).sort((a, b) => +a - +b);
  mkChart("valShiftChart", "Alert Rate vs Phantom Shift (mm)", shiftKeys.map((k) => `${k}mm`), [
    { label: "Alert Trigger Rate", data: shiftKeys.map((k) => s.phantom_movement[k].alert_rate), color: "#ef4444" },
    { label: "True Lost Rate", data: shiftKeys.map((k) => s.phantom_movement[k].lost_rate), color: "#22c55e" },
  ]);

  let rows = `<tr><th>Occlusion</th><th>SDF-RegNet TRE (mm)</th><th>Fail &gt;2mm</th><th>ICP P2P TRE</th><th>ICP P2Plane TRE</th><th>Alert Rate</th></tr>`;
  for (const k of occlKeys) {
    const v = s.sweeps.occlusion_pct[k];
    rows += `<tr><td>${k}%</td><td>${v.sdf_regnet.mean} ± ${v.sdf_regnet.sd}</td><td>${(v.sdf_regnet.failure_rate_2mm * 100).toFixed(0)}%</td><td>${v.icp_p2p.mean}</td><td>${v.icp_p2plane.mean}</td><td>${(v.alert_rate * 100).toFixed(0)}%</td></tr>`;
  }
  document.getElementById("valTable")!.innerHTML = rows;
}

// Event Wiring
function switchMode(next: "demo" | "lab"): void {
  mode = next;
  document.getElementById("modeDemo")!.classList.toggle("active-tab", mode === "demo");
  document.getElementById("modeLab")!.classList.toggle("active-tab", mode === "lab");
  if (mode === "lab") {
    demoPlaying = false;
    document.getElementById("demoPlayPause")!.textContent = "Play";
    document.getElementById("captionText")!.textContent = "Lab Mode: Adjust simulator sliders or select Split View to compare SDF-RegNet vs ICP.";
  }
}

document.getElementById("modeDemo")!.onclick = () => {
  switchMode("demo");
  demoPlaying = true;
  document.getElementById("demoPlayPause")!.textContent = "Pause";
  runDemoStep(0);
};
document.getElementById("modeLab")!.onclick = () => switchMode("lab");
document.getElementById("modeVal")!.onclick = () => document.getElementById("valModal")!.classList.add("open");
document.getElementById("valClose")!.onclick = () => document.getElementById("valModal")!.classList.remove("open");

document.getElementById("demoPlayPause")!.onclick = () => {
  demoPlaying = !demoPlaying;
  document.getElementById("demoPlayPause")!.textContent = demoPlaying ? "Pause" : "Play";
  if (demoPlaying && demoIdx >= DEMO_STEPS.length - 1) runDemoStep(0);
};
document.getElementById("demoNext")!.onclick = () => runDemoStep((demoIdx + 1) % DEMO_STEPS.length);
document.getElementById("demoSkip")!.onclick = () => switchMode("lab");

["occl", "noise", "az", "el", "out", "shift", "tipOff", "methodSel"].forEach((id) => {
  document.getElementById(id)!.addEventListener("change", () => {
    switchMode("lab");
    if (ws.readyState === 1) ws.send(JSON.stringify(readControls(false)));
  });
});

document.getElementById("sliceZ")!.addEventListener("input", () => {
  const z = +(document.getElementById("sliceZ") as HTMLInputElement).value;
  document.getElementById("sliceV")!.textContent = `${z} mm`;
  if (ws.readyState === 1) ws.send(JSON.stringify({ action: "sdf_slice", z_offset_mm: z }));
});
document.getElementById("sliceVis")!.addEventListener("change", () => {
  const z = +(document.getElementById("sliceZ") as HTMLInputElement).value;
  if (ws.readyState === 1) ws.send(JSON.stringify({ action: "sdf_slice", z_offset_mm: z }));
});

document.getElementById("btnRun")!.onclick = () => { switchMode("lab"); ws.send(JSON.stringify(readControls(false))); };
document.getElementById("btnRereg")!.onclick = () => { switchMode("lab"); ws.send(JSON.stringify(readControls(true))); };
document.getElementById("bannerRereg")!.onclick = () => { switchMode("lab"); ws.send(JSON.stringify(readControls(true))); };
document.getElementById("btnReset")!.onclick = () => {
  switchMode("lab");
  applyParamsToUI({ occlusion_pct: 20, noise_mm: 0.35, azimuth_deg: 15, elevation_deg: 20, outlier_ratio: 0.03, phantom_shift_mm: 0, method: "sdf" });
  ws.send(JSON.stringify(readControls(true)));
};

document.getElementById("fileUpload")!.addEventListener("change", async (e) => {
  const files = Array.from((e.target as HTMLInputElement).files ?? []);
  if (files.length === 0) return;
  const isDicom = files.length > 1 || files.some((f) => /\.(dcm|zip)$/i.test(f.name));
  let res: Response;
  if (isDicom) {
    const fd = new FormData();
    files.forEach((f) => fd.append("files", f, f.name));
    res = await fetch("/api/upload/dicom", { method: "POST", body: fd });
  } else {
    const file = files[0];
    const buf = await file.arrayBuffer();
    res = await fetch(`/api/upload?filename=${encodeURIComponent(file.name)}`, { method: "POST", body: buf });
  }
  const data = await res.json();
  if (data.ok) {
    ["expJson", "expCsv", "expHtml"].forEach((id) => ((document.getElementById(id) as HTMLButtonElement).disabled = true));
    document.getElementById("sourcePill")!.textContent = data.scene.source_label;
    scene3d.setReferenceMesh(data.scene);
    ws.send(JSON.stringify(readControls(true)));
  } else {
    alert(`Upload failed: ${data.error}`);
  }
});

document.getElementById("valStart")!.onclick = () => {
  ["expJson", "expCsv", "expHtml"].forEach((id) => ((document.getElementById(id) as HTMLButtonElement).disabled = true));
  document.getElementById("valCancel")!.style.display = "inline-block";
  const nTrials = +(document.getElementById("valTrials") as HTMLSelectElement).value;
  ws.send(JSON.stringify({ action: "start_eval", n_trials: nTrials }));
};
document.getElementById("valCancel")!.onclick = () => ws.send(JSON.stringify({ action: "cancel_eval" }));
document.getElementById("expJson")!.onclick = () => window.open("/api/eval/export?fmt=json", "_blank");
document.getElementById("expCsv")!.onclick = () => window.open("/api/eval/export?fmt=csv", "_blank");
document.getElementById("expHtml")!.onclick = () => window.open("/api/eval/export?fmt=html", "_blank");

// Info / Architecture / Assumptions / Help modal
const openInfo = (title: string, html: string) => {
  document.getElementById("infoTitle")!.textContent = title;
  document.getElementById("infoBody")!.innerHTML = html;
  document.getElementById("infoModal")!.classList.add("open");
};
document.getElementById("infoClose")!.onclick = () => document.getElementById("infoModal")!.classList.remove("open");

document.getElementById("btnArch")!.onclick = () => openInfo("System Architecture", `
  <pre style="background:#05070f;padding:12px;border-radius:8px;overflow:auto;border:1px solid #334155;">
[Synthetic CT / NIfTI / STL] -> [Marching Cubes Bone Mesh] -> [SIREN Neural SDF + Eikonal]
                                                                       |
[Virtual Structured-Light Camera] -> [PCA + FPFH+RANSAC Init] -> [Huber SDF + Normal LM]
(Viewpoint, Noise, Cartilage, Occlusion)                               |
                                                               [Confidence Monitor]
                                                    (Coverage, Entropy, Residual, Inliers)
                                                                       |
                                           [Three.js + Bloom + WebSocket Streaming HUD]
  </pre>
`);

document.getElementById("btnAssump")!.onclick = () => openInfo("Assumptions & Known Limitations", `
  <ul>
    <li><strong>Synthetic/Simulated Phantom:</strong> Procedural distal femur CT and analytical depth noise/cartilage models do not represent patient osteophytes, bone defects, or real camera calibration drift.</li>
    <li><strong>Non-Clinical Proof of Concept:</strong> Not FDA/CE cleared or clinically validated; physical 3D-printed phantom + optical tracker ground-truth validation is future work.</li>
    <li><strong>Single Anatomy:</strong> Configured for the distal femur; other bones require re-training the SDF and exposure priors.</li>
    <li><strong>High Occlusion &amp; Symmetry:</strong> Above 60% occlusion, FPFH/PCA global initialization can misalign without additional geometric constraints.</li>
  </ul>
`);

document.getElementById("btnHelp")!.onclick = () => openInfo("Keyboard Shortcuts", `
  <ul>
    <li><code>Space</code> — Play / Pause Guided Demo</li>
    <li><code>R</code> — Trigger Re-registration</li>
    <li><code>S</code> — Toggle Split View (SDF-RegNet vs ICP)</li>
    <li><code>1 / 2 / 3</code> — Guided Demo / Lab / Validation</li>
    <li><code>?</code> — Open Help Sheet</li>
  </ul>
`);

window.addEventListener("keydown", (e) => {
  if (e.key === " ") { e.preventDefault(); document.getElementById("demoPlayPause")!.click(); }
  else if (e.key.toLowerCase() === "r") document.getElementById("btnRereg")!.click();
  else if (e.key === "1") document.getElementById("modeDemo")!.click();
  else if (e.key === "2") document.getElementById("modeLab")!.click();
  else if (e.key === "3") document.getElementById("modeVal")!.click();
  else if (e.key === "?") document.getElementById("btnHelp")!.click();
  else if (e.key.toLowerCase() === "s") {
    const sel = document.getElementById("methodSel") as HTMLSelectElement;
    sel.value = sel.value === "split" ? "sdf" : "split";
    sel.dispatchEvent(new Event("change"));
  }
});
