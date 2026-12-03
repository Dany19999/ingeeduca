import { FaceLandmarker, FilesetResolver } from "@mediapipe/tasks-vision";

const MEDIAPIPE_WASM_CDNS = [
  "https://cdn.jsdelivr.net/npm/@mediapipe/tasks-vision@1.2.3/wasm",
  "https://unpkg.com/@mediapipe/tasks-vision@1.2.3/wasm"
];

const FACE_LANDMARKER_MODEL_URL =
  "https://storage.googleapis.com/mediapipe-models/face_landmarker/face_landmarker/float16/1/face_landmarker.task";

const clamp01 = (v) => Math.max(0, Math.min(1, v));

/**
 * Motor biométrico facial 3D optimizado basado en MediaPipe Face Landmarker
 * (468 puntos faciales 3D + 52 Blendshapes).
 *
 * Optimizaciones incluidas:
 * - Auto-calibración suave de la línea base neutra (pitch / ceño) para adaptarse
 *   a la altura de la cámara de cualquier laptop o celular.
 * - Histéresis anti-parpadeo para transiciones estables entre emociones.
 * - Omisión automática cuando la pestaña está en segundo plano o el frame de video no avanzó.
 * - Reutilización de memoria (zero-GC) en el ciclo de inferencia.
 */
export class FaceEmotionEngine {
  constructor() {
    this.landmarker = null;
    this.lastTimestamp = 0;
    this.lastVideoTime = -1;
    this.consecutiveBlinkFrames = 0;
    this.noFaceFrames = 0;
    this.activeClass = "atento";
    this.lastResult = null;

    // Auto-calibración ligera del ángulo vertical neutro de la cámara del usuario
    this.pitchBaseline = 0.17;
    this.baselineSamples = 0;

    // Mapa reutilizable para evitar asignaciones en cada frame
    this.bsMap = Object.create(null);

    this.smoothed = {
      atento: 0.85,
      distraido: 0.05,
      triste: 0.05,
      alegre: 0.05
    };
  }

  async init() {
    if (this.landmarker) return this;

    let vision = null;
    let lastErr = null;
    for (const wasmBase of MEDIAPIPE_WASM_CDNS) {
      try {
        vision = await FilesetResolver.forVisionTasks(wasmBase);
        break;
      } catch (err) {
        lastErr = err;
        console.warn("[MediaPipe] Error cargando WASM desde", wasmBase, err?.message || err);
      }
    }

    if (!vision) {
      throw lastErr || new Error("No se pudo cargar el entorno WASM de MediaPipe Vision.");
    }

    const commonOptions = {
      runningMode: "VIDEO",
      numFaces: 1,
      minFaceDetectionConfidence: 0.45,
      minFacePresenceConfidence: 0.45,
      minTrackingConfidence: 0.45,
      outputFaceBlendshapes: true,
      outputFacialTransformationMatrixes: false
    };

    // Intentar GPU primero (óptimo para escritorio y móviles modernos) con fallback seguro a CPU
    try {
      this.landmarker = await FaceLandmarker.createFromOptions(vision, {
        ...commonOptions,
        baseOptions: {
          modelAssetPath: FACE_LANDMARKER_MODEL_URL,
          delegate: "GPU"
        }
      });
    } catch (gpuErr) {
      console.warn("[MediaPipe] GPU no disponible, activando delegate CPU:", gpuErr?.message || gpuErr);
      this.landmarker = await FaceLandmarker.createFromOptions(vision, {
        ...commonOptions,
        baseOptions: {
          modelAssetPath: FACE_LANDMARKER_MODEL_URL,
          delegate: "CPU"
        }
      });
    }

    return this;
  }

  getClassLabels() {
    return ["atento", "distraido", "triste", "alegre"];
  }

