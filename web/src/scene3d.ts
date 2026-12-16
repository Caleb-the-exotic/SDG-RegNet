import * as THREE from "three";
import { OrbitControls } from "three/examples/jsm/controls/OrbitControls.js";
import { EffectComposer } from "three/examples/jsm/postprocessing/EffectComposer.js";
import { RenderPass } from "three/examples/jsm/postprocessing/RenderPass.js";
import { UnrealBloomPass } from "three/examples/jsm/postprocessing/UnrealBloomPass.js";
import type { RegIterEntry, SceneMeshPayload, SlicePayload, StepResultPayload } from "./types";

function mat4FromArray(T: number[][]): THREE.Matrix4 {
  const m = new THREE.Matrix4();
  m.set(
    T[0][0], T[0][1], T[0][2], T[0][3],
    T[1][0], T[1][1], T[1][2], T[1][3],
    T[2][0], T[2][1], T[2][2], T[2][3],
    T[3][0], T[3][1], T[3][2], T[3][3]
  );
  return m;
}

export class FemurScene3D {
  private container: HTMLElement;
  private renderer: THREE.WebGLRenderer;
  private sceneLeft: THREE.Scene;
  private sceneRight: THREE.Scene;
  private camera: THREE.PerspectiveCamera;
  private controls: OrbitControls;
  private composer: EffectComposer;

  private boneGroupLeft = new THREE.Group();
  private boneGroupRight = new THREE.Group();
  private obsPointsLeft: THREE.Points | null = null;
  private obsPointsRight: THREE.Points | null = null;
  private frustumLine: THREE.LineSegments | null = null;
  private scanLineMesh: THREE.Mesh | null = null;
  private ghostTrail: THREE.Line | null = null;
  private slicePlane: THREE.Mesh | null = null;
  private blobsGroup = new THREE.Group();
  private tipGroup = new THREE.Group();

  private splitMode = false;
  private center = new THREE.Vector3();
  private animStart = 0;
  private animHistory: RegIterEntry[] = [];
  private animObsPts: number[][] = [];
  private animResiduals: number[] = [];
  private animPlaying = false;
  private camTargetPos: THREE.Vector3 | null = null;
  private scanSweepT = 0;

  constructor(container: HTMLElement) {
    this.container = container;
    this.renderer = new THREE.WebGLRenderer({ antialias: true, powerPreference: "high-performance" });
    this.renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
    this.renderer.setSize(container.clientWidth, container.clientHeight);
    this.renderer.setClearColor(0x05070f, 1);
    container.appendChild(this.renderer.domElement);

    this.sceneLeft = new THREE.Scene();
    this.sceneRight = new THREE.Scene();
    this.camera = new THREE.PerspectiveCamera(46, container.clientWidth / Math.max(1, container.clientHeight), 0.5, 2500);
    this.camera.position.set(140, -170, 70);
    this.camera.up.set(0, 0, 1);

    this.controls = new OrbitControls(this.camera, this.renderer.domElement);
    this.controls.enableDamping = true;
    this.controls.dampingFactor = 0.06;

    this.setupEnvironment(this.sceneLeft);
    this.setupEnvironment(this.sceneRight);
    this.sceneLeft.add(this.boneGroupLeft, this.blobsGroup, this.tipGroup);
    this.sceneRight.add(this.boneGroupRight);

    this.composer = new EffectComposer(this.renderer);
    this.composer.addPass(new RenderPass(this.sceneLeft, this.camera));
    const bloom = new UnrealBloomPass(
      new THREE.Vector2(container.clientWidth, container.clientHeight),
      0.42,
      0.35,
      0.65
    );
    this.composer.addPass(bloom);

    window.addEventListener("resize", () => this.onResize());
    this.animate();
  }

  private setupEnvironment(scene: THREE.Scene): void {
    const grid = new THREE.GridHelper(260, 26, 0x1e3a5f, 0x0f172a);
    grid.rotation.x = Math.PI / 2;
    grid.position.z = -55;
    scene.add(grid);

    scene.add(new THREE.AmbientLight(0x94a3b8, 0.7));
    const key = new THREE.DirectionalLight(0x38bdf8, 1.3);
    key.position.set(100, -120, 140);
    scene.add(key);
    const rim = new THREE.DirectionalLight(0xf59e0b, 0.5);
    rim.position.set(-120, 100, -40);
    scene.add(rim);
  }

