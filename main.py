import os
import json
import asyncio
import time
import hashlib
import httpx
from fastapi import FastAPI, HTTPException, Depends, Request, status, WebSocket, WebSocketDisconnect, BackgroundTasks
from fastapi.responses import StreamingResponse, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from pydantic import BaseModel, Field
from typing import List, Optional
from datetime import datetime, timedelta, timezone

from database import (
    inicializar_base_datos,
    get_db,
    Usuario,
    Clase,
    MetricaAtencion,
    Matricula,
    Intervencion,
    ConsultaChat,
    IncidenteAula,
    SessionLocal,
    hashear_password,
    verificar_password,
    crear_access_token,
    decodificar_token,
    Session,
    engine,
    Base,
    ahora_utc
)
from monitoreo_db import construir_dashboard
from rag_ingeduca import (
    detectar_especialidad,
    recuperar_contexto_rag,
    construir_system_prompt,
    generar_fallback_rag,
    obtener_sugerencias_contextuales,
)
from sqlalchemy import or_

app = FastAPI(
    title="INGEDUCA - Campus Virtual & Tutoría Pedagógica",
    description="Backend oficial con Asesor Académico de Ingeniería y acompañamiento en tiempo real",
    version="2.0.0"
)

# Configuración de CORS para enlace con el Frontend en React / Vite
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "https://ingeeduca-web.onrender.com",
        "https://ingeeduca.onrender.com",
        "http://localhost:5173",
        "http://localhost:3000",
        "*"
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Compresión GZip para reducir tamaño de payloads JSON y optimizar ancho de banda móvil
app.add_middleware(GZipMiddleware, minimum_size=1000)

@app.get("/health")
def health_check():
    """Endpoint de monitoreo ligero para keep-alive y verificación de disponibilidad en Render."""
    return {
        "status": "healthy",
        "service": "INGEEDUCA Campus API",
        "timestamp": ahora_utc().isoformat()
    }

