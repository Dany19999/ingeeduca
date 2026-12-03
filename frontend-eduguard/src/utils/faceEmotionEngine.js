import { FaceLandmarker, FilesetResolver } from "@mediapipe/tasks-vision";

const MEDIAPIPE_WASM_CDNS = [
  "https://cdn.jsdelivr.net/npm/@mediapipe/tasks-vision@1.2.3/wasm",
  "https://unpkg.com/@mediapipe/tasks-vision@1.2.3/wasm"
];

const FACE_LANDMARKER_MODEL_URL =
  "https://storage.googleapis.com/mediapipe-models/face_landmarker/face_landmarker/float16/1/face_landmarker.task";

const clamp01 = (v) => Math.max(0, Math.min(1, v));

/**
 * Motor biométrico facial 3D basado en MediaPipe Face Landmarker (52 Blendshapes + Pose 3D).
 * Reemplaza al clasificador genérico 96x96 grayscale de Teachable Machine,
 * logrando detección real de emociones y atención independiente del fondo,
 * la iluminación y la persona frente a la cámara.
 */
export class FaceEmotionEngine {
  constructor() {
    this.landmarker = null;
    this.lastTimestamp = 0;
    this.consecutiveBlinkFrames = 0;
    this.noFaceFrames = 0;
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

    // Intentar GPU primero (óptimo para escritorio y móviles modernos) con fallback seguro a CPU
    try {
      this.landmarker = await FaceLandmarker.createFromOptions(vision, {
        baseOptions: {
          modelAssetPath: FACE_LANDMARKER_MODEL_URL,
          delegate: "GPU"
        },
        runningMode: "VIDEO",
        numFaces: 1,
        minFaceDetectionConfidence: 0.45,
        minFacePresenceConfidence: 0.45,
        minTrackingConfidence: 0.45,
        outputFaceBlendshapes: true,
        outputFacialTransformationMatrixes: false
      });
    } catch (gpuErr) {
      console.warn("[MediaPipe] GPU no disponible, activando delegate CPU:", gpuErr?.message || gpuErr);
      this.landmarker = await FaceLandmarker.createFromOptions(vision, {
        baseOptions: {
          modelAssetPath: FACE_LANDMARKER_MODEL_URL,
          delegate: "CPU"
        },
        runningMode: "VIDEO",
        numFaces: 1,
        minFaceDetectionConfidence: 0.45,
        minFacePresenceConfidence: 0.45,
        minTrackingConfidence: 0.45,
        outputFaceBlendshapes: true,
        outputFacialTransformationMatrixes: false
      });
    }

    return this;
  }

  getClassLabels() {
    return ["atento", "distraido", "triste", "alegre"];
  }

