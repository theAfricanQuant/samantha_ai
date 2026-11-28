/**
 * Three.js WebGL 3D Infinity-to-Ring Presence inspired by Her / os1-her.
 * Uses a continuous Bishop-frame ribbon tube with custom Fresnel/depth glow shaders,
 * a soft volumetric aura layer, and a trailing gossamer echo filament that reacts
 * smoothly to live mic & tutor AnalyserNode energies.
 */

import * as THREE from "three";
import type { PresencePhase } from "../types";

const SEGMENTS = 220;
const RADIAL_SEGMENTS = 10;

const CORE_VERT = `
  varying vec3 vNormal;
  varying vec3 vViewPos;
  varying float vU;
  void main() {
    vU = uv.x;
    vec4 mvPos = modelViewMatrix * vec4(position, 1.0);
    vViewPos = -mvPos.xyz;
    vNormal = normalize(normalMatrix * normal);
    gl_Position = projectionMatrix * mvPos;
  }
`;

const CORE_FRAG = `
  uniform float uOpacity;
  uniform float uEnergy;
  uniform float uTime;
  uniform vec3 uColorInner;
  uniform vec3 uColorRim;
  varying vec3 vNormal;
  varying vec3 vViewPos;
  varying float vU;

  void main() {
    vec3 N = normalize(vNormal);
    vec3 V = normalize(vViewPos);
    float ndotv = clamp(abs(dot(N, V)), 0.0, 1.0);
    float fresnel = pow(1.0 - ndotv, 1.85);
    float shimmer = 0.06 * sin(vU * 18.8495 - uTime * 2.4) * (0.35 + uEnergy);
    vec3 col = mix(uColorInner, uColorRim, fresnel * 0.72 + shimmer);
    float alpha = uOpacity * (0.86 + 0.14 * fresnel);
    gl_FragColor = vec4(col, alpha);
  }
`;

const GLOW_FRAG = `
  uniform float uOpacity;
  uniform float uEnergy;
  uniform vec3 uGlowColor;
  varying vec3 vNormal;
  varying vec3 vViewPos;

  void main() {
    vec3 N = normalize(vNormal);
    vec3 V = normalize(vViewPos);
    float ndotv = clamp(abs(dot(N, V)), 0.0, 1.0);
    float softEdge = pow(ndotv, 1.35);
    float alpha = softEdge * uOpacity * (0.72 + 0.55 * uEnergy);
    gl_FragColor = vec4(uGlowColor, alpha);
  }
`;

interface TubeLayer {
  mesh: THREE.Mesh;
  geometry: THREE.BufferGeometry;
  material: THREE.ShaderMaterial;
  positions: Float32Array;
  normals: Float32Array;
}

function clamp01(x: number): number {
  return Math.max(0, Math.min(1, x));
}

function lerp(a: number, b: number, t: number): number {
  return a + (b - a) * t;
}

class BishopTubeBuilder {
  private readonly points: THREE.Vector3[] = Array.from({ length: SEGMENTS }, () => new THREE.Vector3());
  private readonly tangents: THREE.Vector3[] = Array.from({ length: SEGMENTS }, () => new THREE.Vector3());
  private readonly normals: THREE.Vector3[] = Array.from({ length: SEGMENTS }, () => new THREE.Vector3());
  private readonly binormals: THREE.Vector3[] = Array.from({ length: SEGMENTS }, () => new THREE.Vector3());
  private readonly prevT = new THREE.Vector3();
  private readonly nextT = new THREE.Vector3();
  private readonly rotAxis = new THREE.Vector3();
  private readonly quat = new THREE.Quaternion();