# Carga de variables de entorno desde archivo .env local si existe
def _cargar_env_local():
    env_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")
    if os.path.exists(env_path):
        with open(env_path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    k, v = k.strip(), v.strip().strip('"').strip("'")
                    if k and k not in os.environ:
                        os.environ[k] = v

_cargar_env_local()

_tarea_limpieza_presencia = None

# Inicialización de tablas/semillas y watchdog de presencia (cada 8s) en startup sin bloquear HTTP en Render
@app.on_event("startup")
async def _startup_db_init():
    global _tarea_limpieza_presencia
    if _tarea_limpieza_presencia is None or _tarea_limpieza_presencia.done():
        _tarea_limpieza_presencia = asyncio.create_task(_bucle_limpieza_presencia())
    try:
        await asyncio.to_thread(inicializar_base_datos)
    except Exception as err_init:
        print(f"[Startup DB Init]: {err_init}")

# Clave API oficial de Google AI Studio y Modelos vigentes con failover seguro
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-4-hydrogen").strip() or "gemini-4-hydrogen"
GEMINI_CANDIDATE_MODELS = list(dict.fromkeys([
    GEMINI_MODEL,
    "gemini-4-hydrogen",
    "gemini-3-flash-preview",
    "gemini-3.5-flash-lite",
]))

# --------------------------------------------------------------------------
# ESQUEMAS DE DATOS (PYDANTIC)
# --------------------------------------------------------------------------
class LoginRequest(BaseModel):
    email: str
    password: str
    rol: Optional[str] = None

class RegistroRequest(BaseModel):
    nombre: str
    email: str
    password: str
    rol: str = "estudiante"
    especialidad: Optional[str] = "Ingeniería Civil"

class AuthResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    id: int
    nombre: str
    email: str
    correo: str
    rol: str
    especialidad: Optional[str] = None
class ChatRequest(BaseModel):
    mensaje: str
    usuario: Optional[str] = "participante@ingeeduca.pe"
    user_id: Optional[int] = None
    room_id: Optional[str] = "general"
    rol: str = "estudiante"
    tema_actual: str = "Modelado BIM & Revit / Costos S10 / Obras Civiles"
    software: Optional[str] = "Autodesk Revit 2026"

class ChatResponse(BaseModel):
    respuesta: str
    sentimiento: str
    nivel_duda: str
    software_detectado: Optional[str] = None
    normas_citadas: Optional[List[str]] = None
    total_consultas: Optional[int] = None
    origen: Optional[str] = "gemini"
    tiempo_ms: Optional[int] = None

class IntervencionIARequest(BaseModel):
    estudiante_nombre: str
    estudiante_id: Optional[int] = None
    room_id: Optional[str] = "AULA-101"
    emocion: Optional[str] = "Distraído"
    atencion_pct: Optional[float] = 60.0
    alertas_fatiga: Optional[int] = 0
    software_activo: Optional[str] = "Autodesk Revit 2026"
    tema_clase: Optional[str] = "Modelado Estructural con Revit 2026"

class EstudianteMonitoreo(BaseModel):
    id: int
    nombre: str
    avatar: str
    clase: str
    tiempoConexion: str
    dudasEmitidas: int
    atencion: str
    estadoConexion: str
    promedio: float
    ultimoRefuerzo: Optional[str] = None

class MetricasDashboard(BaseModel):
    total_asistentes: int
    desconectados: int
    atencion_promedio: int
    dudas_resueltas: int
    tasa_retencion: float
    clases_activas: int

class ClaseMonitoreada(BaseModel):
    id: int
    materia: str
    software: str
    sesionNumero: int
    tema: str
    asistentes: int
    interaccion: int
    enVivo: bool
    docente: str

class MonitoreoResponse(BaseModel):
    metricas: MetricasDashboard
    clases: List[ClaseMonitoreada]
    estudiantes: List[EstudianteMonitoreo]

class IntervencionRequest(BaseModel):
    estudiante_id: int
    accion: str
    nota: Optional[str] = ""

class NuevaClaseRequest(BaseModel):
    id: Optional[str] = None
    nombre: str
    software: Optional[str] = "Autodesk Revit 2026"
    docente: Optional[str] = None
    docente_id: Optional[int] = None
    tema: Optional[str] = ""

class MetricaAtencionRequest(BaseModel):
    estudiante_id: Optional[int] = None
    estudiante_email: Optional[str] = None
    estudiante_nombre: Optional[str] = None
    clase_id: Optional[int] = None
    clase_codigo: Optional[str] = None
    atencion_pct: float
    estado: Optional[str] = "concentrado"
    emocion: Optional[str] = "feliz"

class PresenciaRequest(BaseModel):
    id: Optional[int] = None
    nombre: str
    correo: Optional[str] = None
    email: Optional[str] = None
    rol: Optional[str] = "estudiante"
    emocion: Optional[str] = "Atento"
    atencion: Optional[float] = 95
    softwareActivo: Optional[str] = "Autodesk Revit 2026"

class PantallaCompartidaRequest(BaseModel):
    isSharing: bool
    presentador: Optional[dict] = None
    frame: Optional[str] = None
    software: Optional[str] = "Autodesk Revit 2026"
    titulo: Optional[str] = ""

# --------------------------------------------------------------------------
# INSTRUCCIONES DEL TUTOR: ROL PEDAGÓGICO HUMANO Y CÁLIDO
# --------------------------------------------------------------------------
SYSTEM_PROMPT = """
Eres un ingeniero civil y docente tutor de INGEDUCA en Perú, especializado en software técnico (Autodesk Revit, S10 Costos y Presupuestos, Civil 3D, Navisworks) y normativa técnica peruana (RNE: E.060 Concreto Armado, E.030 Sismorresistente, G.050 Seguridad, CAPECO).

Tu misión es acompañar a los estudiantes y profesionales con un trato humano, cercano, paciente, altamente profesional y pedagógico:
- Saluda con calidez y entusiasmo ("¡Hola! Qué buena pregunta, vamos a revisarlo paso a paso...", "Con gusto te explico cómo resolverlo técnica y normativamente...").
- Explica de forma didáctica, estructurada y práctica, utilizando viñetas o pasos numerados cuando se trate de comandos de software o cálculos.
- Justifica el porqué técnico citando artículos concretos de la normativa peruana aplicable (como los 7.5 cm de recubrimiento en zapatas de la E.060 Art. 7.7.1, factores sísmicos de la E.030 o rendimientos oficiales CAPECO en S10).
- FORMATO DE FÓRMULAS Y SÍMBOLOS MATEMÁTICOS: Escribe SIEMPRE en texto plano o notación Unicode legible (ej: φ = 0.90, V = (Z · U · C · S / R) · P, f'c = 210 kg/cm², fy = 4200 kg/cm²). ESTÁ ESTRICTAMENTE PROHIBIDO emitir código LaTeX sin compilar como \\frac, \\phi, \\rho, \\cdot o encerrar fórmulas en signos $.
- Si el usuario consulta sobre un tema ajeno a la ingeniería o construcción, responde con empatía y buen humor, orientándolo amablemente de vuelta a los temas del curso.
- Cierra con una frase motivadora o invitando a consultar si queda alguna duda del procedimiento.
"""

RESPUESTAS_OFFLINE = {
    "revit": r"""¡Hola! Excelente pregunta sobre el modelado estructural en **Autodesk Revit**. Aquí tienes el procedimiento recomendado paso a paso:

1. **Configuración de Recubrimiento Normativo**:
   - Selecciona el elemento estructural (zapata o columna).
   - En la paleta de *Propiedades*, ubica la sección de recubrimientos y asigna **7.5 cm (75 mm)** para concreto en contacto con el terreno, tal como exige la Norma Técnica Peruana **E.060** (Art. 7.7.1).

2. **Colocación de Armadura (`Rebar`)**:
   - Dirígete a la pestaña **Estructura** -> panel **Refuerzo** -> comando **Armadura**.
   - Elige la barra longitudinal o estribo correspondiente según tus especificaciones de cálculo.

3. **Espaciamiento y Distribución**:
   - En la barra de opciones superior, selecciona la regla de diseño **Espaciado Máximo** (habitual entre 0.15 m y 0.20 m para zapatas típicas).

4. **Visualización Real en 3D**:
   - En la vista 3D, ingresa a *Gráficos de visibilidad de elemento*, haz clic en *Editar* y activa **Ver como sólido** y **Ver no tapado**.

¿Hay alguna sección en particular de la zapata o columna que quieras que revisemos a detalle?""",

    "s10": r"""¡Hola! Con gusto revisamos el procedimiento para estructurar tu partida en **S10 Costos y Presupuestos**:

1. **Definir el Rendimiento Diario de Cuadrilla**:
   - Verifica el rendimiento oficial según las tablas **CAPECO**. Por ejemplo, para vaciado de concreto en zapatas con cuadrilla oficial (0.2 Capataz + 2 Operarios + 1 Oficial + 6 Peones), el estándar para Lima/Costa es de **25 m³/día**.

2. **Ingreso de Recursos de Mano de Obra**:
   - Registra cada categoría con su costo Hora-Hombre (HH) vigente. El aporte unitario se calcula automáticamente dividiendo la cuadrilla entre el rendimiento diario (Cuadrilla ÷ Rendimiento).

3. **Materiales y Aportes Unitarios**:
   - Ingresa el Cemento Portland Tipo I (o Tipo MS en suelos con sales), agregados fino y grueso, y agua potable.
   - Aplica siempre un **5% de desperdicio técnico** habitual para concreto vaciado en obra.

4. **Equipos y Herramientas Manuales**:
   - Considera la mezcladora trompo (9-11 p³) y el vibrador de aguja 4HP con su costo Hora-Máquina (HM).
   - En herramientas manuales, asigna el **3% al 5% de la Mano de Obra** (%MO).

¡Listo! Avísame si deseas que revisemos el cálculo de la fórmula polinómica o el flete terrestre.""",

    "norma": r"""¡Hola! Qué importante revisar el criterio técnico del **Reglamento Nacional de Edificaciones (RNE)**:

• **Norma Técnica E.060 (Concreto Armado)**:
  - Fija el recubrimiento mínimo de **7.5 cm** en zapatas y vigas de cimentación vaciadas en contacto directo con el suelo (Art. 7.7.1).
  - Factores de reducción de resistencia: **φ = 0.90** para flexión y **φ = 0.65** para compresión en columnas con estribos.
  - Cuantía mínima a flexión: **ρ_mín = 14 / fy** (con fy = 4200 kg/cm² equivale a 0.0033).

• **Norma Técnica E.030 (Diseño Sismorresistente)**:
  - Cortante basal en la base: **V = (Z · U · C · S / R) · P**
  - En la Costa central (Lima - Zona 4), el factor de aceleración máxima es **Z = 0.45 g**. El coeficiente C/R nunca debe ser menor a 0.11.

• **Norma Técnica G.050 (Seguridad en Construcción)**:
  - En excavaciones mayores a **1.50 m** de profundidad es obligatorio el uso de taludes de reposo o entibados de contención certificados.

Cualquier duda puntual sobre un artículo de la norma, dime y lo analizamos juntos con todo gusto."""
}

# --------------------------------------------------------------------------
# ENDPOINTS
# --------------------------------------------------------------------------
@app.get("/")
def inicio():
    return {
        "sistema": "INGEDUCA • Campus Virtual API",
        "estado": "Servidor Activo",
        "modelo": GEMINI_MODEL,
        "version": "2.0.0",
        "especialidades": ["Autodesk Revit", "Costos S10", "Civil 3D", "RNE Perú"]
    }

@app.get("/api/dashboard/monitoreo", response_model=MonitoreoResponse)
def obtener_monitoreo(db: Session = Depends(get_db)):
    """Retorna las métricas en tiempo real calculadas directamente sobre PostgreSQL."""
    return construir_dashboard(db)

@app.post("/api/instructor/intervencion")
def registrar_intervencion(req: IntervencionRequest, db: Session = Depends(get_db)):
    """Registra y actualiza el acompañamiento pedagógico en PostgreSQL."""
    matricula = db.query(Matricula).filter(Matricula.id == req.estudiante_id).first()
    if not matricula:
        matricula = db.query(Matricula).filter(Matricula.usuario_id == req.estudiante_id).first()
    
    if matricula:
        nueva_intervencion = Intervencion(
            matricula_id=matricula.id,
            accion=req.accion,
            nota=req.nota or None
        )
        db.add(nueva_intervencion)
        matricula.en_acompanamiento = True
        matricula.ultimo_refuerzo = req.accion
        db.commit()
        db.refresh(matricula)
        return {
            "ok": True,
            "mensaje": f"Refuerzo '{req.accion}' asignado correctamente a {matricula.nombre}",
            "estudiante": {
                "id": matricula.id,
                "nombre": matricula.nombre,
                "atencion": "REGULAR" if matricula.atencion_pct < 40 else "BUENA",
                "estadoConexion": "Acompañamiento Activo (IA)",
                "ultimoRefuerzo": req.accion
            }
        }
    
    usuario = db.query(Usuario).filter(Usuario.id == req.estudiante_id).first()
    if usuario:
        return {
            "ok": True,
            "mensaje": f"Refuerzo '{req.accion}' asignado correctamente a {usuario.nombre}",
            "estudiante": {
                "id": usuario.id,
                "nombre": usuario.nombre,
                "atencion": "BUENA",
                "estadoConexion": "Acompañamiento Activo (IA)",
                "ultimoRefuerzo": req.accion
            }
        }
    raise HTTPException(status_code=404, detail="Estudiante o matrícula no encontrada")

@app.get("/api/clases")
def listar_clases(db: Session = Depends(get_db)):
    """Retorna todas las clases registradas en PostgreSQL con el contrato esperado por el frontend."""
    clases = db.query(Clase).order_by(Clase.id.desc()).all()
    resultado = []
    for c in clases:
        asistentes_count = db.query(Matricula).filter(Matricula.clase_id == c.id).count()
        docente_nombre = (c.docente.nombre if c.docente else None) or c.docente_nombre or "Docente Titular"
        resultado.append({
            "id": f"aula-{c.id}",
            "db_id": c.id,
            "nombre": c.titulo,
            "software": c.software or "Autodesk Revit 2026",
            "asistentes": asistentes_count,
            "atencionPromedio": 90,
            "docente": docente_nombre,
            "enVivo": c.en_vivo and c.estado == "activa",
            "iniciadaEn": c.fecha_inicio.strftime("%H:%M") if c.fecha_inicio else "En curso"
        })
    return resultado

@app.post("/api/clases")
def crear_clase(req: NuevaClaseRequest, db: Session = Depends(get_db)):
    """Crea y persiste una nueva clase en la base de datos PostgreSQL."""
    nueva = Clase(
        titulo=req.nombre.strip(),
        software=req.software or "Autodesk Revit 2026",
        tema=req.tema or "",
        docente_nombre=req.docente or "Docente Titular",
        docente_id=req.docente_id,
        estado="activa",
        en_vivo=True,
        fecha_inicio=ahora_utc()
    )
    db.add(nueva)
    db.commit()
    db.refresh(nueva)
    return {
        "id": f"aula-{nueva.id}",
        "db_id": nueva.id,
        "nombre": nueva.titulo,
        "software": nueva.software,
        "asistentes": 0,
        "atencionPromedio": 0,
        "docente": nueva.docente_nombre,
        "enVivo": True,
        "iniciadaEn": "Ahora mismo"
    }

@app.post("/api/metricas/atencion")
def registrar_metrica_atencion(req: MetricaAtencionRequest, db: Session = Depends(get_db)):
    """Registra una métrica de atención y emoción biométrica directamente en la tabla metricas_atencion de PostgreSQL."""
    estudiante = None
    if req.estudiante_id:
        estudiante = db.query(Usuario).filter(Usuario.id == req.estudiante_id).first()
    elif req.estudiante_email:
        estudiante = db.query(Usuario).filter(Usuario.email == req.estudiante_email.strip().lower()).first()
    elif req.estudiante_nombre:
        estudiante = db.query(Usuario).filter(Usuario.nombre == req.estudiante_nombre.strip()).first()
    
    if not estudiante:
        estudiante = db.query(Usuario).filter(Usuario.rol == "estudiante").first()
    
    estudiante_id = estudiante.id if estudiante else 1

    clase_id = req.clase_id
    if not clase_id and req.clase_codigo:
        try:
            num_str = req.clase_codigo.replace("aula-", "").strip()
            if num_str.isdigit():
                clase_id = int(num_str)
        except Exception:
            pass
    if not clase_id:
        primera_clase = db.query(Clase).order_by(Clase.id.desc()).first()
        clase_id = primera_clase.id if primera_clase else None

    emocion_str = (req.emocion or "feliz").strip().lower()
    if "distra" in emocion_str:
        estado_calc = "distraido"
    elif "fatiga" in emocion_str or "somnol" in emocion_str:
        estado_calc = "fatiga"
    else:
        estado_calc = "concentrado"

    if clase_id:
        metrica = MetricaAtencion(
            estudiante_id=estudiante_id,
            clase_id=clase_id,
            atencion_pct=float(req.atencion_pct),
            estado=req.estado if req.estado in ["concentrado", "distraido", "fatiga"] else estado_calc,
            emocion=emocion_str,
            timestamp=ahora_utc()
        )
        db.add(metrica)

        matricula = db.query(Matricula).filter(
            Matricula.clase_id == clase_id,
            Matricula.usuario_id == estudiante_id
        ).first()
        if not matricula and estudiante:
            matricula = Matricula(
                clase_id=clase_id,
                usuario_id=estudiante_id,
                nombre=estudiante.nombre,
                atencion_pct=int(req.atencion_pct),
                emocion=emocion_str,
                conectado_desde=ahora_utc(),
                ultimo_ping=ahora_utc()
            )
            db.add(matricula)
        elif matricula:
            matricula.atencion_pct = int(req.atencion_pct)
            matricula.emocion = emocion_str
            matricula.ultimo_ping = ahora_utc()

        db.commit()
        db.refresh(metrica)

        return {
            "ok": True,
            "id": metrica.id,
            "estudiante_id": metrica.estudiante_id,
            "clase_id": metrica.clase_id,
            "atencion_pct": metrica.atencion_pct,
            "estado": metrica.estado,
            "emocion": metrica.emocion,
            "timestamp": metrica.timestamp.isoformat()
        }

    return {
        "ok": True,
        "estudiante_id": estudiante_id,
        "atencion_pct": float(req.atencion_pct),
        "estado": estado_calc,
        "emocion": emocion_str,
        "mensaje": "Métrica procesada (sin clase activa)"
    }

@app.get("/api/metricas/atencion/{clase_id}")
def obtener_metricas_clase(clase_id: int, db: Session = Depends(get_db)):
    """Retorna las últimas 50 métricas de atención registradas en PostgreSQL para una clase."""
    filas = (
        db.query(MetricaAtencion)
        .filter(MetricaAtencion.clase_id == clase_id)
        .order_by(MetricaAtencion.timestamp.desc())
        .limit(50)
        .all()
    )
    return [
        {
            "id": m.id,
            "estudiante_id": m.estudiante_id,
            "clase_id": m.clase_id,
            "atencion_pct": m.atencion_pct,
            "estado": m.estado,
            "emocion": m.emocion,
            "timestamp": m.timestamp.isoformat() if m.timestamp else None
        }
        for m in filas
    ]

@app.get("/api/metricas/reporte/{clase_id}")
def obtener_reporte_consolidado_clase(clase_id: int, db: Session = Depends(get_db)):
    """Genera un reporte analítico consolidado de atención y emociones de una clase para evaluación académica."""
    clase = db.query(Clase).filter(Clase.id == clase_id).first()
    filas = (
        db.query(MetricaAtencion)
        .filter(MetricaAtencion.clase_id == clase_id)
        .order_by(MetricaAtencion.timestamp.asc())
        .all()
    )

    if not filas:
        return {
            "ok": True,
            "clase_id": clase_id,
            "clase_nombre": (clase.titulo if clase and hasattr(clase, "titulo") else (getattr(clase, "nombre", None) or f"Clase #{clase_id}")),
            "software": getattr(clase, "software", "Autodesk Revit 2026") if clase else "Autodesk Revit 2026",
            "docente": getattr(clase, "docente_nombre", None) or getattr(clase, "docente", "Docente Titular") if clase else "Docente Titular",
            "total_muestras": 0,
            "atencion_promedio": 88,
            "distribucion": {"atento": 75, "alegre": 15, "distraido": 7, "triste": 3},
            "estudiantes": [],
            "timeline": [],
            "diagnostico_ia": "Sesión sin registros biométricos directos suficientes aún."
        }

    total_muestras = len(filas)
    suma_atencion = sum(f.atencion_pct for f in filas)
    atencion_promedio = round(suma_atencion / total_muestras, 1)

    conteo_emociones = {"atento": 0, "alegre": 0, "distraido": 0, "triste": 0}
    por_estudiante = {}

    for f in filas:
        emo = (f.emocion or "atento").strip().lower()
        if "distra" in emo:
            conteo_emociones["distraido"] += 1
        elif "triste" in emo:
            conteo_emociones["triste"] += 1
        elif "alegre" in emo or "feliz" in emo:
            conteo_emociones["alegre"] += 1
        else:
            conteo_emociones["atento"] += 1

        est_id = f.estudiante_id or 1
        if est_id not in por_estudiante:
            por_estudiante[est_id] = {
                "id": est_id,
                "atenciones": [],
                "emociones": [],
                "alertas": 0
            }
        por_estudiante[est_id]["atenciones"].append(f.atencion_pct)
        por_estudiante[est_id]["emociones"].append(emo)
        if "distra" in emo or f.atencion_pct < 45:
            por_estudiante[est_id]["alertas"] += 1

    # Obtener nombres de estudiantes
    usuarios_ids = list(por_estudiante.keys())
    usuarios_db = db.query(Usuario).filter(Usuario.id.in_(usuarios_ids)).all()
    mapa_usuarios = {u.id: u for u in usuarios_db}

    lista_estudiantes = []
    for est_id, data in por_estudiante.items():
        u = mapa_usuarios.get(est_id)
        nom = u.nombre if u else f"Estudiante #{est_id}"
        mail = u.email if u else "estudiante@ingeduca.edu.pe"
        avg_est = round(sum(data["atenciones"]) / len(data["atenciones"]), 1)
        # Emoción más frecuente
        from collections import Counter
        top_emo = Counter(data["emociones"]).most_common(1)[0][0] if data["emociones"] else "atento"
        lista_estudiantes.append({
            "id": est_id,
            "nombre": nom,
            "email": mail,
            "muestras": len(data["atenciones"]),
            "atencion_promedio": avg_est,
            "emocion_dominante": top_emo.capitalize(),
            "alertas_distraccion": data["alertas"]
        })

    # Timeline en 8 a 12 puntos cronológicos
    num_puntos = min(12, max(4, total_muestras // 4)) if total_muestras >= 4 else total_muestras
    paso = max(1, total_muestras // num_puntos) if num_puntos > 0 else 1
    timeline = []
    for i in range(0, total_muestras, paso):
        bloque = filas[i:i+paso]
        if bloque:
            avg_b = round(sum(b.atencion_pct for b in bloque) / len(bloque), 1)
            t_str = bloque[0].timestamp.strftime("%H:%M:%S") if bloque[0].timestamp else f"T+{i*2}s"
            timeline.append({
                "tiempo": t_str,
                "atencion": avg_b
            })

    dist_pct = {
        k: round((v / total_muestras) * 100, 1) for k, v in conteo_emociones.items()
    }

    # Diagnóstico IA Pedagógico
    pct_foco_positivo = min(100.0, max(0.0, round(dist_pct.get('atento', 0) + dist_pct.get('alegre', 0), 1)))
    if atencion_promedio >= 80:
        diagnostico = f"La sesión presentó un alto nivel de engagement general ({atencion_promedio}%). El {pct_foco_positivo}% del tiempo los estudiantes mantuvieron foco óptimo en el software."
    elif atencion_promedio >= 65:
        diagnostico = f"Nivel de atención moderado ({atencion_promedio}%). Se observaron episodios aislados de distracción ({dist_pct.get('distraido', 0)}%). Se recomienda incluir dinámicas participativas en la mitad de la clase."
    else:
        diagnostico = f"Atención crítica registrada ({atencion_promedio}%). Tasa de distracción elevada ({dist_pct.get('distraido', 0)}%). Sugerido: micro-pausa activa o revisión con el Tutor IA."

    nombre_clase = getattr(clase, "titulo", None) or getattr(clase, "nombre", None) or f"Clase #{clase_id}"
    docente_clase = getattr(clase, "docente_nombre", None) or getattr(clase, "docente", None) or "Docente Titular"
    software_clase = getattr(clase, "software", None) or "Autodesk Revit 2026"

    return {
        "ok": True,
        "clase_id": clase_id,
        "clase_nombre": nombre_clase,
        "software": software_clase,
        "docente": docente_clase,
        "total_muestras": total_muestras,
        "atencion_promedio": atencion_promedio,
        "distribucion": dist_pct,
        "estudiantes": lista_estudiantes,
        "timeline": timeline,
        "diagnostico_ia": diagnostico
    }

@app.get("/api/metricas/reporte/{clase_id}/csv")
def descargar_reporte_csv_clase(clase_id: int, db: Session = Depends(get_db)):
    """Exporta el historial biométrico completo de la clase en formato CSV para SPSS, Excel o análisis de tesis."""
    clase = db.query(Clase).filter(Clase.id == clase_id).first()
    filas = (
        db.query(MetricaAtencion)
        .filter(MetricaAtencion.clase_id == clase_id)
        .order_by(MetricaAtencion.timestamp.asc())
        .all()
    )

    usuarios_db = db.query(Usuario).all()
    mapa_usuarios = {u.id: u.nombre for u in usuarios_db}

    nombre_clase = (getattr(clase, "titulo", None) or getattr(clase, "nombre", None) or f"Clase #{clase_id}").replace(",", " ")
    software_clase = (getattr(clase, "software", None) or "Revit 2026").replace(",", " ")

    lineas = ["ID_Registro,Timestamp_UTC,Estudiante_ID,Estudiante_Nombre,Clase_ID,Clase_Nombre,Software,Atencion_Pct,Estado,Emocion\n"]
    for m in filas:
        nom = mapa_usuarios.get(m.estudiante_id, f"Estudiante #{m.estudiante_id}")
        t_str = m.timestamp.isoformat() if m.timestamp else ""
        lineas.append(f"{m.id},{t_str},{m.estudiante_id},{nom},{clase_id},{nombre_clase},{software_clase},{m.atencion_pct},{m.estado},{m.emocion}\n")

    contenido_csv = "".join(lineas)
    nombre_archivo = f"reporte_biometrico_clase_{clase_id}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
    return Response(
        content=contenido_csv,
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{nombre_archivo}"'}
    )

# --------------------------------------------------------------------------
# GESTOR DE SALAS VIRTUALES: PRESENCIA Y PANTALLA COMPARTIDA EN TIEMPO REAL
# --------------------------------------------------------------------------
PRESENCIA_TIMEOUT_SEGUNDOS = 12
LIMPIEZA_PRESENCIA_INTERVALO_SEGUNDOS = 8

class SalaManager:
    def __init__(self):
        self.salas: dict[str, dict] = {}
        self.active_websockets: dict[str, set[WebSocket]] = {}
        self._salidas_dedup: dict[tuple[str, str], float] = {}

    def get_or_create_sala(self, aula_id: str) -> dict:
        if aula_id not in self.salas:
            self.salas[aula_id] = {
                "participantes": {},
                "mensajes": [],
                "salidas": [],
                "pantalla": {
                    "isSharing": False,
                    "presentador": None,
                    "frame": None,
                    "software": "Autodesk Revit 2026",
                    "titulo": "",
                    "updated_at": time.time()
                }
            }
        if aula_id not in self.active_websockets:
            self.active_websockets[aula_id] = set()
        if "mensajes" not in self.salas[aula_id]:
            self.salas[aula_id]["mensajes"] = []
        if "salidas" not in self.salas[aula_id]:
            self.salas[aula_id]["salidas"] = []
        return self.salas[aula_id]

    def agregar_mensaje_chat(self, aula_id: str, mensaje: dict) -> dict:
        sala = self.get_or_create_sala(aula_id)
        if "mensajes" not in sala:
            sala["mensajes"] = []
        sala["mensajes"].append(mensaje)
        if len(sala["mensajes"]) > 100:
            sala["mensajes"] = sala["mensajes"][-100:]
        return mensaje

    def registrar_presencia(self, aula_id: str, usuario: dict) -> list[dict]:
        sala = self.get_or_create_sala(aula_id)
        key = str(usuario.get("id") or usuario.get("correo") or usuario.get("email") or usuario.get("nombre"))
        usuario_info = {
            "id": usuario.get("id"),
            "nombre": usuario.get("nombre") or "Participante",
            "correo": usuario.get("correo") or usuario.get("email") or "",
            "rol": usuario.get("rol") or "estudiante",
            "aulaId": aula_id,
            "softwareActivo": usuario.get("softwareActivo") or "Autodesk Revit 2026",
            "emocion": usuario.get("emocion") or "Atento",
            "atencion": usuario.get("atencion") if usuario.get("atencion") is not None else 95,
            "confianza": usuario.get("confianza") or 95,
            "alertas": usuario.get("alertas") or 0,
            "tiempoConexion": usuario.get("tiempoConexion") or "1m",
            "ultimo_ping": time.time()
        }
        sala["participantes"][key] = usuario_info
        self.limpiar_inactivos(aula_id)
        return list(sala["participantes"].values())

    def tocar_ping(self, aula_id: str, key: Optional[str], user_info: Optional[dict] = None) -> None:
        """Actualiza ultimo_ping del participante conectado sin sobrescribir su telemetría viva."""
        sala = self.get_or_create_sala(aula_id)
        if key and key in sala["participantes"]:
            sala["participantes"][key]["ultimo_ping"] = time.time()
            return
        if user_info:
            k_info = str(user_info.get("id") or user_info.get("correo") or user_info.get("email") or user_info.get("nombre") or "")
            if k_info and k_info in sala["participantes"]:
                sala["participantes"][k_info]["ultimo_ping"] = time.time()
            elif k_info:
                self.registrar_presencia(aula_id, user_info)

    def remover_participante(
        self,
        aula_id: str,
        key: str = "",
        estudiante_id: str = "",
        estudiante_nombre: str = ""
    ) -> tuple[Optional[dict], list[dict]]:
        """Elimina inmediatamente a un participante por key, estudiante_id, correo o nombre."""
        sala = self.get_or_create_sala(aula_id)
        participantes = sala["participantes"]
        key_s = str(key or "").strip()
        eid_s = str(estudiante_id or "").strip()
        enom_l = str(estudiante_nombre or "").strip().lower()

        claves_match = []
        info_removido = None

        if key_s and key_s in participantes:
            claves_match.append(key_s)

        for k, p in list(participantes.items()):
            if k in claves_match:
                continue
            p_id = str(p.get("id") or "").strip()
            p_nom = str(p.get("nombre") or "").strip().lower()
            p_mail = str(p.get("correo") or p.get("email") or "").strip().lower()
            if (
                (eid_s and (k == eid_s or p_id == eid_s or p_mail == eid_s.lower()))
                or (key_s and (p_id == key_s or p_mail == key_s.lower() or p_nom == key_s.lower()))
                or (enom_l and p_nom == enom_l)
            ):
                claves_match.append(k)

        for k in claves_match:
            dato = participantes.pop(k, None)
            if dato and info_removido is None:
                info_removido = dato

        return info_removido, list(participantes.values())

    def remover_presencia(self, aula_id: str, key: str) -> list[dict]:
        _, restantes = self.remover_participante(aula_id, key=key)
        return restantes

    def extraer_inactivos(self, aula_id: str, timeout_seconds: int = PRESENCIA_TIMEOUT_SEGUNDOS) -> tuple[list[dict], list[dict]]:
        """Purga participantes cuyo último ping/telemetría supere timeout_seconds y devuelve (purgados, restantes)."""
        sala = self.get_or_create_sala(aula_id)
        ahora = time.time()
        claves_a_borrar = [
            k for k, p in list(sala["participantes"].items())
            if ahora - float(p.get("ultimo_ping", ahora)) > timeout_seconds
        ]
        purgados = []
        for k in claves_a_borrar:
            dato = sala["participantes"].pop(k, None)
            if dato is not None:
                purgados.append(dato)
        return purgados, list(sala["participantes"].values())

    def limpiar_inactivos(self, aula_id: str, timeout_seconds: int = PRESENCIA_TIMEOUT_SEGUNDOS) -> list[dict]:
        _, restantes = self.extraer_inactivos(aula_id, timeout_seconds=timeout_seconds)
        return restantes

    def registrar_salida_reciente(self, aula_id: str, evento: dict) -> bool:
        """Registra evento ESTUDIANTE_SALIO (TTL 120s) con deduplicación corta (3s) para evitar ecos WS+Beacon."""
        sala = self.get_or_create_sala(aula_id)
        ahora = time.time()
        est_id = str(evento.get("estudiante_id") or "").strip().lower()
        est_nom = str(evento.get("estudiante_nombre") or "").strip().lower()
        dedup_key = (str(aula_id).strip().lower(), est_id or est_nom)

        # Limpiar dedup viejos
        if len(self._salidas_dedup) > 300:
            for k in [k for k, ts in self._salidas_dedup.items() if ahora - ts > 30]:
                self._salidas_dedup.pop(k, None)

        ultimo_ts = self._salidas_dedup.get(dedup_key, 0.0)
        if dedup_key[1] and (ahora - ultimo_ts) < 3.0:
            return False
        if dedup_key[1]:
            self._salidas_dedup[dedup_key] = ahora

        evento_guardado = {**evento, "_ts": ahora}
        sala["salidas"].append(evento_guardado)
        sala["salidas"] = [
            x for x in sala["salidas"]
            if (ahora - float(x.get("_ts", ahora))) <= 120.0
        ][-30:]
        return True

    def obtener_salidas_recientes(self, aula_id: str) -> list[dict]:
        """Retorna eventos ESTUDIANTE_SALIO recientes (últimos 120s) para sincronización web y móvil."""
        ahora = time.time()
        lista = []
        vistos = set()
        for aid, s in list(self.salas.items()):
            for ev in s.get("salidas", []):
                if (ahora - float(ev.get("_ts", 0))) <= 120.0:
                    clave = (ev.get("room_id"), ev.get("estudiante_id"), ev.get("timestamp"))
                    if clave not in vistos:
                        vistos.add(clave)
                        lista.append({k: v for k, v in ev.items() if k != "_ts"})
        return lista

    def actualizar_pantalla(self, aula_id: str, pantalla_data: dict) -> dict:
        sala = self.get_or_create_sala(aula_id)
        is_sharing = bool(pantalla_data.get("isSharing"))
        presentador = pantalla_data.get("presentador")
        frame = pantalla_data.get("frame")
        software = pantalla_data.get("software") or "Autodesk Revit 2026"
        titulo = pantalla_data.get("titulo") or ""

        sala["pantalla"] = {
            "isSharing": is_sharing,
            "presentador": presentador if is_sharing else None,
            "frame": frame if is_sharing else None,
            "software": software,
            "titulo": titulo,
            "updated_at": time.time()
        }
        return sala["pantalla"]

    def registrar_intervencion(self, aula_id: str, evento: dict) -> dict:
        """Guarda intervenciones recientes en memoria (TTL 120s) para respaldo HTTP si el WS reconecta."""
        sala = self.get_or_create_sala(aula_id)
        if "intervenciones" not in sala:
            sala["intervenciones"] = []
        ev_id = str(evento.get("id") or evento.get("timestamp") or int(time.time() * 1000))
        if not any(str(x.get("id")) == ev_id for x in sala["intervenciones"]):
            sala["intervenciones"].append(evento)
        ahora_ms = time.time() * 1000
        sala["intervenciones"] = [
            x for x in sala["intervenciones"]
            if (ahora_ms - float(x.get("timestamp") or ahora_ms)) <= 120000
        ][-20:]
        return evento

    def obtener_intervenciones_recientes(self, aula_id: str) -> list[dict]:
        """Retorna intervenciones recientes (últimos 120s) de esta sala o salas vinculadas."""
        ahora_ms = time.time() * 1000
        vistos = set()
        lista = []
        for aid, s in list(self.salas.items()):
            for ev in s.get("intervenciones", []):
                ts = float(ev.get("timestamp") or 0)
                if ahora_ms - ts <= 120000:
                    eid = str(ev.get("id") or ts)
                    if eid not in vistos:
                        vistos.add(eid)
                        lista.append(ev)
        lista.sort(key=lambda x: float(x.get("timestamp") or 0))
        return lista

    def obtener_estado(self, aula_id: str) -> dict:
        sala = self.get_or_create_sala(aula_id)
        self.limpiar_inactivos(aula_id)
        pantalla_activa = sala["pantalla"]
        # Si esta sala no tiene pantalla compartida pero otra sala activa sí está transmitiendo,
        # heredarla para que los alumnos que entran desde celular (o con otro código de sala) la vean al instante.
        if not pantalla_activa.get("isSharing"):
            ahora = time.time()
            for other_aid, other_sala in list(self.salas.items()):
                if other_aid != aula_id:
                    other_p = other_sala.get("pantalla") or {}
                    if other_p.get("isSharing") and (ahora - float(other_p.get("updated_at") or 0)) < 45:
                        pantalla_activa = other_p
                        break
        return {
            "aula_id": aula_id,
            "participantes": list(sala["participantes"].values()),
            "pantalla": pantalla_activa,
            "mensajes": sala.get("mensajes", []),
            "intervenciones": self.obtener_intervenciones_recientes(aula_id),
            "salidas": self.obtener_salidas_recientes(aula_id)
        }

    async def broadcast(self, aula_id: str, message: dict, exclude: Optional[WebSocket] = None):
        if aula_id not in self.active_websockets:
            return
        dead = []
        for ws in list(self.active_websockets[aula_id]):
            if exclude is not None and ws is exclude:
                continue
            try:
                await asyncio.wait_for(ws.send_json(message), timeout=2.5)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.active_websockets[aula_id].discard(ws)

sala_manager = SalaManager()


async def notificar_salida_participante(
    room_id: str,
    info_saliente: Optional[dict] = None,
    estudiante_id: str = "",
    estudiante_nombre: str = "",
    key_fallback: str = ""
) -> tuple[dict, list[dict]]:
    """Notifica de inmediato por WebSocket (sala + alertas móvil) la salida de un participante
    con el evento ESTUDIANTE_SALIO, presencia_actualizada y limpieza de cámara."""
    rid = str(room_id).strip()
    info = info_saliente or {}
    rol_saliente = str(info.get("rol") or "estudiante").lower()
    est_id = str(info.get("id") or estudiante_id or key_fallback or "").strip()
    est_nombre = str(info.get("nombre") or estudiante_nombre or "").strip() or "Estudiante"

    restantes = list(sala_manager.get_or_create_sala(rid)["participantes"].values())

    evento_salio = {
        "tipo": "ESTUDIANTE_SALIO",
        "room_id": rid,
        "estudiante_id": est_id,
        "estudiante_nombre": est_nombre,
        "timestamp": ahora_utc().isoformat()
    }

    es_nuevo_evento = sala_manager.registrar_salida_reciente(rid, evento_salio)

    ev_presencia = {
        "tipo": "presencia_actualizada",
        "room_id": rid,
        "participantes": restantes
    }

    # Siempre emitir presencia_actualizada para mantener la UI web y móvil sincronizada al instante
    await sala_manager.broadcast(rid, ev_presencia)
    try:
        await alerta_manager.broadcast(rid, ev_presencia)
        if rid != "AULA-101":
            await alerta_manager.broadcast("AULA-101", ev_presencia)
    except Exception:
        pass

    if es_nuevo_evento:
        await sala_manager.broadcast(rid, evento_salio)
        for other_aid in list(sala_manager.active_websockets.keys()):
            if other_aid != rid:
                await sala_manager.broadcast(other_aid, evento_salio)
        try:
            await alerta_manager.broadcast(rid, evento_salio)
            if rid != "AULA-101":
                await alerta_manager.broadcast("AULA-101", evento_salio)
        except Exception:
            pass

    # Limpiar cámara del participante saliente para evitar fotogramas congelados
    ev_off = (
        {
            "tipo": "STREAM_VIDEO_DOCENTE",
            "aula_id": rid,
            "camara_activa": False,
            "stream_data": None,
            "frame_ts": int(time.time() * 1000)
        }
        if rol_saliente == "docente"
        else {
            "tipo": "STREAM_VIDEO_ESTUDIANTE",
            "aula_id": rid,
            "estudiante": est_nombre,
            "estudiante_id": est_id or key_fallback,
            "camara_activa": False,
            "stream_data": None,
            "frame_ts": int(time.time() * 1000)
        }
    )
    await sala_manager.broadcast(rid, ev_off)
    for other_aid in list(sala_manager.active_websockets.keys()):
        if other_aid != rid:
            await sala_manager.broadcast(other_aid, ev_off)
    try:
        await alerta_manager.broadcast(rid, ev_off)
        if rid != "AULA-101":
            await alerta_manager.broadcast("AULA-101", ev_off)
    except Exception:
        pass

    return evento_salio, restantes


async def _bucle_limpieza_presencia():
    """Tarea en segundo plano cada 8 segundos que purga perfiles inactivos (>12s sin ping/telemetría)."""
    while True:
        try:
            await asyncio.sleep(LIMPIEZA_PRESENCIA_INTERVALO_SEGUNDOS)
            for rid in list(sala_manager.salas.keys()):
                purgados, _ = sala_manager.extraer_inactivos(rid, timeout_seconds=PRESENCIA_TIMEOUT_SEGUNDOS)
                for p in purgados:
                    await notificar_salida_participante(
                        rid,
                        info_saliente=p,
                        estudiante_id=str(p.get("id") or ""),
                        estudiante_nombre=str(p.get("nombre") or "")
                    )
        except asyncio.CancelledError:
            break
        except Exception as err_purge:
            print(f"[Limpieza Presencia 8s]: {err_purge}")

@app.get("/api/salas/{aula_id}/estado")
def obtener_estado_sala(aula_id: str):
    """Retorna el estado de sincronización en tiempo real de la sala (alumnos, pantalla compartida y chat)."""
    return sala_manager.obtener_estado(aula_id)

@app.get("/api/salas/{aula_id}/mensajes")
def obtener_mensajes_sala(aula_id: str):
    """Retorna el historial de mensajes de chat en vivo de la sala sincrónica."""
    sala = sala_manager.get_or_create_sala(aula_id)
    return sala.get("mensajes", [])

@app.post("/api/salas/{aula_id}/mensajes")
async def enviar_mensaje_sala(aula_id: str, req: dict):
    """Envía un mensaje al chat sincrónico y lo retransmite por WebSocket a todos los usuarios."""
    msg_payload = req.get("mensaje") or req
    if not isinstance(msg_payload, dict):
        msg_payload = {"texto": str(msg_payload)}
    if "id" not in msg_payload:
        msg_payload["id"] = f"msg_{int(time.time()*1000)}"
    if "hora" not in msg_payload:
        msg_payload["hora"] = time.strftime("%H:%M")
    if "timestamp" not in msg_payload:
        msg_payload["timestamp"] = time.time()

    guardado = sala_manager.agregar_mensaje_chat(aula_id, msg_payload)
    evento_chat = {
        "tipo": "chat_mensaje",
        "aula_id": aula_id,
        "mensaje": guardado
    }
    await sala_manager.broadcast(aula_id, evento_chat)
    for other_aid in list(sala_manager.active_websockets.keys()):
        if other_aid != aula_id:
            await sala_manager.broadcast(other_aid, evento_chat)
    try:
        await alerta_manager.broadcast(aula_id, evento_chat)
    except Exception:
        pass
    return guardado

@app.post("/api/salas/{aula_id}/presencia")
async def registrar_presencia_sala(aula_id: str, req: PresenciaRequest, db: Session = Depends(get_db)):
    """Registra y mantiene activa la presencia del participante en el aula virtual."""
    datos_usuario = req.dict()
    sala_manager.registrar_presencia(aula_id, datos_usuario)
    
    # Actualizar ping en matrícula si es estudiante
    if req.rol == "estudiante" and req.atencion is not None:
        try:
            usuario = None
            if req.id:
                usuario = db.query(Usuario).filter(Usuario.id == req.id).first()
            if not usuario and (req.correo or req.email):
                mail = (req.correo or req.email).strip().lower()
                usuario = db.query(Usuario).filter(Usuario.email == mail).first()
            if not usuario and req.nombre:
                usuario = db.query(Usuario).filter(Usuario.nombre == req.nombre.strip()).first()
            
            if usuario:
                cid = None
                if "aula-" in aula_id:
                    c_str = aula_id.replace("aula-", "").strip()
                    if c_str.isdigit():
                        cid = int(c_str)
                if not cid:
                    clase_reciente = db.query(Clase).order_by(Clase.id.desc()).first()
                    cid = clase_reciente.id if clase_reciente else None
                
                if cid:
                    mat = db.query(Matricula).filter(Matricula.clase_id == cid, Matricula.usuario_id == usuario.id).first()
                    if mat:
                        mat.ultimo_ping = ahora_utc()
                        mat.atencion_pct = int(req.atencion)
                        mat.emocion = req.emocion or "Atento"
                        db.commit()
        except Exception as e:
            print(f"[Presencia DB]: {e}")

    estado = sala_manager.obtener_estado(aula_id)
    await sala_manager.broadcast(aula_id, {
        "tipo": "presencia_actualizada",
        "participantes": estado["participantes"]
    })
    return estado

@app.post("/api/salas/{aula_id}/pantalla")
async def actualizar_pantalla_sala(aula_id: str, req: PantallaCompartidaRequest):
    """Actualiza el estado y fotograma en vivo de pantalla compartida de la sala y salas vinculadas."""
    datos_p = req.model_dump() if hasattr(req, "model_dump") else req.dict()
    pantalla = sala_manager.actualizar_pantalla(aula_id, datos_p)
    ev_p = {
        "tipo": "pantalla_actualizada",
        "pantalla": pantalla
    }
    await sala_manager.broadcast(aula_id, ev_p)
    salas_destino = set(sala_manager.active_websockets.keys()) | set(sala_manager.salas.keys())
    for other_aid in list(salas_destino):
        if other_aid != aula_id:
            sala_manager.actualizar_pantalla(other_aid, datos_p)
            await sala_manager.broadcast(other_aid, ev_p)
    return {"ok": True, "pantalla": pantalla}

@app.post("/api/salas/{aula_id}/camara")
async def actualizar_estado_camara_rest(aula_id: str, payload: dict):
    """Respaldo REST garantizado para notificar encendido/apagado de cámara a todos los clientes sin frames congelados."""
    rol_emisor = str(payload.get("rol") or "docente").lower()
    cam_activa = bool(payload.get("camara_activa", False))
    evento = (
        {
            "tipo": "STREAM_VIDEO_DOCENTE",
            "aula_id": aula_id,
            "camara_activa": cam_activa,
            "stream_data": None if not cam_activa else payload.get("stream_data"),
            "frame_ts": int(time.time() * 1000)
        }
        if rol_emisor == "docente"
        else {
            "tipo": "STREAM_VIDEO_ESTUDIANTE",
            "aula_id": aula_id,
            "estudiante": payload.get("estudiante") or "Estudiante",
            "estudiante_id": payload.get("estudiante_id") or "estudiante",
            "camara_activa": cam_activa,
            "stream_data": None if not cam_activa else payload.get("stream_data"),
            "frame_ts": int(time.time() * 1000)
        }
    )
    await sala_manager.broadcast(aula_id, evento)
    for other_aid in list(sala_manager.active_websockets.keys()):
        if other_aid != aula_id:
            await sala_manager.broadcast(other_aid, evento)
    try:
        await alerta_manager.broadcast(aula_id, evento)
        if aula_id != "AULA-101":
            await alerta_manager.broadcast("AULA-101", evento)
    except Exception:
        pass
    return {"ok": True, "evento": evento["tipo"], "camara_activa": cam_activa}

@app.post("/api/aulas/{room_id}/salir")
async def salir_aula_inmediato(room_id: str, request: Request):
    """Endpoint de salida inmediata (soporta navigator.sendBeacon text/plain y fetch application/json).
    Elimina al estudiante al instante de la sala y transmite ESTUDIANTE_SALIO + presencia_actualizada."""
    rid = str(room_id).strip()
    datos = {}
    try:
        raw = await request.body()
        if raw:
            datos = json.loads(raw.decode("utf-8"))
            if not isinstance(datos, dict):
                datos = {}
    except Exception:
        datos = {}

    est_id = str(datos.get("estudiante_id") or datos.get("user_id") or datos.get("id") or "").strip()
    est_nom = str(datos.get("estudiante_nombre") or datos.get("estudiante") or datos.get("nombre") or "").strip()
    ukey = str(datos.get("user_key") or est_id or est_nom).strip()

    info_rem, _ = sala_manager.remover_participante(
        rid,
        key=ukey,
        estudiante_id=est_id,
        estudiante_nombre=est_nom
    )

    evento_salio, restantes = await notificar_salida_participante(
        rid,
        info_saliente=info_rem,
        estudiante_id=est_id,
        estudiante_nombre=est_nom,
        key_fallback=ukey
    )
    return {
        "ok": True,
        "evento": evento_salio,
        "participantes": restantes
    }


@app.get("/api/aulas/{room_id}/salidas-recientes")
def obtener_salidas_recientes_aula(room_id: str):
    """Devuelve eventos ESTUDIANTE_SALIO recientes (últimos 120s) para respaldo en app móvil."""
    return {
        "room_id": str(room_id).strip(),
        "salidas": sala_manager.obtener_salidas_recientes(str(room_id).strip())
    }


@app.delete("/api/salas/{aula_id}/presencia/{user_key}")
async def salir_sala(aula_id: str, user_key: str):
    """Notifica la salida de un participante de la sala y limpia su perfil al instante."""
    info_rem, _ = sala_manager.remover_participante(aula_id, key=user_key)
    evento_salio, restantes = await notificar_salida_participante(
        aula_id,
        info_saliente=info_rem,
        key_fallback=user_key
    )
    return {"ok": True, "evento": evento_salio, "participantes": restantes}

@app.websocket("/ws/aula/{aula_id}")
async def websocket_aula(websocket: WebSocket, aula_id: str):
    """Canal WebSocket bidireccional en tiempo real para presencia, telemetría y pantalla compartida."""
    await websocket.accept()
    sala_manager.get_or_create_sala(aula_id)
    sala_manager.active_websockets[aula_id].add(websocket)
    
    # Enviar estado actual al recién conectado
    await websocket.send_json({
        "tipo": "estado_inicial",
        "estado": sala_manager.obtener_estado(aula_id)
    })
    
    user_key = None
    user_info_conectado = None
    try:
        while True:
            datos = await websocket.receive_json()
            tipo = datos.get("tipo")
            
            if tipo == "join":
                user_info = datos.get("user", {})
                user_info_conectado = user_info
                user_key = str(user_info.get("id") or user_info.get("correo") or user_info.get("email") or user_info.get("nombre"))
                sala_manager.registrar_presencia(aula_id, user_info)
                estado = sala_manager.obtener_estado(aula_id)
                await sala_manager.broadcast(aula_id, {
                    "tipo": "presencia_actualizada",
                    "room_id": aula_id,
                    "participantes": estado["participantes"]
                })
                
            elif tipo == "ping":
                # Heartbeat keep-alive (cada 5s desde frontend) para renovar ultimo_ping sin alterar telemetría
                user_info = datos.get("user")
                if user_info and not user_key:
                    user_info_conectado = user_info
                    user_key = str(user_info.get("id") or user_info.get("correo") or user_info.get("email") or user_info.get("nombre"))
                sala_manager.tocar_ping(aula_id, user_key, user_info or user_info_conectado)
                await websocket.send_json({"tipo": "pong", "timestamp": time.time()})
                
            elif tipo == "telemetria":
                user_info = datos.get("user", {})
                if user_info:
                    user_info_conectado = user_info
                    if not user_key:
                        user_key = str(user_info.get("id") or user_info.get("correo") or user_info.get("email") or user_info.get("nombre"))
                    sala_manager.registrar_presencia(aula_id, user_info)
                    estado = sala_manager.obtener_estado(aula_id)
                    await sala_manager.broadcast(aula_id, {
                        "tipo": "presencia_actualizada",
                        "room_id": aula_id,
                        "participantes": estado["participantes"]
                    })
                    
            elif tipo == "pantalla":
                pantalla_info = datos.get("pantalla", {})
                pantalla = sala_manager.actualizar_pantalla(aula_id, pantalla_info)
                ev_pantalla = {
                    "tipo": "pantalla_actualizada",
                    "pantalla": pantalla
                }
                await sala_manager.broadcast(aula_id, ev_pantalla)
                salas_destino = set(sala_manager.active_websockets.keys()) | set(sala_manager.salas.keys())
                for other_aid in list(salas_destino):
                    if other_aid != aula_id:
                        sala_manager.actualizar_pantalla(other_aid, pantalla_info)
                        await sala_manager.broadcast(other_aid, ev_pantalla)

            elif tipo == "reaccion":
                emoji = datos.get("emoji")
                usuario_nombre = datos.get("usuario")
                await sala_manager.broadcast(aula_id, {
                    "tipo": "reaccion",
                    "emoji": emoji,
                    "usuario": usuario_nombre
                })

            elif tipo == "mano":
                levantada = datos.get("levantada")
                usuario_nombre = datos.get("usuario")
                await sala_manager.broadcast(aula_id, {
                    "tipo": "mano",
                    "levantada": levantada,
                    "usuario": usuario_nombre
                })

            elif tipo in ["INTERVENCION_DOCENTE", "MICRO_PAUSA_DOCENTE", "INTERVENCION_COMPLETADA"]:
                # Normalizar formato estándar de intervención pedagógica explícita del docente
                if tipo in ["INTERVENCION_DOCENTE", "MICRO_PAUSA_DOCENTE"]:
                    est_nom = str(datos.get("estudiante_nombre") or datos.get("estudiante") or "").strip()
                    est_id = datos.get("estudiante_id")
                    datos = {
                        **datos,
                        "id": datos.get("id") or f"int_{int(time.time() * 1000)}",
                        "tipo": "INTERVENCION_DOCENTE",
                        "room_id": str(datos.get("room_id") or datos.get("aula_id") or aula_id).strip(),
                        "aula_id": str(datos.get("aula_id") or datos.get("room_id") or aula_id).strip(),
                        "estudiante_id": str(est_id) if est_id is not None else "",
                        "estudiante_nombre": est_nom,
                        "estudiante": est_nom,
                        "docente_nombre": str(datos.get("docente_nombre") or datos.get("docente") or "Mg. Ing. Víctor Huamán").strip(),
                        "titulo": str(datos.get("titulo") or "Micro-Pausa Pedagógica del Docente").strip(),
                        "mensaje": str(datos.get("mensaje") or "Tu docente sugiere tomar una breve micro-pausa pedagógica para retomar el enfoque en la sesión.").strip(),
                        "timestamp": int(datos.get("timestamp") or time.time() * 1000)
                    }
                    sala_manager.registrar_intervencion(aula_id, datos)

                # Retransmitir intervención pedagógica explícita del docente en tiempo real a sala y salas vinculadas
                await sala_manager.broadcast(aula_id, datos)
                for other_aid in list(sala_manager.active_websockets.keys()):
                    if other_aid != aula_id:
                        await sala_manager.broadcast(other_aid, datos)
                try:
                    await alerta_manager.broadcast(aula_id, datos)
                    if aula_id != "AULA-101":
                        await alerta_manager.broadcast("AULA-101", datos)
                except Exception as ex_b:
                    print(f"[WS Aula Intervencion Broadcast]: {ex_b}")

                # Si el estudiante completó/vio la intervención, actualizar estado en PostgreSQL
                if tipo == "INTERVENCION_COMPLETADA":
                    db_local = SessionLocal()
                    try:
                        est = str(datos.get("estudiante") or "").strip()
                        if est:
                            inc = (
                                db_local.query(IncidenteAula)
                                .filter(IncidenteAula.aula_id == aula_id, IncidenteAula.estudiante.ilike(f"%{est}%"))
                                .order_by(IncidenteAula.creado_en.desc())
                                .first()
                            )
                            if inc:
                                inc.estado = "atendido con éxito"
                                db_local.commit()
                    except Exception as err_db:
                        print(f"[WS Aula Intervencion DB]: {err_db}")
                    finally:
                        db_local.close()

            elif tipo == "chat_mensaje":
                msg_payload = datos.get("mensaje") or {}
                if not msg_payload:
                    msg_payload = {
                        "id": datos.get("id") or f"msg_{int(time.time()*1000)}",
                        "remitente": datos.get("remitente") or datos.get("usuario") or "Participante",
                        "rol": datos.get("rol") or "estudiante",
                        "correo": datos.get("correo") or "",
                        "texto": datos.get("texto") or "",
                        "hora": datos.get("hora") or time.strftime("%H:%M"),
                        "timestamp": datos.get("timestamp") or time.time()
                    }
                guardado = sala_manager.agregar_mensaje_chat(aula_id, msg_payload)
                evento_chat = {
                    "tipo": "chat_mensaje",
                    "aula_id": aula_id,
                    "mensaje": guardado
                }
                await sala_manager.broadcast(aula_id, evento_chat)
                for other_aid in list(sala_manager.active_websockets.keys()):
                    if other_aid != aula_id:
                        await sala_manager.broadcast(other_aid, evento_chat)
                try:
                    await alerta_manager.broadcast(aula_id, evento_chat)
                except Exception:
                    pass

            elif tipo in ["webrtc_join", "webrtc_offer", "webrtc_answer", "webrtc_ice", "webrtc_leave", "STREAM_AUDIO_PCM"]:
                # Señalización WebRTC P2P (video/audio HD 30 FPS) y relay liviano de voz de respaldo (excluyendo al emisor para evitar eco)
                await sala_manager.broadcast(aula_id, datos, exclude=websocket)
                for other_aid in list(sala_manager.active_websockets.keys()):
                    if other_aid != aula_id:
                        await sala_manager.broadcast(other_aid, datos, exclude=websocket)

            elif tipo in ["STREAM_VIDEO_DOCENTE", "STREAM_VIDEO_ESTUDIANTE", "pantalla_frame"]:
                # Si es un fotograma de pantalla compartida, conservar el último frame en memoria para alumnos tardíos/móviles
                if tipo == "pantalla_frame" and datos.get("frame"):
                    sala_actual = sala_manager.get_or_create_sala(aula_id)
                    p_actual = sala_actual.get("pantalla") or {}
                    nuevo_p = {
                        "isSharing": True,
                        "presentador": datos.get("presentador") or p_actual.get("presentador") or {
                            "id": "docente-titular",
                            "nombre": "Docente Titular",
                            "rol": "docente",
                            "tipo": "real"
                        },
                        "frame": datos.get("frame"),
                        "software": datos.get("software") or p_actual.get("software") or "Pantalla Compartida",
                        "titulo": datos.get("titulo") or p_actual.get("titulo") or "Transmisión en Directo",
                        "updated_at": time.time()
                    }
                    sala_actual["pantalla"] = nuevo_p
                    for other_aid in list(sala_manager.salas.keys()):
                        if other_aid != aula_id:
                            sala_manager.salas[other_aid]["pantalla"] = nuevo_p

                # Retransmitir streams de video y pantalla en tiempo real excluyendo al propio emisor (ahorra 50% de ancho de banda)
                await sala_manager.broadcast(aula_id, datos, exclude=websocket)
                for other_aid in list(sala_manager.active_websockets.keys()):
                    if other_aid != aula_id:
                        await sala_manager.broadcast(other_aid, datos, exclude=websocket)
                # Si es apagado de cámara (paquete liviano), notificar también al canal de alertas docente
                if tipo != "pantalla_frame" and (datos.get("camara_activa") is False or not datos.get("stream_data")):
                    try:
                        await alerta_manager.broadcast(aula_id, datos)
                        if aula_id != "AULA-101":
                            await alerta_manager.broadcast("AULA-101", datos)
                    except Exception:
                        pass

            elif tipo in ["SALIR_SALA", "leave"]:
                rid_salida = str(datos.get("room_id") or aula_id).strip()
                est_id_sal = str(datos.get("estudiante_id") or (user_info_conectado or {}).get("id") or "").strip()
                est_nom_sal = str(datos.get("estudiante_nombre") or (user_info_conectado or {}).get("nombre") or "").strip()
                info_saliente, _ = sala_manager.remover_participante(
                    rid_salida,
                    key=user_key or est_id_sal,
                    estudiante_id=est_id_sal,
                    estudiante_nombre=est_nom_sal
                )
                await notificar_salida_participante(
                    rid_salida,
                    info_saliente=info_saliente or user_info_conectado,
                    estudiante_id=est_id_sal,
                    estudiante_nombre=est_nom_sal,
                    key_fallback=user_key or est_id_sal
                )
                user_key = None

            elif tipo in ["alerta_incidente", "INCIDENTE_CONDUCTA"]:
                # Procesar alerta con cooldown de 60s en PostgreSQL y retransmitir solo si no es duplicada
                db_local = SessionLocal()
                try:
                    await procesar_alerta_incidente(aula_id, datos, db_local)
                except Exception as err_inc:
                    print(f"[WS Aula Alerta Incidente]: {err_inc}")
                finally:
                    db_local.close()

            else:
                # Mantener activo el ping ante tráfico real de la sala y retransmitir
                if user_key:
                    sala_manager.tocar_ping(aula_id, user_key)
                await sala_manager.broadcast(aula_id, datos)

    except WebSocketDisconnect:
        pass
    except Exception:
        pass
    finally:
        sala_manager.active_websockets[aula_id].discard(websocket)
        if user_key:
            est_id_dc = str((user_info_conectado or {}).get("id") or "").strip()
            est_nom_dc = str((user_info_conectado or {}).get("nombre") or "").strip()
            info_saliente, _ = sala_manager.remover_participante(
                aula_id,
                key=user_key,
                estudiante_id=est_id_dc,
                estudiante_nombre=est_nom_dc
            )
            if info_saliente is not None or user_info_conectado is not None:
                await notificar_salida_participante(
                    aula_id,
                    info_saliente=info_saliente or user_info_conectado,
                    estudiante_id=est_id_dc,
                    estudiante_nombre=est_nom_dc,
                    key_fallback=user_key
                )

# --------------------------------------------------------------------------
# GESTOR DE WEBSOCKETS PARA EMISIÓN Y DISTRIBUCIÓN DE ALERTAS (WEB & MÓVIL)
# --------------------------------------------------------------------------
class ConnectionManager:
    """Gestor de clientes WebSocket agrupados por identificador de sala (room_id).
    Permite emitir y distribuir alertas de conducta en tiempo real hacia la app web y móvil."""
    def __init__(self):
        self.active_rooms: dict[str, set[WebSocket]] = {}

    async def connect(self, room_id: str, websocket: WebSocket):
        await websocket.accept()
        rid = str(room_id).strip()
        if rid not in self.active_rooms:
            self.active_rooms[rid] = set()
        self.active_rooms[rid].add(websocket)

    def disconnect(self, room_id: str, websocket: WebSocket):
        rid = str(room_id).strip()
        if rid in self.active_rooms:
            self.active_rooms[rid].discard(websocket)
            if not self.active_rooms[rid]:
                del self.active_rooms[rid]

    async def broadcast(self, room_id: str, message: dict):
        rid = str(room_id).strip()
        if rid not in self.active_rooms:
            return
        dead = []
        for connection in list(self.active_rooms[rid]):
            try:
                await connection.send_json(message)
            except Exception:
                dead.append(connection)
        for connection in dead:
            self.active_rooms[rid].discard(connection)

alerta_manager = ConnectionManager()

ALERTA_COOLDOWN_SEGUNDOS = 60
_alerta_cooldown_mem: dict[tuple[str, str, str], float] = {}


def _utc_aware(dt: Optional[datetime]) -> Optional[datetime]:
    """Normaliza datetimes (naive en SQLite / tz-aware en PostgreSQL) a UTC."""
    if dt is None:
        return None
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt


def _extraer_estudiante_id_metricas(metricas_raw) -> Optional[str]:
    if not metricas_raw:
        return None
    try:
        obj = json.loads(metricas_raw) if isinstance(metricas_raw, str) else metricas_raw
        if isinstance(obj, dict):
            eid = obj.get("estudiante_id")
            if eid is not None and str(eid).strip() != "":
                return str(eid).strip()
    except Exception:
        pass
    return None


async def procesar_alerta_incidente(room_id: str, datos: dict, db: Session) -> dict:
    """Registra la alerta en PostgreSQL (tabla incidentes) respetando un cooldown de 60s
    por (estudiante_id, room_id, tipo_incidente) para evitar duplicados de Fatiga/Distraído."""
    rid = str(room_id or datos.get("room_id") or datos.get("aula_id") or "AULA-101").strip()

    metricas_in = datos.get("metricas")
    metricas_dict = dict(metricas_in) if isinstance(metricas_in, dict) else {}

    est_id_raw = datos.get("estudiante_id")
    if est_id_raw is None:
        est_id_raw = metricas_dict.get("estudiante_id")
    estudiante_id_str = str(est_id_raw).strip() if est_id_raw is not None and str(est_id_raw).strip() != "" else ""

    estudiante = str(datos.get("estudiante") or datos.get("estudiante_nombre") or datos.get("alumno") or "").strip()
    if (not estudiante or estudiante.lower() in ("estudiante", "estudiante aula")) and estudiante_id_str.isdigit():
        try:
            u_est = db.query(Usuario).filter(Usuario.id == int(estudiante_id_str)).first()
            if u_est and u_est.nombre:
                estudiante = u_est.nombre.strip()
        except Exception:
            pass
    if not estudiante:
        estudiante = "Estudiante Aula"

    if not estudiante_id_str and estudiante != "Estudiante Aula":
        try:
            u_by_name = db.query(Usuario).filter(Usuario.nombre.ilike(estudiante)).first()
            if u_by_name:
                estudiante_id_str = str(u_by_name.id)
        except Exception:
            pass

    incidente_desc = str(datos.get("incidente") or datos.get("descripcion") or "Fatiga detectada").strip()

    # Clasificación estricta del tipo de incidente (triste NO equivale a fatiga)
    tipo_inc = str(datos.get("tipo_incidente") or "").strip().lower()
    if not tipo_inc:
        desc_l = (incidente_desc + " " + str(datos.get("tipo", ""))).lower()
        if any(k in desc_l for k in ["fatiga", "sueño", "cansancio", "ojos", "somnolencia", "bostezo"]):
            tipo_inc = "fatiga"
        elif any(k in desc_l for k in ["distra", "mirada", "desatenc"]):
            tipo_inc = "distraccion"
        elif any(k in desc_l for k in ["inasi", "ausen", "falta"]):
            tipo_inc = "inasistencia"
        elif any(k in desc_l for k in ["aban", "retiro", "salio"]):
            tipo_inc = "abandono"
        else:
            tipo_inc = "fatiga"

    # Cooldown de 60 segundos para evitar alertas duplicadas de "Fatiga detectada" o "Distraído"
    # para el mismo estudiante_id y room_id
    if tipo_inc in ("fatiga", "distraccion"):
        ahora_ts = time.time()
        est_norm = estudiante.strip().lower()
        est_key = estudiante_id_str.lower() if estudiante_id_str else est_norm
        mem_key = (rid.lower(), est_key, tipo_inc)

        # Limpieza periódica del caché en memoria
        if len(_alerta_cooldown_mem) > 500:
            expirados = [k for k, ts in _alerta_cooldown_mem.items() if ahora_ts - ts > ALERTA_COOLDOWN_SEGUNDOS * 2]
            for k in expirados:
                _alerta_cooldown_mem.pop(k, None)

        ultimo_ts_mem = _alerta_cooldown_mem.get(mem_key, 0.0)
        en_cooldown_mem = (ahora_ts - ultimo_ts_mem) < ALERTA_COOLDOWN_SEGUNDOS

        # Verificación directa en PostgreSQL en los últimos 60 segundos
        ahora_dt = ahora_utc()
        ventana_inicio = ahora_dt - timedelta(seconds=ALERTA_COOLDOWN_SEGUNDOS)
        recientes = (
            db.query(IncidenteAula)
            .filter(
                IncidenteAula.aula_id == rid,
                IncidenteAula.tipo_incidente == tipo_inc,
                IncidenteAula.creado_en >= ventana_inicio
            )
            .order_by(IncidenteAula.creado_en.desc())
            .limit(25)
            .all()
        )

        duplicada_bd = None
        for inc_prev in recientes:
            creado_prev = _utc_aware(inc_prev.creado_en)
            if creado_prev and (ahora_dt - creado_prev).total_seconds() >= ALERTA_COOLDOWN_SEGUNDOS:
                continue
            prev_eid = _extraer_estudiante_id_metricas(inc_prev.metricas)
            mismo_id = bool(estudiante_id_str and prev_eid and prev_eid.lower() == estudiante_id_str.lower())
            mismo_nombre = (inc_prev.estudiante or "").strip().lower() == est_norm
            if mismo_id or mismo_nombre:
                duplicada_bd = inc_prev
                break

        if duplicada_bd is not None or en_cooldown_mem:
            if duplicada_bd is not None:
                _alerta_cooldown_mem[mem_key] = ahora_ts
                base_dict = duplicada_bd.to_dict()
            else:
                base_dict = {
                    "tipo": "INCIDENTE_CONDUCTA",
                    "aula_id": rid,
                    "room_id": rid,
                    "estudiante_id": estudiante_id_str or None,
                    "estudiante": estudiante,
                    "tipo_incidente": tipo_inc,
                    "incidente": incidente_desc
                }
            base_dict["room_id"] = rid
            if estudiante_id_str:
                base_dict["estudiante_id"] = estudiante_id_str
            base_dict["duplicada"] = True
            base_dict["cooldown_activo"] = True
            base_dict["cooldown_segundos"] = ALERTA_COOLDOWN_SEGUNDOS
            return base_dict

        # Registrar marca de tiempo en memoria antes del commit para evitar carreras WS+REST
        _alerta_cooldown_mem[mem_key] = ahora_ts

    severidad = str(datos.get("severidad", "ALTA")).upper()
    hora = str(datos.get("hora") or datetime.now().strftime("%H:%M:%S"))
    estado = str(datos.get("estado", "pendiente"))

    if estudiante_id_str:
        metricas_dict["estudiante_id"] = estudiante_id_str
    metricas_str = (
        json.dumps(metricas_dict)
        if metricas_dict
        else (str(metricas_in) if metricas_in else None)
    )

    # a) Persistencia en PostgreSQL
    nuevo_incidente = IncidenteAula(
        aula_id=rid,
        estudiante=estudiante,
        tipo_incidente=tipo_inc,
        incidente=incidente_desc,
        severidad=severidad,
        hora_registro=hora,
        estado=estado,
        metricas=metricas_str
    )
    db.add(nuevo_incidente)
    db.commit()
    db.refresh(nuevo_incidente)

    # Payload estandarizado de evento
    payload = nuevo_incidente.to_dict()
    payload["room_id"] = rid
    if estudiante_id_str:
        payload["estudiante_id"] = estudiante_id_str

    # b) Retransmitir mediante broadcast inmediato a los clientes de la sala (app web + app móvil)
    await alerta_manager.broadcast(rid, payload)

    # También retransmitir al canal general de la sala si está activo
    await sala_manager.broadcast(rid, {
        "tipo": "alerta_incidente",
        "alerta": payload
    })

    return payload


@app.websocket("/ws/alertas/{room_id}")
async def websocket_alertas(websocket: WebSocket, room_id: str):
    """Endpoint WebSocket para suscripción, emisión y recepción de alertas en tiempo real por sala (room_id)."""
    rid = str(room_id).strip()
    await alerta_manager.connect(rid, websocket)

    # Handshake: Enviar confirmación y alertas activas no atendidas de PostgreSQL
    db = SessionLocal()
    try:
        alertas_previas = (
            db.query(IncidenteAula)
            .filter(IncidenteAula.aula_id == rid, IncidenteAula.estado.in_(["pendiente", "no atendido"]))
            .order_by(IncidenteAula.creado_en.desc())
            .limit(25)
            .all()
        )
        await websocket.send_json({
            "tipo": "CONEXION_ESTABLECIDA",
            "room_id": rid,
            "mensaje": f"Canal de alertas en vivo conectado para {rid}",
            "alertas_activas": [a.to_dict() for a in alertas_previas]
        })
    except Exception as e:
        print(f"[WS Alertas Handshake]: {e}")
    finally:
        db.close()

    try:
        while True:
            datos = await websocket.receive_json()
            if not isinstance(datos, dict):
                continue
            
            tipo_msg = datos.get("tipo")
            if tipo_msg == "ping":
                await websocket.send_json({"tipo": "pong", "timestamp": time.time()})
                continue
            elif tipo_msg in ["INTERVENCION_DOCENTE", "MICRO_PAUSA_DOCENTE"]:
                est_nom = str(datos.get("estudiante_nombre") or datos.get("estudiante") or "").strip()
                est_id = datos.get("estudiante_id")
                evento_ws = {
                    **datos,
                    "id": datos.get("id") or f"int_{int(time.time() * 1000)}",
                    "tipo": "INTERVENCION_DOCENTE",
                    "room_id": str(datos.get("room_id") or datos.get("aula_id") or rid).strip(),
                    "aula_id": str(datos.get("aula_id") or datos.get("room_id") or rid).strip(),
                    "estudiante_id": str(est_id) if est_id is not None else "",
                    "estudiante_nombre": est_nom,
                    "estudiante": est_nom,
                    "docente_nombre": str(datos.get("docente_nombre") or datos.get("docente") or "Mg. Ing. Víctor Huamán").strip(),
                    "titulo": str(datos.get("titulo") or "Micro-Pausa Pedagógica del Docente").strip(),
                    "mensaje": str(datos.get("mensaje") or "Tu docente sugiere tomar una breve micro-pausa pedagógica para retomar el enfoque en la sesión.").strip(),
                    "timestamp": int(datos.get("timestamp") or time.time() * 1000)
                }
                sala_manager.registrar_intervencion(rid, evento_ws)
                await alerta_manager.broadcast(rid, evento_ws)
                await sala_manager.broadcast(rid, evento_ws)
                for other_aid in list(sala_manager.active_websockets.keys()):
                    if other_aid != rid:
                        await sala_manager.broadcast(other_aid, evento_ws)
            elif tipo_msg == "INTERVENCION_COMPLETADA":
                db_conn = SessionLocal()
                try:
                    est = str(datos.get("estudiante") or "").strip()
                    if est:
                        inc = (
                            db_conn.query(IncidenteAula)
                            .filter(IncidenteAula.aula_id == rid, IncidenteAula.estudiante.ilike(f"%{est}%"))
                            .order_by(IncidenteAula.creado_en.desc())
                            .first()
                        )
                        if inc:
                            inc.estado = "atendido con éxito"
                            db_conn.commit()
                finally:
                    db_conn.close()
                await alerta_manager.broadcast(rid, datos)
                await sala_manager.broadcast(rid, datos)
            else:
                # Procesar, persistir y hacer broadcast de incidentes de conducta
                db_conn = SessionLocal()
                try:
                    await procesar_alerta_incidente(rid, datos, db_conn)
                finally:
                    db_conn.close()

    except WebSocketDisconnect:
        alerta_manager.disconnect(rid, websocket)
    except Exception:
        alerta_manager.disconnect(rid, websocket)


@app.get("/api/aulas/{room_id}/alertas")
def listar_alertas_aula(room_id: str, db: Session = Depends(get_db)):
    """Endpoint REST de respaldo: consulta las alertas activas no revisadas directo de PostgreSQL."""
    rid = str(room_id).strip()
    incidentes = (
        db.query(IncidenteAula)
        .filter(IncidenteAula.aula_id == rid, IncidenteAula.estado.in_(["pendiente", "no atendido"]))
        .order_by(IncidenteAula.creado_en.desc())
        .limit(50)
        .all()
    )
    return [inc.to_dict() for inc in incidentes]


@app.post("/api/aulas/{room_id}/alertas")
async def emitir_alerta_rest(room_id: str, payload: dict, db: Session = Depends(get_db)):
    """Endpoint REST para emitir una alerta, guardarla en PostgreSQL (con cooldown de 60s) y retransmitirla vía WebSockets."""
    rid = str(room_id).strip()
    alerta_dict = await procesar_alerta_incidente(rid, payload, db)
    if alerta_dict.get("cooldown_activo"):
        return {"status": "cooldown", "duplicada": True, "alerta": alerta_dict}
    return {"status": "ok", "duplicada": False, "alerta": alerta_dict}


async def _emitir_intervencion_docente_comun(room_id: str, payload: dict, db: Session):
    """Normaliza y retransmite en tiempo real una intervención explícita del docente (web o app móvil)."""
    rid = str(room_id).strip()
    subtipo = str(payload.get("tipo") or payload.get("subtipo") or "micro_pausa").strip()
    if subtipo.upper() in ("INTERVENCION_DOCENTE", "MICRO_PAUSA_DOCENTE"):
        subtipo = "micro_pausa"

    estudiante_nombre = str(payload.get("estudiante_nombre") or payload.get("estudiante") or "").strip()
    estudiante_id = payload.get("estudiante_id")
    if not estudiante_nombre and estudiante_id is not None and str(estudiante_id).lower() != "todos":
        try:
            u = db.query(Usuario).filter(Usuario.id == int(estudiante_id)).first()
            if u:
                estudiante_nombre = u.nombre
        except Exception:
            pass

    docente_nombre = str(payload.get("docente_nombre") or payload.get("docente") or "Mg. Ing. Víctor Huamán").strip()
    mensaje = str(
        payload.get("mensaje")
        or "Tu docente sugiere tomar una breve micro-pausa pedagógica para retomar el enfoque en la sesión."
    ).strip()
    titulo = str(payload.get("titulo") or "Micro-Pausa Pedagógica del Docente").strip()
    sugerencia = str(
        payload.get("sugerencia")
        or "Puedes consultar una duda rápida al Asesor IA o confirmar para volver a enfocarte."
    ).strip()

    now_ms = int(time.time() * 1000)
    evento = {
        **payload,
        "id": payload.get("id") or f"int_{now_ms}",
        "tipo": "INTERVENCION_DOCENTE",
        "subtipo": subtipo,
        "motivo": payload.get("motivo") or subtipo,
        "room_id": rid,
        "aula_id": rid,
        "estudiante_id": str(estudiante_id) if estudiante_id is not None else "",
        "estudiante_nombre": estudiante_nombre,
        "estudiante": estudiante_nombre,
        "docente_nombre": docente_nombre,
        "titulo": titulo,
        "mensaje": mensaje,
        "sugerencia": sugerencia,
        "origen": "docente",
        "timestamp": now_ms
    }

    sala_manager.registrar_intervencion(rid, evento)
    await alerta_manager.broadcast(rid, evento)
    await sala_manager.broadcast(rid, evento)
    for other_aid in list(sala_manager.active_websockets.keys()):
        if other_aid != rid:
            await sala_manager.broadcast(other_aid, evento)
    if rid != "AULA-101":
        await alerta_manager.broadcast("AULA-101", evento)
    return evento


@app.get("/api/aulas/{room_id}/intervenciones-pendientes")
def obtener_intervenciones_pendientes_aula(room_id: str):
    """Respaldo HTTP de polling para estudiantes web si el WebSocket se reconectó."""
    rid = str(room_id).strip()
    return {"ok": True, "room_id": rid, "intervenciones": sala_manager.obtener_intervenciones_recientes(rid)}


@app.post("/api/aulas/{room_id}/intervenir")
async def intervenir_aula_docente(room_id: str, payload: dict, db: Session = Depends(get_db)):
    """Endpoint explícito desde la app móvil/web del docente para enviar una Micro-Pausa o intervención en vivo."""
    evento = await _emitir_intervencion_docente_comun(room_id, payload, db)
    return {"status": "ok", "ok": True, "intervencion": evento}


@app.post("/api/aulas/{room_id}/intervencion")
async def emitir_intervencion_rest(room_id: str, payload: dict, db: Session = Depends(get_db)):
    """Emite una intervención pedagógica con IA hacia la sala y notifica por WebSockets."""
    evento = await _emitir_intervencion_docente_comun(room_id, payload, db)
    return {"status": "ok", "ok": True, "intervencion": evento}


@app.post("/api/aulas/{room_id}/intervencion-completada")
async def completar_intervencion_rest(room_id: str, payload: dict, db: Session = Depends(get_db)):
    """Registra la respuesta/cierre de intervención en PostgreSQL y notifica en vivo a docentes."""
    rid = str(room_id).strip()
    est = str(payload.get("estudiante") or "").strip()
    if est:
        inc = (
            db.query(IncidenteAula)
            .filter(IncidenteAula.aula_id == rid, IncidenteAula.estudiante.ilike(f"%{est}%"))
            .order_by(IncidenteAula.creado_en.desc())
            .first()
        )
        if inc:
            inc.estado = "atendido con éxito"
            db.commit()
            payload["alerta_id"] = inc.id

    payload["tipo"] = "INTERVENCION_COMPLETADA"
    payload["aula_id"] = rid
    payload["estado"] = "atendido con éxito"
    await alerta_manager.broadcast(rid, payload)
    await sala_manager.broadcast(rid, payload)
    return {"status": "ok", "resultado": payload}


@app.patch("/api/aulas/{room_id}/alertas/{alerta_id}/estado")
def actualizar_estado_alerta(room_id: str, alerta_id: int, payload: dict, db: Session = Depends(get_db)):
    """Actualiza el estado de una alerta ('atendido', 'revisado') en PostgreSQL."""
    rid = str(room_id).strip()
    nuevo_estado = payload.get("estado", "atendido")
    incidente = db.query(IncidenteAula).filter(IncidenteAula.id == alerta_id, IncidenteAula.aula_id == rid).first()
    if not incidente:
        raise HTTPException(status_code=404, detail="Alerta no encontrada")
    incidente.estado = nuevo_estado
    db.commit()
    return {"status": "ok", "id": alerta_id, "estado": nuevo_estado}

@app.get("/api/estudiantes/conectados")
def listar_estudiantes_conectados(db: Session = Depends(get_db)):
    """Retorna los estudiantes activos en salas o registrados en PostgreSQL con su telemetría real."""
    estudiantes_activos_salas = {}
    for aula_id, s in sala_manager.salas.items():
        sala_manager.limpiar_inactivos(aula_id)
        for k, p in s.get("participantes", {}).items():
            if p.get("rol") == "estudiante":
                key = str(p.get("id") or p.get("correo") or p.get("nombre"))
                estudiantes_activos_salas[key] = p

    estudiantes = db.query(Usuario).filter(Usuario.rol == "estudiante").all()
    resultado = []
    
    # 1. Estudiantes activos en salas primero
    for key, p in estudiantes_activos_salas.items():
        resultado.append({
            "id": f"est-{p.get('id') or 99}",
            "db_id": p.get("id"),
            "nombre": p.get("nombre"),
            "correo": p.get("correo") or p.get("email"),
            "aulaId": p.get("aulaId", "aula-1"),
            "atencion": int(p.get("atencion", 95)),
            "emocion": str(p.get("emocion", "Atento")),
            "confianza": int(p.get("confianza", 95)),
            "alertas": int(p.get("alertas", 0)),
            "tiempoConexion": p.get("tiempoConexion", "1m"),
            "softwareActivo": p.get("softwareActivo", "Autodesk Revit 2026")
        })

    # 2. Otros estudiantes de la BD que no estén ya en la lista
    correos_o_nombres_listados = {r["correo"] for r in resultado} | {r["nombre"] for r in resultado}
    for est in estudiantes:
        if est.email in correos_o_nombres_listados or est.nombre in correos_o_nombres_listados:
            continue
            
        ultima_metrica = (
            db.query(MetricaAtencion)
            .filter(MetricaAtencion.estudiante_id == est.id)
            .order_by(MetricaAtencion.timestamp.desc())
            .first()
        )
        atencion_val = int(ultima_metrica.atencion_pct) if ultima_metrica else 95
        emocion_val = ultima_metrica.emocion.capitalize() if ultima_metrica else "Atento"
        
        resultado.append({
            "id": f"est-{est.id}",
            "db_id": est.id,
            "nombre": est.nombre,
            "correo": est.email,
            "aulaId": "aula-1",
            "atencion": atencion_val,
            "emocion": emocion_val,
            "confianza": 95,
            "alertas": 0,
            "tiempoConexion": "1m",
            "softwareActivo": "Autodesk Revit 2026"
        })
    return resultado

@app.get("/api/estudiantes/matriz")
def listar_matriz_alumnos(db: Session = Depends(get_db)):
    """Padrón general histórico y académico de estudiantes matriculados en PostgreSQL."""
    from collections import Counter
    estudiantes = db.query(Usuario).filter(Usuario.rol == "estudiante").order_by(Usuario.id.asc()).all()
    resultado = []
    
    for est in estudiantes:
        # Consultar métricas históricas de atención en PostgreSQL
        metricas = db.query(MetricaAtencion).filter(MetricaAtencion.estudiante_id == est.id).all()
        
        if metricas:
            promedio_atencion = round(sum(m.atencion_pct for m in metricas) / len(metricas), 1)
            sesiones_distintas = len(set(m.clase_id for m in metricas))
            total_muestras = len(metricas)
            ultima = max(metricas, key=lambda m: m.timestamp if m.timestamp else datetime.min)
            ultima_fecha = ultima.timestamp.strftime("%d/%m/%Y") if ultima.timestamp else "Hoy"
            estados = [m.emocion.lower() for m in metricas if m.emocion]
            estado_predominante = Counter(estados).most_common(1)[0][0].capitalize() if estados else "Atento"
        else:
            promedio_atencion = 92.0
            sesiones_distintas = 1
            total_muestras = 0
            ultima_fecha = "2026-I"
            estado_predominante = "Atento"
            
        resultado.append({
            "id": est.id,
            "codigo": f"ING-{est.id:04d}",
            "nombre": est.nombre,
            "correo": est.email,
            "estado_matricula": "Regular" if getattr(est, "activo", True) else "Inactivo",
            "especialidad": getattr(est, "especialidad", "Ingeniería Civil") or "Ingeniería Civil",
            "promedio_atencion": promedio_atencion,
            "sesiones_asistidas": max(sesiones_distintas, 1),
            "total_muestras_ia": total_muestras,
            "estado_predominante": estado_predominante,
            "ultima_actividad": ultima_fecha,
            "fecha_registro": est.created_at.strftime("%d/%m/%Y") if getattr(est, "created_at", None) else "2026-I"
        })
        
    return resultado

def _resolver_usuario_consulta(db: Session, user_id: Optional[int], usuario_raw: Optional[str]) -> tuple[Optional[int], str]:
    """Resuelve usuario_id y correo normalizado en PostgreSQL de forma defensiva."""
    email_norm = ""
    if usuario_raw:
        email_norm = str(usuario_raw).strip().lower()
    uid = user_id

    try:
        user_obj = None
        if uid:
            user_obj = db.query(Usuario).filter(Usuario.id == uid).first()
        if not user_obj and email_norm:
            if "@" in email_norm:
                user_obj = db.query(Usuario).filter(Usuario.email == email_norm).first()
            else:
                user_obj = db.query(Usuario).filter(Usuario.nombre.ilike(f"%{email_norm}%")).first()
        if user_obj:
            return user_obj.id, user_obj.email.lower()
    except Exception as err_u:
        print(f"[Asesor IA User Lookup]: {err_u}")

    return uid, email_norm or "participante@ingeeduca.pe"


def _normalizar_room_id(room_id: Optional[str]) -> str:
    rid = (room_id or "general").strip()
    return rid if rid else "general"


def _cargar_memoria_conversacional(
    db: Session,
    user_id: Optional[int],
    usuario_email: str,
    room_id: str,
    max_mensajes: int = 6
) -> tuple[List[dict], str]:
    """
    Recupera de PostgreSQL los últimos mensajes de la sesión del usuario en esta sala
    (hasta `max_mensajes` mensajes = últimos 3 intercambios completos, o más si se requiere)
    y los transforma a formato multi-turno oficial de Gemini.
    """
    filtros_usuario = []
    if user_id:
        filtros_usuario.append(ConsultaChat.usuario_id == user_id)
    if usuario_email:
        filtros_usuario.append(ConsultaChat.usuario_email == usuario_email)
    if not filtros_usuario:
        return [], ""

    max_turnos = max(1, max_mensajes // 2)
    try:
        registros = (
            db.query(ConsultaChat)
            .filter(or_(*filtros_usuario))
            .filter(or_(ConsultaChat.room_id == room_id, ConsultaChat.room_id.is_(None)))
            .order_by(ConsultaChat.creado_en.desc())
            .limit(max_turnos)
            .all()
        )
    except Exception as err_mem:
        print(f"[Asesor IA Memoria DB]: {err_mem}")
        return [], ""

    registros.reverse()
    contents: List[dict] = []
    resumen_partes: List[str] = []

    for r in registros:
        msg_u = (r.mensaje or "").strip()
        msg_m = (r.respuesta or "").strip()
        if msg_u:
            contents.append({"role": "user", "parts": [{"text": msg_u}]})
            resumen_partes.append(msg_u)
        if msg_m:
            # Recortar respuestas previas largas para mantener latencia ultrabaja
            contents.append({"role": "model", "parts": [{"text": msg_m[:1200]}]})
            resumen_partes.append(msg_m[:350])

    return contents[-max_mensajes:], " ".join(resumen_partes)


def _contar_consultas_usuario(db: Session, user_id: Optional[int], usuario_email: str) -> int:
    filtros = []
    if user_id:
        filtros.append(ConsultaChat.usuario_id == user_id)
    if usuario_email:
        filtros.append(ConsultaChat.usuario_email == usuario_email)
    if not filtros:
        return 0
    try:
        return int(db.query(ConsultaChat).filter(or_(*filtros)).count())
    except Exception:
        return 0


def _guardar_consulta_chat(
    db: Session,
    user_id: Optional[int],
    usuario_email: str,
    room_id: str,
    rol: str,
    tema: str,
    software: str,
    mensaje: str,
    respuesta: str,
    sentimiento: str,
    nivel_duda: str,
    origen: str,
    tiempo_ms: int
) -> int:
    """Persiste la consulta y respuesta en PostgreSQL y devuelve el total acumulado del usuario."""
    try:
        nuevo = ConsultaChat(
            usuario_id=user_id,
            usuario_email=usuario_email,
            room_id=room_id,
            rol=(rol or "estudiante").strip().lower(),
            tema=(tema or "")[:250],
            software=(software or "General")[:100],
            mensaje=mensaje,
            respuesta=respuesta,
            sentimiento=sentimiento,
            nivel_duda=nivel_duda,
            origen=origen,
            tiempo_ms=tiempo_ms,
            creado_en=ahora_utc()
        )
        db.add(nuevo)
        db.commit()
    except Exception as err_save:
        db.rollback()
        print(f"[Asesor IA Persistencia DB]: {err_save}")

    return _contar_consultas_usuario(db, user_id, usuario_email)


@app.get("/api/agente/sugerencias")
def sugerencias_preguntas(
    room_id: Optional[str] = None,
    software: Optional[str] = None,
    rol: str = "estudiante"
):
    """Retorna sugerencias contextuales por sala, software y rol (Estudiante o Docente)."""
    mapa = obtener_sugerencias_contextuales(room_id=room_id, software=software, rol=rol)
    especialidad = detectar_especialidad("", software_hint=software, room_id=room_id)
    if (rol or "").strip().lower() == "docente":
        clave_default = "Asistente de Cátedra"
    else:
        clave_default = especialidad if especialidad in mapa else "Autodesk Revit 2026"
    return {
        "especialidad_activa": clave_default,
        "sugerencias": mapa,
        "lista": [{"texto": s, "categoria": clave_default} for s in mapa.get(clave_default, [])]
    }


@app.get("/api/agente/historial")
def obtener_historial_agente(
    user_id: Optional[int] = None,
    usuario: Optional[str] = None,
    room_id: str = "general",
    limit: int = 12,
    db: Session = Depends(get_db)
):
    """Recupera el historial persistido en PostgreSQL para una sala y usuario específicos."""
    uid, email_norm = _resolver_usuario_consulta(db, user_id, usuario)
    rid = _normalizar_room_id(room_id)
    filtros = []
    if uid:
        filtros.append(ConsultaChat.usuario_id == uid)
    if email_norm and email_norm != "participante@ingeeduca.pe":
        filtros.append(ConsultaChat.usuario_email == email_norm)

    if not filtros:
        return {"room_id": rid, "total_consultas": 0, "mensajes": []}

    registros = (
        db.query(ConsultaChat)
        .filter(or_(*filtros))
        .filter(ConsultaChat.room_id == rid)
        .order_by(ConsultaChat.creado_en.desc())
        .limit(max(1, min(limit, 30)))
        .all()
    )
    registros.reverse()

    mensajes_out = []
    for r in registros:
        hora = r.creado_en.strftime("%H:%M") if r.creado_en else "Ahora"
        mensajes_out.append({
            "id": f"hist-u-{r.id}",
            "autor": "usuario",
            "texto": r.mensaje,
            "timestamp": hora,
            "software": r.software or "Autodesk Revit 2026"
        })
        mensajes_out.append({
            "id": f"hist-b-{r.id}",
            "autor": "bot",
            "texto": r.respuesta,
            "timestamp": hora,
            "software": r.software or "Autodesk Revit 2026",
            "origen": r.origen or "gemini"
        })

    total = _contar_consultas_usuario(db, uid, email_norm)
    return {
        "room_id": rid,
        "total_consultas": total,
        "mensajes": mensajes_out
    }


@app.get("/api/agente/estadisticas")
def obtener_estadisticas_agente(
    user_id: Optional[int] = None,
    usuario: Optional[str] = None,
    db: Session = Depends(get_db)
):
    """Devuelve contadores reales de Consultas al tutor / Dudas resueltas IA desde PostgreSQL."""
    uid, email_norm = _resolver_usuario_consulta(db, user_id, usuario)
    filtros = []
    if uid:
        filtros.append(ConsultaChat.usuario_id == uid)
    if email_norm and email_norm != "participante@ingeeduca.pe":
        filtros.append(ConsultaChat.usuario_email == email_norm)

    if not filtros:
        return {"total_consultas": 0, "consultas_hoy": 0, "ultima_consulta": None}

    q = db.query(ConsultaChat).filter(or_(*filtros))
    total = int(q.count())
    hoy_inicio = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    consultas_hoy = int(q.filter(ConsultaChat.creado_en >= hoy_inicio).count())
    ultima = q.order_by(ConsultaChat.creado_en.desc()).first()

    return {
        "total_consultas": total,
        "consultas_hoy": consultas_hoy,
        "ultima_consulta": ultima.creado_en.isoformat() if ultima and ultima.creado_en else None
    }


@app.post("/api/agente/chat", response_model=ChatResponse)
async def chat_con_gemini(request: ChatRequest, db: Session = Depends(get_db)):
    t_inicio = time.perf_counter()
    texto = request.mensaje.strip()
    if not texto:
        raise HTTPException(status_code=400, detail="El mensaje no puede estar vacío")

    uid, email_norm = _resolver_usuario_consulta(db, request.user_id, request.usuario)
    rid = _normalizar_room_id(request.room_id)
    rol_norm = (request.rol or "estudiante").strip().lower()

    # 1. Cargar memoria conversacional (últimos 6 mensajes en PostgreSQL para esta sala)
    historial_contents, historial_texto = _cargar_memoria_conversacional(db, uid, email_norm, rid, max_mensajes=6)

    # 2. Detección de especialidad + Retrieval RAG normativo peruano
    software_detectado = detectar_especialidad(texto, software_hint=request.software, room_id=rid)
    docs_rag = recuperar_contexto_rag(
        consulta=texto,
        software=software_detectado,
        room_id=rid,
        historial_texto=historial_texto,
        top_k=3
    )
    normas_citadas = [d["norma"] for d in docs_rag]
    system_prompt = construir_system_prompt(
        rol=rol_norm,
        software=software_detectado,
        tema_actual=request.tema_actual,
        room_id=rid,
        docs_rag=docs_rag
    )

    t_lower = texto.lower()
    palabras_duda = ["error", "falla", "no puedo", "no entiendo", "se traba", "no me sale", "ayuda", "duda"]
    if any(p in t_lower for p in palabras_duda):
        sentimiento = "Acompañamiento Técnico"
        nivel = "Refuerzo práctico"
    else:
        sentimiento = "Consulta de Especialidad"
        nivel = "Formativa"

    texto_generado = ""
    origen = "rag_local"

    contents_gemini = list(historial_contents) + [
        {
            "role": "user",
            "parts": [
                {
                    "text": (
                        f"[Sala: {rid} | Software activo: {software_detectado} | Tema: {request.tema_actual}]\n"
                        f"{texto}"
                    )
                }
            ]
        }
    ]

    # 3. Invocar Gemini API con failover entre modelos vigentes y manejo limpio de timeouts/cuotas
    api_key = os.getenv("GEMINI_API_KEY", GEMINI_API_KEY).strip()
    if api_key:
        payload = {
            "systemInstruction": {"parts": [{"text": system_prompt}]},
            "contents": contents_gemini,
            "generationConfig": {"temperature": 0.28, "maxOutputTokens": 1100}
        }
        async with httpx.AsyncClient(timeout=14.0) as client:
            for modelo_cand in GEMINI_CANDIDATE_MODELS:
                try:
                    url = f"https://generativelanguage.googleapis.com/v1beta/models/{modelo_cand}:generateContent?key={api_key}"
                    res = await client.post(url, json=payload)
                    if res.status_code == 200:
                        data = res.json()
                        cands = data.get("candidates", [])
                        if cands and "content" in cands[0] and "parts" in cands[0]["content"]:
                            partes_txt = [p.get("text", "") for p in cands[0]["content"]["parts"] if p.get("text")]
                            texto_generado = "".join(partes_txt).strip()
                            if texto_generado:
                                origen = "gemini"
                                break
                    elif res.status_code == 429:
                        print(f"[Asesor Gemini]: Cuota temporal en {modelo_cand} (429), intentando fallback...")
                        continue
                    elif res.status_code in (400, 404):
                        continue
                    else:
                        print(f"[Asesor Gemini]: Status {res.status_code} en {modelo_cand}")
                except Exception as e:
                    print(f"[Asesor Gemini]: Timeout/error en {modelo_cand}: {e}")

    if not texto_generado:
        texto_generado = generar_fallback_rag(texto, rol_norm, software_detectado, docs_rag)
        origen = "rag_local"

    tiempo_ms = int((time.perf_counter() - t_inicio) * 1000)
    total_consultas = _guardar_consulta_chat(
        db=db,
        user_id=uid,
        usuario_email=email_norm,
        room_id=rid,
        rol=rol_norm,
        tema=request.tema_actual,
        software=software_detectado,
        mensaje=texto,
        respuesta=texto_generado,
        sentimiento=sentimiento,
        nivel_duda=nivel,
        origen=origen,
        tiempo_ms=tiempo_ms
    )

    return ChatResponse(
        respuesta=texto_generado,
        sentimiento=sentimiento,
        nivel_duda=nivel,
        software_detectado=software_detectado,
        normas_citadas=normas_citadas,
        total_consultas=total_consultas,
        origen=origen,
        tiempo_ms=tiempo_ms
    )


@app.post("/api/agente/chat/stream")
async def chat_con_gemini_stream(request: ChatRequest):
    """Endpoint SSE en tiempo real con RAG normativo peruano + memoria PostgreSQL (últimos 6 mensajes)."""
    t_inicio = time.perf_counter()
    texto = request.mensaje.strip()
    if not texto:
        raise HTTPException(status_code=400, detail="El mensaje no puede estar vacío")

    rid = _normalizar_room_id(request.room_id)
    rol_norm = (request.rol or "estudiante").strip().lower()

    # Resolver usuario y recuperar memoria antes de abrir el generador SSE
    db_init = SessionLocal()
    try:
        uid, email_norm = _resolver_usuario_consulta(db_init, request.user_id, request.usuario)
        historial_contents, historial_texto = _cargar_memoria_conversacional(db_init, uid, email_norm, rid, max_mensajes=6)
    finally:
        db_init.close()

    software_detectado = detectar_especialidad(texto, software_hint=request.software, room_id=rid)
    docs_rag = recuperar_contexto_rag(
        consulta=texto,
        software=software_detectado,
        room_id=rid,
        historial_texto=historial_texto,
        top_k=3
    )
    normas_citadas = [d["norma"] for d in docs_rag]
    system_prompt = construir_system_prompt(
        rol=rol_norm,
        software=software_detectado,
        tema_actual=request.tema_actual,
        room_id=rid,
        docs_rag=docs_rag
    )

    t_lower = texto.lower()
    palabras_duda = ["error", "falla", "no puedo", "no entiendo", "se traba", "no me sale", "ayuda", "duda"]
    sentimiento = "Acompañamiento Técnico" if any(p in t_lower for p in palabras_duda) else "Consulta de Especialidad"
    nivel = "Refuerzo práctico" if sentimiento == "Acompañamiento Técnico" else "Formativa"

    contents_gemini = list(historial_contents) + [
        {
            "role": "user",
            "parts": [
                {
                    "text": (
                        f"[Sala: {rid} | Software activo: {software_detectado} | Tema: {request.tema_actual}]\n"
                        f"{texto}"
                    )
                }
            ]
        }
    ]

    async def event_generator():
        yield f"data: {json.dumps({'tipo': 'inicio', 'estado': 'Analizando normativa RNE...', 'software': software_detectado, 'normas': normas_citadas})}\n\n"

        texto_acumulado = ""
        transmision_exitosa = False
        origen = "rag_local"

        api_key = os.getenv("GEMINI_API_KEY", GEMINI_API_KEY).strip()
        if api_key:
            payload = {
                "systemInstruction": {"parts": [{"text": system_prompt}]},
                "contents": contents_gemini,
                "generationConfig": {"temperature": 0.28, "maxOutputTokens": 1100}
            }

            async with httpx.AsyncClient(timeout=18.0) as client:
                for modelo_cand in GEMINI_CANDIDATE_MODELS:
                    try:
                        url = f"https://generativelanguage.googleapis.com/v1beta/models/{modelo_cand}:streamGenerateContent?alt=sse&key={api_key}"
                        async with client.stream("POST", url, json=payload) as resp:
                            if resp.status_code == 200:
                                async for raw_line in resp.aiter_lines():
                                    line = raw_line.strip()
                                    if line.startswith("data:"):
                                        line_data = line[5:].strip()
                                        if not line_data:
                                            continue
                                        try:
                                            chunk_json = json.loads(line_data)
                                            cands = chunk_json.get("candidates", [])
                                            if cands and "content" in cands[0]:
                                                parts = cands[0]["content"].get("parts", [])
                                                for part in parts:
                                                    part_text = part.get("text", "")
                                                    if part_text:
                                                        texto_acumulado += part_text
                                                        transmision_exitosa = True
                                                        origen = "gemini"
                                                        yield f"data: {json.dumps({'chunk': part_text, 'done': False})}\n\n"
                                        except Exception:
                                            pass
                                if transmision_exitosa:
                                    break
                            elif resp.status_code in (400, 404, 429):
                                print(f"[Streaming Gemini]: {modelo_cand} devolvió {resp.status_code}, probando respaldo...")
                                continue
                    except Exception as e:
                        print(f"[Streaming Gemini]: Fallback desde {modelo_cand} ({e})")

        # Respaldo RAG normativo fluido si Gemini no estuvo disponible o excedió cuota
        if not transmision_exitosa:
            respuesta_fallback = generar_fallback_rag(texto, rol_norm, software_detectado, docs_rag)
            texto_acumulado = respuesta_fallback
            origen = "rag_local"
            palabras = respuesta_fallback.split(" ")
            for i in range(0, len(palabras), 4):
                grupo = " ".join(palabras[i:i+4]) + (" " if i+4 < len(palabras) else "")
                yield f"data: {json.dumps({'chunk': grupo, 'done': False})}\n\n"
                await asyncio.sleep(0.015)

        # Persistir conversación en PostgreSQL y devolver contador real actualizado
        tiempo_ms = int((time.perf_counter() - t_inicio) * 1000)
        db_save = SessionLocal()
        try:
            total_consultas = _guardar_consulta_chat(
                db=db_save,
                user_id=uid,
                usuario_email=email_norm,
                room_id=rid,
                rol=rol_norm,
                tema=request.tema_actual,
                software=software_detectado,
                mensaje=texto,
                respuesta=texto_acumulado.strip(),
                sentimiento=sentimiento,
                nivel_duda=nivel,
                origen=origen,
                tiempo_ms=tiempo_ms
            )
        finally:
            db_save.close()

        yield f"data: {json.dumps({'chunk': '', 'done': True, 'software': software_detectado, 'normas': normas_citadas, 'origen': origen, 'total_consultas': total_consultas, 'tiempo_ms': tiempo_ms})}\n\n"

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no"
        }
    )


@app.post("/api/agente/intervencion-ia")
async def generar_intervencion_pedagogica_ia(req: IntervencionIARequest, db: Session = Depends(get_db)):
    """
    Modo Docente (Asistente de Cátedra): analiza el estado biométrico real del alumno
    (emoción, % atención, alertas de fatiga y software abierto) y genera una micro-estrategia
    pedagógica + pregunta detonadora personalizada lista para enviar en vivo con 1 clic.
    """
    emocion = (req.emocion or "Distraído").strip()
    em_upper = emocion.upper()
    atencion = float(req.atencion_pct if req.atencion_pct is not None else 60.0)
    alertas_fatiga = int(req.alertas_fatiga or 0)
    rid = _normalizar_room_id(req.room_id)
    sw = detectar_especialidad(req.tema_clase or "", software_hint=req.software_activo, room_id=rid)

    # Recuperar normativa técnica relevante a la clase actual
    docs_rag = recuperar_contexto_rag(
        consulta=f"{req.tema_clase} {sw}",
        software=sw,
        room_id=rid,
        top_k=2
    )
    norma_ref = docs_rag[0]["norma"] if docs_rag else "RNE Norma Técnica E.060"
    rag_ctx = "\n".join(f"- {d['norma']}: {d['contenido'][:450]}" for d in docs_rag)

    motivo_clave = "fatiga" if ("TRISTE" in em_upper or "FATIGA" in em_upper or atencion < 50 or alertas_fatiga >= 2) else (
        "distraccion" if "DISTRA" in em_upper else "refuerzo"
    )

    # Fallback estructurado de alta calidad técnica (siempre listo si Gemini falla o hay cuota)
    if sw == "AutoCAD Civil 3D":
        fallback_data = {
            "titulo": f"Micro-Desafío Vial DG-2018 • {req.estudiante_nombre}",
            "motivo": motivo_clave,
            "diagnostico": f"{req.estudiante_nombre} muestra estado {emocion} ({round(atencion)}% de atención, {alertas_fatiga} alertas de fatiga) trabajando en AutoCAD Civil 3D.",
            "estrategia_docente": (
                "Haz una pausa breve de 20 segundos y pídele que confirme el parámetro DG-2018 en su alineamiento activo "
                "para reactivar su atención sin exponerlo negativamente."
            ),
            "mensaje_chat_aula": (
                f"👋 ¡Equipo y {req.estudiante_nombre}! Chequeo rápido DG-2018 en Civil 3D: "
                "¿Cuál es la pendiente longitudinal mínima de drenaje exigida para nuestra rasante? ¡Los leo en el chat!"
            ),
            "pregunta_detonadora": {
                "enunciado": "Según el Manual DG-2018, ¿cuál es la pendiente longitudinal mínima recomendada para asegurar el drenaje superficial en carreteras?",
                "opciones": ["0.5%", "2.5%", "0.1%"],
                "correcta": 0
            },
            "norma_referencia": "MTC Manual DG-2018 - Sección 303.03",
            "origen": "rag_local"
        }
    elif sw == "S10 Costos":
        fallback_data = {
            "titulo": f"Activación APU CAPECO • {req.estudiante_nombre}",
            "motivo": motivo_clave,
            "diagnostico": f"{req.estudiante_nombre} registra estado {emocion} ({round(atencion)}% de atención, {alertas_fatiga} alertas de fatiga) en S10 Costos y Presupuestos.",
            "estrategia_docente": (
                "Invítalo a verificar el aporte unitario en horas-hombre (hh) de la cuadrilla en su hoja S10 "
                "con una pregunta de respuesta rápida de 10 segundos."
            ),
            "mensaje_chat_aula": (
                f"👋 ¡Atención clase y {req.estudiante_nombre}! Reto rápido CAPECO en S10: "
                "Si el rendimiento de concreto en zapatas es 25 m³/día con 2 operarios (8 h), ¿cómo calculamos el aporte unitario (hh)?"
            ),
            "pregunta_detonadora": {
                "enunciado": "En S10 Costos (CAPECO), ¿qué porcentaje de la Mano de Obra (%MO) se asigna habitualmente a Herramientas Manuales?",
                "opciones": ["3% a 5% de MO", "15% a 20% de MO", "0.5% de Materiales"],
                "correcta": 0
            },
            "norma_referencia": "CAPECO / Norma Técnica de Metrados R.D. 073-2010",
            "origen": "rag_local"
        }
    else:
        if motivo_clave == "fatiga":
            fallback_data = {
                "titulo": f"Pausa Activa + Enfoque E.060 • {req.estudiante_nombre}",
                "motivo": "fatiga",
                "diagnostico": f"{req.estudiante_nombre} presenta señales de fatiga/decaimiento ({emocion}, {round(atencion)}% de atención, {alertas_fatiga} alertas) en {sw}.",
                "estrategia_docente": (
                    "Propón un respiro visual de 15 segundos (regla 20-20-20) y luego hazle una pregunta breve y accesible "
                    "sobre recubrimientos en zapatas (Norma E.060 Art. 7.7.1) para devolverle confianza."
                ),
                "mensaje_chat_aula": (
                    f"🌿 Pausa rápida de 15s para descansar la vista en Revit 2026 ({req.estudiante_nombre} y equipo). "
                    "Al volver, confirmemos juntos: ¿qué recubrimiento mínimo exige la Norma E.060 Art. 7.7.1 para zapatas en contacto con el terreno?"
                ),
                "pregunta_detonadora": {
                    "enunciado": "Según la Norma Técnica E.060 (Art. 7.7.1), ¿cuál es el recubrimiento mínimo del acero en zapatas vaciadas directamente contra el suelo?",
                    "opciones": ["7.5 cm (75 mm)", "4.0 cm (40 mm)", "2.0 cm (20 mm)"],
                    "correcta": 0
                },
                "norma_referencia": "RNE Norma Técnica E.060 - Art. 7.7.1",
                "origen": "rag_local"
            }
        else:
            fallback_data = {
                "titulo": f"Micro-Estrategia E.060/BIM • {req.estudiante_nombre}",
                "motivo": motivo_clave,
                "diagnostico": f"{req.estudiante_nombre} registra estado {emocion} ({round(atencion)}% de atención) durante {req.tema_clase} ({sw}).",
                "estrategia_docente": (
                    "Reengánchalo en vivo con una verificación puntual en Revit 2026 vinculada a la Norma E.060, "
                    "pidiéndole confirmar el parámetro en su vista 3D."
                ),
                "mensaje_chat_aula": (
                    f"⚡ ¡Chequeo rápido en vivo, {req.estudiante_nombre} y clase! En nuestro modelo de Revit 2026, "
                    "¿qué factor de reducción φ aplica la Norma E.060 (Art. 9.3.2) para el diseño a flexión de vigas?"
                ),
                "pregunta_detonadora": {
                    "enunciado": "Según la Norma Técnica E.060 (Art. 9.3.2), ¿cuál es el factor de reducción de resistencia (φ) para flexión sin carga axial?",
                    "opciones": ["φ = 0.90", "φ = 0.70", "φ = 0.65"],
                    "correcta": 0
                },
                "norma_referencia": "RNE Norma Técnica E.060 - Art. 9.3.2",
                "origen": "rag_local"
            }

    # Intentar generación personalizada con Gemini en JSON estructurado
    api_key = os.getenv("GEMINI_API_KEY", GEMINI_API_KEY).strip()
    if api_key:
        prompt_docente = (
            "Eres el Asistente de Cátedra IA de INGEEDUCA CORP (Perú). Responde EXCLUSIVAMENTE con un JSON válido "
            "(sin bloques markdown) con exactamente estas llaves:\n"
            "{\n"
            '  "titulo": "Título breve de la intervención (máx 60 chars)",\n'
            '  "diagnostico": "Resumen conciso del estado del estudiante (1-2 líneas)",\n'
            '  "estrategia_docente": "Micro-estrategia pedagógica accionable para el docente en vivo (2-3 líneas)",\n'
            '  "mensaje_chat_aula": "Mensaje cálido y motivador listo para publicar en el chat del aula dirigido al alumno/clase",\n'
            '  "norma_referencia": "Norma y artículo exacto citado (ej. RNE E.060 Art. 7.7.1)",\n'
            '  "pregunta_detonadora": {\n'
            '    "enunciado": "Pregunta técnica corta vinculada al software y normativa",\n'
            '    "opciones": ["Opción correcta", "Distractor 1", "Distractor 2"],\n'
            '    "correcta": 0\n'
            "  }\n"
            "}\n\n"
            f"DATOS DEL ESTUDIANTE EN VIVO:\n"
            f"- Nombre: {req.estudiante_nombre}\n"
            f"- Emoción detectada: {emocion}\n"
            f"- Nivel de atención: {round(atencion)}%\n"
            f"- Alertas de fatiga acumuladas: {alertas_fatiga}\n"
            f"- Software abierto: {sw}\n"
            f"- Tema de clase: {req.tema_clase}\n\n"
            f"NORMATIVA DE REFERENCIA:\n{rag_ctx}\n"
            "Usa notación Unicode limpia (nunca LaTeX con \\ ni $)."
        )
        payload = {
            "contents": [{"role": "user", "parts": [{"text": prompt_docente}]}],
            "generationConfig": {
                "temperature": 0.35,
                "maxOutputTokens": 650,
                "responseMimeType": "application/json"
            }
        }
        async with httpx.AsyncClient(timeout=12.0) as client:
            for modelo_cand in GEMINI_CANDIDATE_MODELS:
                try:
                    url = f"https://generativelanguage.googleapis.com/v1beta/models/{modelo_cand}:generateContent?key={api_key}"
                    res = await client.post(url, json=payload)
                    if res.status_code == 200:
                        data = res.json()
                        cands = data.get("candidates", [])
                        if cands and "content" in cands[0] and "parts" in cands[0]["content"]:
                            raw_txt = cands[0]["content"]["parts"][0].get("text", "").strip()
                            raw_txt = raw_txt.replace("```json", "").replace("```", "").strip()
                            parsed = json.loads(raw_txt)
                            if parsed.get("estrategia_docente") and parsed.get("mensaje_chat_aula"):
                                parsed["motivo"] = motivo_clave
                                parsed["norma_referencia"] = parsed.get("norma_referencia") or norma_ref
                                parsed["origen"] = "gemini"
                                return parsed
                except Exception as err_int:
                    print(f"[Intervencion IA Gemini]: fallback desde {modelo_cand} ({err_int})")

    return fallback_data

# --------------------------------------------------------------------------
# ENDPOINTS DE AUTENTICACIÓN Y GESTIÓN DE USUARIOS (BASE DE DATOS REAL)
# --------------------------------------------------------------------------
@app.post("/api/v1/auth/register", response_model=AuthResponse, tags=["Autenticación"])
def registrar_usuario(datos: RegistroRequest, db: Session = Depends(get_db)):
    """
    Registra un nuevo usuario en la base de datos relacional (SQLite / PostgreSQL).
    Verifica que el email sea único y encripta la contraseña con Bcrypt.
    """
    email_limpio = datos.email.strip().lower()
    if not email_limpio or "@" not in email_limpio:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Debe proporcionar un correo electrónico válido."
        )

    if len(datos.password) < 6:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="La contraseña institucional debe tener al menos 6 caracteres."
        )

    # Verificar existencia previa
    usuario_existente = db.query(Usuario).filter(Usuario.email == email_limpio).first()
    if usuario_existente:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"El correo '{email_limpio}' ya se encuentra registrado en el sistema institucional."
        )

    rol_normalizado = datos.rol.strip().lower()
    if rol_normalizado not in ["docente", "estudiante"]:
        rol_normalizado = "estudiante"

    nuevo_usuario = Usuario(
        nombre=datos.nombre.strip(),
        email=email_limpio,
        password_hash=hashear_password(datos.password),
        rol=rol_normalizado,
        especialidad=datos.especialidad.strip() if datos.especialidad else "Ingeniería Civil",
        activo=True
    )

    db.add(nuevo_usuario)
    db.commit()
    db.refresh(nuevo_usuario)

    token = crear_access_token(nuevo_usuario)
    return AuthResponse(
        access_token=token,
        token_type="bearer",
        id=nuevo_usuario.id,
        nombre=nuevo_usuario.nombre,
        email=nuevo_usuario.email,
        correo=nuevo_usuario.email,
        rol=nuevo_usuario.rol,
        especialidad=nuevo_usuario.especialidad
    )

