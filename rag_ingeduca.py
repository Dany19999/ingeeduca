"""
=============================================================================
INGEEDUCA CORP - Motor RAG Técnico Especializado (Perú: RNE, DG-2018, CAPECO, BIM)
=============================================================================
Base de conocimiento estructurada con citas normativas exactas, fórmulas
en Unicode, unidades del sistema internacional/peruano y procedimientos de
software (Autodesk Revit 2026, AutoCAD Civil 3D, S10 Costos y Presupuestos).
=============================================================================
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any, Dict, List, Optional


def _normalizar(texto: str) -> str:
    if not texto:
        return ""
    nfd = unicodedata.normalize("NFD", texto.lower())
    sin_tildes = "".join(c for c in nfd if unicodedata.category(c) != "Mn")
    return re.sub(r"[^a-z0-9.\s'/_-]+", " ", sin_tildes)


# ---------------------------------------------------------------------------
# BASE DE CONOCIMIENTO NORMATIVO Y BIM (PERÚ)
# ---------------------------------------------------------------------------
DOCUMENTOS_RAG: List[Dict[str, Any]] = [
    {
        "id": "rne-e060-recubrimientos",
        "norma": "RNE Norma Técnica E.060 (Concreto Armado) - Art. 7.7.1",
        "categoria": "Normativa RNE",
        "software": ["Autodesk Revit 2026", "Normativa RNE"],
        "keywords": [
            "e.060", "e060", "recubrimiento", "zapata", "cimentacion", "viga", "columna",
            "losa", "muro", "terreno", "suelo", "intemperie", "7.7", "7.5 cm", "4 cm", "2 cm"
        ],
        "contenido": (
            "Según la Norma Técnica E.060 (Concreto Armado), Art. 7.7.1, los recubrimientos mínimos "
            "de protección del acero de refuerzo en concreto vaciado en obra son:\n"
            "- Concreto vaciado directamente contra el suelo y expuesto permanentemente a él (zapatas, vigas de cimentación): 7.5 cm (75 mm).\n"
            "- Concreto expuesto al suelo o a la intemperie: 5.0 cm (50 mm) para barras de Ø 3/4\" a Ø 1 3/8\", y 4.0 cm (40 mm) para barras Ø 5/8\" o menores.\n"
            "- Vigas y columnas no expuestas a la intemperie ni en contacto con el suelo: 4.0 cm (40 mm) hasta el estribo.\n"
            "- Losas aligeradas, losas macizas, muros y viguetas no expuestas a intemperie: 2.0 cm (20 mm) para barras ≤ Ø 1 3/8\".\n"
            "Aplicación en Revit 2026: Estructura -> Refuerzo -> Recubrimiento -> Configurar 75 mm (zapata), 40 mm (viga/columna) o 20 mm (losa)."
        ),
    },
    {
        "id": "rne-e060-flexion-cuantia-phi",
        "norma": "RNE Norma Técnica E.060 - Art. 9.3, Art. 10.3 y Art. 10.5",
        "categoria": "Normativa RNE",
        "software": ["Autodesk Revit 2026", "Normativa RNE"],
        "keywords": [
            "e.060", "e060", "phi", "factor de reduccion", "cuantia", "minima", "maxima",
            "flexion", "cortante", "compresion", "fc", "f'c", "210", "280", "fy", "4200",
            "acero", "viga", "columna", "9.3", "10.5", "as min"
        ],
        "contenido": (
            "Según la Norma Técnica E.060:\n"
            "• Factores de reducción de resistencia φ (Art. 9.3.2):\n"
            "  - Flexión sin carga axial: φ = 0.90\n"
            "  - Cortante y torsión: φ = 0.85\n"
            "  - Compresión axial con estribos: φ = 0.70 (o 0.75 con espirales)\n"
            "  - Aplastamiento en concreto: φ = 0.70\n"
            "• Cuantía mínima a flexión en vigas (Art. 10.5.2):\n"
            "  As_mín = (0.7 · √f'c / fy) · bw · d   (en kg/cm² y cm)\n"
            "  Para f'c = 210 kg/cm² y fy = 4200 kg/cm²: ρ_mín ≈ 0.00242 (y verificación práctica 14 / fy = 0.00333 para losas/vigas según diseño).\n"
            "• Cuantía máxima en zonas sísmicas (Art. 10.3.5 / Cap. 21): ρ_máx ≤ 0.75 · ρ_b (y en pórticos especiales ≤ 0.025).\n"
            "• Cuantía longitudinal en columnas (Art. 10.9.1): 1% ≤ ρ_g ≤ 6% (práctica sísmica recomendada en Perú: 1% a 4%).\n"
            "• Módulo de elasticidad del concreto normal: Ec = 15,000 · √f'c (en kg/cm²). Para f'c = 210 kg/cm², Ec ≈ 217,371 kg/cm²."
        ),
    },
    {
        "id": "rne-e060-anclaje-empalmes-estribos",
        "norma": "RNE Norma Técnica E.060 - Cap. 12 (Anclaje y Empalmes) y Art. 21.4/21.5",
        "categoria": "Normativa RNE",
        "software": ["Autodesk Revit 2026", "Normativa RNE"],
        "keywords": [
            "anclaje", "longitud de desarrollo", "ld", "ldh", "gancho", "empalme", "traslape",
            "estribo", "confinamiento", "zona de confinamiento", "doblado", "e.060", "cap 12", "21.4"
        ],
        "contenido": (
            "Según la Norma Técnica E.060, Cap. 12 y Cap. 21:\n"
            "• Longitud de desarrollo en tracción (Art. 12.2): ld ≥ 30 cm.\n"
            "  Fórmula simplificada para barras corrugadas (con espaciamiento y recubrimiento adecuados):\n"
            "  - Barras ≤ Ø 3/4\": ld = (fy · ψt · ψe / (5.3 · λ · √f'c)) · db\n"
            "  - Barras ≥ Ø 7/8\": ld = (fy · ψt · ψe / (4.2 · λ · √f'c)) · db\n"
            "• Longitud de desarrollo con gancho estándar a 90° o 180° (Art. 12.5): ldh = (0.075 · fy / (λ · √f'c)) · db ≥ máx(8·db, 15 cm).\n"
            "  Extensión libre de gancho a 90° = 12·db.\n"
            "• Empalmes por traslape en tracción (Art. 12.15): Clase A = 1.0 · ld; Clase B = 1.3 · ld (mínimo 30 cm).\n"
            "• Estribos de confinamiento en vigas (Art. 21.4.4): Zona Lo = 2·h desde la cara de la columna; primer estribo a 5 cm y luego s ≤ mín(d/4, 8·db_mín, 24·db_est, 30 cm)."
        ),
    },
    {
        "id": "rne-e030-sismorresistente",
        "norma": "RNE Norma Técnica E.030 (Diseño Sismorresistente) - Art. 10 al 32",
        "categoria": "Normativa RNE",
        "software": ["Normativa RNE", "Autodesk Revit 2026"],
        "keywords": [
            "e.030", "e030", "sismo", "sismorresistente", "cortante basal", "zona sismica",
            "factor z", "factor u", "factor s", "factor c", "factor r", "drift", "distorsion",
            "deriva", "entrepiso", "espectro", "lima", "zona 4"
        ],
        "contenido": (
            "Según la Norma Técnica E.030 (Diseño Sismorresistente, D.S. 003-2016-VIVIENDA y mod.):\n"
            "• Fuerza Cortante en la Base (Art. 28.2): V = (Z · U · C · S / R) · P, con la condición obligatoria C / R ≥ 0.11.\n"
            "• Factor de Zona Z (Art. 10): Zona 4 (Costa / Lima / Arequipa costa) Z = 0.45; Zona 3 Z = 0.35; Zona 2 Z = 0.25; Zona 1 (Selva) Z = 0.10.\n"
            "• Factor de Uso U (Art. 15): Esenciales (hospitales/colegios A2) U = 1.5; Importantes (B) U = 1.3; Comunes (viviendas/oficinas C) U = 1.0.\n"
            "• Coeficiente básico de reducción R0 (Art. 18): Pórticos de Concreto Armado R0 = 8; Sistema Dual R0 = 7; Muros Estructurales R0 = 6; Albañilería Armada/Confinada R0 = 3.\n"
            "• Límites de Distorsión de Entrepiso Δi / hei (Art. 32, Tabla N° 11):\n"
            "  - Concreto Armado: 0.007 (7‰)\n"
            "  - Acero Estructural: 0.010 (10‰)\n"
            "  - Albañilería: 0.005 (5‰)\n"
            "  - Madera: 0.010 (10‰)."
        ),
    },
    {
        "id": "rne-g050-seguridad",
        "norma": "RNE Norma Técnica G.050 (Seguridad durante la Construcción) - Art. 13 y Art. 23",
        "categoria": "Normativa RNE",
        "software": ["Normativa RNE"],
        "keywords": [
            "g.050", "g050", "seguridad", "excavacion", "entibado", "talud", "epp",
            "arnes", "altura", "andamio", "ats", "petar", "obra", "zanja", "1.50", "1.80"
        ],
        "contenido": (
            "Según la Norma Técnica G.050 (Seguridad durante la Construcción):\n"
            "• Excavaciones y Zanjas (Art. 23):\n"
            "  - Toda excavación con profundidad mayor a 1.50 m requiere estudio de mecánica de suelos y diseño de sostenimiento (entibados, calzaduras o taludes de reposo).\n"
            "  - El material excavado u objetos pesados deben acopiarse a una distancia mínima de 0.60 m (o H/2) del borde de la excavación para evitar sobrecargas.\n"
            "  - Instalar escaleras de acceso/evacuación en zanjas ≥ 1.20 m separadas máximo cada 7.5 m de recorrido horizontal, sobresaliendo 1.0 m sobre el borde.\n"
            "• Trabajos en Altura (Art. 13 / Art. 20):\n"
            "  - Obligatorio arnés de cuerpo entero con línea de vida y punto de anclaje resistente (2,270 kg / 5,000 lb) a partir de 1.80 m de altura.\n"
            "• Gestión preventiva: Uso obligatorio de EPP normado (casco ANSI Z89.1, botas punta de acero, lentes, guantes), llenado diario de ATS y permiso PETAR para trabajos de alto riesgo."
        ),
    },
    {
        "id": "mtc-dg2018-carreteras",
        "norma": "MTC Manual de Carreteras: Diseño Geométrico DG-2018",
        "categoria": "AutoCAD Civil 3D",
        "software": ["AutoCAD Civil 3D", "Normativa RNE"],
        "keywords": [
            "dg-2018", "dg2018", "carretera", "via", "vial", "civil 3d", "civil3d",
            "peralte", "radio minimo", "curva", "clotoide", "espiral", "pendiente",
            "sobreancho", "alineamiento", "rasante", "velocidad de diseno", "visibilidad", "orografia"
        ],
        "contenido": (
            "Según el Manual de Carreteras DG-2018 (MTC - Perú):\n"
            "• Clasificación por Orografía (Tabla 102.01): Tipo 1 Plano (pendiente transversal ≤ 10%), Tipo 2 Ondulado (11%–50%), Tipo 3 Accidentado (51%–100%), Tipo 4 Escarpado (> 100%).\n"
            "• Radio Mínimo en Curvas Horizontales (Sección 302.04.02):\n"
            "  R_mín = V² / (127 · (e_máx + f_máx))\n"
            "  donde V es la velocidad de diseño (km/h), e_máx el peralte máximo en decimal (ej. 0.08 rural normal, 0.12 zonas especiales, 0.04 urbano) y f_máx la fricción transversal máxima.\n"
            "• Distancia de Visibilidad de Parada (Sección 205.02):\n"
            "  Dp = 0.278 · V · tp + V² / (254 · (f ± i)), con tiempo de percepción-reacción tp = 2.5 s.\n"
            "• Pendientes Longitudinales (Sección 303.03): Pendiente mínima de drenaje i_mín = 0.5%; pendiente máxima varía según clase de vía y Vd (típicamente 6% a 10% en carreteras de 2da/3ra clase).\n"
            "• Curvas de Transición (Clotoide): A_mín según criterio de confort dinámico, estética y transición de peralte.\n"
            "Aplicación en Civil 3D: Cargar criterios DG-2018 (.xml) en Alignment Properties -> Design Criteria y usar Superelevation -> Calculate/Edit Superelevation."
        ),
    },
    {
        "id": "s10-capeco-apu-metrados",
        "norma": "Norma Técnica de Metrados (R.D. 073-2010) + CAPECO + S10 Costos",
        "categoria": "S10 Costos",
        "software": ["S10 Costos", "Normativa RNE"],
        "keywords": [
            "s10", "apu", "capeco", "rendimiento", "cuadrilla", "metrado", "presupuesto",
            "hh", "hm", "hora hombre", "hora maquina", "herramientas", "desperdicio",
            "formula polinomica", "inei", "subpresupuesto", "flete", "peso acero", "m3", "m2", "ml"
        ],
        "contenido": (
            "Criterios oficiales de Metrados (R.D. 073-2010/VIVIENDA), CAPECO y S10 Costos y Presupuestos:\n"
            "• Fórmula de Aporte Unitario de Mano de Obra (hh) y Equipos (hm):\n"
            "  Aporte Unitario = (Cuadrilla × Jornada de 8 h) / Rendimiento diario\n"
            "• Rendimientos referenciales CAPECO (Costa / Lima, jornada 8 h):\n"
            "  - Excavación manual de zanjas (terreno normal): 4.0 m³/día (1 Peón).\n"
            "  - Concreto en zapatas f'c = 210 kg/cm²: 25.0 m³/día (0.2 Capataz + 2 Operarios + 1 Oficial + 6 Peones + mezcladora 9-11 p³ + vibrador 4 HP).\n"
            "  - Encofrado y desencofrado de columnas/vigas: 10 a 14 m²/día (0.1 Capataz + 1 Operario + 1 Oficial).\n"
            "  - Acero corrugado fy = 4200 kg/cm² (habilitación + colocación): 250 kg/día (0.1 Capataz + 1 Operario + 1 Oficial).\n"
            "• Unidades de metrado y pesos nominales de acero corrugado (kg/ml):\n"
            "  Concreto en m³, Encofrado en m², Acero en kg, Tuberías/Juntas en ml.\n"
            "  Pesos de barras: Ø 3/8\" = 0.560 kg/m | Ø 1/2\" = 0.994 kg/m | Ø 5/8\" = 1.552 kg/m | Ø 3/4\" = 2.235 kg/m | Ø 1\" = 3.973 kg/m.\n"
            "• Desperdicios y Herramientas: 5% concreto, 7% acero/ladrillo; Herramientas manuales = 3% a 5% del costo de Mano de Obra (%MO).\n"
            "• Fórmula Polinómica (D.S. 011-79-VC): K = a(Jr/Jo) + b(Mr/Mo) + ...; máximo 8 monomios, cada monomio con incidencia ≥ 5% (0.05), agrupando hasta 3 Índices Unificados (INEI) por monomio, suma de coeficientes = 1.000."
        ),
    },
    {
        "id": "revit-2026-bim-estructural",
        "norma": "Flujo BIM Estructural en Autodesk Revit 2026 (E.060 + Metrados)",
        "categoria": "Autodesk Revit 2026",
        "software": ["Autodesk Revit 2026"],
        "keywords": [
            "revit", "rebar", "armadura", "tabla de planificacion", "schedule", "computo metrico",
            "solido", "visibilidad", "familia", "bim", "navisworks", "ifc", "clash", "interferencia",
            "zapata", "columna", "viga", "acero"
        ],
        "contenido": (
            "Flujo técnico recomendado en Autodesk Revit 2026 para modelado estructural y metrados:\n"
            "1. Recubrimientos (E.060 Art. 7.7.1): Pestaña Estructura -> Refuerzo -> Recubrimiento -> crear tipos: Zapata (75 mm), Vigas/Columnas (40 mm), Losas (20 mm).\n"
            "2. Modelado de Armadura (`Rebar`): Seleccionar elemento -> Estructura -> Armadura -> elegir forma (M_00 barra recta, M_T1 estribo) -> definir regla de diseño (Espaciado máximo o Número con espaciado).\n"
            "3. Visualización 3D real: Seleccionar armaduras -> Propiedades -> Estados de visibilidad de vista -> Editar -> activar 'Ver no tapado' y 'Ver como sólido' en la vista 3D.\n"
            "4. Cómputo Métrico / Tablas de Planificación (`Schedules`): Vista -> Tablas de planificación -> elegir 'Armadura estructural' (campos: Tipo, Diámetro de barra, Cantidad, Longitud total de barra) y añadir Parámetro Calculado de Masa en kg = (Longitud total en m) × (Peso lineal kg/m) × 1.07 (7% desperdicio).\n"
            "5. Exportación BIM: Archivo -> Exportar -> Informes -> Tabla de planificación (.txt/.csv para Excel/S10) o formato IFC / NWC para detección de interferencias (Clash Detective) en Navisworks."
        ),
    },
    {
        "id": "civil3d-flujo-vial",
        "norma": "Flujo Vial en AutoCAD Civil 3D (Alineamientos, Corredores y Volúmenes)",
        "categoria": "AutoCAD Civil 3D",
        "software": ["AutoCAD Civil 3D"],
        "keywords": [
            "civil 3d", "civil3d", "superficie", "tin", "alineamiento", "perfil", "rasante",
            "ensamblaje", "assembly", "corredor", "corridor", "obra lineal", "seccion transversal",
            "sample lines", "corte", "relleno", "volumen", "explanacion", "diagrama de masas"
        ],
        "contenido": (
            "Flujo técnico oficial en AutoCAD Civil 3D para diseño geométrico de carreteras (DG-2018):\n"
            "1. Superficie TIN: Prospector -> Surfaces -> Create Surface -> añadir grupos de puntos (PENZD) o curvas de nivel y líneas de rotura (Breaklines).\n"
            "2. Alineamiento Horizontal: Home -> Alignment -> Alignment Creation Tools -> pestaña Design Criteria -> activar 'Use criteria-based design' con plantilla DG-2018 (.xml) y velocidad de diseño Vd.\n"
            "3. Perfil Longitudinal y Rasante: Profile -> Create Surface Profile -> Draw in Profile View -> luego Profile Creation Tools para trazar la rasante respetando pendientes máximas/mínimas DG-2018 y curvas verticales parabólicas (parámetro K).\n"
            "4. Ensamblaje y Obra Lineal (`Corridor`): Assembly -> Create Assembly -> insertar Subassemblies (LaneSuperelevationAOR, DaylightStandard) -> Corridor -> asignar Alineamiento, Perfil de Rasante, Ensamblaje y Superficie objetivo (Target).\n"
            "5. Secciones y Volúmenes de Movimiento de Tierras: Sample Lines -> Analyze -> Compute Materials (comparar superficie EG terreno natural vs Datum de obra lineal) -> generar tablas de Corte (m³) y Relleno (m³)."
        ),
    },
]


# ---------------------------------------------------------------------------
# DETECCIÓN DE ESPECIALIDAD Y RETRIEVAL RAG
# ---------------------------------------------------------------------------
def detectar_especialidad(mensaje: str, software_hint: Optional[str] = None, room_id: Optional[str] = None) -> str:
    t = _normalizar(mensaje)
    sw_hint = _normalizar(software_hint or "")
    rid = _normalizar(room_id or "")

    if any(k in t for k in ["civil 3d", "civil3d", "dg-2018", "dg2018", "peralte", "clotoide", "carretera", "alineamiento", "rasante", "corredor", "obra lineal", "sobreancho", "orografia"]):
        return "AutoCAD Civil 3D"
    if any(k in t for k in ["s10", "apu", "presupuesto", "rendimiento", "capeco", "polinomica", "inei", "hora hombre", "cuadrilla", "subpresupuesto", "metrado"]):
        return "S10 Costos"
    if any(k in t for k in ["revit", "rebar", "armadura", "tabla de planificacion", "schedule", "bim", "navisworks", "ifc", "zapata", "columna", "viga", "estribo"]):
        return "Autodesk Revit 2026"
    if any(k in t for k in ["e.060", "e060", "e.030", "e030", "g.050", "g050", "rne", "norma", "sismo", "cortante basal", "drift", "excavacion", "entibado", "anclaje", "cuantia", "recubrimiento"]):
        return "Normativa RNE"

    # Inferir por sala o hint de software
    if "aula-2" in rid or "civil" in sw_hint or "vial" in sw_hint:
        return "AutoCAD Civil 3D"
    if "s10" in sw_hint or "costo" in sw_hint or "presupuesto" in sw_hint:
        return "S10 Costos"
    if "aula-1" in rid or "revit" in sw_hint or "bim" in sw_hint:
        return "Autodesk Revit 2026"
    if "norma" in sw_hint or "rne" in sw_hint:
        return "Normativa RNE"
    return "Autodesk Revit 2026"


def recuperar_contexto_rag(
    consulta: str,
    software: Optional[str] = None,
    room_id: Optional[str] = None,
    historial_texto: str = "",
    top_k: int = 3
) -> List[Dict[str, Any]]:
    """
    Recupera los fragmentos técnicos más relevantes combinando la consulta actual,
    el contexto conversacional reciente, la sala activa y el software abierto.
    """
    query_norm = _normalizar(consulta)
    hist_norm = _normalizar(historial_texto)
    sw_norm = _normalizar(software or "")
    rid_norm = _normalizar(room_id or "")

    palabras_q = {w for w in query_norm.split() if len(w) >= 3}
    palabras_h = {w for w in hist_norm.split() if len(w) >= 4}

    scored: List[tuple[float, Dict[str, Any]]] = []
    for doc in DOCUMENTOS_RAG:
        score = 0.0
        for kw in doc["keywords"]:
            kw_norm = _normalizar(kw)
            if kw_norm in query_norm:
                score += 4.5 if ("." in kw_norm or " " in kw_norm or len(kw_norm) >= 6) else 3.0
            elif kw_norm in hist_norm:
                score += 1.2

        contenido_norm = _normalizar(doc["contenido"])
        for w in palabras_q:
            if w in contenido_norm:
                score += 0.6
        for w in palabras_h:
            if w in contenido_norm:
                score += 0.2

        # Bonus por coincidencia con software o sala
        for doc_sw in doc["software"]:
            if sw_norm and _normalizar(doc_sw) in sw_norm or (sw_norm and sw_norm in _normalizar(doc_sw)):
                score += 1.5
        if "aula-2" in rid_norm and "civil" in _normalizar(doc["categoria"]):
            score += 2.0
        elif "aula-1" in rid_norm and ("revit" in _normalizar(doc["categoria"]) or "e060" in doc["id"]):
            score += 1.5

        scored.append((score, doc))

    scored.sort(key=lambda item: item[0], reverse=True)
    seleccionados = [doc for sc, doc in scored[:top_k] if sc > 0.5]
    if not seleccionados:
        seleccionados = [doc for _, doc in scored[:2]]
    return seleccionados


def construir_system_prompt(
    rol: str,
    software: str,
    tema_actual: str,
    room_id: str,
    docs_rag: List[Dict[str, Any]]
) -> str:
    bloques_rag = "\n\n".join(
        f"[FUENTE OFICIAL: {d['norma']}]\n{d['contenido']}"
        for d in docs_rag
    )

    reglas_formato = (
        "REGLAS ESTRICTAS DE RIGOR TÉCNICO Y FORMATO:\n"
        "1. CITA NORMATIVA OBLIGATORIA: Cita siempre la norma y artículo exacto aplicable "
        "(ej: 'Según la Norma Técnica E.060, Art. 7.7.1...', 'Según la Norma E.030, Art. 28.2...', "
        "'Según el Manual DG-2018, Sección 302.04.02...' o 'Según tablas CAPECO / R.D. 073-2010').\n"
        "2. FÓRMULAS Y UNIDADES DEL PERÚ: Presenta cada fórmula en su propia línea destacada usando texto plano o Unicode limpio "
        "(ej: `V = (Z · U · C · S / R) · P`, `R_mín = V² / (127 · (e_máx + f_máx))`, `As_mín = (0.7 · √f'c / fy) · bw · d`, `Aporte = (Cuadrilla × 8 h) / Rendimiento`) "
        "y usa SIEMPRE unidades peruanas/SI (`kg/cm²`, `m³`, `m²`, `ml`, `kg`, `hh`, `hm`, `cm`, `mm`).\n"
        "3. PROHIBIDO LATEX CRUDO: Nunca emitas comandos como \\frac, \\phi, \\rho, \\cdot ni signos $ o $$.\n"
        "4. APLICACIÓN PRÁCTICA AL SOFTWARE: Incluye pasos concretos aplicables al software que se está usando en clase "
        f"({software}) dentro de la sala `{room_id}` (Tema: {tema_actual}).\n"
        "5. MEMORIA CONVERSACIONAL: Si el usuario hace preguntas de seguimiento ('¿y el recubrimiento?', '¿y con f'c=280?'), "
        "mantén el contexto de los mensajes previos sin pedirle que repita los datos ya indicados."
    )

    if (rol or "").strip().lower() == "docente":
        rol_prompt = (
            "ERES EL ASISTENTE DE CÁTEDRA IA DE INGEEDUCA CORP (PERÚ) PARA DOCENTES DE INGENIERÍA CIVIL.\n"
            "Tu rol es apoyar al docente titular en vivo con:\n"
            "- Estrategias pedagógicas concretas para reenganchar estudiantes distraídos o con fatiga visual/cognitiva.\n"
            "- Preguntas detonadoras cortas de ingeniería (con respuesta verificada por RNE/DG-2018/CAPECO) listas para lanzar en clase.\n"
            "- Ejemplos rápidos de demostración en Revit 2026, Civil 3D o S10 Costos.\n"
            "Sé estructurado, directo, claro y con tono profesional colegiado."
        )
    else:
        rol_prompt = (
            "ERES EL ASESOR ACADÉMICO EN VIVO DE INGEEDUCA CORP (PERÚ) PARA ESTUDIANTES DE INGENIERÍA CIVIL.\n"
            "Aplica un ENFOQUE SOCRÁTICO GUIADO:\n"
            "- Explica el criterio normativo, la fórmula y los pasos exactos en el software con claridad y calidez.\n"
            "- Si el estudiante pide que le resuelvas un ejercicio completo o tarea, guíalo paso a paso con un ejemplo numérico paralelo "
            "o plantéale el primer paso resuelto y pídele que calcule o verifique el siguiente paso antes de darle la respuesta final completa.\n"
            "- Cierra siempre con una pregunta corta de verificación para comprobar que comprendió y guiar su siguiente acción en pantalla."
        )

    return (
        f"{rol_prompt}\n\n"
        f"{reglas_formato}\n\n"
        f"BASE DE CONOCIMIENTO NORMATIVO RECUPERADA (ÚSALA COMO REFERENCIA PRINCIPAL):\n"
        f"{bloques_rag}\n"
    )


def generar_fallback_rag(
    consulta: str,
    rol: str,
    software: str,
    docs_rag: List[Dict[str, Any]]
) -> str:
    """
    Genera una respuesta técnica limpia y útil basada en los documentos RAG
    recuperados cuando Gemini no está configurado, excede cuota o hay timeout.
    Nunca muestra errores crudos al usuario.
    """
    doc_principal = docs_rag[0] if docs_rag else DOCUMENTOS_RAG[0]
    norma = doc_principal["norma"]
    contenido = doc_principal["contenido"]

    if (rol or "").strip().lower() == "docente":
        return (
            f"### Guía Técnica de Cátedra ({software})\n"
            f"Según **{norma}**, aquí tienes los criterios clave listos para reforzar en sesión:\n\n"
            f"{contenido}\n\n"
            "### Micro-dinámica sugerida en vivo\n"
            "1. Proyecta el parámetro normativo en pantalla y pide a los alumnos verificarlo en su archivo activo.\n"
            "2. Lanza una pregunta rápida en el chat del aula para validar que todos obtienen el mismo valor.\n\n"
            "¿Deseas que prepare una pregunta detonadora con alternativas para el chat de la clase?"
        )

    return (
        f"¡Hola! Revisemos tu consulta paso a paso con base en **{norma}** para **{software}**:\n\n"
        f"{contenido}\n\n"
        "### Siguiente paso guiado\n"
        "1. Verifica los datos de partida de tu proyecto (dimensiones, resistencia `f'c` o velocidad de diseño).\n"
        "2. Aplica el criterio normativo indicado arriba directamente en tu modelo o hoja de cálculo.\n\n"
        "¿Qué valores específicos tienes en tu ejercicio actual para revisar juntos el primer cálculo?"
    )


def obtener_sugerencias_contextuales(
    room_id: Optional[str] = None,
    software: Optional[str] = None,
    rol: str = "estudiante"
) -> Dict[str, List[str]]:
    if (rol or "").strip().lower() == "docente":
        return {
            "Asistente de Cátedra": [
                "Sugiere una pregunta detonadora rápida sobre la Norma E.060 para activar a alumnos distraídos",
                "Diseña una pausa activa técnica de 2 minutos para alumnos con fatiga en Revit 2026",
                "Dame un caso práctico corto de APU CAPECO para evaluar en vivo en el chat del aula",
                "Resumen comparativo rápido de distorsiones sísmicas (drift) de la Norma E.030 para explicar en pizarra"
            ],
            "Autodesk Revit 2026": [
                "¿Qué errores frecuentes cometen los alumnos al configurar recubrimientos en zapatas en Revit?",
                "Genera un ejercicio guiado de 10 minutos sobre tablas de planificación de acero en Revit 2026"
            ],
            "AutoCAD Civil 3D": [
                "Propón una pregunta práctica sobre radios mínimos y peralte DG-2018 en Civil 3D",
                "¿Cómo explicar visualmente el cálculo de volúmenes de corte y relleno en obra lineal?"
            ],
            "S10 Costos": [
                "Crea un reto rápido de cálculo de aporte unitario (hh) con rendimiento CAPECO",
                "¿Cómo verificar en clase que la fórmula polinómica cumple el D.S. 011-79-VC?"
            ]
        }

    return {
        "Autodesk Revit 2026": [
            "¿Cómo configuro el recubrimiento de 7.5 cm en zapatas según la Norma E.060 Art. 7.7.1 en Revit?",
            "¿Cómo calculo la cuantía mínima y longitud de anclaje de una viga con f'c = 210 kg/cm²?",
            "¿Cómo genero la tabla de planificación de concreto (m³) y acero (kg) en Revit 2026?"
        ],
        "AutoCAD Civil 3D": [
            "¿Cómo calculo el radio mínimo y peralte según el Manual DG-2018 para Vd = 50 km/h?",
            "¿Cuáles son los pasos para crear la obra lineal (Corridor) y calcular corte y relleno en Civil 3D?",
            "¿Qué pendiente mínima de drenaje y distancia de visibilidad de parada exige la DG-2018?"
        ],
        "S10 Costos": [
            "¿Cómo calculo el aporte unitario (hh) de una cuadrilla CAPECO para concreto en zapatas (25 m³/día)?",
            "¿Qué porcentajes de desperdicio y herramientas manuales (%MO) debo usar en un APU en S10?",
            "¿Cómo agrupo los monomios e índices INEI en la fórmula polinómica según D.S. 011-79-VC?"
        ],
        "Normativa RNE": [
            "¿Cuáles son los factores de reducción φ y recubrimientos mínimos de la Norma E.060?",
            "¿Cómo se calcula el cortante basal V y el límite de distorsión sísmica en la Norma E.030?",
            "¿Qué exige la Norma G.050 para excavaciones mayores a 1.50 m y trabajos en altura?"
        ]
    }
