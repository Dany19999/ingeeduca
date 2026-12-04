/**
 * Motor de Audio & Video en Tiempo Real para INGEEDUCA AulaVirtual
 * 1. WebRTCAulaManager: Video HD 24-30 FPS + Audio Opus P2P sin re-renders de React.
 * 2. WsVoiceFallback: Respaldo automático de voz (16 kHz PCM + VAD) sobre WebSocket
 *    si una red celular 4G/CGNAT bloquea el túnel P2P directo.
 */

const ICE_CONFIG = {
  iceServers: [
    { urls: "stun:stun.l.google.com:19302" },
    { urls: "stun:stun1.l.google.com:19302" },
    { urls: "stun:stun2.l.google.com:19302" },
    { urls: "stun:stun3.l.google.com:19302" },
    { urls: "stun:stun4.l.google.com:19302" }
  ],
  iceCandidatePoolSize: 4
};

export class WebRTCAulaManager {
  constructor({
    peerId,
    userId = "",
    rol,
    nombre,
    sendSignal,
    onRemoteStream,
    onRemoteStreamRemoved,
    onConnectionChange
  }) {
    this.peerId = String(peerId);
    this.userId = userId != null ? String(userId) : "";
    this.rol = rol || "estudiante";
    this.nombre = nombre || "Participante";
    this.sendSignal = sendSignal;
    this.onRemoteStream = onRemoteStream;
    this.onRemoteStreamRemoved = onRemoteStreamRemoved;
    this.onConnectionChange = onConnectionChange;

    this.localStream = null;
    this.peers = new Map(); // remoteId -> { pc, rol, nombre, userId, stream, connected }
    this.pendingCandidates = new Map(); // remoteId -> RTCIceCandidateInit[]
    this.destroyed = false;
  }

  setLocalStream(stream) {
    this.localStream = stream || null;
    if (!stream) return;

    for (const [remoteId, entry] of this.peers.entries()) {
      this._syncLocalTracksToPeer(remoteId, entry.pc);
    }
  }

  async _syncLocalTracksToPeer(remoteId, pc) {
    if (!this.localStream || !pc || pc.signalingState === "closed") return;
    let needsRenegotiate = false;

    const senders = pc.getSenders();
    for (const track of this.localStream.getTracks()) {
      const existing = senders.find((s) => s.track && s.track.kind === track.kind);
      if (existing) {
        if (existing.track !== track) {
          try {
            await existing.replaceTrack(track);
          } catch {}
        }
      } else {
        try {
          pc.addTrack(track, this.localStream);
          needsRenegotiate = true;
        } catch {}
      }
    }

    if (needsRenegotiate && pc.signalingState === "stable") {
      try {
        const offer = await pc.createOffer();
        await pc.setLocalDescription(offer);
        this.sendSignal({
          tipo: "webrtc_offer",
          sender_id: this.peerId,
          sender_user_id: this.userId,
          sender_role: this.rol,
          sender_name: this.nombre,
          target_id: remoteId,
          sdp: pc.localDescription
        });
      } catch {}
    }
  }

  announceJoin() {
    if (this.destroyed) return;
    this.sendSignal({
      tipo: "webrtc_join",
      sender_id: this.peerId,
      sender_user_id: this.userId,
      sender_role: this.rol,
      sender_name: this.nombre
    });
  }