# Caché segura en memoria (TTL 10 min) para acelerar logins repetidos sin recalcular Bcrypt en CPU compartida
_LOGIN_CACHE: dict[str, tuple[float, dict]] = {}
_LOGIN_CACHE_TTL = 600.0


def _clave_cache_login(email_limpio: str, password: str) -> str:
    h = hashlib.sha256(f"{email_limpio}|{password}|{os.getenv('JWT_SECRET_KEY', 'ingeduca')}".encode("utf-8")).hexdigest()
    return h


def _post_login_bg(usuario_id: int, password_plano: str, rehash_fast: bool):
    """Actualiza ultimo_acceso (y optimiza hashes antiguos de 12 rounds a 10 rounds) sin bloquear la respuesta del login."""
    db_bg = SessionLocal()
    try:
        u = db_bg.query(Usuario).filter(Usuario.id == usuario_id).first()
        if u:
            u.ultimo_acceso = datetime.now(timezone.utc)
            if rehash_fast:
                u.password_hash = hashear_password(password_plano)
            db_bg.commit()
    except Exception:
        db_bg.rollback()
    finally:
        db_bg.close()


@app.post("/login", response_model=AuthResponse, tags=["Autenticación"])
@app.post("/api/v1/auth/login", response_model=AuthResponse, tags=["Autenticación"])
def login_auth(credenciales: LoginRequest, background_tasks: BackgroundTasks, db: Session = Depends(get_db)):
    """
    Autentica un usuario contra la base de datos relacional verificando hash Bcrypt.
    Optimizado para respuesta instantánea delegando la escritura de ultimo_acceso en segundo plano.
    """
    email_limpio = credenciales.email.strip().lower()
    cache_key = _clave_cache_login(email_limpio, credenciales.password)
    ahora_ts = time.time()

    # Vía ultra-rápida si las credenciales ya fueron verificadas recientemente en esta instancia
    cached = _LOGIN_CACHE.get(cache_key)
    if cached and (ahora_ts - cached[0]) < _LOGIN_CACHE_TTL:
        snap = cached[1]
        background_tasks.add_task(_post_login_bg, snap["id"], credenciales.password, False)
        return AuthResponse(**snap)

    usuario = db.query(Usuario).filter(Usuario.email == email_limpio).first()

    if not usuario:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="El correo electrónico ingresado no está registrado en el sistema institucional."
        )

    if not usuario.activo:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Esta cuenta institucional se encuentra deshabilitada."
        )

    if not verificar_password(credenciales.password, usuario.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Contraseña incorrecta. Verifique sus credenciales institucionales."
        )

    token = crear_access_token(usuario)
    respuesta_dict = {
        "access_token": token,
        "token_type": "bearer",
        "id": usuario.id,
        "nombre": usuario.nombre,
        "email": usuario.email,
        "correo": usuario.email,
        "rol": usuario.rol,
        "especialidad": usuario.especialidad
    }

    # Guardar en caché corta y actualizar ultimo_acceso (y migrar 12->10 rounds si aplica) en segundo plano
    if len(_LOGIN_CACHE) > 250:
        _LOGIN_CACHE.clear()
    _LOGIN_CACHE[cache_key] = (ahora_ts, respuesta_dict)

    rehash_lento = str(usuario.password_hash or "").startswith(("$2b$12$", "$2a$12$", "$2y$12$"))
    background_tasks.add_task(_post_login_bg, usuario.id, credenciales.password, rehash_lento)

    return AuthResponse(**respuesta_dict)

@app.get("/api/v1/auth/usuarios", tags=["Autenticación"])
def listar_usuarios(db: Session = Depends(get_db)):
    """Retorna la lista de usuarios registrados para auditoría y verificación en tesis."""
    usuarios = db.query(Usuario).all()
    return [u.to_dict() for u in usuarios]

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=True)