  private onResize(): void {
    const w = this.container.clientWidth;
    const h = Math.max(1, this.container.clientHeight);
    this.camera.aspect = this.splitMode ? (w * 0.5) / h : w / h;
    this.camera.updateProjectionMatrix();
    this.renderer.setSize(w, h);
    this.composer.setSize(w, h);
  }

  public setSplitMode(enabled: boolean): void {
    this.splitMode = enabled;
    this.onResize();
  }

  public flyCameraTo(pos: [number, number, number]): void {
    this.camTargetPos = new THREE.Vector3(pos[0], pos[1], pos[2]);
  }

  public setReferenceMesh(payload: SceneMeshPayload): void {
    this.boneGroupLeft.clear();
    this.boneGroupRight.clear();
    this.center.set(payload.center[0], payload.center[1], payload.center[2]);
    this.controls.target.copy(this.center);

    const buildMesh = () => {
      const g = new THREE.Group();
      const geo = new THREE.BufferGeometry();
      geo.setAttribute("position", new THREE.Float32BufferAttribute(payload.vertices, 3));
      geo.setAttribute("normal", new THREE.Float32BufferAttribute(payload.normals, 3));
      geo.setIndex(payload.faces);

      // Custom Fresnel ShaderMaterial for translucent bone silhouette
      const fresnelMat = new THREE.ShaderMaterial({
        transparent: true,
        depthWrite: false,
        side: THREE.DoubleSide,
        uniforms: {
          uColor: { value: new THREE.Color(0x22d3ee) },
          uCore: { value: new THREE.Color(0x0b1730) },
        },
        vertexShader: `
          varying vec3 vNormalW;
          varying vec3 vViewDir;
          void main() {
            vec4 wp = modelMatrix * vec4(position, 1.0);
            vNormalW = normalize(mat3(modelMatrix) * normal);
            vViewDir = normalize(cameraPosition - wp.xyz);
            gl_Position = projectionMatrix * viewMatrix * wp;
          }
        `,
        fragmentShader: `
          uniform vec3 uColor;
          uniform vec3 uCore;
          varying vec3 vNormalW;
          varying vec3 vViewDir;
          void main() {
            float fres = pow(1.0 - abs(dot(normalize(vNormalW), normalize(vViewDir))), 2.2);
            vec3 col = mix(uCore, uColor, fres);
            float alpha = clamp(0.14 + 0.72 * fres, 0.14, 0.88);
            gl_FragColor = vec4(col, alpha);
          }
        `,
      });
      g.add(new THREE.Mesh(geo, fresnelMat));

      const wire = new THREE.Mesh(
        geo,
        new THREE.MeshBasicMaterial({ color: 0x1d4ed8, wireframe: true, transparent: true, opacity: 0.12 })
      );
      g.add(wire);

      // Held-out surgical target markers (posterior condyles + proximal shaft)
      const tGeo = new THREE.OctahedronGeometry(2.1, 0);
      const tMat = new THREE.MeshBasicMaterial({ color: 0x38bdf8 });
      for (const t of payload.targets) {
        const m = new THREE.Mesh(tGeo, tMat);
        m.position.set(t[0], t[1], t[2]);
        g.add(m);
      }
      return g;
    };

    this.boneGroupLeft.add(buildMesh());
    this.boneGroupRight.add(buildMesh());
  }

  public updateSdfSlice(slice: SlicePayload, visible = true): void {
    if (this.slicePlane) {
      this.sceneLeft.remove(this.slicePlane);
      this.slicePlane.geometry.dispose();
      this.slicePlane = null;
    }
    if (!visible) return;

    const res = slice.res;
    const data = new Uint8Array(res * res * 4);
    for (let y = 0; y < res; y++) {
      for (let x = 0; x < res; x++) {
        const v = slice.values[y][x];
        const idx = (y * res + x) * 4;
        if (Math.abs(v) < 1.3) {
          // Glowing zero level set
          data[idx] = 34; data[idx + 1] = 240; data[idx + 2] = 255; data[idx + 3] = 230;
        } else if (v < 0) {
          const t = Math.min(1, Math.abs(v) / 25);
          data[idx] = 10; data[idx + 1] = Math.round(70 + 110 * (1 - t)); data[idx + 2] = 210; data[idx + 3] = 140;
        } else {
          const t = Math.min(1, v / 35);
          data[idx] = Math.round(240 * t); data[idx + 1] = Math.round(130 * (1 - t)); data[idx + 2] = 40; data[idx + 3] = 85;
        }
      }
    }
    const tex = new THREE.DataTexture(data, res, res, THREE.RGBAFormat);
    tex.needsUpdate = true;
    const size = slice.half_extent_mm * 2;
    const geo = new THREE.PlaneGeometry(size, size);
    const mat = new THREE.MeshBasicMaterial({ map: tex, transparent: true, side: THREE.DoubleSide, depthWrite: false });
    this.slicePlane = new THREE.Mesh(geo, mat);
    this.slicePlane.position.set(this.center.x, this.center.y, slice.z_mm);
    this.sceneLeft.add(this.slicePlane);
  }

