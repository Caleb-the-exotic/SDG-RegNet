export interface SceneMeshPayload {
  vertices: number[];
  normals: number[];
  faces: number[];
  targets: number[][];
  target_labels: string[];
  center: number[];
  scale: number;
  source_label: string;
}

export interface SlicePayload {
  res: number;
  z_mm: number;
  half_extent_mm: number;
  values: number[][];
}

export interface RegIterEntry {
  iter: number;
  T: number[][];
  residual_mm: number;
  inlier_ratio: number;
  tre_mm: number | null;
}

export interface StepMetrics {
  tre_mm: number;
  confidence: number;
  status: "HIGH" | "MARGINAL" | "LOW";
  coverage: number;
  normal_entropy: number;
  robust_residual_mm: number;
  inlier_ratio: number;
  iterations: number;
  runtime_ms: number;
  alert_insufficient_coverage: boolean;
  alert_alignment_lost: boolean;
  alert_re_register: boolean;
}

export interface StepResultPayload {
  type: "step_result";
  label: string;
  method: string;
  obs_points_cam: number[][];
  frustum_ct: number[][];
  occlusion_blobs: { center: number[]; radius: number }[];
  phantom_shift_mm: number;
  T_est: number[][];
  T_gt: number[][];
  residuals: number[];
  history: RegIterEntry[];
  baselines: Record<string, { tre_mm: number; T: number[][]; residuals: number[] }>;
  metrics: StepMetrics;
  tip: { tip_ct_mm: number[]; signed_distance_mm: number };
}