  /**
   * Ejecuta inferencia sobre un HTMLVideoElement y devuelve el mismo formato
   * compatible con el pipeline de AulaVirtual:
   *   [{ className: "atento", probability }, ...]
   * además de metadatos de diagnóstico en la propiedad `.meta`.
   */
  predict(videoEl) {
    if (!this.landmarker || !videoEl || videoEl.videoWidth === 0 || videoEl.videoHeight === 0) {
      return [];
    }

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

    let raw = { atento: 0.1, distraido: 0.1, triste: 0.1, alegre: 0.1 };
    let motivo = "Enfoque sostenido";

    if (!hasFace) {
      this.noFaceFrames += 1;
      this.consecutiveBlinkFrames = 0;

      if (this.noFaceFrames >= 2) {
        raw = { atento: 0.04, distraido: 0.90, triste: 0.04, alegre: 0.02 };
        motivo = "Rostro fuera de cámara";
      } else {
        // Evitar falsos positivos si se pierde 1 solo frame al moverse
        raw = { ...this.smoothed };
        motivo = "Recalibrando rostro";
      }
    } else {
      this.noFaceFrames = 0;
      const landmarks = result.faceLandmarks[0];
      const categories = result.faceBlendshapes[0]?.categories || [];

      const bs = Object.create(null);
      for (let i = 0; i < categories.length; i++) {
        bs[categories[i].categoryName] = categories[i].score;
      }

      const g = (name) => bs[name] || 0;

      // 1. ALEGRE: sonrisa + elevación de mejillas (sonrisa Duchenne)
      const smile = (g("mouthSmileLeft") + g("mouthSmileRight")) / 2;
      const cheek = (g("cheekSquintLeft") + g("cheekSquintRight")) / 2;
      const alegreScore = clamp01(Math.max(0, smile - 0.14) * 1.95 + cheek * 0.45);

      // 2. TRISTE / FATIGA: comisuras hacia abajo + ceño interno elevado + ojos cerrados sostenidos / bostezo
      const frown = (g("mouthFrownLeft") + g("mouthFrownRight")) / 2;
      const browInner = g("browInnerUp");
      const browDown = (g("browDownLeft") + g("browDownRight")) / 2;
      const eyeBlink = (g("eyeBlinkLeft") + g("eyeBlinkRight")) / 2;
      const jawOpen = g("jawOpen");

      if (eyeBlink > 0.58) {
        this.consecutiveBlinkFrames += 1;
      } else {
        this.consecutiveBlinkFrames = Math.max(0, this.consecutiveBlinkFrames - 1);
      }

      const drowsyBoost = this.consecutiveBlinkFrames >= 3 ? 0.68 : 0;
      const yawnBoost = jawOpen > 0.55 && smile < 0.22 ? 0.52 : 0;

      let sadExpr =
        Math.max(0, frown - 0.07) * 2.3 +
        Math.max(0, browInner - 0.12) * 1.35 +
        Math.max(0, browDown - 0.24) * 0.55;

      if (frown > 0.15 && browInner > 0.13) {
        sadExpr += 0.22;
      }

      // Reducir señal triste si claramente hay sonrisa
      const smileSuppress = smile > 0.35 ? 0.2 : 1.0;
      const tristeScore = clamp01(sadExpr * smileSuppress + drowsyBoost + yawnBoost);

      // 3. DISTRAÍDO: giro de cabeza (Yaw), inclinación vertical (Pitch) y desvío de mirada (Eye Gaze)
      const nose = landmarks[1];
      const leftEdge = landmarks[234];
      const rightEdge = landmarks[454];
      const forehead = landmarks[10];
      const chin = landmarks[152];

      let yawScore = 0;
      let pitchScore = 0;

      if (nose && leftEdge && rightEdge) {
        const faceWidth = Math.max(0.001, Math.abs(rightEdge.x - leftEdge.x));
        const distLeft = Math.abs(nose.x - leftEdge.x);
        const distRight = Math.abs(rightEdge.x - nose.x);
        const yawRatio = Math.abs(distLeft - distRight) / faceWidth;
        // Mirando de frente ~0.0 - 0.20; girando la cabeza a un lado > 0.28
        yawScore = clamp01((yawRatio - 0.26) * 2.9);
      }

      if (nose && forehead && chin) {
        const distTop = Math.max(0.001, nose.y - forehead.y);
        const distBottom = Math.max(0.001, chin.y - nose.y);
        const pitchRatio = (distTop - distBottom) / (distTop + distBottom);
        // En vista frontal normal pitchRatio ronda +0.12 a +0.24
        // Mirando claramente abajo (celular/mesa) > 0.36 | arriba (techo) < -0.14
        const pitchDown = clamp01((pitchRatio - 0.36) * 3.0);
        const pitchUp = clamp01((-0.14 - pitchRatio) * 3.0);
        pitchScore = Math.max(pitchDown, pitchUp);
      }

      const lookRight = (g("eyeLookOutLeft") + g("eyeLookInRight")) / 2;
      const lookLeft = (g("eyeLookInLeft") + g("eyeLookOutRight")) / 2;
      const lookSide = Math.max(lookLeft, lookRight);
      const lookDown = (g("eyeLookDownLeft") + g("eyeLookDownRight")) / 2;
      const gazeScore = clamp01(
        Math.max((lookSide - 0.48) * 2.2, (lookDown - 0.60) * 2.0)
      );

      const distraidoScore = clamp01(Math.max(yawScore, pitchScore, gazeScore * 0.92));

      // 4. ATENTO: rostro centrado mirando a pantalla sin fatiga ni desvío fuerte
      const maxNoAtento = Math.max(distraidoScore * 1.15, alegreScore * 0.95, tristeScore * 0.95);
      const atentoScore = clamp01(1.0 - maxNoAtento);

      // Motivo descriptivo para depuración / UI
      if (distraidoScore >= 0.45 && distraidoScore >= alegreScore && distraidoScore >= tristeScore) {
        motivo = yawScore >= pitchScore ? "Cabeza/mirada desviada" : "Mirando abajo o fuera";
      } else if (alegreScore >= 0.35 && alegreScore >= tristeScore) {
        motivo = "Sonrisa detectada";
      } else if (tristeScore >= 0.35) {
        motivo = drowsyBoost > 0 ? "Fatiga ocular detectada" : yawnBoost > 0 ? "Bostezo / cansancio" : "Expresión de decaimiento";
      } else {
        motivo = "Mirada centrada en clase";
      }

      // Normalizar para que las 4 clases sumen 1.0 (formato probabilístico)
      const wAtento = Math.max(0.05, atentoScore);
      const wDistraido = Math.max(0.03, distraidoScore * 1.15);
      const wTriste = Math.max(0.03, tristeScore * 1.15);
      const wAlegre = Math.max(0.03, alegreScore * 1.15);
      const suma = wAtento + wDistraido + wTriste + wAlegre;

      raw = {
        atento: wAtento / suma,
        distraido: wDistraido / suma,
        triste: wTriste / suma,
        alegre: wAlegre / suma
      };
    }

    // Suavizado temporal EMA (alpha=0.55) para transiciones fluidas sin parpadeo
    const alpha = 0.55;
    this.smoothed = {
      atento: alpha * raw.atento + (1 - alpha) * this.smoothed.atento,
      distraido: alpha * raw.distraido + (1 - alpha) * this.smoothed.distraido,
      triste: alpha * raw.triste + (1 - alpha) * this.smoothed.triste,
      alegre: alpha * raw.alegre + (1 - alpha) * this.smoothed.alegre
    };

    const totalSmooth =
      this.smoothed.atento +
      this.smoothed.distraido +
      this.smoothed.triste +
      this.smoothed.alegre;

    const predicciones = [
      { className: "atento", probability: this.smoothed.atento / totalSmooth },
      { className: "distraido", probability: this.smoothed.distraido / totalSmooth },
      { className: "triste", probability: this.smoothed.triste / totalSmooth },
      { className: "alegre", probability: this.smoothed.alegre / totalSmooth }
    ];

    predicciones.meta = {
      motivo,
      rostroDetectado: hasFace
    };

    return predicciones;
  }

  dispose() {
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