  public applyStepResult(res: StepResultPayload, animateConvergence = true): void {
    // Physical bone phantom movement visualization
    this.boneGroupLeft.position.set(res.phantom_shift_mm, 0, 0);
    this.boneGroupRight.position.set(res.phantom_shift_mm, 0, 0);

    // Virtual camera frustum
    if (this.frustumLine) this.sceneLeft.remove(this.frustumLine);
    const fc = res.frustum_ct;
    if (fc.length === 5) {
      const edges = [
        fc[0], fc[1], fc[0], fc[2], fc[0], fc[3], fc[0], fc[4],
        fc[1], fc[2], fc[2], fc[3], fc[3], fc[4], fc[4], fc[1],
      ].flat();
      const fg = new THREE.BufferGeometry();
      fg.setAttribute("position", new THREE.Float32BufferAttribute(edges, 3));
      this.frustumLine = new THREE.LineSegments(fg, new THREE.LineBasicMaterial({ color: 0xf59e0b, transparent: true, opacity: 0.55 }));
      this.sceneLeft.add(this.frustumLine);

      // Scan-line sweep plane
      if (this.scanLineMesh) this.sceneLeft.remove(this.scanLineMesh);
      const sg = new THREE.PlaneGeometry(80, 2.2);
      this.scanLineMesh = new THREE.Mesh(sg, new THREE.MeshBasicMaterial({ color: 0xfbbf24, transparent: true, opacity: 0.45, side: THREE.DoubleSide }));
      this.scanLineMesh.position.set(fc[0][0], fc[0][1], fc[0][2]);
      this.sceneLeft.add(this.scanLineMesh);
      this.scanSweepT = 1.0;
    }

    // Occlusion blocker spheres ("retractor / blood")
    this.blobsGroup.clear();
    for (const b of res.occlusion_blobs) {
      const sph = new THREE.Mesh(
        new THREE.SphereGeometry(b.radius, 18, 18),
        new THREE.MeshBasicMaterial({ color: 0xef4444, transparent: true, opacity: 0.22, wireframe: false })
      );
      sph.position.set(b.center[0], b.center[1], b.center[2]);
      this.blobsGroup.add(sph);
    }

    // Tracked virtual instrument tip
    this.tipGroup.clear();
    if (res.tip?.tip_ct_mm) {
      const p = res.tip.tip_ct_mm;
      const tipSphere = new THREE.Mesh(
        new THREE.SphereGeometry(2.6, 16, 16),
        new THREE.MeshBasicMaterial({ color: 0x22d3ee })
      );
      tipSphere.position.set(p[0], p[1], p[2]);
      const stemGeo = new THREE.BufferGeometry().setFromPoints([
        new THREE.Vector3(p[0], p[1], p[2]),
        new THREE.Vector3(p[0], p[1] - 26, p[2] + 18),
      ]);
      this.tipGroup.add(tipSphere, new THREE.Line(stemGeo, new THREE.LineBasicMaterial({ color: 0x38bdf8 })));
    }

    // Ghost trail of pose centroids across LM iterations
    if (this.ghostTrail) this.sceneLeft.remove(this.ghostTrail);
    if (res.history.length > 1 && res.obs_points_cam.length > 0) {
      const cLocal = new THREE.Vector3();
      for (const p of res.obs_points_cam) cLocal.add(new THREE.Vector3(p[0], p[1], p[2]));
      cLocal.divideScalar(res.obs_points_cam.length);
      const trailPts = res.history.map((h) => cLocal.clone().applyMatrix4(mat4FromArray(h.T)));
      const tg = new THREE.BufferGeometry().setFromPoints(trailPts);
      this.ghostTrail = new THREE.Line(tg, new THREE.LineBasicMaterial({ color: 0x22d3ee, transparent: true, opacity: 0.65 }));
      this.sceneLeft.add(this.ghostTrail);
    }

    // Observed cloud points & animation setup
    this.animObsPts = res.obs_points_cam;
    this.animResiduals = res.residuals;
    this.animHistory = res.history;

    if (animateConvergence && res.history.length > 1) {
      this.animStart = performance.now();
      this.animPlaying = true;
      this.updateObservedPoints(this.sceneLeft, "left", mat4FromArray(res.history[0].T), res.residuals, true);
    } else {
      this.animPlaying = false;
      this.updateObservedPoints(this.sceneLeft, "left", mat4FromArray(res.T_est), res.residuals, false);
    }

    // ICP baseline on right viewport (for Split View)
    const icp = res.baselines["icp_p2plane"] ?? res.baselines["icp_p2p"];
    if (icp) {
      this.updateObservedPoints(this.sceneRight, "right", mat4FromArray(icp.T), icp.residuals, false);
    } else {
      this.updateObservedPoints(this.sceneRight, "right", mat4FromArray(res.T_est), res.residuals, false);
    }
  }