  _getOrCreatePeer(remoteId, remoteRole, remoteName, remoteUserId = "") {
    const existing = this.peers.get(remoteId);
    if (existing && existing.pc.signalingState !== "closed") {
      if (remoteRole) existing.rol = remoteRole;
      if (remoteName) existing.nombre = remoteName;
      if (remoteUserId) existing.userId = remoteUserId;
      return existing;
    }

    const pc = new RTCPeerConnection(ICE_CONFIG);
    const entry = {
      pc,
      rol: remoteRole || "estudiante",
      nombre: remoteName || "Participante",
      userId: remoteUserId || "",
      stream: new MediaStream(),
      connected: false,
      disconnectTimer: null
    };
    this.peers.set(remoteId, entry);

    // Adjuntar tracks locales disponibles (video y audio)
    if (this.localStream) {
      for (const track of this.localStream.getTracks()) {
        try {
          pc.addTrack(track, this.localStream);
        } catch {}
      }
    }

    pc.onicecandidate = (event) => {
      if (event.candidate && !this.destroyed) {
        this.sendSignal({
          tipo: "webrtc_ice",
          sender_id: this.peerId,
          sender_user_id: this.userId,
          sender_role: this.rol,
          sender_name: this.nombre,
          target_id: remoteId,
          candidate: event.candidate.toJSON ? event.candidate.toJSON() : event.candidate
        });
      }
    };

    pc.ontrack = (event) => {
      if (this.destroyed) return;
      const incomingStream = event.streams && event.streams[0];
      if (incomingStream) {
        entry.stream = incomingStream;
      } else if (event.track) {
        if (!entry.stream.getTracks().some((t) => t.id === event.track.id)) {
          entry.stream.addTrack(event.track);
        }
      }

      if (event.track) {
        event.track.onended = () => {
          if (this.destroyed) return;
          const sigueVivo = entry.stream
            ?.getTracks()
            .some((t) => t.readyState === "live");
          if (!sigueVivo) {
            this._removePeer(remoteId);
          }
        };
      }

      if (typeof this.onRemoteStream === "function") {
        this.onRemoteStream(remoteId, entry.stream, {
          rol: entry.rol,
          nombre: entry.nombre,
          userId: entry.userId
        });
      }
    };

    const handleStateChange = () => {
      if (this.destroyed) return;
      const iceState = pc.iceConnectionState;
      const connState = pc.connectionState;
      const isNowConnected =
        iceState === "connected" ||
        iceState === "completed" ||
        connState === "connected";

      if (isNowConnected && entry.disconnectTimer) {
        clearTimeout(entry.disconnectTimer);
        entry.disconnectTimer = null;
      }

      if (entry.connected !== isNowConnected) {
        entry.connected = isNowConnected;
        if (typeof this.onConnectionChange === "function") {
          this.onConnectionChange(this.hasConnectedPeer(), remoteId, entry.rol);
        }
      }

      if (iceState === "failed" || connState === "failed" || connState === "closed") {
        this._removePeer(remoteId);
      } else if (iceState === "disconnected" || connState === "disconnected") {
        // Evitar cámara congelada durante 20-30s si el otro dispositivo cerró navegador o perdió señal
        if (!entry.disconnectTimer) {
          entry.disconnectTimer = setTimeout(() => {
            entry.disconnectTimer = null;
            if (this.destroyed) return;
            const cur = this.peers.get(remoteId);
            if (!cur) return;
            const curIce = cur.pc.iceConnectionState;
            const curConn = cur.pc.connectionState;
            if (
              curIce === "disconnected" ||
              curIce === "failed" ||
              curIce === "closed" ||
              curConn === "disconnected" ||
              curConn === "failed" ||
              curConn === "closed"
            ) {
              this._removePeer(remoteId);
            }
          }, 2500);
        }
      }
    };

    pc.oniceconnectionstatechange = handleStateChange;
    pc.onconnectionstatechange = handleStateChange;

    return entry;
  }

  _removePeer(remoteId) {
    const entry = this.peers.get(remoteId);
    if (!entry) return;
    if (entry.disconnectTimer) {
      clearTimeout(entry.disconnectTimer);
      entry.disconnectTimer = null;
    }
    try {
      entry.stream?.getTracks().forEach((t) => {
        try { t.stop(); } catch {}
      });
    } catch {}
    try {
      entry.pc.onicecandidate = null;
      entry.pc.ontrack = null;
      entry.pc.oniceconnectionstatechange = null;
      entry.pc.onconnectionstatechange = null;
      entry.pc.close();
    } catch {}
    this.peers.delete(remoteId);
    this.pendingCandidates.delete(remoteId);
    if (typeof this.onRemoteStreamRemoved === "function") {
      this.onRemoteStreamRemoved(remoteId, { rol: entry.rol, nombre: entry.nombre, userId: entry.userId });
    }
    if (typeof this.onConnectionChange === "function") {
      this.onConnectionChange(this.hasConnectedPeer(), remoteId, entry.rol);
    }
  }

  removePeerByIdentity(userId = "", nombre = "", peerId = "") {
    const uidStr = userId != null ? String(userId).trim() : "";
    const nomLower = String(nombre || "").trim().toLowerCase();
    const pidStr = String(peerId || "").trim();
    const toRemove = [];

    for (const [remoteId, entry] of this.peers.entries()) {
      const eUid = entry.userId != null ? String(entry.userId).trim() : "";
      const eNom = String(entry.nombre || "").trim().toLowerCase();
      if (
        (pidStr && remoteId === pidStr) ||
        (uidStr && (eUid === uidStr || remoteId.includes(`_${uidStr}_`))) ||
        (nomLower && eNom && eNom === nomLower)
      ) {
        toRemove.push(remoteId);
      }
    }

    toRemove.forEach((rid) => this._removePeer(rid));
  }