  /**
   * Ejecuta inferencia sobre un HTMLVideoElement y devuelve:
   *   [{ className: "atento", probability }, ...] + `.meta`
   */
  predict(videoEl) {
    if (!this.landmarker || !videoEl || videoEl.videoWidth === 0 || videoEl.videoHeight === 0) {
      return [];
    }

    // Ahorro de CPU/batería: no procesar si la pestaña está oculta
    if (typeof document !== "undefined" && document.hidden) {
      return this.lastResult || [];
    }

    // Evitar reprocesar exactamente el mismo frame de video
    if (videoEl.currentTime > 0 && videoEl.currentTime === this.lastVideoTime && this.lastResult) {
      return this.lastResult;
    }
    this.lastVideoTime = videoEl.currentTime;

    // MediaPipe en modo VIDEO exige timestamps estrictamente crecientes en ms
    const now = Math.round(performance.now());
    const timestampMs = now > this.lastTimestamp ? now : this.lastTimestamp + 1;
    this.lastTimestamp = timestampMs;

    const result = this.landmarker.detectForVideo(videoEl, timestampMs);
    const hasFace =
      Array.isArray(result?.faceLandmarks) &&
      result.faceLandmarks.length > 0 &&
      Array.isArray(result?.faceBlendshapes) &&
      result.faceBlendshapes.length > 0;

    let rawAtento = 0.1;
    let rawDistraido = 0.1;
    let rawTriste = 0.1;
    let rawAlegre = 0.1;
    let motivo = "Enfoque sostenido";

    if (!hasFace) {
      this.noFaceFrames += 1;
      this.consecutiveBlinkFrames = 0;

      if (this.noFaceFrames >= 2) {
        rawAtento = 0.04;
        rawDistraido = 0.90;
        rawTriste = 0.04;
        rawAlegre = 0.02;
        motivo = "Rostro fuera de cámara";
      } else {
        rawAtento = this.smoothed.atento;
        rawDistraido = this.smoothed.distraido;
        rawTriste = this.smoothed.triste;
        rawAlegre = this.smoothed.alegre;
        motivo = "Recalibrando rostro";
      }
    } else {
      this.noFaceFrames = 0;
      const landmarks = result.faceLandmarks[0];
      const categories = result.faceBlendshapes[0]?.categories || [];

      const bs = this.bsMap;
      for (let i = 0; i < categories.length; i++) {
        bs[categories[i].categoryName] = categories[i].score;
      }

      const g = (name) => bs[name] || 0;

      // 1. ALEGRE: sonrisa + elevación de mejillas (sonrisa Duchenne)
      const smile = (g("mouthSmileLeft") + g("mouthSmileRight")) * 0.5;
      const cheek = (g("cheekSquintLeft") + g("cheekSquintRight")) * 0.5;
      const alegreScore = clamp01(Math.max(0, smile - 0.13) * 2.0 + cheek * 0.45);

      // 2. TRISTE / FATIGA: comisuras hacia abajo + ceño interno elevado + somnolencia / bostezo
      const frown = (g("mouthFrownLeft") + g("mouthFrownRight")) * 0.5;
      const browInner = g("browInnerUp");
      const browDown = (g("browDownLeft") + g("browDownRight")) * 0.5;
      const eyeBlink = (g("eyeBlinkLeft") + g("eyeBlinkRight")) * 0.5;
      const jawOpen = g("jawOpen");

      if (eyeBlink > 0.58) {
        this.consecutiveBlinkFrames += 1;
      } else {
        this.consecutiveBlinkFrames = Math.max(0, this.consecutiveBlinkFrames - 1);
      }

      const drowsyBoost = this.consecutiveBlinkFrames >= 3 ? 0.72 : 0;
      const yawnBoost = jawOpen > 0.55 && smile < 0.22 ? 0.55 : 0;

      let sadExpr =
        Math.max(0, frown - 0.07) * 2.35 +
        Math.max(0, browInner - 0.12) * 1.40 +
        Math.max(0, browDown - 0.24) * 0.55;

      if (frown > 0.14 && browInner > 0.12) {
        sadExpr += 0.24;
      }

      const smileSuppress = smile > 0.35 ? 0.18 : 1.0;
      const tristeScore = clamp01(sadExpr * smileSuppress + drowsyBoost + yawnBoost);

      // 3. DISTRAÍDO: giro de cabeza (Yaw), inclinación vertical relativa (Pitch) y desvío ocular
      const nose = landmarks[1];
      const leftEdge = landmarks[234];
      const rightEdge = landmarks[454];
      const forehead = landmarks[10];
      const chin = landmarks[152];

      let yawRatio = 0;
      let yawScore = 0;
      let pitchScore = 0;

      if (nose && leftEdge && rightEdge) {
        const faceWidth = Math.max(0.001, Math.abs(rightEdge.x - leftEdge.x));
        const distLeft = Math.abs(nose.x - leftEdge.x);
        const distRight = Math.abs(rightEdge.x - nose.x);
        yawRatio = Math.abs(distLeft - distRight) / faceWidth;
        yawScore = clamp01((yawRatio - 0.25) * 2.95);
      }

      if (nose && forehead && chin) {
        const distTop = Math.max(0.001, nose.y - forehead.y);
        const distBottom = Math.max(0.001, chin.y - nose.y);
        const pitchRatio = (distTop - distBottom) / (distTop + distBottom);

        // Auto-calibrar la línea base neutra durante las primeras muestras frontales centradas
        if (this.baselineSamples < 12 && yawRatio < 0.16 && pitchRatio > -0.05 && pitchRatio < 0.32) {
          this.pitchBaseline = this.pitchBaseline * 0.8 + pitchRatio * 0.2;
          this.baselineSamples += 1;
        }

        const pitchDelta = pitchRatio - this.pitchBaseline;
        const pitchDown = clamp01((pitchDelta - 0.17) * 3.1);
        const pitchUp = clamp01((-0.26 - pitchDelta) * 3.0);
        pitchScore = Math.max(pitchDown, pitchUp);
      }

      const lookRight = (g("eyeLookOutLeft") + g("eyeLookInRight")) * 0.5;
      const lookLeft = (g("eyeLookInLeft") + g("eyeLookOutRight")) * 0.5;
      const lookSide = Math.max(lookLeft, lookRight);
      const lookDown = (g("eyeLookDownLeft") + g("eyeLookDownRight")) * 0.5;
      const gazeScore = clamp01(
        Math.max((lookSide - 0.46) * 2.25, (lookDown - 0.58) * 2.05)
      );

      const distraidoScore = clamp01(Math.max(yawScore, pitchScore, gazeScore * 0.92));

      // 4. ATENTO: rostro centrado mirando a pantalla
      const maxNoAtento = Math.max(distraidoScore * 1.15, alegreScore * 0.95, tristeScore * 0.95);
      const atentoScore = clamp01(1.0 - maxNoAtento);

      if (distraidoScore >= 0.45 && distraidoScore >= alegreScore && distraidoScore >= tristeScore) {
        motivo = yawScore >= pitchScore ? "Cabeza/mirada desviada" : "Mirando abajo o fuera";
      } else if (alegreScore >= 0.35 && alegreScore >= tristeScore) {
        motivo = "Sonrisa detectada";
      } else if (tristeScore >= 0.35) {
        motivo = drowsyBoost > 0 ? "Fatiga ocular detectada" : yawnBoost > 0 ? "Bostezo / cansancio" : "Expresión de decaimiento";
      } else {
        motivo = "Mirada centrada en clase";
      }

      const wAtento = Math.max(0.05, atentoScore);
      const wDistraido = Math.max(0.03, distraidoScore * 1.15);
      const wTriste = Math.max(0.03, tristeScore * 1.15);
      const wAlegre = Math.max(0.03, alegreScore * 1.15);
      const suma = wAtento + wDistraido + wTriste + wAlegre;

      rawAtento = wAtento / suma;
      rawDistraido = wDistraido / suma;
      rawTriste = wTriste / suma;
      rawAlegre = wAlegre / suma;
    }

    // Suavizado temporal EMA (alpha=0.52) para balancear respuesta rápida y estabilidad
    const alpha = 0.52;
    const invAlpha = 1 - alpha;
    this.smoothed.atento = alpha * rawAtento + invAlpha * this.smoothed.atento;
    this.smoothed.distraido = alpha * rawDistraido + invAlpha * this.smoothed.distraido;
    this.smoothed.triste = alpha * rawTriste + invAlpha * this.smoothed.triste;
    this.smoothed.alegre = alpha * rawAlegre + invAlpha * this.smoothed.alegre;

    const totalSmooth =
      this.smoothed.atento +
      this.smoothed.distraido +
      this.smoothed.triste +
      this.smoothed.alegre;

    const probs = {
      atento: this.smoothed.atento / totalSmooth,
      distraido: this.smoothed.distraido / totalSmooth,
      triste: this.smoothed.triste / totalSmooth,
      alegre: this.smoothed.alegre / totalSmooth
    };

    // Histéresis ligera (+0.05) para que no parpadee entre dos clases empatadas
    const currentProb = probs[this.activeClass] || 0;
    let bestClass = this.activeClass;
    let bestProb = currentProb + 0.05;
    for (const cls of ["atento", "distraido", "triste", "alegre"]) {
      if (probs[cls] > bestProb) {
        bestProb = probs[cls];
        bestClass = cls;
      }
    }
    this.activeClass = bestClass;

    const predicciones = [
      { className: "atento", probability: probs.atento },
      { className: "distraido", probability: probs.distraido },
      { className: "triste", probability: probs.triste },
      { className: "alegre", probability: probs.alegre }
    ];

    predicciones.meta = {
      motivo,
      rostroDetectado: hasFace,
      claseEstable: bestClass
    };

    this.lastResult = predicciones;
    return predicciones;
  }

  dispose() {
    this.lastResult = null;
    if (this.landmarker) {
      try {
        this.landmarker.close();
      } catch {
        // ignorar errores de cierre
      }
      this.landmarker = null;
    }
  }
}
