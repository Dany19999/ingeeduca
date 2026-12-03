import React, { useState, useRef, useEffect, useMemo } from "react";
import { API_URL } from "../config/api.js";
import {
  Send,
  Copy,
  Check,
  User,
  GraduationCap,
  BookOpen,
  CheckCircle2,
  Sparkles,
  MessageSquare,
  Database
} from "lucide-react";

// Limpieza de caracteres LaTeX crudos para una visualización técnica limpia y profesional
function sanitizarTextoMatematico(texto) {
  if (!texto) return "";
  let t = texto;
  t = t.replace(/\\frac\{([^}]+)\}\{([^}]+)\}/g, "($1 / $2)");
  t = t.replace(/\\frac\s*([0-9a-zA-Z]+)\s*([0-9a-zA-Z]+)/g, "($1 / $2)");

  t = t.replace(/\\phi/g, "φ");
  t = t.replace(/\\rho_?\{?min\}?/g, "ρ_mín");
  t = t.replace(/\\rho/g, "ρ");
  t = t.replace(/\\theta/g, "θ");
  t = t.replace(/\\sigma/g, "σ");
  t = t.replace(/\\Delta/g, "Δ");
  t = t.replace(/\\lambda/g, "λ");
  t = t.replace(/\\alpha/g, "α");
  t = t.replace(/\\beta/g, "β");
  t = t.replace(/\\gamma/g, "γ");
  t = t.replace(/\\omega/g, "ω");
  t = t.replace(/\\sqrt\{([^}]+)\}/g, "√($1)");
  t = t.replace(/\\sqrt/g, "√");

  t = t.replace(/\\cdot/g, " · ");
  t = t.replace(/\\times/g, " × ");
  t = t.replace(/\\ge(q)?/g, "≥");
  t = t.replace(/\\le(q)?/g, "≤");
  t = t.replace(/\\pm/g, "±");
  t = t.replace(/\\approx/g, "≈");
  t = t.replace(/\\neq/g, "≠");

  t = t.replace(/\$\$([^$]+)\$\$/g, "$1");
  t = t.replace(/\$([^$]+)\$/g, "$1");
  t = t.replace(/\s*·\s*/g, " · ");
  return t;
}