  async handleSignal(msg) {
    if (this.destroyed || !msg || !msg.sender_id) return;
    const remoteId = String(msg.sender_id);
    if (remoteId === this.peerId) return;
    if (msg.target_id && String(msg.target_id) !== this.peerId) return;

    const remoteRole = msg.sender_role || "estudiante";
    const remoteName = msg.sender_name || "Participante";
    const remoteUserId = msg.sender_user_id != null ? String(msg.sender_user_id) : "";

    if (msg.tipo === "webrtc_leave") {
      this._removePeer(remoteId);
      return;
    }

    if (msg.tipo === "webrtc_join") {
      // Quien ya estaba en la sala inicia la oferta al recién llegado
      const entry = this._getOrCreatePeer(remoteId, remoteRole, remoteName, remoteUserId);
      try {
        // Asegurar recepción de audio y video aunque este peer aún no tenga tracks locales
        if (entry.pc.getTransceivers().length === 0) {
          entry.pc.addTransceiver("video", { direction: "recvonly" });
          entry.pc.addTransceiver("audio", { direction: "recvonly" });
        }
        const offer = await entry.pc.createOffer({
          offerToReceiveAudio: true,
          offerToReceiveVideo: true
        });
        await entry.pc.setLocalDescription(offer);
        this.sendSignal({
          tipo: "webrtc_offer",
          sender_id: this.peerId,
          sender_user_id: this.userId,
          sender_role: this.rol,
          sender_name: this.nombre,
          target_id: remoteId,
          sdp: entry.pc.localDescription
        });
      } catch (err) {
        console.warn("[WebRTC Offer Error]:", err);
      }
      return;
    }

    if (msg.tipo === "webrtc_offer" && msg.sdp) {
      const entry = this._getOrCreatePeer(remoteId, remoteRole, remoteName, remoteUserId);
      try {
        // Evitar colisión de ofertas (glare): si ambos enviaron offer, cede el peerId menor
        if (entry.pc.signalingState !== "stable") {
          if (this.peerId > remoteId) {
            return;
          }
          await entry.pc.setLocalDescription({ type: "rollback" });
        }
        await entry.pc.setRemoteDescription(new RTCSessionDescription(msg.sdp));
        await this._flushCandidates(remoteId, entry.pc);
        const answer = await entry.pc.createAnswer();
        await entry.pc.setLocalDescription(answer);
        this.sendSignal({
          tipo: "webrtc_answer",
          sender_id: this.peerId,
          sender_user_id: this.userId,
          sender_role: this.rol,
          sender_name: this.nombre,
          target_id: remoteId,
          sdp: entry.pc.localDescription
        });
      } catch (err) {
        console.warn("[WebRTC Answer Error]:", err);
      }
      return;
    }

    if (msg.tipo === "webrtc_answer" && msg.sdp) {
      const entry = this.peers.get(remoteId);
      if (!entry) return;
      try {
        if (entry.pc.signalingState === "have-local-offer") {
          await entry.pc.setRemoteDescription(new RTCSessionDescription(msg.sdp));
          await this._flushCandidates(remoteId, entry.pc);
        }
      } catch (err) {
        console.warn("[WebRTC SetAnswer Error]:", err);
      }
      return;
    }

    if (msg.tipo === "webrtc_ice" && msg.candidate) {
      const entry = this.peers.get(remoteId);
      if (entry && entry.pc.remoteDescription && entry.pc.remoteDescription.type) {
        try {
          await entry.pc.addIceCandidate(new RTCIceCandidate(msg.candidate));
        } catch {}
      } else {
        const queue = this.pendingCandidates.get(remoteId) || [];
        queue.push(msg.candidate);
        this.pendingCandidates.set(remoteId, queue);
      }
    }
  }

  async _flushCandidates(remoteId, pc) {
    const queue = this.pendingCandidates.get(remoteId);
    if (!queue || queue.length === 0) return;
    this.pendingCandidates.delete(remoteId);
    for (const cand of queue) {
      try {
        await pc.addIceCandidate(new RTCIceCandidate(cand));
      } catch {}
    }
  }

  hasConnectedPeer(roleFilter = null) {
    for (const entry of this.peers.values()) {
      if (entry.connected && (!roleFilter || entry.rol === roleFilter)) {
        return true;
      }
    }
    return false;
  }

