import { FaceLandmarker, FilesetResolver } from "@mediapipe/tasks-vision";

const MEDIAPIPE_WASM_CDNS = [
  "https://cdn.jsdelivr.net/npm/@mediapipe/tasks-vision@1.2.3/wasm",
  "https://unpkg.com/@mediapipe/tasks-vision@1.2.3/wasm"
];

const FACE_LANDMARKER_MODEL_URL =
  "https://storage.googleapis.com/mediapipe-models/face_landmarker/face_landmarker/float16/1/face_landmarker.task";

const clamp01 = (v) => Math.max(0, Math.min(1, v));

const dist2D = (a, b) => {
  if (!a || !b) return 0;
  const dx = a.x - b.x;
  const dy = a.y - b.y;
  return Math.hypot(dx, dy);
};

/**
 * Calcula Eye Aspect Ratio (EAR) geométrico para detectar ojos caídos / somnolencia real.
 */
const calcEAR = (lm, p1, p2, p3, p4, p5, p6) => {
  const horiz = dist2D(lm[p1], lm[p4]);
  if (horiz < 0.001) return 0.3;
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

/**
 * Motor biométrico facial 3D en tiempo real v2 (MediaPipe Face Landmarker +
 * 52 Blendshapes + Matriz de Pose 3D + Geometría de boca y ojos EAR).
 *
 * Detecta en tiempo real (< 350 ms):
 *  - Atento: rostro centrado mirando a pantalla y expresión estable
 *  - Alegre: sonrisa natural o amplia (mouthSmile + cheekSquint + comisuras elevadas)
 *  - Triste: ceño/comisuras bajas, gesto de preocupación/puchero, bostezo u ojos cerrados sostenidos
 *  - Distraído: giro de cabeza (>= 17°), mirada hacia abajo/costado o ausencia de rostro
 */
export class FaceEmotionEngine {
  constructor() {
    this.landmarker = null;
    this.lastTimestamp = 0;
    this.lastVideoTime = -1;
    this.consecutiveDrowsyFrames = 0;
    this.noFaceFrames = 0;
    this.activeClass = "atento";
    this.lastResult = null;
    this.bsMap = Object.create(null);

    this.resetCalibration();

    this.smoothed = {
      atento: 0.82,
      distraido: 0.06,
      triste: 0.06,
      alegre: 0.06
    };
  }

  resetCalibration() {
    this.baselineSamples = 0;
    this.yawBaseline = 0;
    this.pitchBaseline = 0;
    this.pitchRatioBaseline = 0.17;
    this.smileBaseline = 0.04;
    this.frownBaseline = 0.05;
    this.browInnerBaseline = 0.05;
    this.browDownBaseline = 0.06;
    this.droopBaseline = 0.002;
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
    return ["atento", "distraido", "triste", "alegre"];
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

    const now = Math.round(performance.now());
    const timestampMs = now > this.lastTimestamp ? now : this.lastTimestamp + 1;
    this.lastTimestamp = timestampMs;

    const result = this.landmarker.detectForVideo(videoEl, timestampMs);
    const hasFace =
      Array.isArray(result?.faceLandmarks) &&
      result.faceLandmarks.length > 0 &&
      Array.isArray(result?.faceBlendshapes) &&
      result.faceBlendshapes.length > 0;

    let rawAtento = 0.75;
    let rawDistraido = 0.08;
    let rawTriste = 0.08;
    let rawAlegre = 0.09;
    let motivo = "Mirada centrada en clase";

    if (!hasFace) {
      this.noFaceFrames += 1;
      this.consecutiveDrowsyFrames = 0;

      if (this.noFaceFrames >= 3) {
        rawAtento = 0.03;
        rawDistraido = 0.92;
        rawTriste = 0.03;
        rawAlegre = 0.02;
        motivo = "Rostro fuera de cámara";
      } else {
        rawAtento = this.smoothed.atento;
        rawDistraido = this.smoothed.distraido;
        rawTriste = this.smoothed.triste;
        rawAlegre = this.smoothed.alegre;
        motivo = "Buscando rostro...";
      }
    } else {
      this.noFaceFrames = 0;
      const lm = result.faceLandmarks[0];
      const categories = result.faceBlendshapes[0]?.categories || [];
      const matrixData = result?.facialTransformationMatrixes?.[0]?.data || null;

      const bs = this.bsMap;
      for (let i = 0; i < categories.length; i++) {
        bs[categories[i].categoryName] = categories[i].score;
      }
      const g = (name) => bs[name] || 0;

      // === A. GEOMETRÍA FACIAL DIRECTA (normalizada por altura del rostro) ===
      const forehead = lm[10];
      const chin = lm[152];
      const nose = lm[1];
      const leftEdge = lm[234];
      const rightEdge = lm[454];
      const mouthLeft = lm[61];
      const mouthRight = lm[291];
      const upperLip = lm[13];
      const lowerLip = lm[14];

      const faceHeight = Math.max(0.05, dist2D(forehead, chin));

      // Curvatura geométrica de la boca:
      // > 0 cuando las comisuras suben (sonrisa), < 0 cuando las comisuras caen (triste)
      let mouthCornerLift = 0;
      if (mouthLeft && mouthRight && upperLip && lowerLip) {
        const lipCenterY = (upperLip.y + lowerLip.y) * 0.5;
        const cornersY = (mouthLeft.y + mouthRight.y) * 0.5;
        mouthCornerLift = (lipCenterY - cornersY) / faceHeight;
      }

      // Eye Aspect Ratio (EAR) promedio de ambos ojos
      const earLeft = calcEAR(lm, 33, 160, 158, 133, 153, 144);
      const earRight = calcEAR(lm, 362, 385, 387, 263, 373, 380);
      const earAvg = (earLeft + earRight) * 0.5;

      // === B. POSE 3D REAL (Yaw & Pitch en grados) ===
      const pose3D = extractHeadPoseDeg(matrixData);

      let yawDeg = 0;
      let pitchDeg = 0;
      let pitchRatio = 0.17;

      if (pose3D) {
        yawDeg = pose3D.yawDeg;
        pitchDeg = pose3D.pitchDeg;
      } else if (nose && leftEdge && rightEdge) {
        const faceWidth = Math.max(0.001, Math.abs(rightEdge.x - leftEdge.x));
        const distLeft = Math.abs(nose.x - leftEdge.x);
        const distRight = Math.abs(rightEdge.x - nose.x);
        yawDeg = ((distLeft - distRight) / faceWidth) * 55;
      }

      if (nose && forehead && chin) {
        const distTop = Math.max(0.001, nose.y - forehead.y);
        const distBottom = Math.max(0.001, chin.y - nose.y);
        pitchRatio = (distTop - distBottom) / (distTop + distBottom);
        if (!pose3D) {
          pitchDeg = (pitchRatio - 0.17) * 95;
        }
      }

      // Blendshapes clave
      const smile = (g("mouthSmileLeft") + g("mouthSmileRight")) * 0.5;
      const cheek = (g("cheekSquintLeft") + g("cheekSquintRight")) * 0.5;
      const frown = (g("mouthFrownLeft") + g("mouthFrownRight")) * 0.5;
      const browInner = g("browInnerUp");
      const browDown = (g("browDownLeft") + g("browDownRight")) * 0.5;
      const eyeBlink = (g("eyeBlinkLeft") + g("eyeBlinkRight")) * 0.5;
      const jawOpen = g("jawOpen");
      const pout = Math.max(
        g("mouthShrugLower"),
        g("mouthShrugUpper") * 0.75,
        (g("mouthPressLeft") + g("mouthPressRight")) * 0.55,
        g("mouthPucker") * 0.7
      );

      // === C. AUTO-CALIBRACIÓN RÁPIDA DE ROSTRO NEUTRO (primeros ~10 frames frontales) ===
      const pareceFrontalYNeutro =
        Math.abs(yawDeg) < 15 &&
        smile < 0.22 &&
        frown < 0.25 &&
        browInner < 0.28 &&
        eyeBlink < 0.45 &&
        jawOpen < 0.35;

      if (this.baselineSamples < 10 && pareceFrontalYNeutro) {
        const w = this.baselineSamples === 0 ? 1.0 : 0.22;
        this.yawBaseline = this.yawBaseline * (1 - w) + yawDeg * w;
        this.pitchBaseline = this.pitchBaseline * (1 - w) + pitchDeg * w;
        this.pitchRatioBaseline = this.pitchRatioBaseline * (1 - w) + pitchRatio * w;
        this.smileBaseline = Math.min(0.11, this.smileBaseline * (1 - w) + smile * w);
        this.frownBaseline = Math.min(0.14, this.frownBaseline * (1 - w) + frown * w);
        this.browInnerBaseline = Math.min(0.14, this.browInnerBaseline * (1 - w) + browInner * w);
        this.browDownBaseline = Math.min(0.16, this.browDownBaseline * (1 - w) + browDown * w);
        this.droopBaseline = Math.min(0.015, this.droopBaseline * (1 - w) + Math.max(0, -mouthCornerLift) * w);
        this.baselineSamples += 1;
      }

      // === 1. ALEGRE (Sonrisa natural o amplia) ===
      const smileDelta = Math.max(0, smile - this.smileBaseline);
      const liftBonus = Math.max(0, mouthCornerLift - 0.008) * 14;
      const alegreIntensity = clamp01(
        Math.max(0, smileDelta - 0.11) * 2.75 + cheek * 0.65 + liftBonus
      );

      // === 2. TRISTE / FATIGA (Comisuras caídas + cejas tristes + puchero + ojos cerrados / bostezo) ===
      const frownDelta = Math.max(0, frown - this.frownBaseline);
      const browInnerDelta = Math.max(0, browInner - this.browInnerBaseline);
      const browDownDelta = Math.max(0, browDown - this.browDownBaseline);
      const droopDelta = Math.max(0, -mouthCornerLift - this.droopBaseline);

      // Somnolencia sostenida (parpadeo normal dura ~1 frame; ojos cerrados/pesados >= 4 frames ~0.75s)
      const eyesClosedNow = eyeBlink > 0.48 || earAvg < 0.185;
      if (eyesClosedNow) {
        this.consecutiveDrowsyFrames = Math.min(12, this.consecutiveDrowsyFrames + 1);
      } else {
        this.consecutiveDrowsyFrames = Math.max(0, this.consecutiveDrowsyFrames - 2);
      }

      const drowsyBoost = this.consecutiveDrowsyFrames >= 4 ? 0.88 : 0;
      const yawnBoost = jawOpen > 0.48 && smile < 0.20 ? 0.75 : 0;

      const sadMouth = clamp01(
        Math.max(0, frownDelta - 0.045) * 3.1 + Math.max(0, droopDelta - 0.005) * 26
      );
      const sadBrows = clamp01(
        Math.max(0, browInnerDelta - 0.06) * 2.5 + Math.max(0, browDownDelta - 0.10) * 1.45
      );
      const sadPout =
        browInnerDelta > 0.08 || frownDelta > 0.06 || droopDelta > 0.006
          ? clamp01(Math.max(0, pout - 0.09) * 1.75)
          : 0;

      const sadSynergy = sadMouth > 0.18 && sadBrows > 0.18 ? 0.28 : 0;
      const sadCombo = sadMouth * 0.68 + sadBrows * 0.58 + sadPout * 0.42 + sadSynergy;

      // Si el usuario está sonriendo claramente, suprimir señal triste
      const smileSuppress = smile > 0.24 ? 0.12 : 1.0;
      const tristeIntensity = clamp01(sadCombo * smileSuppress + drowsyBoost + yawnBoost);

      // === 3. DISTRAÍDO (Giro 3D de cabeza + inclinación vertical + mirada desviada) ===
      const absYaw = Math.abs(yawDeg - this.yawBaseline);
      const absPitch = Math.abs(pitchDeg - this.pitchBaseline);
      const pitchRatioDelta = Math.abs(pitchRatio - this.pitchRatioBaseline);

      // Giro lateral >= 17° -> distraído; >= 30° -> 100%
      const yawIntensity = clamp01((absYaw - 15) / 16);
      // Mirando abajo (celular/mesa) o techo >= 15° -> distraído
      const pitchIntensity = Math.max(
        clamp01((absPitch - 14) / 15),
        clamp01((pitchRatioDelta - 0.15) * 3.4)
      );

      // Desvío ocular (mirando a los costados o abajo sin mover mucho la cabeza)
      const lookRight = (g("eyeLookOutLeft") + g("eyeLookInRight")) * 0.5;
      const lookLeft = (g("eyeLookInLeft") + g("eyeLookOutRight")) * 0.5;
      const lookSide = Math.max(lookLeft, lookRight);
      const lookDown = (g("eyeLookDownLeft") + g("eyeLookDownRight")) * 0.5;
      const gazeIntensity = clamp01(
        Math.max((lookSide - 0.38) * 2.4, (lookDown - 0.50) * 2.15)
      );

      const distraidoIntensity = clamp01(Math.max(yawIntensity, pitchIntensity, gazeIntensity));

      // === 4. MAPEO PROBABILÍSTICO CALIBRADO (sin sesgo artificial hacia Atento) ===
      const peakEmotion = Math.max(distraidoIntensity, alegreIntensity, tristeIntensity);
      let sAtento;
      let sDistraido;
      let sTriste;
      let sAlegre;

      if (distraidoIntensity >= 0.36) {
        // Prioridad a distracción si voltea cabeza o desvía la mirada claramente
        sDistraido = 0.45 + distraidoIntensity * 0.55;
        sAtento = clamp01(0.24 - distraidoIntensity * 0.20);
        sAlegre = alegreIntensity * 0.22;
        sTriste = tristeIntensity * 0.22;
        motivo =
          yawIntensity >= pitchIntensity && yawIntensity >= gazeIntensity
            ? "Cabeza girada fuera de pantalla"
            : pitchIntensity >= gazeIntensity
            ? "Mirando abajo / fuera de clase"
            : "Mirada desviada";
      } else if (peakEmotion >= 0.30) {
        // Expresión clara detectada (Alegre o Triste) -> supera limpiamente a Atento
        sAtento = clamp01(0.26 - peakEmotion * 0.20);
        sDistraido = distraidoIntensity * 0.35;
        sAlegre = alegreIntensity >= 0.30 ? 0.40 + alegreIntensity * 0.60 : alegreIntensity * 0.28;
        sTriste = tristeIntensity >= 0.30 ? 0.40 + tristeIntensity * 0.60 : tristeIntensity * 0.28;

        if (alegreIntensity >= tristeIntensity) {
          motivo = smile > 0.45 ? "Sonrisa amplia detectada" : "Expresión alegre";
        } else {
          motivo =
            drowsyBoost > 0
              ? "Fatiga / ojos cerrados"
              : yawnBoost > 0
              ? "Bostezo / cansancio"
              : "Expresión triste o decaída";
        }
      } else {
        // Rostro centrado, ojos abiertos y sin emoción marcada -> Atento
        sAtento = 0.82 - peakEmotion * 0.45;
        sDistraido = Math.max(0.03, distraidoIntensity * 0.55);
        sAlegre = Math.max(0.03, alegreIntensity * 0.55);
        sTriste = Math.max(0.03, tristeIntensity * 0.55);
        motivo = "Mirada centrada en clase";
      }

      const suma = sAtento + sDistraido + sTriste + sAlegre;
      rawAtento = sAtento / suma;
      rawDistraido = sDistraido / suma;
      rawTriste = sTriste / suma;
      rawAlegre = sAlegre / suma;
    }

    // Suavizado EMA rápido (alpha=0.65 a ~180 ms -> respuesta real en ~0.35 segundos)
    const alpha = 0.65;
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

    // Histéresis suave (+0.04) para evitar parpadeo en bordes
    const currentProb = probs[this.activeClass] || 0;
    let bestClass = this.activeClass;
    let bestProb = currentProb + 0.04;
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