  private updateObservedPoints(
    scene: THREE.Scene,
    side: "left" | "right",
    mat: THREE.Matrix4,
    residuals: number[],
    amberOnly: boolean
  ): void {
    const prev = side === "left" ? this.obsPointsLeft : this.obsPointsRight;
    if (prev) {
      scene.remove(prev);
      prev.geometry.dispose();
    }
    const pos: number[] = [];
    const col: number[] = [];
    const v = new THREE.Vector3();
    for (let i = 0; i < this.animObsPts.length; i++) {
      const p = this.animObsPts[i];
      v.set(p[0], p[1], p[2]).applyMatrix4(mat);
      pos.push(v.x, v.y, v.z);
      if (amberOnly) {
        col.push(0.96, 0.62, 0.04);
      } else {
        const t = Math.min(1, (residuals[i] ?? 0) / 3.5);
        // Cool cyan-green (low residual) -> hot red-orange (high residual)
        col.push(0.12 + 0.88 * t, 0.92 * (1 - t * 0.75), 0.95 * (1 - t));
      }
    }
    const geo = new THREE.BufferGeometry();
    geo.setAttribute("position", new THREE.Float32BufferAttribute(pos, 3));
    geo.setAttribute("color", new THREE.Float32BufferAttribute(col, 3));
    const pts = new THREE.Points(geo, new THREE.PointsMaterial({ size: 2.6, vertexColors: true }));
    scene.add(pts);
    if (side === "left") this.obsPointsLeft = pts;
    else this.obsPointsRight = pts;
  }

  private animate = (): void => {
    requestAnimationFrame(this.animate);
    this.controls.update();

    if (this.camTargetPos) {
      this.camera.position.lerp(this.camTargetPos, 0.08);
      if (this.camera.position.distanceTo(this.camTargetPos) < 0.8) this.camTargetPos = null;
    }

    if (this.scanSweepT > 0 && this.scanLineMesh) {
      this.scanSweepT = Math.max(0, this.scanSweepT - 0.025);
      this.scanLineMesh.position.lerp(this.center, 0.06);
      if (this.scanSweepT <= 0.01) this.scanLineMesh.visible = false;
      else this.scanLineMesh.visible = true;
    }

    if (this.animPlaying && this.animHistory.length > 1) {
      const elapsed = (performance.now() - this.animStart) / 950;
      if (elapsed >= 1.0) {
        this.animPlaying = false;
        const last = this.animHistory[this.animHistory.length - 1];
        this.updateObservedPoints(this.sceneLeft, "left", mat4FromArray(last.T), this.animResiduals, false);
      } else {
        const idx = Math.min(this.animHistory.length - 1, Math.floor(elapsed * this.animHistory.length));
        this.updateObservedPoints(this.sceneLeft, "left", mat4FromArray(this.animHistory[idx].T), this.animResiduals, false);
      }
    }

    const w = this.container.clientWidth;
    const h = Math.max(1, this.container.clientHeight);
    if (this.splitMode) {
      this.renderer.setScissorTest(true);
      this.renderer.setViewport(0, 0, Math.floor(w / 2), h);
      this.renderer.setScissor(0, 0, Math.floor(w / 2), h);
      this.renderer.render(this.sceneLeft, this.camera);

      this.renderer.setViewport(Math.floor(w / 2), 0, Math.ceil(w / 2), h);
      this.renderer.setScissor(Math.floor(w / 2), 0, Math.ceil(w / 2), h);
      this.renderer.render(this.sceneRight, this.camera);
      this.renderer.setScissorTest(false);
    } else {
      this.renderer.setViewport(0, 0, w, h);
      this.composer.render();
    }
  };
}