  destroy() {
    if (this.destroyed) return;
    this.destroyed = true;
    try {
      this.sendSignal({
        tipo: "webrtc_leave",
        sender_id: this.peerId,
        sender_user_id: this.userId,
        sender_role: this.rol,
        sender_name: this.nombre
      });
    } catch {}
    for (const remoteId of Array.from(this.peers.keys())) {
      const entry = this.peers.get(remoteId);
      if (entry?.disconnectTimer) {
        clearTimeout(entry.disconnectTimer);
      }
      try {
        entry?.stream?.getTracks().forEach((t) => {
          try { t.stop(); } catch {}
        });
      } catch {}
      try { entry?.pc?.close(); } catch {}
    }
    this.peers.clear();
    this.pendingCandidates.clear();
  }
}

/* ============================================================================
 * Respaldo de Voz por WebSocket (PCM 16kHz Int16 con VAD)
 * Solo se transmite si el túnel P2P WebRTC aún no está conectado (ej. 4G CGNAT)
 * ============================================================================ */
function downsampleTo16kInt16(float32Buffer, inputSampleRate, targetRate = 16000) {
  if (!float32Buffer || float32Buffer.length === 0) return new Int16Array(0);
  const ratio = inputSampleRate / targetRate;
  const newLen = Math.max(1, Math.round(float32Buffer.length / ratio));
  const result = new Int16Array(newLen);
  let offsetResult = 0;
  let offsetBuffer = 0;

  while (offsetResult < newLen) {
    const nextOffsetBuffer = Math.min(float32Buffer.length, Math.round((offsetResult + 1) * ratio));
    let accum = 0;
    let count = 0;
    for (let i = offsetBuffer; i < nextOffsetBuffer; i++) {
      accum += float32Buffer[i];
      count++;
    }
    const sample = count > 0 ? Math.max(-1, Math.min(1, accum / count)) : 0;
    result[offsetResult] = sample < 0 ? sample * 0x8000 : sample * 0x7fff;
    offsetResult++;
    offsetBuffer = nextOffsetBuffer;
  }
  return result;
}

function int16ToBase64(int16) {
  const bytes = new Uint8Array(int16.buffer, int16.byteOffset, int16.byteLength);
  let binary = "";
  const chunk = 0x8000;
  for (let i = 0; i < bytes.length; i += chunk) {
    binary += String.fromCharCode.apply(null, bytes.subarray(i, i + chunk));
  }
  return btoa(binary);
}

function base64ToInt16(b64) {
  const binary = atob(b64);
  const len = binary.length;
  const bytes = new Uint8Array(len);
  for (let i = 0; i < len; i++) {
    bytes[i] = binary.charCodeAt(i);
  }
  return new Int16Array(bytes.buffer);
}

export class WsVoiceFallback {
  constructor() {
    this.captureCtx = null;
    this.captureSource = null;
    this.processor = null;
    this.silentGain = null;

    this.playCtx = null;
    this.playGain = null;
    this.nextPlayTime = 0;

    this.micEnabled = true;
    this.speakerEnabled = true;
    this.lastVoiceTs = 0;
  }

  setMicEnabled(enabled) {
    this.micEnabled = Boolean(enabled);
  }

  setSpeakerEnabled(enabled) {
    this.speakerEnabled = Boolean(enabled);
    if (this.playGain && this.playCtx) {
      try {
        this.playGain.gain.setValueAtTime(this.speakerEnabled ? 1.0 : 0.0, this.playCtx.currentTime);
      } catch {}
    }
  }

  unlockAudio() {
    try {
      const AudioCtx = window.AudioContext || window.webkitAudioContext;
      if (!AudioCtx) return;
      if (!this.playCtx || this.playCtx.state === "closed") {
        this.playCtx = new AudioCtx();
        this.playGain = this.playCtx.createGain();
        this.playGain.gain.value = this.speakerEnabled ? 1.0 : 0.0;
        this.playGain.connect(this.playCtx.destination);
      }
      if (this.playCtx.state === "suspended") {
        this.playCtx.resume().catch(() => {});
      }
      if (this.captureCtx && this.captureCtx.state === "suspended") {
        this.captureCtx.resume().catch(() => {});
      }
    } catch {}
  }