  evaluateCurve(
    spin: number,
    morphToRing: number,
    waveAmp: number,
    wavePhase: number,
    ringRadius: number,
    scale: number,
  ): void {
    const invMorph = 1 - morphToRing;
    for (let i = 0; i < SEGMENTS; i++) {
      const u = (i / SEGMENTS) * Math.PI * 2;
      const theta = u + spin;

      // 3D lemniscate / infinity helix
      const denom = 1 + Math.sin(theta) * Math.sin(theta);
      const hx = (13.8 * Math.cos(theta)) / denom;
      const hy = (13.8 * Math.sin(theta) * Math.cos(theta)) / denom;
      const hz = 5.4 * Math.sin(theta);

      // Calm breathing ring with subtle audio-reactive harmonics
      const harmonic =
        waveAmp *
        (0.55 * Math.sin(3 * u + wavePhase) +
          0.3 * Math.cos(5 * u - wavePhase * 1.35) +
          0.15 * Math.sin(2 * u + wavePhase * 0.7));
      const r = ringRadius + harmonic;
      const rx = r * Math.cos(u);
      const ry = r * Math.sin(u);
      const rz = waveAmp * 0.45 * Math.sin(4 * u + wavePhase * 0.9);

      this.points[i].set(
        lerp(hx, rx, morphToRing) * scale,
        lerp(hy, ry, morphToRing) * scale,
        lerp(hz, rz, morphToRing) * scale,
      );
    }

    // Closed-loop tangents
    for (let i = 0; i < SEGMENTS; i++) {
      const prev = this.points[(i - 1 + SEGMENTS) % SEGMENTS];
      const next = this.points[(i + 1) % SEGMENTS];
      this.tangents[i].subVectors(next, prev).normalize();
    }

    // Initial Bishop frame normal
    const t0 = this.tangents[0];
    const seed = Math.abs(t0.z) < 0.9 ? new THREE.Vector3(0, 0, 1) : new THREE.Vector3(0, 1, 0);
    this.normals[0].crossVectors(t0, seed).normalize();
    this.binormals[0].crossVectors(t0, this.normals[0]).normalize();

    // Parallel transport around the closed curve
    for (let i = 1; i < SEGMENTS; i++) {
      this.prevT.copy(this.tangents[i - 1]);
      this.nextT.copy(this.tangents[i]);
      this.rotAxis.crossVectors(this.prevT, this.nextT);
      const sinA = this.rotAxis.length();
      if (sinA > 1e-6) {
        this.rotAxis.divideScalar(sinA);
        const angle = Math.acos(Math.max(-1, Math.min(1, this.prevT.dot(this.nextT))));
        this.quat.setFromAxisAngle(this.rotAxis, angle);
        this.normals[i].copy(this.normals[i - 1]).applyQuaternion(this.quat).normalize();
      } else {
        this.normals[i].copy(this.normals[i - 1]);
      }
      this.binormals[i].crossVectors(this.nextT, this.normals[i]).normalize();
    }

    // Close twist seam gently so the loop stays seamless
    const endNormal = this.normals[SEGMENTS - 1];
    const startNormal = this.normals[0];
    const twist = Math.atan2(
      endNormal.dot(this.binormals[0]),
      Math.max(-1, Math.min(1, endNormal.dot(startNormal))),
    );
    for (let i = 1; i < SEGMENTS; i++) {
      const a = -twist * (i / SEGMENTS);
      const c = Math.cos(a);
      const s = Math.sin(a);
      const nx = this.normals[i].x * c + this.binormals[i].x * s;
      const ny = this.normals[i].y * c + this.binormals[i].y * s;
      const nz = this.normals[i].z * c + this.binormals[i].z * s;
      this.normals[i].set(nx, ny, nz).normalize();
      this.binormals[i].crossVectors(this.tangents[i], this.normals[i]).normalize();
    }
    void invMorph;
  }

  writeToLayer(layer: TubeLayer, radius: number): void {
    const pos = layer.positions;
    const norm = layer.normals;
    let ptr = 0;

    for (let i = 0; i <= SEGMENTS; i++) {
      const idx = i % SEGMENTS;
      const p = this.points[idx];
      const n = this.normals[idx];
      const b = this.binormals[idx];

      for (let j = 0; j <= RADIAL_SEGMENTS; j++) {
        const phi = (j / RADIAL_SEGMENTS) * Math.PI * 2;
        const cosP = Math.cos(phi);
        const sinP = Math.sin(phi);

        const nx = n.x * cosP + b.x * sinP;
        const ny = n.y * cosP + b.y * sinP;
        const nz = n.z * cosP + b.z * sinP;

        norm[ptr] = nx;
        norm[ptr + 1] = ny;
        norm[ptr + 2] = nz;

        pos[ptr] = p.x + nx * radius;
        pos[ptr + 1] = p.y + ny * radius;
        pos[ptr + 2] = p.z + nz * radius;

        ptr += 3;
      }
    }

    (layer.geometry.attributes.position as THREE.BufferAttribute).needsUpdate = true;
    (layer.geometry.attributes.normal as THREE.BufferAttribute).needsUpdate = true;
  }
}

