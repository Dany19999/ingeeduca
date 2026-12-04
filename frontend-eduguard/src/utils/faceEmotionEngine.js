import { FaceLandmarker, FilesetResolver } from "@mediapipe/tasks-vision";

const MEDIAPIPE_WASM_CDNS = [
  "https://cdn.jsdelivr.net/npm/@mediapipe/tasks-vision@1.2.3/wasm",
  "https://unpkg.com/@mediapipe/tasks-vision@1.2.3/wasm"
];

const FACE_LANDMARKER_MODEL_URL =
  "https://storage.googleapis.com/mediapipe-models/face_landmarker/face_landmarker/float16/1/face_landmarker.task";

const clamp = (v, min, max) => Math.max(min, Math.min(max, v));
const clamp01 = (v) => clamp(v, 0, 1);

const dist2D = (a, b) => {
  if (!a || !b) return 0;
  return Math.hypot(a.x - b.x, a.y - b.y);
};

/**
 * Eye Aspect Ratio (EAR) geométrico para medir apertura ocular real.
 */
const calcEAR = (lm, p1, p2, p3, p4, p5, p6) => {
  const horiz = dist2D(lm[p1], lm[p4]);
  if (horiz < 0.001) return 0.28;
  const vert1 = dist2D(lm[p2], lm[p6]);
  const vert2 = dist2D(lm[p3], lm[p5]);
  return (vert1 + vert2) / (2 * horiz);
};

/**
 * Extrae ángulos 3D reales (yaw, pitch en grados) desde la matriz 4x4 de MediaPipe,
 * auto-detectando el orden de almacenamiento (column-major / row-major).
 */
const extractHeadPoseDeg = (matrixData) => {
  if (!matrixData || matrixData.length < 16) return null;
  const m = matrixData;
  const colTrans = Math.abs(m[12]) + Math.abs(m[13]) + Math.abs(m[14]);
  const rowTrans = Math.abs(m[3]) + Math.abs(m[7]) + Math.abs(m[11]);
  const isRowMajor = rowTrans > colTrans;

  const zx = isRowMajor ? m[2] : m[8];
  const zy = isRowMajor ? m[6] : m[9];
  const zz = m[10];

  const yawDeg = Math.atan2(zx, Math.max(0.0001, Math.abs(zz))) * (180 / Math.PI);
  const pitchDeg = Math.atan2(zy, Math.max(0.0001, Math.abs(zz))) * (180 / Math.PI);
  return { yawDeg, pitchDeg };
};

// EMA de 5 frames: alpha = 2 / (N + 1) = 2 / 6 = 0.3333
const EMA_ALPHA = 2 / (5 + 1);
const CALIBRATION_DURATION_MS = 2500;
const DISTRACTED_HOLD_MS = 2500;
const SAD_HOLD_MS = 2000;
const FATIGUE_HOLD_MS = 6000; // 6 segundos continuos obligatorios antes de emitir "Fatiga detectada"

/**
 * Motor biométrico facial 3D 100% real (MediaPipe FaceLandmarker + Blendshapes).
 * - Autocalibración automática de postura neutral y apertura ocular personal (baselineEAR / 1 - eyeBlink)
 *   durante 2.5s al iniciar cámara o pulsar "Recalibrar" (funciona en celular vertical y laptop).
 * - Todas las desviaciones de mirada/cabeza y cierre ocular son 100% relativas al baseline calibrado.
 * - Suavizado exponencial EMA de 5 frames sobre landmarks/blendshapes reales.
 * - Clasificación estricta:
 *   • Atento: deltaYaw < 22° y deltaPitch < 20°, ojos abiertos -> 80% a 98%
 *   • Alegre: mouthSmile > 0.45 con mirada en clase -> 88% a 100%
 *   • Triste: mouthFrown > 0.40 y browInnerUp > 0.38 sostenido > 2.0s -> 45% a 65%
 *   • Distraído: deltaYaw >= 22° o deltaPitch >= 20° o rostro ausente sostenido > 2.5s -> 15% a 35%
 *   • Fatiga: cierre ocular relativo (earActual < baselineEAR * 0.62 o eyeBlink > 0.65 relativo)
 *     o bostezo sostenido (jawOpen > 0.60) continuo durante >= 6.0s -> 18% a 32%
 */
export class FaceEmotionEngine {
  constructor() {
    this.landmarker = null;
    this.lastTimestamp = 0;
    this.lastVideoTime = -1;
    this.lastResult = null;
    this.bsMap = Object.create(null);

    this.resetCalibration();
  }