  startCapture(audioStream, onChunk, shouldSkipFn) {
    this.stopCapture();
    if (!audioStream || audioStream.getAudioTracks().length === 0) return;

    try {
      const AudioCtx = window.AudioContext || window.webkitAudioContext;
      if (!AudioCtx) return;
      const ctx = new AudioCtx();
      this.captureCtx = ctx;

      const source = ctx.createMediaStreamSource(audioStream);
      this.captureSource = source;

      // 4096 samples a 48kHz ≈ 85ms; acumulamos 2 bloques (~170ms) antes de enviar
      const processor = ctx.createScriptProcessor(4096, 1, 1);
      this.processor = processor;

      const silentGain = ctx.createGain();
      silentGain.gain.value = 0;
      this.silentGain = silentGain;

      let accum = [];
      let accumLen = 0;
      const minSamples = Math.round(ctx.sampleRate * 0.17);

      processor.onaudioprocess = (ev) => {
        if (!this.micEnabled) {
          accum = [];
          accumLen = 0;
          return;
        }
        if (typeof shouldSkipFn === "function" && shouldSkipFn()) {
          accum = [];
          accumLen = 0;
          return;
        }

        const input = ev.inputBuffer.getChannelData(0);
        // Cálculo de energía RMS (Voice Activity Detection liviano)
        let sumSq = 0;
        for (let i = 0; i < input.length; i++) {
          sumSq += input[i] * input[i];
        }
        const rms = Math.sqrt(sumSq / input.length);
        const now = Date.now();
        if (rms > 0.009) {
          this.lastVoiceTs = now;
        }
        // Mantener 550ms de cola tras hablar para no cortar finales de palabra
        if (now - this.lastVoiceTs > 550) {
          accum = [];
          accumLen = 0;
          return;
        }

        const copy = new Float32Array(input.length);
        copy.set(input);
        accum.push(copy);
        accumLen += copy.length;

        if (accumLen >= minSamples) {
          const merged = new Float32Array(accumLen);
          let off = 0;
          for (const chunk of accum) {
            merged.set(chunk, off);
            off += chunk.length;
          }
          accum = [];
          accumLen = 0;

          const pcm16 = downsampleTo16kInt16(merged, ctx.sampleRate, 16000);
          if (pcm16.length > 0 && typeof onChunk === "function") {
            onChunk(int16ToBase64(pcm16), 16000);
          }
        }
      };

      source.connect(processor);
      processor.connect(silentGain);
      silentGain.connect(ctx.destination);
    } catch (err) {
      console.warn("[WsVoiceFallback Capture]:", err);
    }
  }

  playChunk(base64Pcm, sampleRate = 16000) {
    if (!this.speakerEnabled || !base64Pcm) return;
    try {
      const AudioCtx = window.AudioContext || window.webkitAudioContext;
      if (!AudioCtx) return;

      if (!this.playCtx || this.playCtx.state === "closed") {
        this.playCtx = new AudioCtx();
        this.playGain = this.playCtx.createGain();
        this.playGain.gain.value = this.speakerEnabled ? 1.0 : 0.0;
        this.playGain.connect(this.playCtx.destination);
      }

      if (this.playCtx.state === "suspended") {
        this.playCtx.resume().catch(() => {});
      }

      const pcm16 = base64ToInt16(base64Pcm);
      if (pcm16.length === 0) return;

      const audioBuffer = this.playCtx.createBuffer(1, pcm16.length, sampleRate);
      const channel = audioBuffer.getChannelData(0);
      for (let i = 0; i < pcm16.length; i++) {
        channel[i] = pcm16[i] / 0x8000;
      }

      const src = this.playCtx.createBufferSource();
      src.buffer = audioBuffer;
      src.connect(this.playGain);

      const now = this.playCtx.currentTime;
      // Si el reloj quedó muy atrás o muy adelante (> 0.6s), re-sincronizar
      if (this.nextPlayTime < now + 0.02 || this.nextPlayTime > now + 0.65) {
        this.nextPlayTime = now + 0.05;
      }
      src.start(this.nextPlayTime);
      this.nextPlayTime += audioBuffer.duration;
    } catch {}
  }

  stopCapture() {
    try { this.processor?.disconnect(); } catch {}
    try { this.captureSource?.disconnect(); } catch {}
    try { this.silentGain?.disconnect(); } catch {}
    if (this.captureCtx && this.captureCtx.state !== "closed") {
      try { this.captureCtx.close(); } catch {}
    }
    this.processor = null;
    this.captureSource = null;
    this.silentGain = null;
    this.captureCtx = null;
  }

  destroy() {
    this.stopCapture();
    if (this.playCtx && this.playCtx.state !== "closed") {
      try { this.playCtx.close(); } catch {}
    }
    this.playCtx = null;
    this.playGain = null;
    this.nextPlayTime = 0;
  }
}