function createTubeLayer(material: THREE.ShaderMaterial): TubeLayer {
  const vertexCount = (SEGMENTS + 1) * (RADIAL_SEGMENTS + 1);
  const positions = new Float32Array(vertexCount * 3);
  const normals = new Float32Array(vertexCount * 3);
  const uvs = new Float32Array(vertexCount * 2);

  let uvPtr = 0;
  for (let i = 0; i <= SEGMENTS; i++) {
    const u = i / SEGMENTS;
    for (let j = 0; j <= RADIAL_SEGMENTS; j++) {
      uvs[uvPtr++] = u;
      uvs[uvPtr++] = j / RADIAL_SEGMENTS;
    }
  }

  const indices: number[] = [];
  const stride = RADIAL_SEGMENTS + 1;
  for (let i = 0; i < SEGMENTS; i++) {
    for (let j = 0; j < RADIAL_SEGMENTS; j++) {
      const a = i * stride + j;
      const b = (i + 1) * stride + j;
      const c = (i + 1) * stride + (j + 1);
      const d = i * stride + (j + 1);
      indices.push(a, b, d, b, c, d);
    }
  }

  const geometry = new THREE.BufferGeometry();
  geometry.setAttribute("position", new THREE.BufferAttribute(positions, 3));
  geometry.setAttribute("normal", new THREE.BufferAttribute(normals, 3));
  geometry.setAttribute("uv", new THREE.BufferAttribute(uvs, 2));
  geometry.setIndex(indices);

  const mesh = new THREE.Mesh(geometry, material);
  mesh.frustumCulled = false;

  return { mesh, geometry, material, positions, normals };
}

export class PresenceRenderer {
  private readonly container: HTMLElement;
  private readonly renderer: THREE.WebGLRenderer;
  private readonly scene: THREE.Scene;
  private readonly camera: THREE.PerspectiveCamera;
  private readonly group: THREE.Group;
  private readonly builder = new BishopTubeBuilder();
  private readonly coreLayer: TubeLayer;
  private readonly glowLayer: TubeLayer;
  private readonly echoLayer: TubeLayer;
  private readonly reducedMotion: boolean;
  private readonly resizeObserver: ResizeObserver | null;

  private phase: PresencePhase = "idle";
  private micEnergy = 0;
  private tutorEnergy = 0;
  private smoothEnergy = 0;
  private morph = 0.0; // starts as infinity loop, settles into luminous ring
  private spinAngle = 0;
  private rafId: number | null = null;
  private lastNow = performance.now();
  private destroyed = false;