  resetCalibration() {
    this.calibrationStartMs = null;
    this.isCalibrated = false;
    this.calSamples = 0;

    // Acumuladores de baseline (2.5 segundos)
    this.sumYaw = 0;
    this.sumPitch = 0;
    this.sumEAR = 0;
    this.sumEARAll = 0;
    this.sumEyeOpen = 0;
    this.sumEyeOpenAll = 0;
    this.earCalSamples = 0;
    this.sumLookDown = 0;
    this.sumLookLeft = 0;
    this.sumLookRight = 0;
    this.sumSmile = 0;
    this.sumFrown = 0;
    this.sumBrowInner = 0;

    // Valores de postura neutral y apertura ocular personal calibrados
    this.baselineYaw = 0;
    this.baselinePitch = 0;
    this.baselineEAR = 0.26;
    this.baselineEyeOpen = 0.85;
    this.baselineBlink = 0.15;
    this.baselineLookDown = 0.25;
    this.baselineLookLeft = 0.15;
    this.baselineLookRight = 0.15;
    this.baselineSmile = 0.05;
    this.baselineFrown = 0.05;
    this.baselineBrowInner = 0.05;

    // Estado EMA de 5 frames
    this.emaInitialized = false;
    this.ema = {
      yaw: 0,
      pitch: 0,
      ear: 0.26,
      lookDown: 0,
      lookLeft: 0,
      lookRight: 0,
      smile: 0,
      frown: 0,
      browInner: 0,
      blink: 0,
      jawOpen: 0
    };

    // Temporizadores reales de persistencia (ms)
    this.distractedSinceMs = null;
    this.sadSinceMs = null;
    this.noFaceSinceMs = null;
    this.eyesClosedSinceMs = null;
    this.yawnSinceMs = null;
    this.activeClass = "atento";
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
      outputFacialTransformationMatrixes: true
    };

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
    return ["atento", "distraido", "triste", "alegre", "fatiga"];
  }

  _updateEma(raw) {
    if (!this.emaInitialized) {
      this.ema = { ...raw };
      this.emaInitialized = true;
      return this.ema;
    }
    const a = EMA_ALPHA;
    const inv = 1 - a;
    this.ema.yaw = a * raw.yaw + inv * this.ema.yaw;
    this.ema.pitch = a * raw.pitch + inv * this.ema.pitch;
    this.ema.ear = a * raw.ear + inv * this.ema.ear;
    this.ema.lookDown = a * raw.lookDown + inv * this.ema.lookDown;
    this.ema.lookLeft = a * raw.lookLeft + inv * this.ema.lookLeft;
    this.ema.lookRight = a * raw.lookRight + inv * this.ema.lookRight;
    this.ema.smile = a * raw.smile + inv * this.ema.smile;
    this.ema.frown = a * raw.frown + inv * this.ema.frown;
    this.ema.browInner = a * raw.browInner + inv * this.ema.browInner;
    this.ema.blink = a * raw.blink + inv * this.ema.blink;
    this.ema.jawOpen = a * raw.jawOpen + inv * this.ema.jawOpen;
    return this.ema;
  }

  predict(videoEl) {
    if (!this.landmarker || !videoEl || videoEl.videoWidth === 0 || videoEl.videoHeight === 0) {
      return [];
    }

    if (typeof document !== "undefined" && document.hidden) {
      return this.lastResult || [];
    }

    if (videoEl.currentTime > 0 && videoEl.currentTime === this.lastVideoTime && this.lastResult) {
      return this.lastResult;
    }
    this.lastVideoTime = videoEl.currentTime;

    const nowMs = Math.round(performance.now());
    const timestampMs = nowMs > this.lastTimestamp ? nowMs : this.lastTimestamp + 1;
    this.lastTimestamp = timestampMs;

    const result = this.landmarker.detectForVideo(videoEl, timestampMs);
    const hasFace =
      Array.isArray(result?.faceLandmarks) &&
      result.faceLandmarks.length > 0 &&
      Array.isArray(result?.faceBlendshapes) &&
      result.faceBlendshapes.length > 0;

    let bestClass = "atento";
    let atencionExacta = 92;
    let motivo = "Mirada centrada en clase";
    let probs = { atento: 0.90, distraido: 0.03, triste: 0.03, alegre: 0.03, fatiga: 0.01 };
    let deltaYaw = 0;
    let deltaPitch = 0;
    let fatigaConfirmada = false;
    let fatigaTipo = null;
    let fatigaDuracionMs = 0;

    if (!hasFace) {
      this.sadSinceMs = null;
      this.eyesClosedSinceMs = null;
      this.yawnSinceMs = null;

      if (this.noFaceSinceMs === null) {
        this.noFaceSinceMs = nowMs;
      }
      if (this.distractedSinceMs === null) {
        this.distractedSinceMs = nowMs;
      }

      const sinRostroMs = nowMs - this.noFaceSinceMs;
      if (sinRostroMs >= DISTRACTED_HOLD_MS) {
        bestClass = "distraido";
        // Sin rostro sostenido > 2.5s -> atención entre 15% y 25%
        const extraRatio = clamp01((sinRostroMs - DISTRACTED_HOLD_MS) / 3000);
        atencionExacta = Math.round(25 - extraRatio * 10); // 25% -> 15%
        probs = { atento: 0.04, distraido: 0.88, triste: 0.03, alegre: 0.03, fatiga: 0.02 };
        motivo = "Rostro fuera de cámara (>2.5s)";
      } else {
        // Breve oclusión (< 2.5s): mantener estado previo estable sin falso positivo instantáneo
        bestClass = this.activeClass === "distraido" ? "distraido" : "atento";
        atencionExacta = bestClass === "distraido" ? 28 : 84;
        probs =
          bestClass === "distraido"
            ? { atento: 0.12, distraido: 0.78, triste: 0.04, alegre: 0.04, fatiga: 0.02 }
            : { atento: 0.82, distraido: 0.09, triste: 0.04, alegre: 0.04, fatiga: 0.01 };
        motivo = "Detectando rostro...";
      }
    } else {
      this.noFaceSinceMs = null;
      const lm = result.faceLandmarks[0];
      const categories = result.faceBlendshapes[0]?.categories || [];
      const matrixData = result?.facialTransformationMatrixes?.[0]?.data || null;

      const bs = this.bsMap;
      for (let i = 0; i < categories.length; i++) {
        bs[categories[i].categoryName] = categories[i].score;
      }
      const g = (name) => bs[name] || 0;

      // 1. Geometría ocular (EAR)
      const earLeft = calcEAR(lm, 33, 160, 158, 133, 153, 144);
      const earRight = calcEAR(lm, 362, 385, 387, 263, 373, 380);
      const earAvg = (earLeft + earRight) * 0.5;

      // 2. Pose 3D real de cabeza (yaw & pitch en grados)
      const pose3D = extractHeadPoseDeg(matrixData);
      let yawDeg = 0;
      let pitchDeg = 0;

      if (pose3D) {
        yawDeg = pose3D.yawDeg;
        pitchDeg = pose3D.pitchDeg;
      } else {
        const nose = lm[1];
        const leftEdge = lm[234];
        const rightEdge = lm[454];
        const forehead = lm[10];
        const chin = lm[152];
        if (nose && leftEdge && rightEdge) {
          const faceWidth = Math.max(0.001, Math.abs(rightEdge.x - leftEdge.x));
          yawDeg = ((Math.abs(nose.x - leftEdge.x) - Math.abs(rightEdge.x - nose.x)) / faceWidth) * 55;
        }
        if (nose && forehead && chin) {
          const distTop = Math.max(0.001, nose.y - forehead.y);
          const distBottom = Math.max(0.001, chin.y - nose.y);
          pitchDeg = ((distTop - distBottom) / (distTop + distBottom) - 0.17) * 95;
        }
      }

      // 3. Blendshapes reales solicitados
      const lookDown = (g("eyeLookDownLeft") + g("eyeLookDownRight")) * 0.5;
      const lookRight = (g("eyeLookOutLeft") + g("eyeLookInRight")) * 0.5;
      const lookLeft = (g("eyeLookInLeft") + g("eyeLookOutRight")) * 0.5;
      const smile = (g("mouthSmileLeft") + g("mouthSmileRight")) * 0.5;
      const frown = (g("mouthFrownLeft") + g("mouthFrownRight")) * 0.5;
      const browInner = g("browInnerUp");
      const blink = (g("eyeBlinkLeft") + g("eyeBlinkRight")) * 0.5;
      const eyeOpenRaw = clamp01(1 - blink);
      const jawOpen = g("jawOpen");

      // 4. Suavizado exponencial EMA de 5 frames
      const smooth = this._updateEma({
        yaw: yawDeg,
        pitch: pitchDeg,
        ear: earAvg,
        lookDown,
        lookLeft,
        lookRight,
        smile,
        frown,
        browInner,
        blink,
        jawOpen
      });

      // 5. Autocalibración automática de postura neutral y apertura ocular personal (2.5 segundos)
      if (!this.isCalibrated) {
        if (this.calibrationStartMs === null) {
          this.calibrationStartMs = nowMs;
        }
        const elapsedCal = nowMs - this.calibrationStartMs;

        // Acumular muestras reales del estudiante mirando su pantalla (celular vertical o laptop)
        this.calSamples += 1;
        this.sumYaw += yawDeg;
        this.sumPitch += pitchDeg;
        this.sumEARAll += earAvg;
        this.sumEyeOpenAll += eyeOpenRaw;

        // Excluir parpadeos momentáneos al calcular el promedio personal de ojos abiertos
        if (blink < 0.60) {
          this.earCalSamples += 1;
          this.sumEAR += earAvg;
          this.sumEyeOpen += eyeOpenRaw;
        }

        this.sumLookDown += lookDown;
        this.sumLookLeft += lookLeft;
        this.sumLookRight += lookRight;
        this.sumSmile += smile;
        this.sumFrown += frown;
        this.sumBrowInner += browInner;

        this.baselineYaw = this.sumYaw / this.calSamples;
        this.baselinePitch = this.sumPitch / this.calSamples;

        const earProm =
          this.earCalSamples >= 2
            ? this.sumEAR / this.earCalSamples
            : this.sumEARAll / this.calSamples;
        const openProm =
          this.earCalSamples >= 2
            ? this.sumEyeOpen / this.earCalSamples
            : this.sumEyeOpenAll / this.calSamples;

        // Sin umbral absoluto alto que penalice mirar hacia abajo en celular
        this.baselineEAR = Math.max(0.08, earProm);
        this.baselineEyeOpen = Math.max(0.15, openProm);
        this.baselineBlink = clamp01(1 - this.baselineEyeOpen);

        this.baselineLookDown = this.sumLookDown / this.calSamples;
        this.baselineLookLeft = this.sumLookLeft / this.calSamples;
        this.baselineLookRight = this.sumLookRight / this.calSamples;
        this.baselineSmile = Math.min(0.20, this.sumSmile / this.calSamples);
        this.baselineFrown = Math.min(0.22, this.sumFrown / this.calSamples);
        this.baselineBrowInner = Math.min(0.22, this.sumBrowInner / this.calSamples);

        // Reiniciar temporizadores de fatiga durante calibración
        this.eyesClosedSinceMs = null;
        this.yawnSinceMs = null;

        if (elapsedCal >= CALIBRATION_DURATION_MS && this.calSamples >= 3) {
          this.isCalibrated = true;
        }

        const restante = Math.max(0.1, (CALIBRATION_DURATION_MS - elapsedCal) / 1000).toFixed(1);
        bestClass = "atento";
        atencionExacta = 94;
        probs = { atento: 0.94, distraido: 0.02, triste: 0.02, alegre: 0.02, fatiga: 0.0 };
        motivo = this.isCalibrated
          ? "Postura y apertura ocular calibradas"
          : `Calibrando mirada y ojos (${restante}s)...`;
      } else {
        // 6. Desviaciones 100% RELATIVAS al baseline personal calibrado (inmune a ángulo de celular)
        deltaYaw = Math.abs(smooth.yaw - this.baselineYaw);
        deltaPitch = Math.abs(smooth.pitch - this.baselinePitch);
        const deltaLookDown = Math.max(0, smooth.lookDown - this.baselineLookDown);
        const deltaLookSide = Math.max(
          Math.max(0, smooth.lookLeft - this.baselineLookLeft),
          Math.max(0, smooth.lookRight - this.baselineLookRight)
        );

        // 7. Detección RELATIVA de fatiga/somnolencia con persistencia obligatoria de 6 segundos:
        //    - Cierre ocular relativo: earActual < baselineEAR * 0.62 O (eyeBlink > 0.65 con caída relativa de apertura)
        //    - Bostezo sostenido: jawOpen > 0.60
        //    - Un parpadeo normal (150-400 ms) o abrir los ojos antes de 6s reinicia silenciosamente el contador.
        const earActual = smooth.ear;
        const aperturaActual = clamp01(1 - smooth.blink);
        const ojosAbiertosRaw =
          earAvg >= this.baselineEAR * 0.72 && blink <= Math.max(0.55, this.baselineBlink + 0.18);

        const cierreOcularRelativo =
          !ojosAbiertosRaw &&
          (earActual < this.baselineEAR * 0.62 ||
            (smooth.blink > 0.65 && aperturaActual < this.baselineEyeOpen * 0.62));

        if (cierreOcularRelativo) {
          if (this.eyesClosedSinceMs === null) {
            this.eyesClosedSinceMs = nowMs;
          }
        } else {
          // Abrió los ojos antes de 6s: reiniciar silenciosamente sin disparar alerta ni guardar incidencia
          this.eyesClosedSinceMs = null;
        }

        const bostezoSostenidoAhora = smooth.jawOpen > 0.60 && jawOpen > 0.50;
        if (bostezoSostenidoAhora) {
          if (this.yawnSinceMs === null) {
            this.yawnSinceMs = nowMs;
          }
        } else {
          this.yawnSinceMs = null;
        }

        const cierreContinuoMs =
          this.eyesClosedSinceMs !== null ? nowMs - this.eyesClosedSinceMs : 0;
        const bostezoContinuoMs =
          this.yawnSinceMs !== null ? nowMs - this.yawnSinceMs : 0;

        const fatigaPorOjos = cierreContinuoMs >= FATIGUE_HOLD_MS;
        const fatigaPorBostezo = bostezoContinuoMs >= FATIGUE_HOLD_MS;
        fatigaConfirmada = fatigaPorOjos || fatigaPorBostezo;
        fatigaTipo = fatigaPorBostezo ? "bostezo" : fatigaPorOjos ? "ojos_cerrados" : null;
        fatigaDuracionMs = Math.max(cierreContinuoMs, bostezoContinuoMs);

        // Condición de desviación fuera de pantalla (deltaYaw >= 22° o deltaPitch >= 20° o desvío ocular extremo relativo)
        // Nota: NO se incluye cierre ocular aquí para no generar falsos positivos antes de los 6s obligatorios.
        const miradaFueraPantalla =
          deltaYaw >= 22 ||
          deltaPitch >= 20 ||
          (deltaLookSide >= 0.48 && deltaYaw >= 14) ||
          (deltaLookDown >= 0.50 && deltaPitch >= 14);

        if (miradaFueraPantalla && !fatigaConfirmada) {
          if (this.distractedSinceMs === null) this.distractedSinceMs = nowMs;
        } else {
          this.distractedSinceMs = null;
        }

        const distraidoConfirmado =
          !fatigaConfirmada &&
          this.distractedSinceMs !== null &&
          nowMs - this.distractedSinceMs >= DISTRACTED_HOLD_MS;

        // Condición real de Triste: mouthFrown > 0.40 y browInnerUp > 0.38 sostenido > 2.0s (sin sonrisa)
        const gestoTristeReal =
          !fatigaConfirmada &&
          !miradaFueraPantalla &&
          smooth.smile < 0.30 &&
          smooth.frown > 0.40 &&
          smooth.browInner > 0.38;

        if (gestoTristeReal) {
          if (this.sadSinceMs === null) this.sadSinceMs = nowMs;
        } else {
          this.sadSinceMs = null;
        }

        const tristeConfirmado =
          this.sadSinceMs !== null && nowMs - this.sadSinceMs >= SAD_HOLD_MS;

        // Condición real de Alegre: mouthSmile > 0.45 con mirada centrada en clase
        const alegreConfirmado =
          !fatigaConfirmada && !miradaFueraPantalla && smooth.smile > 0.45;

        if (fatigaConfirmada) {
          bestClass = "fatiga";
          const extraFatiga = clamp01((fatigaDuracionMs - FATIGUE_HOLD_MS) / 4000);
          atencionExacta = Math.round(clamp(32 - extraFatiga * 14, 18, 32));
          const pFatiga = clamp(0.80 + extraFatiga * 0.15, 0.80, 0.95);
          probs = {
            atento: (1 - pFatiga) * 0.30,
            distraido: (1 - pFatiga) * 0.35,
            triste: (1 - pFatiga) * 0.25,
            alegre: (1 - pFatiga) * 0.10,
            fatiga: pFatiga
          };
          motivo = fatigaPorBostezo
            ? "Fatiga detectada • Bostezo sostenido (>6s)"
            : "Fatiga detectada • Cierre ocular continuo (>6s)";
        } else if (distraidoConfirmado) {
          bestClass = "distraido";
          // Severidad real de desviación -> atención exacta entre 15% y 35%
          const devNorm = clamp01(
            Math.max((deltaYaw - 22) / 28, (deltaPitch - 20) / 26)
          );
          atencionExacta = Math.round(clamp(35 - devNorm * 20, 15, 35));
          const pDist = clamp(0.75 + devNorm * 0.20, 0.75, 0.95);
          probs = {
            atento: (1 - pDist) * 0.45,
            distraido: pDist,
            triste: (1 - pDist) * 0.25,
            alegre: (1 - pDist) * 0.20,
            fatiga: (1 - pDist) * 0.10
          };
          motivo =
            deltaYaw >= deltaPitch
              ? `Cabeza desviada ${Math.round(deltaYaw)}° (>2.5s)`
              : `Mirada fuera de pantalla ${Math.round(deltaPitch)}° (>2.5s)`;
        } else if (alegreConfirmado) {
          bestClass = "alegre";
          // Sonrisa real con mirada en clase -> atención exacta entre 88% y 100%
          const smileStrength = clamp01((smooth.smile - 0.45) / 0.45);
          const centerFactor = clamp01(1 - Math.max(deltaYaw / 22, deltaPitch / 20) * 0.35);
          atencionExacta = Math.round(clamp(88 + (smileStrength * 0.65 + centerFactor * 0.35) * 12, 88, 100));
          const pAlegre = clamp(0.72 + smileStrength * 0.24, 0.72, 0.96);
          probs = {
            atento: (1 - pAlegre) * 0.75,
            distraido: (1 - pAlegre) * 0.10,
            triste: (1 - pAlegre) * 0.10,
            alegre: pAlegre,
            fatiga: (1 - pAlegre) * 0.05
          };
          motivo = "Sonrisa natural detectada • En clase";
        } else if (tristeConfirmado) {
          bestClass = "triste";
          // Comisuras descendidas + cejas internas elevadas > 2s -> atención exacta entre 45% y 65%
          const sadStrength = clamp01(((smooth.frown - 0.40) + (smooth.browInner - 0.38)) / 0.80);
          atencionExacta = Math.round(clamp(65 - sadStrength * 20, 45, 65));
          const pTriste = clamp(0.70 + sadStrength * 0.24, 0.70, 0.94);
          probs = {
            atento: (1 - pTriste) * 0.60,
            distraido: (1 - pTriste) * 0.20,
            triste: pTriste,
            alegre: (1 - pTriste) * 0.10,
            fatiga: (1 - pTriste) * 0.10
          };
          motivo = "Expresión triste o decaída (>2s)";
        } else {
          // Atento: mirada centrada dentro del margen calibrado (deltaYaw < 22° y deltaPitch < 20°) y ojos abiertos
          bestClass = "atento";
          const normYaw = clamp01(deltaYaw / 22);
          const normPitch = clamp01(deltaPitch / 20);
          const gazeOffset = Math.max(normYaw, normPitch);
          // 0° de desvío -> ~97-98%; cerca del borde del margen (18-21°) -> ~80-84%
          atencionExacta = Math.round(clamp(98 - gazeOffset * 18, 80, 98));
          const pAtento = clamp(0.95 - gazeOffset * 0.18, 0.77, 0.96);
          probs = {
            atento: pAtento,
            distraido: (1 - pAtento) * 0.45,
            triste: (1 - pAtento) * 0.20,
            alegre: (1 - pAtento) * 0.30,
            fatiga: (1 - pAtento) * 0.05
          };
          motivo = miradaFueraPantalla
            ? "Mirada desviándose brevemente..."
            : "Mirada centrada en clase";
        }
      }
    }

    this.activeClass = bestClass;

    const predicciones = [
      { className: "atento", probability: probs.atento },
      { className: "distraido", probability: probs.distraido },
      { className: "triste", probability: probs.triste },
      { className: "alegre", probability: probs.alegre },
      { className: "fatiga", probability: probs.fatiga }
    ];

    predicciones.meta = {
      motivo,
      rostroDetectado: hasFace,
      claseEstable: bestClass,
      atencionExacta,
      calibrando: !this.isCalibrated,
      deltaYaw: Math.round(deltaYaw),
      deltaPitch: Math.round(deltaPitch),
      earActual: Number(this.ema.ear.toFixed(3)),
      baselineEAR: Number(this.baselineEAR.toFixed(3)),
      eyeBlink: Number(this.ema.blink.toFixed(3)),
      jawOpen: Number(this.ema.jawOpen.toFixed(3)),
      fatigaConfirmada,
      fatigaTipo,
      fatigaDuracionMs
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