function esLineaFormulaONorma(linea) {
  const t = linea.trim();
  if (t.length < 6 || t.length > 140) return false;
  if (t.startsWith("•") || t.startsWith("-") || /^\d+\.\s/.test(t)) return false;
  const tieneIgual = /\s=\s|=/.test(t);
  const tieneSimboloIng = /(f'c|fy|φ|ρ|√|kg\/cm²|m³|m²|R_mín|As_mín|Dp\s*=|V\s*=|ld\s*=|ldh\s*=|Aporte|Ec\s*=|K\s*=)/i.test(t);
  return tieneIgual && tieneSimboloIng;
}

function renderizarTextoEnriquecido(str, esUsuario) {
  const partes = [];
  const regex = /(\*\*[^*]+\*\*|`[^`]+`)/g;
  let ultimoIndice = 0;
  let match;

  while ((match = regex.exec(str)) !== null) {
    if (match.index > ultimoIndice) {
      partes.push(str.substring(ultimoIndice, match.index));
    }
    const token = match[0];
    if (token.startsWith("**") && token.endsWith("**")) {
      partes.push(
        <strong key={match.index} className={esUsuario ? "font-bold text-white" : "font-bold text-slate-900"}>
          {token.slice(2, -2)}
        </strong>
      );
    } else if (token.startsWith("`") && token.endsWith("`")) {
      partes.push(
        <code
          key={match.index}
          className={
            esUsuario
              ? "bg-white/20 text-white px-1.5 py-0.5 rounded font-mono text-[11px]"
              : "bg-emerald-50 border border-emerald-200/80 text-emerald-900 px-1.5 py-0.5 rounded font-mono text-[11px] font-semibold"
          }
        >
          {token.slice(1, -1)}
        </code>
      );
    }
    ultimoIndice = regex.lastIndex;
  }
  if (ultimoIndice < str.length) {
    partes.push(str.substring(ultimoIndice));
  }
  return partes;
}

function BloqueFormula({ formula, esUsuario }) {
  const [copiado, setCopiado] = useState(false);

  const copiar = () => {
    navigator.clipboard?.writeText(formula).catch(() => {});
    setCopiado(true);
    setTimeout(() => setCopiado(false), 1800);
  };

  return (
    <div
      className={`my-1.5 px-3 py-2 rounded-xl font-mono text-[11px] sm:text-xs flex items-center justify-between gap-2 border ${
        esUsuario
          ? "bg-white/15 border-white/25 text-white"
          : "bg-slate-900 text-emerald-300 border-slate-800 shadow-2xs"
      }`}
    >
      <span className="overflow-x-auto whitespace-pre-wrap break-words font-semibold">
        {formula}
      </span>
      {!esUsuario && (
        <button
          type="button"
          onClick={copiar}
          title="Copiar fórmula"
          className="shrink-0 text-[10px] font-sans font-bold px-2 py-1 rounded-lg bg-slate-800 hover:bg-emerald-700 text-slate-200 hover:text-white transition-colors flex items-center gap-1 cursor-pointer"
        >
          {copiado ? <Check size={11} /> : <Copy size={11} />}
          <span>{copiado ? "Copiada" : "Copiar"}</span>
        </button>
      )}
    </div>
  );
}

function MensajeContenido({ texto, esUsuario, streaming }) {
  const textoLimpio = sanitizarTextoMatematico(texto);
  const lineas = textoLimpio.split("\n");

  return (
    <div className={`space-y-1.5 text-xs sm:text-[13px] leading-relaxed ${esUsuario ? "text-white" : "text-slate-700"}`}>
      {lineas.map((linea, idx) => {
        const trimmed = linea.trim();
        if (!trimmed || trimmed === "```") {
          return <div key={idx} className="h-1" />;
        }

        // Títulos / Secciones
        if (trimmed.startsWith("### ") || trimmed.startsWith("## ")) {
          const titulo = trimmed.replace(/^#+\s*/, "");
          return (
            <h4 key={idx} className={`font-bold mt-2 pt-1 text-xs sm:text-sm ${esUsuario ? "text-white" : "text-slate-900"}`}>
              {titulo}
            </h4>
          );
        }

        // Bloque destacado de fórmula o valor normativo con botón de copiado
        if (!esUsuario && esLineaFormulaONorma(trimmed)) {
          return <BloqueFormula key={idx} formula={trimmed.replace(/`/g, "")} esUsuario={esUsuario} />;
        }

        // Subviñetas anidadas (con sangría)
        if (/^\s{2,}[-•*]\s+/.test(linea)) {
          return (
            <div key={idx} className="flex items-start gap-2 ml-4 my-0.5 text-[12px] opacity-95">
              <span className={`w-1 h-1 rounded-full mt-2 shrink-0 ${esUsuario ? "bg-white/70" : "bg-slate-400"}`} />
              <div className="flex-1">
                {renderizarTextoEnriquecido(trimmed.replace(/^[-•*]\s*/, ""), esUsuario)}
              </div>
            </div>
          );
        }

        // Pasos numerados (1. , 2. )
        const matchNum = trimmed.match(/^(\d+)\.\s+(.*)/);
        if (matchNum) {
          return (
            <div key={idx} className="flex items-start gap-2.5 my-1">
              <span
                className={`w-5 h-5 rounded-full flex items-center justify-center font-bold text-[10px] shrink-0 mt-0.5 ${
                  esUsuario ? "bg-white/20 text-white" : "bg-emerald-100 text-emerald-800 border border-emerald-200"
                }`}
              >
                {matchNum[1]}
              </span>
              <div className="flex-1">{renderizarTextoEnriquecido(matchNum[2], esUsuario)}</div>
            </div>
          );
        }

        // Viñetas principales (- o • o *)
        const matchBullet = trimmed.match(/^[-•*]\s+(.*)/);
        if (matchBullet) {
          return (
            <div key={idx} className="flex items-start gap-2 ml-1 my-0.5">
              <span className={`w-1.5 h-1.5 rounded-full mt-1.5 shrink-0 ${esUsuario ? "bg-white" : "bg-emerald-500"}`} />
              <div className="flex-1">{renderizarTextoEnriquecido(matchBullet[1], esUsuario)}</div>
            </div>
          );
        }

        // Línea estándar
        return (
          <p key={idx} className="leading-relaxed">
            {renderizarTextoEnriquecido(trimmed, esUsuario)}
          </p>
        );
      })}

      {streaming && (
        <span className="inline-block w-2 h-4 ml-1 bg-emerald-500 animate-pulse align-middle" />
      )}
    </div>
  );
}

function inferirSoftwareInicial(roomId, softwareInicial, temaClase, rol) {
  const rid = String(roomId || "").toLowerCase();
  const sw = String(softwareInicial || "").toLowerCase();
  const tema = String(temaClase || "").toLowerCase();

  if (rol === "docente") return "Asistente de Cátedra";
  if (rid.includes("aula-2") || sw.includes("civil") || tema.includes("civil") || tema.includes("vía") || tema.includes("via")) {
    return "AutoCAD Civil 3D";
  }
  if (sw.includes("s10") || tema.includes("s10") || tema.includes("costo") || tema.includes("presupuesto")) {
    return "S10 Costos";
  }
  if (rid.includes("aula-1") || sw.includes("revit") || tema.includes("revit") || tema.includes("bim")) {
    return "Autodesk Revit 2026";
  }
  return "Autodesk Revit 2026";
}

const SUGERENCIAS_POR_MODULO = {
  "Asistente de Cátedra": [
    "Sugiere una pregunta detonadora rápida sobre la Norma E.060 para activar a alumnos distraídos",
    "Diseña una pausa activa técnica de 2 minutos para alumnos con fatiga en Revit 2026",
    "Dame un reto corto de APU CAPECO en S10 para lanzar en el chat del aula",
    "Resumen de límites de distorsión sísmica (E.030) para repasar en vivo"
  ],
  "Autodesk Revit 2026": [
    "¿Cómo configuro el recubrimiento de 7.5 cm en zapatas según la Norma E.060 Art. 7.7.1?",
    "¿Cómo calculo la cuantía mínima y longitud de anclaje con f'c = 210 kg/cm²?",
    "¿Cómo genero el metrado de concreto (m³) y acero (kg) en tablas de planificación de Revit 2026?"
  ],
  "AutoCAD Civil 3D": [
    "¿Cómo calculo el radio mínimo y peralte según el Manual DG-2018 para Vd = 50 km/h?",
    "¿Cuáles son los pasos para crear la obra lineal (Corridor) y volúmenes de corte y relleno?",
    "¿Qué pendiente mínima de drenaje y visibilidad de parada exige la DG-2018?"
  ],
  "S10 Costos": [
    "¿Cómo calculo el aporte unitario (hh) con rendimiento CAPECO de 25 m³/día en zapatas?",
    "¿Cómo estructuro la fórmula polinómica y agrupo índices INEI (D.S. 011-79-VC)?",
    "¿Qué porcentaje de desperdicio y herramientas manuales (%MO) exige un APU en S10?"
  ],
  "Normativa RNE": [
    "¿Cuáles son los factores de reducción φ y recubrimientos de la Norma E.060?",
    "¿Cómo se calcula el cortante basal V y el límite de drift según la Norma E.030?",
    "¿Qué exige la Norma G.050 para excavaciones mayores a 1.50 m y trabajos en altura?"
  ]
};

export default function ChatAgent({
  rol = "estudiante",
  temaClase = "Modelado BIM & Revit",
  usuario = "participante@ingeeduca.pe",
  userId = null,
  roomId = "general",
  softwareInicial = null,
  onNuevaConsulta = null,
  onEnviarAlChatAula = null
}) {
  const esDocente = String(rol || "").toLowerCase() === "docente";

  // Soportar prop `usuario` tanto como objeto ({ id, correo, email, nombre }) o string
  const usuarioCorreo = useMemo(() => {
    if (usuario && typeof usuario === "object") {
      return usuario.correo || usuario.email || usuario.nombre || "participante@ingeeduca.pe";
    }
    return String(usuario || "participante@ingeeduca.pe");
  }, [usuario]);

  const usuarioIdResuelto = useMemo(() => {
    if (userId) return Number(userId) || null;
    if (usuario && typeof usuario === "object" && usuario.id) {
      return Number(usuario.id) || null;
    }
    return null;
  }, [userId, usuario]);

  const salaActiva = String(roomId || "general").trim() || "general";
  const swDefault = useMemo(
    () => inferirSoftwareInicial(salaActiva, softwareInicial, temaClase, esDocente ? "docente" : "estudiante"),
    [salaActiva, softwareInicial, temaClase, esDocente]
  );

  const [softwareActivo, setSoftwareActivo] = useState(swDefault);
  const [estadoProceso, setEstadoProceso] = useState("");
  const [historialCargado, setHistorialCargado] = useState(false);
  const [mensajesEnviadosAlAula, setMensajesEnviadosAlAula] = useState({});

  const mensajeBienvenida = useMemo(() => {
    if (esDocente) {
      return {
        id: "bienvenida",
        autor: "bot",
        texto: `¡Hola, docente! Soy el **Asistente de Cátedra IA** para **${temaClase}**.\n\nPuedo ayudarte en tiempo real a diseñar **micro-estrategias pedagógicas**, generar **preguntas detonadoras** con sustento en el **RNE (E.060, E.030, G.050), DG-2018 y CAPECO/S10**, o redactar mensajes breves listos para lanzar al chat del aula.\n\n¿Qué refuerzo o dinámica necesitas preparar ahora?`,
        timestamp: "Ahora",
        software: "Asistente de Cátedra"
      };
    }
    return {
      id: "bienvenida",
      autor: "bot",
      texto: `¡Hola! Soy tu **Asesor Académico en Vivo** para **${temaClase}** (${swDefault}).\n\nTe guiaré **paso a paso** citando las normas técnicas del Perú (**RNE E.060, E.030, G.050, DG-2018, CAPECO/S10**) con fórmulas claras y comandos exactos para tu software en clase.\n\nRecuerdo el hilo de nuestra conversación en esta sala. ¿Qué duda técnica revisamos juntos?`,
      timestamp: "Ahora",
      software: swDefault
    };
  }, [esDocente, temaClase, swDefault]);

  const [mensajes, setMensajes] = useState([mensajeBienvenida]);
  const [nuevoTexto, setNuevoTexto] = useState("");
  const [enviando, setEnviando] = useState(false);
  const [copiadoIdx, setCopiadoIdx] = useState(null);
  const finMensajesRef = useRef(null);

  useEffect(() => {
    setSoftwareActivo(swDefault);
  }, [swDefault]);

  // Cargar historial conversacional persistido en PostgreSQL para esta sala
  useEffect(() => {
    let activo = true;
    const cargarHistorial = async () => {
      try {
        const params = new URLSearchParams({
          room_id: salaActiva,
          usuario: usuarioCorreo,
          limit: "10"
        });
        if (usuarioIdResuelto) params.set("user_id", String(usuarioIdResuelto));

        const res = await fetch(`${API_URL}/api/agente/historial?${params.toString()}`);
        if (!res.ok) return;
        const data = await res.json();
        if (!activo) return;

        if (Array.isArray(data?.mensajes) && data.mensajes.length > 0) {
          setMensajes([mensajeBienvenida, ...data.mensajes]);
          setHistorialCargado(true);
        } else {
          setMensajes([mensajeBienvenida]);
          setHistorialCargado(false);
        }
        if (typeof data?.total_consultas === "number" && onNuevaConsulta) {
          onNuevaConsulta(data.total_consultas);
        }
      } catch {
        // Silencioso: opera en sesión local si la red demora
      }
    };

    cargarHistorial();
    return () => {
      activo = false;
    };
  }, [salaActiva, usuarioCorreo, usuarioIdResuelto, mensajeBienvenida]);

  useEffect(() => {
    finMensajesRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [mensajes, enviando, estadoProceso]);

  const simularStreamLocal = async (respuestaFallback, onChunk) => {
    const palabras = respuestaFallback.split(" ");
    for (let i = 0; i < palabras.length; i += 4) {
      const bloque = palabras.slice(i, i + 4).join(" ") + (i + 4 < palabras.length ? " " : "");
      onChunk(bloque);
      await new Promise((r) => setTimeout(r, 18));
    }
  };

  const getFallbackRespuesta = (consulta, software) => {
    const tLower = (consulta || "").toLowerCase();
    if (tLower.includes("civil") || tLower.includes("dg-2018") || tLower.includes("peralte") || tLower.includes("radio") || software.includes("Civil 3D")) {
      return `Revisemos el criterio del **Manual de Carreteras DG-2018 (Sección 302.04.02)** para **AutoCAD Civil 3D**:

1. **Radio Mínimo en Curvas Horizontales**:
R_mín = V² / (127 · (e_máx + f_máx))
   - Usa velocidad de diseño **V** en km/h, peralte máximo **e_máx** en decimal (0.08 rural, 0.04 urbano) y fricción transversal **f_máx**.

2. **Pendiente Mínima de Drenaje (Sección 303.03)**:
   - Mantén siempre una pendiente longitudinal mínima de **0.5%** en la rasante.

3. **Aplicación en Civil 3D**:
   - Ingresa a \`Alignment Properties\` -> \`Design Criteria\` y carga la plantilla **DG-2018 (.xml)** para validar automáticamente radios y peraltes.

¿Con qué velocidad de diseño \`Vd\` y tipo de orografía estás trabajando para verificar tu primer radio?`;
    }
    if (tLower.includes("s10") || tLower.includes("apu") || tLower.includes("rendimiento") || tLower.includes("capeco") || software.includes("S10")) {
      return `Revisemos el procedimiento oficial según **CAPECO / Norma Técnica de Metrados (R.D. 073-2010)** en **S10 Costos**:

1. **Aporte Unitario de Mano de Obra (hh)**:
Aporte (hh) = (Cuadrilla × 8 h) / Rendimiento diario
   - Ejemplo CAPECO para concreto en zapatas: rendimiento **25 m³/día** con cuadrilla \`0.2 Cap + 2 Op + 1 Of + 6 Pe\`.

2. **Materiales, Desperdicios y Equipos**:
   - Considera **5%** de desperdicio en concreto y **7%** en acero/ladrillo.
   - Asigna entre **3% y 5% de la Mano de Obra (%MO)** para herramientas manuales y registra equipos en **hm**.

¿Cuál es la partida y rendimiento diario de tu APU para validar juntos el aporte en \`hh\`?`;
    }
    if (tLower.includes("e.030") || tLower.includes("sismo") || tLower.includes("cortante") || tLower.includes("drift")) {
      return `Según la **Norma Técnica E.030 (Diseño Sismorresistente)**:

1. **Fuerza Cortante en la Base (Art. 28.2)**:
V = (Z · U · C · S / R) · P
   - Verifica siempre la condición mínima **C / R ≥ 0.11**.
   - En Zona 4 (Lima / Costa): **Z = 0.45**; Viviendas (Categoría C): **U = 1.0**.

2. **Límites de Distorsión de Entrepiso Δi / hei (Art. 32, Tabla N° 11)**:
   - Concreto Armado: **0.007** | Acero: **0.010** | Albañilería: **0.005**.

¿Qué sistema estructural y perfil de suelo (\`S1\`, \`S2\` o \`S3\`) tiene tu edificación para hallar \`R\` y \`S\`?`;
    }
    return `Según la **Norma Técnica E.060 (Concreto Armado)** y su aplicación en **Autodesk Revit 2026**:

1. **Recubrimientos Mínimos (Art. 7.7.1)**:
   - Zapatas / concreto en contacto con el suelo: **7.5 cm (75 mm)**.
   - Vigas y columnas interiores: **4.0 cm (40 mm)**.
   - Losas y muros interiores: **2.0 cm (20 mm)**.

2. **Factores y Cuantía Mínima (Art. 9.3 y Art. 10.5)**:
As_mín = (0.7 · √f'c / fy) · bw · d
   - Para flexión **φ = 0.90**, cortante **φ = 0.85**, compresión con estribos **φ = 0.70**.

3. **Pasos en Revit 2026**:
   - Ve a **Estructura** -> **Refuerzo** -> **Recubrimiento**, asigna **75 mm** a la zapata y coloca el acero con el comando \`Armadura\`.

¿Qué dimensiones y \`f'c\` (ej. \`210 kg/cm²\`) tiene el elemento que estás modelando para revisarlo paso a paso?`;
  };

  const enviarConsulta = async (textoAEnviar) => {
    const consulta = (textoAEnviar || "").trim();
    if (!consulta || enviando) return;

    const tLower = consulta.toLowerCase();
    let softwareDetectado = softwareActivo;
    if (!esDocente) {
      if (tLower.includes("civil") || tLower.includes("dg-2018") || tLower.includes("peralte") || tLower.includes("carretera") || tLower.includes("alineamiento")) {
        softwareDetectado = "AutoCAD Civil 3D";
      } else if (tLower.includes("s10") || tLower.includes("apu") || tLower.includes("presupuesto") || tLower.includes("capeco") || tLower.includes("rendimiento")) {
        softwareDetectado = "S10 Costos";
      } else if (tLower.includes("revit") || tLower.includes("acero") || tLower.includes("zapata") || tLower.includes("columna") || tLower.includes("bim")) {
        softwareDetectado = "Autodesk Revit 2026";
      } else if (tLower.includes("norma") || tLower.includes("rne") || tLower.includes("e.060") || tLower.includes("e.030") || tLower.includes("g.050")) {
        softwareDetectado = "Normativa RNE";
      }
      setSoftwareActivo(softwareDetectado);
    }

    setNuevoTexto("");
    const timestampActual = new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
    const botMsgId = "msg-" + Date.now();

    setMensajes((prev) => [
      ...prev,
      { id: "usr-" + Date.now(), autor: "usuario", texto: consulta, timestamp: timestampActual },
      { id: botMsgId, autor: "bot", texto: "", timestamp: timestampActual, streaming: true, software: softwareDetectado, normas: [] }
    ]);
    setEnviando(true);
    setEstadoProceso("Analizando normativa RNE...");

    const appendChunk = (chunk) => {
      setEstadoProceso("");
      setMensajes((prev) =>
        prev.map((m) => (m.id === botMsgId ? { ...m, texto: m.texto + chunk } : m))
      );
    };

    const updateMeta = (meta) => {
      setMensajes((prev) =>
        prev.map((m) => (m.id === botMsgId ? { ...m, ...meta } : m))
      );
    };

    let streamCompletado = false;

    // Intento 1: Backend FastAPI SSE (RAG + Memoria PostgreSQL + Gemini con failover)
    const controller = new AbortController();
    const timeoutId = setTimeout(() => controller.abort(), 22000);

    try {
      const response = await fetch(`${API_URL}/api/agente/chat/stream`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        signal: controller.signal,
        body: JSON.stringify({
          mensaje: consulta,
          usuario: usuarioCorreo,
          user_id: usuarioIdResuelto,
          room_id: salaActiva,
          rol: esDocente ? "docente" : "estudiante",
          tema_actual: `${temaClase} (Módulo: ${softwareDetectado})`,
          software: softwareDetectado
        })
      });

      if (response.ok && response.body) {
        const reader = response.body.getReader();
        const decoder = new TextDecoder("utf-8");
        let buffer = "";

        while (true) {
          const { done, value } = await reader.read();
          if (done) break;
          buffer += decoder.decode(value, { stream: true });
          const lines = buffer.split("\n");
          buffer = lines.pop() || "";

          for (const line of lines) {
            const trimmed = line.trim();
            if (!trimmed.startsWith("data:")) continue;
            const jsonStr = trimmed.replace("data:", "").trim();
            if (!jsonStr) continue;
            try {
              const parsed = JSON.parse(jsonStr);
              if (parsed.tipo === "inicio") {
                if (parsed.estado) setEstadoProceso(parsed.estado);
                if (parsed.software || parsed.normas) {
                  updateMeta({
                    software: parsed.software || softwareDetectado,
                    normas: parsed.normas || []
                  });
                }
              }
              if (parsed.chunk) {
                appendChunk(parsed.chunk);
                streamCompletado = true;
              }
              if (parsed.done) {
                updateMeta({
                  software: parsed.software || softwareDetectado,
                  normas: parsed.normas || [],
                  origen: parsed.origen || "gemini"
                });
                if (typeof parsed.total_consultas === "number" && onNuevaConsulta) {
                  onNuevaConsulta(parsed.total_consultas);
                }
              }
            } catch {
              // Ignorar fragmentos JSON parciales
            }
          }
        }
      }
    } catch {
      // Manejo silencioso de timeout/red sin mostrar errores crudos al usuario
    } finally {
      clearTimeout(timeoutId);
    }

    // Intento 2: Fallback local guiado con citas normativas RNE/DG-2018/CAPECO
    if (!streamCompletado) {
      setEstadoProceso("");
      const fallbackTexto = getFallbackRespuesta(consulta, softwareDetectado);
      await simularStreamLocal(fallbackTexto, (chunk) => {
        appendChunk(chunk);
      });
      updateMeta({ origen: "rag_local" });
    }

    setEstadoProceso("");
    setMensajes((prev) =>
      prev.map((m) => (m.id === botMsgId ? { ...m, streaming: false } : m))
    );
    setEnviando(false);
  };

  const handleSubmit = (e) => {
    e.preventDefault();
    enviarConsulta(nuevoTexto);
  };

  const handleCopiar = (texto, idx) => {
    navigator.clipboard?.writeText(sanitizarTextoMatematico(texto)).catch(() => {});
    setCopiadoIdx(idx);
    setTimeout(() => setCopiadoIdx(null), 2000);
  };

  const handlePublicarEnChat = (texto, idx) => {
    if (!onEnviarAlChatAula) return;
    const limpio = sanitizarTextoMatematico(texto).slice(0, 600);
    onEnviarAlChatAula(limpio);
    setMensajesEnviadosAlAula((prev) => ({ ...prev, [idx]: true }));
    setTimeout(() => {
      setMensajesEnviadosAlAula((prev) => ({ ...prev, [idx]: false }));
    }, 3000);
  };

  const listaModulos = esDocente
    ? ["Asistente de Cátedra", "Autodesk Revit 2026", "AutoCAD Civil 3D", "S10 Costos"]
    : ["Autodesk Revit 2026", "AutoCAD Civil 3D", "S10 Costos", "Normativa RNE"];

  const sugerenciasActivas =
    SUGERENCIAS_POR_MODULO[softwareActivo] ||
    SUGERENCIAS_POR_MODULO[esDocente ? "Asistente de Cátedra" : "Autodesk Revit 2026"];

  return (
    <div className="card-obsidian flex flex-col h-full shadow-lg overflow-hidden border border-slate-200 bg-white">
      {/* 1. Header contextual según Rol */}
      <div className="px-4 sm:px-5 py-3 bg-white border-b border-slate-200 flex flex-col gap-2 shrink-0">
        <div className="flex items-center justify-between gap-2">
          <div className="flex items-center gap-2.5 min-w-0">
            <div className="w-9 h-9 rounded-2xl bg-gradient-to-tr from-emerald-600 to-teal-700 text-white flex items-center justify-center shadow-md shadow-emerald-600/20 font-bold shrink-0">
              {esDocente ? <Sparkles size={18} /> : <GraduationCap size={19} />}
            </div>
            <div className="min-w-0">
              <div className="flex items-center gap-2 flex-wrap">
                <h3 className="text-sm font-bold text-slate-900 leading-tight truncate">
                  {esDocente ? "Asistente de Cátedra IA" : "Asesor Académico en Vivo"}
                </h3>
                <span className="badge-pill bg-emerald-50 text-emerald-700 border border-emerald-200 text-[10px]">
                  <span className="w-1.5 h-1.5 rounded-full bg-emerald-500 animate-pulse" />
                  RAG RNE
                </span>
              </div>
              <p className="text-[11px] text-slate-500 truncate flex items-center gap-1.5">
                <span>
                  {esDocente
                    ? "Estrategias pedagógicas, preguntas detonadoras y normativa"
                    : "Guía socrática paso a paso • RNE, DG-2018, CAPECO y BIM"}
                </span>
                {historialCargado && (
                  <span className="hidden sm:inline-flex items-center gap-0.5 text-[10px] text-emerald-700 font-semibold">
                    <Database size={10} /> Memoria activa
                  </span>
                )}
              </p>
            </div>
          </div>
        </div>

        {/* Selector rápido de especialidad / software */}
        <div className="flex items-center gap-1.5 overflow-x-auto no-scrollbar">
          {listaModulos.map((mod) => (
            <button
              key={mod}
              type="button"
              onClick={() => setSoftwareActivo(mod)}
              className={`shrink-0 px-2.5 py-1 rounded-lg text-[10px] font-bold transition-all cursor-pointer border ${
                softwareActivo === mod
                  ? "bg-slate-900 text-white border-slate-900 shadow-2xs"
                  : "bg-slate-50 text-slate-600 border-slate-200 hover:bg-slate-100 hover:text-slate-900"
              }`}
            >
              {mod}
            </button>
          ))}
        </div>
      </div>

      {/* 2. Área de Conversación */}
      <div className="flex-1 overflow-y-auto p-4 sm:p-5 space-y-4 bg-slate-50/70">
        {mensajes.map((m, idx) => {
          const esUsuario = m.autor === "usuario";
          const esperandoPrimerChunk = m.streaming && !m.texto;

          return (
            <div
              key={m.id || idx}
              className={`flex gap-3 items-start ${esUsuario ? "flex-row-reverse" : "flex-row"}`}
            >
              <div
                className={`w-8 h-8 rounded-xl flex items-center justify-center shrink-0 shadow-sm font-bold text-xs ${
                  esUsuario
                    ? "bg-gradient-to-tr from-cyan-600 to-blue-600 text-white"
                    : "bg-gradient-to-tr from-emerald-600 to-teal-700 text-white shadow-emerald-600/20"
                }`}
              >
                {esUsuario ? <User size={15} /> : <GraduationCap size={15} />}
              </div>

              <div
                className={`max-w-[88%] sm:max-w-[80%] rounded-2xl p-3.5 sm:p-4 shadow-xs text-xs sm:text-sm leading-relaxed ${
                  esUsuario
                    ? "bg-gradient-to-r from-emerald-600 to-teal-700 text-white rounded-tr-xs shadow-sm"
                    : "bg-white border border-slate-200/90 text-slate-800 rounded-tl-xs hover:border-emerald-400/50 transition-colors"
                }`}
              >
                <div
                  className={`flex items-center justify-between text-[11px] pb-1.5 mb-2 border-b ${
                    esUsuario ? "text-emerald-100 border-white/20" : "text-slate-400 border-slate-100"
                  }`}
                >
                  <span className="font-bold flex items-center gap-1.5">
                    {esUsuario ? "Tú" : esDocente ? "Asistente de Cátedra" : "Asesor Académico"}
                  </span>
                  <div className="flex items-center gap-2 font-mono text-[10px]">
                    <span>{m.timestamp}</span>
                    {!esUsuario && m.texto && !m.streaming && (
                      <button
                        type="button"
                        onClick={() => handleCopiar(m.texto, idx)}
                        title="Copiar explicación y fórmulas"
                        className="text-slate-400 hover:text-emerald-600 transition-colors p-0.5 cursor-pointer"
                      >
                        {copiadoIdx === idx ? <Check size={13} className="text-emerald-600" /> : <Copy size={13} />}
                      </button>
                    )}
                  </div>
                </div>

                {esperandoPrimerChunk ? (
                  <div className="flex items-center gap-2.5 py-1 text-xs text-emerald-700 font-semibold">
                    <span className="w-2 h-2 rounded-full bg-emerald-500 animate-ping" />
                    <span>{estadoProceso || "Analizando normativa RNE..."}</span>
                  </div>
                ) : (
                  <MensajeContenido texto={m.texto} esUsuario={esUsuario} streaming={m.streaming} />
                )}

                {!esUsuario && !m.streaming && m.texto && (
                  <div className="mt-3 pt-2 border-t border-slate-100 flex flex-wrap items-center justify-between gap-2 text-[10px] text-slate-400">
                    <div className="flex items-center gap-1.5 flex-wrap">
                      <span className="font-medium text-emerald-600 flex items-center gap-1">
                        <CheckCircle2 size={12} />
                        {m.origen === "rag_local" ? "RAG Normativo Perú" : "Gemini + RAG RNE"}
                      </span>
                      <span className="bg-slate-100 text-slate-600 px-2 py-0.5 rounded-md font-medium border border-slate-200">
                        {m.software || softwareActivo}
                      </span>
                    </div>

                    {esDocente && onEnviarAlChatAula && m.id !== "bienvenida" && (
                      <button
                        type="button"
                        onClick={() => handlePublicarEnChat(m.texto, idx)}
                        className={`px-2.5 py-1 rounded-lg font-bold flex items-center gap-1 transition-all cursor-pointer border ${
                          mensajesEnviadosAlAula[idx]
                            ? "bg-emerald-600 text-white border-emerald-600"
                            : "bg-emerald-50 hover:bg-emerald-100 text-emerald-700 border-emerald-200"
                        }`}
                      >
                        {mensajesEnviadosAlAula[idx] ? <Check size={11} /> : <MessageSquare size={11} />}
                        <span>{mensajesEnviadosAlAula[idx] ? "Enviado al aula" : "Enviar al Chat del Aula"}</span>
                      </button>
                    )}
                  </div>
                )}
              </div>
            </div>
          );
        })}

        <div ref={finMensajesRef} />
      </div>

      {/* 3. Chips de Preguntas Rápidas Contextuales según Sala y Rol */}
      <div className="px-4 py-2 bg-white border-t border-slate-200 overflow-x-auto flex items-center gap-2 text-xs shrink-0">
        <span className="text-[11px] font-bold text-slate-500 shrink-0 flex items-center gap-1">
          <BookOpen size={13} className="text-emerald-600" />
          {esDocente ? "Acciones rápidas:" : "Preguntas rápidas:"}
        </span>
        {sugerenciasActivas.map((sug, i) => (
          <button
            key={i}
            type="button"
            disabled={enviando}
            onClick={() => enviarConsulta(sug)}
            className="shrink-0 px-3 py-1 rounded-full bg-slate-100 border border-slate-200 hover:border-emerald-400 hover:bg-emerald-50 text-slate-600 hover:text-emerald-700 font-medium text-[11px] transition-all cursor-pointer truncate max-w-[290px] disabled:opacity-50"
            title={sug}
          >
            {sug}
          </button>
        ))}
      </div>

      {/* 4. Barra de Envío */}
      <form onSubmit={handleSubmit} className="p-3 sm:p-3.5 bg-white border-t border-slate-200 flex items-center gap-2.5 shrink-0">
        <input
          type="text"
          value={nuevoTexto}
          onChange={(e) => setNuevoTexto(e.target.value)}
          placeholder={
            esDocente
              ? "Pide una pregunta detonadora, pausa activa o resumen RNE para tu clase..."
              : `Consulta sobre ${softwareActivo}, normas RNE (E.060/E.030/G.050), DG-2018 o APU...`
          }
          className="flex-1 bg-slate-50 border border-slate-300 rounded-xl px-3.5 py-2.5 text-xs sm:text-sm text-slate-900 placeholder-slate-400 outline-none focus:border-emerald-500 focus:bg-white focus:ring-2 focus:ring-emerald-500/20 transition-all font-medium"
        />

        <button
          type="submit"
          disabled={!nuevoTexto.trim() || enviando}
          className="btn-emerald py-2.5 px-4 text-xs font-bold shrink-0 disabled:opacity-40 disabled:cursor-not-allowed shadow-sm flex items-center gap-1.5"
        >
          <span>{enviando ? "Analizando..." : "Preguntar"}</span>
          <Send size={14} />
        </button>
      </form>
    </div>
  );
}