  constructor(container: HTMLElement) {
    this.container = container;
    this.reducedMotion = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches ?? false;

    this.renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true, powerPreference: "high-performance" });
    this.renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    this.renderer.setClearColor(0x000000, 0);
    container.appendChild(this.renderer.domElement);

    this.scene = new THREE.Scene();
    this.camera = new THREE.PerspectiveCamera(42, 1, 0.1, 200);
    this.camera.position.set(0, 0, 44);

    this.group = new THREE.Group();
    this.scene.add(this.group);

    this.coreLayer = createTubeLayer(
      new THREE.ShaderMaterial({
        vertexShader: CORE_VERT,
        fragmentShader: CORE_FRAG,
        transparent: true,
        depthWrite: false,
        uniforms: {
          uOpacity: { value: 0.96 },
          uEnergy: { value: 0.1 },
          uTime: { value: 0 },
          uColorInner: { value: new THREE.Color("#fffdf9") },
          uColorRim: { value: new THREE.Color("#ffd8c7") },
        },
      }),
    );

    this.glowLayer = createTubeLayer(
      new THREE.ShaderMaterial({
        vertexShader: CORE_VERT,
        fragmentShader: GLOW_FRAG,
        transparent: true,
        depthWrite: false,
        blending: THREE.AdditiveBlending,
        uniforms: {
          uOpacity: { value: 0.28 },
          uEnergy: { value: 0.1 },
          uGlowColor: { value: new THREE.Color("#ff9d7e") },
        },
      }),
    );

    this.echoLayer = createTubeLayer(
      new THREE.ShaderMaterial({
        vertexShader: CORE_VERT,
        fragmentShader: CORE_FRAG,
        transparent: true,
        depthWrite: false,
        uniforms: {
          uOpacity: { value: 0.24 },
          uEnergy: { value: 0.1 },
          uTime: { value: 0 },
          uColorInner: { value: new THREE.Color("#ffe7dc") },
          uColorRim: { value: new THREE.Color("#fffdf9") },
        },
      }),
    );

    this.group.add(this.glowLayer.mesh);
    this.group.add(this.echoLayer.mesh);
    this.group.add(this.coreLayer.mesh);

    this.handleResize();
    window.addEventListener("resize", this.handleResize);
    this.resizeObserver =
      typeof ResizeObserver !== "undefined" ? new ResizeObserver(() => this.handleResize()) : null;
    this.resizeObserver?.observe(container);
    this.rafId = requestAnimationFrame(this.tick);
  }

  setState(phase: PresencePhase, micEnergy: number, tutorEnergy: number): void {
    this.phase = phase;
    this.micEnergy = clamp01(micEnergy);
    this.tutorEnergy = clamp01(tutorEnergy);
  }

  private handleResize = (): void => {
    if (this.destroyed) return;
    const w = Math.max(1, this.container.clientWidth);
    const h = Math.max(1, this.container.clientHeight);
    this.camera.aspect = w / h;
    this.camera.updateProjectionMatrix();
    this.renderer.setSize(w, h, false);
  };

  private tick = (now: number): void => {
    if (this.destroyed) return;
    const dt = Math.min(0.05, Math.max(0.001, (now - this.lastNow) / 1000));
    this.lastNow = now;
    const timeSec = now * 0.001;

    // Target morph: 0 = 3D infinity helix (connecting / thinking), 1 = luminous ring (idle / listening / speaking)
    const targetMorph = this.phase === "connecting" || this.phase === "thinking" ? 0.12 : 0.98;
    const morphRate = this.reducedMotion ? 4.0 : 2.1;
    this.morph += (targetMorph - this.morph) * Math.min(1, dt * morphRate);

    const activeEnergy =
      this.phase === "speaking"
        ? Math.max(this.tutorEnergy, 0.18 + 0.08 * Math.sin(timeSec * 6.0))
        : this.phase === "listening"
          ? Math.max(this.micEnergy, 0.05)
          : this.phase === "connecting" || this.phase === "thinking"
            ? 0.28
            : 0.04;

    this.smoothEnergy += (activeEnergy - this.smoothEnergy) * Math.min(1, dt * 8.5);

    const spinSpeed =
      this.reducedMotion
        ? 0.25
        : this.phase === "connecting"
          ? 2.2
          : this.phase === "thinking"
            ? 1.5
            : 0.45 + this.smoothEnergy * 0.7;
    this.spinAngle += spinSpeed * dt;

    // Gentle orbital tilt when in infinity mode, steady face-on when ring
    const tiltFactor = 1 - this.morph;
    this.group.rotation.y = Math.sin(timeSec * 0.65) * 0.35 * tiltFactor;
    this.group.rotation.x = Math.cos(timeSec * 0.5) * 0.22 * tiltFactor;

    const breathe = 1 + (this.reducedMotion ? 0.006 : 0.022) * Math.sin(timeSec * 1.9);
    const audioLift = this.phase === "speaking" ? 1 + this.smoothEnergy * 0.085 : 1 - this.micEnergy * 0.035;
    const scale = breathe * audioLift;

    const ringRadius = 10.6;
    const waveAmp =
      this.phase === "speaking"
        ? 0.22 + this.smoothEnergy * 1.35
        : this.phase === "listening"
          ? 0.12 + this.micEnergy * 0.85
          : 0.12;
    const wavePhase = timeSec * (this.phase === "speaking" ? 4.2 : 2.1);

    this.builder.evaluateCurve(this.spinAngle, this.morph, waveAmp, wavePhase, ringRadius, scale);
    this.builder.writeToLayer(this.coreLayer, lerp(0.48, 0.42 + this.smoothEnergy * 0.12, this.morph));
    this.builder.writeToLayer(this.glowLayer, lerp(1.45, 1.55 + this.smoothEnergy * 0.85, this.morph));

    // Gossamer echo filament trails gracefully during infinity / active speech
    const echoAlpha = clamp01((1 - this.morph) * 0.42 + this.smoothEnergy * 0.34);
    this.echoLayer.mesh.visible = echoAlpha > 0.03;
    if (this.echoLayer.mesh.visible) {
      this.builder.evaluateCurve(
        this.spinAngle - 0.34,
        clamp01(this.morph * 0.94),
        waveAmp * 1.35,
        wavePhase - 0.55,
        ringRadius * 1.03,
        scale,
      );
      this.builder.writeToLayer(this.echoLayer, 0.21);
    }

    this.coreLayer.material.uniforms.uEnergy.value = this.smoothEnergy;
    this.coreLayer.material.uniforms.uTime.value = timeSec;

    this.glowLayer.material.uniforms.uOpacity.value = 0.24 + this.smoothEnergy * 0.32;
    this.glowLayer.material.uniforms.uEnergy.value = this.smoothEnergy;

    this.echoLayer.material.uniforms.uOpacity.value = echoAlpha;
    this.echoLayer.material.uniforms.uEnergy.value = this.smoothEnergy;
    this.echoLayer.material.uniforms.uTime.value = timeSec;

    this.renderer.render(this.scene, this.camera);
    this.rafId = requestAnimationFrame(this.tick);
  };

  destroy(): void {
    if (this.destroyed) return;
    this.destroyed = true;
    if (this.rafId !== null) cancelAnimationFrame(this.rafId);
    window.removeEventListener("resize", this.handleResize);
    this.resizeObserver?.disconnect();
    for (const layer of [this.coreLayer, this.glowLayer, this.echoLayer]) {
      layer.geometry.dispose();
      layer.material.dispose();
    }
    this.renderer.dispose();
    this.renderer.domElement.remove();
  }
}
