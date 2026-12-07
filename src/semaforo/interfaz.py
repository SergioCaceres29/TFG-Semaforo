"""Interfaz del operador (tkinter): barra lateral de módulos y panel de los 3 carriles.

El análisis (CU-02, HU-07) corre en un hilo aparte (`GestorEjecucion`) y publica sus mensajes en
`InterfazPrincipal.cola`; la interfaz los lee con `after()` y solo muestra lo que recibe. La demostración (CU-06,
HU-09) la reproduce `GestorDemostracion` a ritmo de `after()` y devuelve los mismos mensajes. La interfaz no decide
nada: muestra los estados del plan elegido y las métricas que calcula `validacion.py` (RF-17). El semáforo solo tiene
sentido en la demostración: durante el análisis no hay plan (CLAUDE.md §6).
"""

from __future__ import annotations

import ctypes
import gc
import logging
import queue
import tkinter as tk
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from semaforo.modelos import (
    NUM_CARRILES,
    POSICIONES_CARRIL,
    ActualizacionCarril,
    CambioFase,
    Clase,
    CuadroCarril,
    ErrorConfiguracion,
    ErrorVideo,
    EstadoEjecucion,
    EstadoSemaforo,
    MensajeInterfaz,
    MetricasPlan,
    ProgresoEjecucion,
    Parametros,
    ResultadoAnalisis,
    ResultadoValidacion,
    TipoPlan,
    Zona,
)
from semaforo.nucleo import (
    ETIQUETAS_PARAMETROS,
    PARAMETROS_INICIALES,
    RUTA_BASE_DATOS,
    RUTA_EXPORTACIONES,
    VELOCIDADES_DEMOSTRACION,
    CarrilAnalisis,
    DetalleEjecucion,
    GestorDemostracion,
    GestorEjecucion,
    GestorZonas,
    Publicar,
    VideoCargado,
    cargar_video,
    comparar_planes,
    configurar_parametros,
    crear_gestor_zonas,
    detalle_ejecucion,
    exportar_conteos,
    listar_ejecuciones,
    nombre_exportacion,
    validar_ejecucion,
    validar_videos_carriles,
    vista_previa,
)

registro = logging.getLogger(__name__)

# --- Apariencia ----------------------------------------------------------------
FUENTE = "Segoe UI"
COLOR_FONDO = "#14161b"
COLOR_BARRA = "#0d0f13"
COLOR_TARJETA = "#1c1f26"
COLOR_SUPERFICIE = "#252932"
COLOR_SUPERFICIE_HOVER = "#2f3440"
COLOR_TEXTO = "#e8eaf0"
COLOR_TEXTO_SUAVE = "#8b93a5"
COLOR_ACENTO = "#4f8cff"
COLOR_ACENTO_HOVER = "#6b9fff"
COLOR_CARCASA = "#0a0b0e"
COLOR_VIDEO = "#101217"
COLOR_ZONA = "#38d9f5"

LUZ_ENCENDIDA = {
    EstadoSemaforo.ROJO: "#ff4d4d",
    EstadoSemaforo.AMARILLO: "#ffc233",
    EstadoSemaforo.VERDE: "#2ee66b",
}
LUZ_APAGADA = {
    EstadoSemaforo.ROJO: "#3a1717",
    EstadoSemaforo.AMARILLO: "#3a2f12",
    EstadoSemaforo.VERDE: "#123a20",
}
ORDEN_LUCES = (EstadoSemaforo.ROJO, EstadoSemaforo.AMARILLO, EstadoSemaforo.VERDE)

class EstadoReproduccion(Enum):
    """RF-16 (HU-09 CA-03): estado de la reproducción, solo de la interfaz.

    Pausar o detener la demostración no cambia `EstadoEjecucion` ni los registros.
    """

    SIN_INICIAR = "Sin reproducir"
    REPRODUCIENDO = "Reproduciendo"
    PAUSADA = "Pausada"
    DETENIDA = "Detenida"
    TERMINADA = "Terminada"


COLOR_REPRODUCCION = {
    EstadoReproduccion.SIN_INICIAR: COLOR_TEXTO_SUAVE,
    EstadoReproduccion.REPRODUCIENDO: LUZ_ENCENDIDA[EstadoSemaforo.VERDE],
    EstadoReproduccion.PAUSADA: LUZ_ENCENDIDA[EstadoSemaforo.AMARILLO],
    EstadoReproduccion.DETENIDA: LUZ_ENCENDIDA[EstadoSemaforo.ROJO],
    EstadoReproduccion.TERMINADA: COLOR_ACENTO,
}
REPRODUCCION_ACTIVA = (EstadoReproduccion.REPRODUCIENDO, EstadoReproduccion.PAUSADA)
ETIQUETA_CLASE = {Clase.AUTO: "Autos", Clase.MOTO: "Motos", Clase.CAMION: "Camiones"}

DPI_BASE = 96
RELACION_VIDEO = 16 / 9
ANCHO_SEMAFORO = 64
ALTO_SEMAFORO = 176
ANCHO_BARRA_LATERAL = 230
TAMANO_VENTANA = "1500x860"
TAMANO_MINIMO = (1200, 720)
PERIODO_COLA_MS = 50
ESPERA_CIERRE_SEG = 5.0
"""Segundos que se espera al hilo del análisis al cerrar la ventana (antes de abandonarlo)."""

# --- Editor de zonas (HU-02) -----------------------------------------------------
FRACCION_PANTALLA_EDITOR = 0.75
RADIO_VERTICE = 6
GROSOR_ZONA = 2

# --- Demostración (HU-09) ---------------------------------------------------------
DEMO_TICK_MS = 100
"""Ritmo de la reproducción: cada tic avanza el plan DEMO_TICK_MS de reloj × la velocidad (×1 o ×2)."""
ETIQUETA_PLAN = {TipoPlan.RECOMENDADO: "Recomendado", TipoPlan.FIJO: "Fijo"}
METRICAS_COMPARACION = (("verde", "Verde sin demanda (s)"), ("espera", "Espera acumulada (veh·s)"))
FILA_TOTAL = "total"

ETIQUETA_ESTADO_EJECUCION = {
    EstadoEjecucion.CREADA: "Creada",
    EstadoEjecucion.EN_EJECUCION: "En ejecución",
    EstadoEjecucion.FINALIZADA: "Finalizada",
    EstadoEjecucion.ABORTADA: "Abortada",
}
Columnas = tuple[tuple[str, str, int], ...]
"""Columnas de una tabla de Resultados: (clave, título, ancho en píxeles a 96 ppp)."""
COLUMNAS_EJECUCIONES: Columnas = (
    ("id", "N.º", 50), ("fecha", "Fecha y hora", 150), ("estado", "Estado", 100),
    *((f"carril{p}", f"Video carril {p}", 170) for p in POSICIONES_CARRIL), ("modelo", "Modelo", 90),
)
COLUMNAS_CONTEOS: Columnas = (
    ("intervalo", "Intervalo (s del video)", 150), ("carril", "Carril", 60),
    *((clase.descripcion, ETIQUETA_CLASE[clase], 80) for clase in Clase), ("demanda", "Demanda", 80),
)
COLUMNAS_EVENTOS: Columnas = (
    ("plan", "Plan", 110), ("inicio", "Inicio (s de simulación)", 150), ("carril", "Carril", 60),
    ("estado", "Estado", 90), ("duracion", "Duración (s)", 90), ("demanda", "Demanda asociada", 120),
)
COLUMNAS_VALIDACION: Columnas = (
    ("carril", "Carril", 70), ("clase", "Clase", 100), ("automatico", "Automático (ΣCa)", 130),
    ("manual", "Manual (ΣCm)", 120), ("error", "Error Σ|Ca − Cm|", 130), ("precision", "Precisión", 100),
)
META_PRECISION = 90.0
"""RNF-02: precisión del conteo ≥ 90 % frente al conteo manual."""
FILAS_TABLA_VALIDACION = 13
FILAS_TABLA_EJECUCIONES = 5
FILAS_TABLA_DETALLE = 10


@dataclass(frozen=True)
class Modulo:
    """Entrada de la barra lateral."""

    clave: str
    titulo: str
    descripcion: str


MODULOS = (
    Modulo("panel", "Panel de carriles", ""),
    Modulo("videos", "Videos y zonas",
           "Sprint 1 · HU-01, HU-02 — Carga de los tres mp4 (uno por carril) "
           "y trazado de la zona virtual sobre el primer cuadro de cada video."),
    Modulo("parametros", "Parámetros",
           "Sprint 1 · RF-10 — Umbral de demanda, umbral de confianza, intervalo "
           "de evaluación, verde mínimo, verde máximo y amarillo."),
    Modulo("analisis", "Análisis",
           "Sprint 2–3 · CU-02, HU-03, HU-04, HU-07 — Detección y conteo de los tres "
           "videos (sin semáforo); se puede cancelar sin perder los conteos guardados. "
           "Al terminar se generan los planes RECOMENDADO y FIJO (HU-05, HU-06)."),
    Modulo("demostracion", "Demostración",
           "Sprint 4 · CU-06, HU-09, RF-16, RF-17 — Reproducción del plan elegido: cada "
           "video avanza en verde o amarillo y se detiene en rojo; comparación del "
           "tiempo de verde sin demanda y la espera acumulada de ambos planes."),
    Modulo("resultados", "Resultados",
           "Sprint 1 · HU-08; Sprint 3 · RF-12; Cierre · RF-13, RF-14 — Conteos por intervalo, "
           "eventos de fase de cada plan, parámetros de cada ejecución y exportación de los conteos a CSV."),
    Modulo("validacion", "Validación",
           "Cierre · RF-15 — Carga del conteo manual y cálculo de error y "
           "precisión por carril y clase."),
)


def color_luz(luz: EstadoSemaforo, estado_actual: EstadoSemaforo) -> str:
    """RF-16: solo la luz del estado vigente se ve encendida."""
    return LUZ_ENCENDIDA[luz] if luz is estado_actual else LUZ_APAGADA[luz]


def formatear_precision(precision: float | None) -> str:
    """RF-15: precisión con un decimal y coma decimal; «—» si no está definida (sin conteo manual)."""
    return "—" if precision is None else f"{precision:.1f} %".replace(".", ",")


def formatear_tiempo(segundos: float) -> str:
    """Segundos (del video o de simulación) en formato mm:ss."""
    minutos, resto = divmod(int(segundos), 60)
    return f"{minutos:02d}:{resto:02d}"


def rectangulo_video(ancho: int, alto: int, relacion: float = RELACION_VIDEO) -> tuple[int, int, int, int]:
    """Mayor rectángulo con la relación ancho/alto dada, centrado dentro de un área de ancho × alto.

    Con la relación real del video, la imagen y la zona dibujada comparten origen y escala.
    """
    ancho_video = min(ancho, round(alto * relacion))
    alto_video = round(ancho_video / relacion)
    x = (ancho - ancho_video) // 2
    y = (alto - alto_video) // 2
    return x, y, x + ancho_video, y + alto_video


def coordenadas_lienzo(vertices: list[tuple[float, float]] | tuple[tuple[int, int], ...],
                       escala: float, origen_x: float = 0, origen_y: float = 0) -> list[float]:
    """Vértices en píxeles del video → lista plana de coordenadas del lienzo."""
    return [c for x, y in vertices for c in (origen_x + x * escala, origen_y + y * escala)]


class BotonPlano(tk.Button):
    """Botón plano con efecto al pasar el mouse; deshabilitado se ve gris."""

    def __init__(self, padre: tk.Misc, texto: str, comando: Callable[[], None],
                 primario: bool = False) -> None:
        self._fondo = COLOR_ACENTO if primario else COLOR_SUPERFICIE
        self._fondo_hover = COLOR_ACENTO_HOVER if primario else COLOR_SUPERFICIE_HOVER
        super().__init__(
            padre, text=texto, command=comando, font=(FUENTE, 10, "bold" if primario else "normal"),
            bg=self._fondo, fg=COLOR_TEXTO, activebackground=self._fondo_hover,
            activeforeground=COLOR_TEXTO, disabledforeground=COLOR_TEXTO_SUAVE,
            relief="flat", bd=0, padx=14, pady=6, cursor="hand2",
        )
        self.bind("<Enter>", lambda _evento: self._pintar(hover=True))
        self.bind("<Leave>", lambda _evento: self._pintar(hover=False))

    @property
    def habilitado(self) -> bool:
        return self["state"] != "disabled"

    def habilitar(self, habilitado: bool) -> None:
        """Activa o desactiva el botón y ajusta su color."""
        self.configure(state="normal" if habilitado else "disabled",
                       cursor="hand2" if habilitado else "arrow")
        self._pintar(hover=False)

    def _pintar(self, hover: bool) -> None:
        if not self.habilitado:
            self.configure(bg=COLOR_SUPERFICIE)
        else:
            self.configure(bg=self._fondo_hover if hover else self._fondo)


class SemaforoVisual(tk.Canvas):
    """RF-08, RF-16: semáforo de un carril con tres luces (solo en la demostración)."""

    def __init__(self, padre: tk.Misc, escala: float) -> None:
        ancho, alto = round(ANCHO_SEMAFORO * escala), round(ALTO_SEMAFORO * escala)
        super().__init__(padre, width=ancho, height=alto, bg=COLOR_TARJETA, highlightthickness=0)
        self._luces: dict[EstadoSemaforo, int] = {}
        self._halos: dict[EstadoSemaforo, int] = {}
        self._dibujar(ancho, alto, escala)
        self.mostrar_estado(EstadoSemaforo.ROJO)

    def _dibujar(self, ancho: int, alto: int, escala: float) -> None:
        margen = round(8 * escala)
        radio_borde = round(14 * escala)
        self._rectangulo_redondeado(1, 1, ancho - 1, alto - 1, radio_borde)
        diametro = ancho - 2 * margen
        separacion = (alto - 3 * diametro) / 4
        grosor_halo = max(2, round(2 * escala))
        for i, luz in enumerate(ORDEN_LUCES):
            y = separacion + i * (diametro + separacion)
            caja = (margen, y, margen + diametro, y + diametro)
            self._halos[luz] = self.create_oval(*caja, outline=COLOR_CARCASA, width=grosor_halo)
            interior = grosor_halo + round(2 * escala)
            self._luces[luz] = self.create_oval(
                caja[0] + interior, caja[1] + interior, caja[2] - interior, caja[3] - interior, width=0,
            )

    def _rectangulo_redondeado(self, x1: float, y1: float, x2: float, y2: float, r: float) -> None:
        puntos = [x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r, x2, y2 - r, x2, y2,
                  x2 - r, y2, x1 + r, y2, x1, y2, x1, y2 - r, x1, y1 + r, x1, y1]
        self.create_polygon(puntos, smooth=True, fill=COLOR_CARCASA, outline="")

    def mostrar_estado(self, estado: EstadoSemaforo) -> None:
        """Enciende la luz del estado recibido y apaga las demás."""
        for luz in ORDEN_LUCES:
            self.itemconfigure(self._luces[luz], fill=color_luz(luz, estado))
            halo = LUZ_ENCENDIDA[luz] if luz is estado else COLOR_CARCASA
            self.itemconfigure(self._halos[luz], outline=halo)


class EditorZona(tk.Toplevel):
    """HU-02 CA-01, CA-04: trazado y edición de la zona virtual sobre el primer cuadro.

    Clic izquierdo agrega un vértice (o lo arrastra si se hace sobre uno existente) y
    clic derecho lo quita. Los vértices se guardan en píxeles del video original.
    """

    def __init__(self, padre: tk.Misc, titulo: str, cuadro, zona: Zona | None,
                 al_confirmar: Callable[[Zona], bool]) -> None:
        super().__init__(padre, bg=COLOR_FONDO, padx=16, pady=16)
        self.title(titulo)
        self.transient(padre.winfo_toplevel())
        self._al_confirmar = al_confirmar
        self._alto_video, self._ancho_video = cuadro.shape[:2]
        self._escala = min(1.0, FRACCION_PANTALLA_EDITOR * self.winfo_screenwidth() / self._ancho_video,
                           FRACCION_PANTALLA_EDITOR * self.winfo_screenheight() / self._alto_video)
        self.vertices: list[tuple[float, float]] = list(zona.vertices) if zona else []
        self._arrastrado: int | None = None
        self._crear_lienzo(cuadro)
        self._crear_controles(zona.nombre_carril if zona else "")
        self._redibujar()

    def _crear_lienzo(self, cuadro) -> None:
        ancho, alto = round(self._ancho_video * self._escala), round(self._alto_video * self._escala)
        self.lienzo = tk.Canvas(self, width=ancho, height=alto, highlightthickness=0, cursor="crosshair")
        self.lienzo.pack()
        self._imagen = tk.PhotoImage(master=self, data=vista_previa(cuadro, ancho, alto), format="ppm")
        self.lienzo.create_image(0, 0, image=self._imagen, anchor="nw")
        self.lienzo.bind("<ButtonPress-1>", self._presionar)
        self.lienzo.bind("<B1-Motion>", self._arrastrar)
        self.lienzo.bind("<ButtonRelease-1>", lambda _e: setattr(self, "_arrastrado", None))
        self.lienzo.bind("<Button-3>", self._quitar_con_clic)

    def _crear_controles(self, nombre: str) -> None:
        fila = tk.Frame(self, bg=COLOR_FONDO)
        fila.pack(fill="x", pady=(12, 0))
        tk.Label(fila, text="Nombre del carril", font=(FUENTE, 10), bg=COLOR_FONDO,
                 fg=COLOR_TEXTO).pack(side="left")
        self._nombre = tk.StringVar(self, value=nombre)
        self.entrada_nombre = tk.Entry(fila, textvariable=self._nombre, font=(FUENTE, 10), width=24,
                                       bg=COLOR_SUPERFICIE, fg=COLOR_TEXTO, insertbackground=COLOR_TEXTO,
                                       relief="flat")
        self.entrada_nombre.pack(side="left", padx=(10, 0), ipady=4)
        BotonPlano(fila, "Guardar zona", self.confirmar, primario=True).pack(side="right")
        BotonPlano(fila, "Cancelar", self.destroy).pack(side="right", padx=(0, 8))
        BotonPlano(fila, "Limpiar", self._limpiar).pack(side="right", padx=(0, 8))
        tk.Label(self, text="Clic izquierdo: agregar o arrastrar vértice · Clic derecho: quitar vértice",
                 font=(FUENTE, 9), bg=COLOR_FONDO, fg=COLOR_TEXTO_SUAVE).pack(anchor="w", pady=(8, 0))

    @property
    def nombre_carril(self) -> str:
        return self._nombre.get()

    @nombre_carril.setter
    def nombre_carril(self, nombre: str) -> None:
        self._nombre.set(nombre)

    def agregar_vertice(self, x: float, y: float) -> None:
        """HU-02 CA-01: agrega un vértice (en píxeles del video) al final del polígono."""
        self.vertices.append(self._dentro_del_cuadro(x, y))
        self._redibujar()

    def mover_vertice(self, indice: int, x: float, y: float) -> None:
        """HU-02 CA-04: cambia la posición de un vértice existente."""
        self.vertices[indice] = self._dentro_del_cuadro(x, y)
        self._redibujar()

    def quitar_vertice(self, indice: int) -> None:
        """HU-02 CA-04: elimina un vértice del polígono."""
        del self.vertices[indice]
        self._redibujar()

    def confirmar(self) -> None:
        """HU-02 CA-03: entrega la zona; si es válida se cierra el editor."""
        zona = Zona(self.nombre_carril, tuple((round(x), round(y)) for x, y in self.vertices))
        if self._al_confirmar(zona):
            self.destroy()

    def _limpiar(self) -> None:
        self.vertices.clear()
        self._redibujar()

    def _dentro_del_cuadro(self, x: float, y: float) -> tuple[float, float]:
        return min(max(x, 0), self._ancho_video - 1), min(max(y, 0), self._alto_video - 1)

    def _vertice_en(self, x_lienzo: float, y_lienzo: float) -> int | None:
        radio = RADIO_VERTICE / self._escala
        x, y = x_lienzo / self._escala, y_lienzo / self._escala
        for indice, (vx, vy) in enumerate(self.vertices):
            if abs(vx - x) <= radio and abs(vy - y) <= radio:
                return indice
        return None

    def _presionar(self, evento: tk.Event) -> None:
        self._arrastrado = self._vertice_en(evento.x, evento.y)
        if self._arrastrado is None:
            self.agregar_vertice(evento.x / self._escala, evento.y / self._escala)

    def _arrastrar(self, evento: tk.Event) -> None:
        if self._arrastrado is not None:
            self.mover_vertice(self._arrastrado, evento.x / self._escala, evento.y / self._escala)

    def _quitar_con_clic(self, evento: tk.Event) -> None:
        indice = self._vertice_en(evento.x, evento.y)
        if indice is not None:
            self.quitar_vertice(indice)

    def _redibujar(self) -> None:
        self.lienzo.delete("zona")
        puntos = coordenadas_lienzo(self.vertices, self._escala)
        if len(self.vertices) >= 3:
            self.lienzo.create_polygon(puntos, outline=COLOR_ZONA, fill="", width=GROSOR_ZONA,
                                       tags=("zona", "poligono"))
        elif len(self.vertices) == 2:
            self.lienzo.create_line(puntos, fill=COLOR_ZONA, width=GROSOR_ZONA, tags="zona")
        for x, y in zip(puntos[::2], puntos[1::2]):
            self.lienzo.create_oval(x - RADIO_VERTICE, y - RADIO_VERTICE, x + RADIO_VERTICE,
                                    y + RADIO_VERTICE, fill=COLOR_ZONA, outline=COLOR_CARCASA,
                                    tags="zona")


class TarjetaCarril(tk.Frame):
    """Tarjeta de un carril: video, semáforo, conteo por clase y acciones."""

    def __init__(self, padre: tk.Misc, posicion: int, escala: float, gestor_zonas: GestorZonas,
                 al_cambiar_video: Callable[[], None],
                 nombres_otros_carriles: Callable[[int], list[str]]) -> None:
        super().__init__(padre, bg=COLOR_TARJETA, highlightthickness=2,
                         highlightbackground=COLOR_TARJETA, padx=14, pady=12)
        self.posicion = posicion
        self.ruta_video: Path | None = None
        self.video: VideoCargado | None = None
        self.id_video: int | None = None
        self.zona: Zona | None = None
        self._gestor_zonas = gestor_zonas
        self._al_cambiar_video = al_cambiar_video
        self._nombres_otros_carriles = nombres_otros_carriles
        self._imagen: tk.PhotoImage | None = None
        self._cuadro_analisis: bytes | None = None
        self.columnconfigure(0, weight=1)
        self.rowconfigure(1, weight=1)
        self._crear_encabezado()
        self._crear_cuerpo(escala)
        self._crear_datos_archivo()
        self._crear_conteos()
        self._crear_acciones()

    def _crear_encabezado(self) -> None:
        encabezado = tk.Frame(self, bg=COLOR_TARJETA)
        encabezado.grid(row=0, column=0, sticky="ew", pady=(0, 10))
        self._etiqueta_titulo = tk.Label(encabezado, text=f"Carril {self.posicion}",
                                         font=(FUENTE, 13, "bold"), bg=COLOR_TARJETA, fg=COLOR_TEXTO)
        self._etiqueta_titulo.pack(side="left")
        self._etiqueta_estado = tk.Label(encabezado, font=(FUENTE, 9, "bold"), bg=COLOR_SUPERFICIE,
                                         padx=10, pady=2)
        self._etiqueta_estado.pack(side="right")

    def _crear_cuerpo(self, escala: float) -> None:
        cuerpo = tk.Frame(self, bg=COLOR_TARJETA)
        cuerpo.grid(row=1, column=0, sticky="nsew")
        cuerpo.columnconfigure(0, weight=1)
        cuerpo.rowconfigure(0, weight=1)
        self._lienzo_video = tk.Canvas(cuerpo, bg=COLOR_TARJETA, highlightthickness=0,
                                       height=round(ALTO_SEMAFORO * escala))
        self._lienzo_video.grid(row=0, column=0, sticky="nsew", padx=(0, 12))
        self._lienzo_video.bind("<Configure>", lambda _e: self._dibujar_video())
        self.semaforo = SemaforoVisual(cuerpo, escala)
        self.semaforo.grid(row=0, column=1)

    def _crear_datos_archivo(self) -> None:
        fila = tk.Frame(self, bg=COLOR_TARJETA)
        fila.grid(row=2, column=0, sticky="ew", pady=(8, 0))
        self._etiqueta_ruta = tk.Label(fila, text="Ningún archivo seleccionado", font=(FUENTE, 8),
                                       bg=COLOR_TARJETA, fg=COLOR_TEXTO_SUAVE, anchor="w")
        self._etiqueta_ruta.pack(fill="x")
        self._etiqueta_metadatos = tk.Label(fila, text="", font=(FUENTE, 8, "bold"),
                                            bg=COLOR_TARJETA, fg=COLOR_TEXTO, anchor="w")
        self._etiqueta_metadatos.pack(fill="x")
        fila.bind("<Configure>", lambda e: self._etiqueta_ruta.configure(wraplength=e.width))

    def _crear_conteos(self) -> None:
        fila = tk.Frame(self, bg=COLOR_TARJETA)
        fila.grid(row=3, column=0, sticky="ew", pady=(12, 0))
        self._valores: dict[str, tk.Label] = {}
        etiquetas = [*ETIQUETA_CLASE.values(), "Demanda"]
        for i, nombre in enumerate(etiquetas):
            fila.columnconfigure(i, weight=1, uniform="conteo")
            celda = tk.Frame(fila, bg=COLOR_SUPERFICIE, padx=8, pady=6)
            celda.grid(row=0, column=i, sticky="ew", padx=(0 if i == 0 else 6, 0))
            tk.Label(celda, text=nombre, font=(FUENTE, 8), bg=COLOR_SUPERFICIE,
                     fg=COLOR_TEXTO_SUAVE).pack(anchor="w")
            valor = tk.Label(celda, text="—", font=(FUENTE, 15, "bold"), bg=COLOR_SUPERFICIE,
                             fg=COLOR_TEXTO)
            valor.pack(anchor="w")
            self._valores[nombre] = valor

    def _crear_acciones(self) -> None:
        fila = tk.Frame(self, bg=COLOR_TARJETA)
        fila.grid(row=4, column=0, sticky="ew", pady=(12, 0))
        self.boton_elegir = BotonPlano(fila, "Elegir mp4", self._abrir_dialogo)
        self.boton_elegir.pack(side="left")
        self.boton_cargar = BotonPlano(fila, "Cargar", self.cargar_video, primario=True)
        self.boton_cargar.habilitar(False)
        self.boton_cargar.pack(side="left", padx=(8, 0))
        fila_zona = tk.Frame(self, bg=COLOR_TARJETA)
        fila_zona.grid(row=5, column=0, sticky="ew", pady=(8, 0))
        self.boton_zona = BotonPlano(fila_zona, "Trazar zona", self.abrir_editor_zona)
        self.boton_zona.pack(side="left")
        self.boton_eliminar_zona = BotonPlano(fila_zona, "Eliminar zona", self.eliminar_zona)
        self.boton_eliminar_zona.pack(side="left", padx=(8, 0))
        self._mostrar_zona()

    @property
    def texto_titulo(self) -> str:
        return self._etiqueta_titulo.cget("text")

    @property
    def texto_ruta(self) -> str:
        return self._etiqueta_ruta.cget("text")

    @property
    def texto_metadatos(self) -> str:
        return self._etiqueta_metadatos.cget("text")

    @property
    def cuadro_analisis(self) -> bytes | None:
        """HU-07: último cuadro anotado del análisis (PPM), o None si se muestra el primer cuadro."""
        return self._cuadro_analisis

    def valor_conteo(self, nombre: str) -> str:
        """Texto de la celda de conteo «Autos», «Motos», «Camiones» o «Demanda»."""
        return self._valores[nombre].cget("text")

    def _abrir_dialogo(self) -> None:
        seleccion = filedialog.askopenfilename(
            title=f"Video del carril {self.posicion}", filetypes=[("Video MP4", "*.mp4")],
        )
        if seleccion:
            self.seleccionar_archivo(Path(seleccion))

    def seleccionar_archivo(self, ruta: Path) -> None:
        """HU-01 CA-01: muestra la ruta elegida y habilita la carga."""
        self.ruta_video = ruta
        self._etiqueta_ruta.configure(text=str(ruta))
        self.boton_cargar.habilitar(True)
        self._descartar_video()

    def cargar_video(self) -> None:
        """HU-01 CA-02..CA-04 / RNF-05: carga el mp4; si falla, avisa y la tarjeta sigue operativa."""
        if self.ruta_video is None:
            return
        try:
            self.video = cargar_video(self.ruta_video)
        except ErrorVideo as error:
            registro.warning("Carril %d: %s", self.posicion, error)
            messagebox.showerror(f"Carril {self.posicion}: video no admitido", str(error))
            return
        metadatos = self.video.metadatos
        self._etiqueta_metadatos.configure(
            text=f"{metadatos.resolucion} · {metadatos.fps:.2f} fps · "
                 f"{formatear_tiempo(metadatos.duracion)}")
        self.id_video = self._gestor_zonas.registrar_video(metadatos)
        self.zona = self._gestor_zonas.zona_guardada(self.id_video)
        self._mostrar_zona()
        self._al_cambiar_video()

    def _descartar_video(self) -> None:
        self.video = None
        self.id_video = None
        self.zona = None
        self._etiqueta_metadatos.configure(text="")
        self._mostrar_zona()
        self._al_cambiar_video()

    def abrir_editor_zona(self) -> EditorZona | None:
        """HU-02 CA-01, CA-04: abre el trazado sobre el primer cuadro con la zona vigente."""
        if self.video is None:
            return None
        return EditorZona(self, f"Zona virtual · Carril {self.posicion}", self.video.primer_cuadro,
                          self.zona, self._confirmar_zona)

    def _confirmar_zona(self, zona: Zona) -> bool:
        """HU-02 CA-02, CA-03: guarda la zona; si no es válida avisa y deja seguir editando."""
        try:
            self.zona = self._gestor_zonas.guardar_zona(
                self.id_video, zona, self._nombres_otros_carriles(self.posicion))
        except ErrorConfiguracion as error:
            messagebox.showerror(f"Carril {self.posicion}: zona no válida", str(error))
            return False
        self._mostrar_zona()
        return True

    def eliminar_zona(self) -> None:
        """HU-02 CA-04: elimina la zona de este carril sin tocar las de los demás."""
        if self.zona is None or not messagebox.askyesno(
                "Eliminar zona", f"¿Eliminar la zona «{self.zona.nombre_carril}» del carril "
                                 f"{self.posicion}?"):
            return
        try:
            self._gestor_zonas.eliminar_zona(self.id_video)
        except ErrorConfiguracion as error:
            messagebox.showerror(f"Carril {self.posicion}", str(error))
            return
        self.zona = None
        self._mostrar_zona()

    def _mostrar_zona(self) -> None:
        self._cuadro_analisis = None
        nombre = f" · {self.zona.nombre_carril}" if self.zona else ""
        self._etiqueta_titulo.configure(text=f"Carril {self.posicion}{nombre}")
        self.boton_zona.configure(text="Editar zona" if self.zona else "Trazar zona")
        self.boton_zona.habilitar(self.video is not None)
        self.boton_eliminar_zona.habilitar(self.zona is not None)
        self._dibujar_video()

    def _rectangulo(self) -> tuple[int, int, int, int]:
        """Rectángulo del lienzo que ocupa el video, con la relación real del video cargado."""
        relacion = (self.video.metadatos.ancho / self.video.metadatos.alto
                    if self.video is not None else RELACION_VIDEO)
        return rectangulo_video(self._lienzo_video.winfo_width(), self._lienzo_video.winfo_height(), relacion)

    def tamano_video(self) -> tuple[int, int]:
        """RF-09: ancho × alto disponibles para el cuadro anotado del análisis."""
        x1, y1, x2, y2 = self._rectangulo()
        return x2 - x1, y2 - y1

    def mostrar_cuadro(self, ppm: bytes) -> None:
        """HU-07 CA-01..CA-03: muestra el cuadro anotado (cajas, zona y conteo) que llega del análisis."""
        self._cuadro_analisis = ppm
        self._dibujar_video()

    def _dibujar_video(self) -> None:
        lienzo = self._lienzo_video
        lienzo.delete("all")
        x1, y1, x2, y2 = self._rectangulo()
        if self.video is not None and self._cuadro_analisis is not None:
            self._imagen = tk.PhotoImage(master=self, data=self._cuadro_analisis, format="ppm")
            lienzo.create_image((x1 + x2) / 2, (y1 + y2) / 2, image=self._imagen)
            return
        if self.video is not None and x2 - x1 > 1 and y2 - y1 > 1:
            ppm = vista_previa(self.video.primer_cuadro, x2 - x1, y2 - y1)
            self._imagen = tk.PhotoImage(master=self, data=ppm, format="ppm")
            lienzo.create_image((x1 + x2) / 2, (y1 + y2) / 2, image=self._imagen)
            if self.zona is not None:
                escala = (x2 - x1) / self.video.metadatos.ancho
                lienzo.create_polygon(coordenadas_lienzo(self.zona.vertices, escala, x1, y1),
                                      outline=COLOR_ZONA, fill="", width=GROSOR_ZONA)
            return
        lienzo.create_rectangle(x1, y1, x2, y2, fill=COLOR_VIDEO, outline=COLOR_SUPERFICIE)
        centro_x, centro_y = (x1 + x2) / 2, (y1 + y2) / 2
        if self.ruta_video is None:
            titulo, detalle = "Sin video", "Elegí el mp4 de este carril"
        else:
            titulo, detalle = self.ruta_video.name, "Presioná «Cargar» para ver el primer cuadro"
        lienzo.create_text(centro_x, centro_y - 10, text=titulo, fill=COLOR_TEXTO,
                           font=(FUENTE, 11, "bold"), width=max(x2 - x1 - 20, 1))
        lienzo.create_text(centro_x, centro_y + 14, text=detalle, fill=COLOR_TEXTO_SUAVE,
                           font=(FUENTE, 9))

    def mostrar_estado(self, estado: EstadoSemaforo) -> None:
        """HU-09 CA-02: refleja el estado del carril en el semáforo, la etiqueta y el borde."""
        color = LUZ_ENCENDIDA[estado]
        self.semaforo.mostrar_estado(estado)
        self._etiqueta_estado.configure(text=estado.value, fg=color)
        self.configure(highlightbackground=color if estado is EstadoSemaforo.VERDE else COLOR_TARJETA)

    def modo_analisis(self, activo: bool) -> None:
        """HU-07: durante el análisis no hay semáforo (CLAUDE.md §6) ni se cambian videos o zonas."""
        if activo:
            self.semaforo.grid_remove()
            self._etiqueta_estado.configure(text="ANÁLISIS", fg=COLOR_ACENTO)
            self.configure(highlightbackground=COLOR_TARJETA)
        else:
            self.semaforo.grid()
            self.mostrar_estado(EstadoSemaforo.ROJO)
        self.habilitar_edicion(not activo)

    def habilitar_edicion(self, habilitado: bool) -> None:
        """Durante el análisis y la demostración no se cambian el video ni la zona del carril."""
        self.boton_elegir.habilitar(habilitado)
        self.boton_cargar.habilitar(habilitado and self.ruta_video is not None)
        self.boton_zona.habilitar(habilitado and self.video is not None)
        self.boton_eliminar_zona.habilitar(habilitado and self.zona is not None)

    def mostrar_conteo(self, actualizacion: ActualizacionCarril) -> None:
        """RF-09 (HU-07 CA-02), HU-09 CA-02: conteo vigente por clase y demanda total del carril."""
        for clase, nombre in ETIQUETA_CLASE.items():
            self._valores[nombre].configure(text=str(actualizacion.conteo.get(clase, 0)))
        self._valores["Demanda"].configure(text=str(actualizacion.demanda))


class InterfazPrincipal(tk.Tk):
    """Ventana principal del operador (CU-01, CU-02, CU-03, CU-06)."""

    def __init__(self, gestor_zonas: GestorZonas | None = None,
                 fabrica_ejecucion: Callable[[Publicar], GestorEjecucion] | None = None,
                 ruta_base: Path | str = RUTA_BASE_DATOS) -> None:
        super().__init__()
        self._ruta_base = ruta_base
        self._gestor_zonas = gestor_zonas or crear_gestor_zonas(ruta_base)
        self._fabrica_ejecucion = fabrica_ejecucion or (lambda publicar: GestorEjecucion(publicar, ruta_base))
        self._gestor_ejecucion: GestorEjecucion | None = None
        self._demostracion = GestorDemostracion(ruta_base)
        self.id_ejecucion: int | None = None
        self.title("Semáforo inteligente · Cambyreta")
        self.geometry(TAMANO_VENTANA)
        self.minsize(*TAMANO_MINIMO)
        self.configure(bg=COLOR_FONDO)
        self.escala = self.winfo_fpixels("1i") / DPI_BASE
        self.cola: queue.Queue[MensajeInterfaz] = queue.Queue()
        self._duracion_comun: float | None = None
        self._tick_pendiente: str | None = None
        self._configurar_estilos()
        self._crear_barra_lateral()
        self._crear_contenido()
        self.mostrar_vista("panel")
        self._mostrar_reproduccion(EstadoReproduccion.SIN_INICIAR)
        self.after(PERIODO_COLA_MS, self._procesar_cola)

    # --- Construcción ---------------------------------------------------------
    def _configurar_estilos(self) -> None:
        estilo = ttk.Style(self)
        estilo.theme_use("clam")
        estilo.configure("Semaforo.Horizontal.TProgressbar", troughcolor=COLOR_SUPERFICIE,
                         background=COLOR_ACENTO, bordercolor=COLOR_SUPERFICIE,
                         lightcolor=COLOR_ACENTO, darkcolor=COLOR_ACENTO,
                         thickness=round(6 * self.escala))
        estilo.configure("Semaforo.Treeview", background=COLOR_TARJETA, fieldbackground=COLOR_TARJETA,
                         foreground=COLOR_TEXTO, bordercolor=COLOR_SUPERFICIE, font=(FUENTE, 9),
                         rowheight=round(24 * self.escala))
        estilo.map("Semaforo.Treeview", background=[("selected", COLOR_ACENTO)],
                   foreground=[("selected", COLOR_TEXTO)])
        estilo.configure("Semaforo.Treeview.Heading", background=COLOR_SUPERFICIE, foreground=COLOR_TEXTO,
                         bordercolor=COLOR_SUPERFICIE, relief="flat", font=(FUENTE, 9, "bold"))
        estilo.map("Semaforo.Treeview.Heading", background=[("active", COLOR_SUPERFICIE_HOVER)])
        estilo.configure("Semaforo.TNotebook", background=COLOR_FONDO, borderwidth=0)
        estilo.configure("Semaforo.TNotebook.Tab", background=COLOR_SUPERFICIE, foreground=COLOR_TEXTO_SUAVE,
                         padding=(14, 6), font=(FUENTE, 9))
        estilo.map("Semaforo.TNotebook.Tab", background=[("selected", COLOR_TARJETA)],
                   foreground=[("selected", COLOR_TEXTO)])

    def _crear_barra_lateral(self) -> None:
        barra = tk.Frame(self, bg=COLOR_BARRA, width=round(ANCHO_BARRA_LATERAL * self.escala))
        barra.pack(side="left", fill="y")
        barra.pack_propagate(False)
        tk.Label(barra, text="Semáforo", font=(FUENTE, 17, "bold"), bg=COLOR_BARRA,
                 fg=COLOR_TEXTO).pack(anchor="w", padx=22, pady=(24, 0))
        tk.Label(barra, text="Ruta 14 · Cambyreta", font=(FUENTE, 9), bg=COLOR_BARRA,
                 fg=COLOR_TEXTO_SUAVE).pack(anchor="w", padx=22, pady=(0, 24))
        self._entradas_menu: dict[str, tuple[tk.Frame, tk.Frame, tk.Label]] = {}
        for modulo in MODULOS:
            self._crear_entrada_menu(barra, modulo)
        tk.Label(barra, text="Prototipo · TFG UNAE", font=(FUENTE, 8), bg=COLOR_BARRA,
                 fg=COLOR_TEXTO_SUAVE).pack(side="bottom", anchor="w", padx=22, pady=18)

    def _crear_entrada_menu(self, barra: tk.Frame, modulo: Modulo) -> None:
        entrada = tk.Frame(barra, bg=COLOR_BARRA, cursor="hand2")
        entrada.pack(fill="x", padx=10, pady=1)
        indicador = tk.Frame(entrada, bg=COLOR_BARRA, width=3)
        indicador.pack(side="left", fill="y")
        texto = tk.Label(entrada, text=modulo.titulo, font=(FUENTE, 10), bg=COLOR_BARRA,
                         fg=COLOR_TEXTO_SUAVE, anchor="w", padx=12, pady=9)
        texto.pack(side="left", fill="x", expand=True)
        for widget in (entrada, texto):
            widget.bind("<Button-1>", lambda _e, clave=modulo.clave: self.mostrar_vista(clave))
            widget.bind("<Enter>", lambda _e, clave=modulo.clave: self._resaltar_menu(clave, True))
            widget.bind("<Leave>", lambda _e, clave=modulo.clave: self._resaltar_menu(clave, False))
        self._entradas_menu[modulo.clave] = (entrada, indicador, texto)

    def _crear_contenido(self) -> None:
        contenido = tk.Frame(self, bg=COLOR_FONDO, padx=24, pady=20)
        contenido.pack(side="left", fill="both", expand=True)
        encabezado = tk.Frame(contenido, bg=COLOR_FONDO)
        encabezado.pack(fill="x", pady=(0, 16))
        self._titulo_vista = tk.Label(encabezado, font=(FUENTE, 18, "bold"), bg=COLOR_FONDO,
                                      fg=COLOR_TEXTO)
        self._titulo_vista.pack(side="left")
        self._etiqueta_plan_listo = tk.Label(encabezado, text="Sin ejecución analizada", font=(FUENTE, 9),
                                             bg=COLOR_FONDO, fg=COLOR_TEXTO_SUAVE)
        self._etiqueta_plan_listo.pack(side="left", padx=18)
        self._etiqueta_ejecucion = tk.Label(encabezado, font=(FUENTE, 9, "bold"),
                                            bg=COLOR_SUPERFICIE, padx=12, pady=4)
        self._etiqueta_ejecucion.pack(side="right")
        apilado = tk.Frame(contenido, bg=COLOR_FONDO)
        apilado.pack(fill="both", expand=True)
        apilado.rowconfigure(0, weight=1)
        apilado.columnconfigure(0, weight=1)
        self._vistas: dict[str, tk.Frame] = {
            "panel": self._crear_vista_panel(apilado),
            "parametros": self._crear_vista_parametros(apilado),
            "resultados": self._crear_vista_resultados(apilado),
            "validacion": self._crear_vista_validacion(apilado),
        }
        for modulo in MODULOS:
            if modulo.clave not in self._vistas:
                self._vistas[modulo.clave] = self._crear_vista_pendiente(apilado, modulo)
        for vista in self._vistas.values():
            vista.grid(row=0, column=0, sticky="nsew")

    def _crear_vista_panel(self, padre: tk.Frame) -> tk.Frame:
        vista = tk.Frame(padre, bg=COLOR_FONDO)
        vista.rowconfigure(0, weight=1)
        self.tarjetas: dict[int, TarjetaCarril] = {}
        for i, posicion in enumerate(POSICIONES_CARRIL):
            vista.columnconfigure(i, weight=1, uniform="tarjeta")
            tarjeta = TarjetaCarril(vista, posicion, self.escala, self._gestor_zonas,
                                    self._revisar_videos, self._nombres_otros_carriles)
            tarjeta.grid(row=0, column=i, sticky="nsew", padx=(0 if i == 0 else 14, 0))
            tarjeta.mostrar_estado(EstadoSemaforo.ROJO)
            self.tarjetas[posicion] = tarjeta
        self._crear_barra_control(vista).grid(row=1, column=0, columnspan=NUM_CARRILES,
                                              sticky="ew", pady=(16, 0))
        self._crear_panel_comparacion(vista).grid(row=2, column=0, columnspan=NUM_CARRILES,
                                                  sticky="ew", pady=(12, 0))
        return vista

    def _crear_barra_control(self, padre: tk.Frame) -> tk.Frame:
        barra = tk.Frame(padre, bg=COLOR_TARJETA, padx=16, pady=12)
        fila_analisis = tk.Frame(barra, bg=COLOR_TARJETA)
        fila_analisis.pack(fill="x")
        self.boton_analizar = BotonPlano(fila_analisis, "◉  Iniciar análisis", self.iniciar_analisis,
                                         primario=True)
        self.boton_analizar.pack(side="left")
        self.boton_cancelar_analisis = BotonPlano(fila_analisis, "✕  Cancelar análisis", self.cancelar_analisis)
        self.boton_cancelar_analisis.pack(side="left", padx=(8, 0))
        self._etiqueta_tiempo = tk.Label(fila_analisis, text="00:00 / 00:00", font=(FUENTE, 11, "bold"),
                                         bg=COLOR_TARJETA, fg=COLOR_TEXTO)
        self._etiqueta_tiempo.pack(side="right")
        self._progreso = ttk.Progressbar(fila_analisis, style="Semaforo.Horizontal.TProgressbar",
                                         length=round(200 * self.escala), maximum=1.0)
        self._progreso.pack(side="right", padx=(0, 14))
        self._crear_fila_demostracion(barra).pack(fill="x", pady=(10, 0))
        self._actualizar_botones(EstadoReproduccion.SIN_INICIAR)
        return barra

    def _crear_fila_demostracion(self, padre: tk.Frame) -> tk.Frame:
        """HU-09 CA-03, CA-04: plan a reproducir, controles de reproducción y velocidad."""
        fila = tk.Frame(padre, bg=COLOR_TARJETA)
        tk.Label(fila, text="Plan", font=(FUENTE, 10), bg=COLOR_TARJETA, fg=COLOR_TEXTO_SUAVE).pack(side="left")
        self._plan = tk.StringVar(self, value=TipoPlan.RECOMENDADO.value)
        self._opciones_plan: list[tk.Radiobutton] = []
        for tipo, texto in ETIQUETA_PLAN.items():
            opcion = tk.Radiobutton(fila, text=texto, value=tipo.value, variable=self._plan, font=(FUENTE, 10),
                                    bg=COLOR_TARJETA, fg=COLOR_TEXTO, selectcolor=COLOR_SUPERFICIE,
                                    activebackground=COLOR_TARJETA, activeforeground=COLOR_TEXTO,
                                    disabledforeground=COLOR_TEXTO_SUAVE, highlightthickness=0)
            opcion.pack(side="left", padx=(8, 0))
            self._opciones_plan.append(opcion)
        self.boton_iniciar = BotonPlano(fila, "▶  Iniciar demostración", self.iniciar_demostracion,
                                        primario=True)
        self.boton_iniciar.pack(side="left", padx=(16, 0))
        self._boton_pausar = BotonPlano(fila, "⏸  Pausar", self.alternar_pausa)
        self._boton_pausar.pack(side="left", padx=(8, 0))
        self._boton_detener = BotonPlano(fila, "■  Detener", self.detener_demo)
        self._boton_detener.pack(side="left", padx=(8, 0))
        self.boton_velocidad = BotonPlano(fila, "×1", self.alternar_velocidad)
        self.boton_velocidad.pack(side="left", padx=(8, 0))
        return fila

    def _crear_panel_comparacion(self, padre: tk.Frame) -> tk.Frame:
        """HU-09 CA-05 / RF-17: métricas de ambos planes por carril y en total (menor es mejor)."""
        panel = tk.Frame(padre, bg=COLOR_TARJETA, padx=16, pady=10)
        encabezado = tk.Frame(panel, bg=COLOR_TARJETA)
        encabezado.grid(row=0, column=0, columnspan=1 + 2 * (NUM_CARRILES + 1), sticky="ew", pady=(0, 6))
        tk.Label(encabezado, text="Comparación de planes", font=(FUENTE, 11, "bold"), bg=COLOR_TARJETA,
                 fg=COLOR_TEXTO).pack(side="left")
        tk.Label(encabezado, text="sobre la ocupación registrada · menor es mejor · el amarillo no suma",
                 font=(FUENTE, 8), bg=COLOR_TARJETA, fg=COLOR_TEXTO_SUAVE).pack(side="left", padx=12)
        # Carriles y total en columnas (un par Recomendado/Fijo por cada uno) y las dos métricas en filas: la tabla
        # queda baja para no quitarle alto al video de las tarjetas.
        grupos: list[tuple[int | str, str]] = [(p, f"Carril {p}") for p in POSICIONES_CARRIL]
        grupos.append((FILA_TOTAL, "Total"))
        self.celdas_comparacion: dict[tuple[int | str, str, TipoPlan], tk.Label] = {}
        for g, (clave, texto) in enumerate(grupos):
            negrita = "bold" if clave == FILA_TOTAL else "normal"
            columna = 1 + 2 * g
            tk.Label(panel, text=texto, font=(FUENTE, 9, "bold"), bg=COLOR_TARJETA,
                     fg=COLOR_TEXTO).grid(row=1, column=columna, columnspan=2, padx=10)
            for j, tipo in enumerate(TipoPlan):
                tk.Label(panel, text=ETIQUETA_PLAN[tipo], font=(FUENTE, 8), bg=COLOR_TARJETA,
                         fg=COLOR_TEXTO_SUAVE).grid(row=2, column=columna + j, padx=10)
                for n, (metrica, _) in enumerate(METRICAS_COMPARACION, start=3):
                    celda = tk.Label(panel, text="—", font=(FUENTE, 10, negrita), bg=COLOR_TARJETA,
                                     fg=COLOR_TEXTO)
                    celda.grid(row=n, column=columna + j, padx=10)
                    self.celdas_comparacion[(clave, metrica, tipo)] = celda
        for n, (_, titulo) in enumerate(METRICAS_COMPARACION, start=3):
            tk.Label(panel, text=titulo, font=(FUENTE, 9), bg=COLOR_TARJETA, fg=COLOR_TEXTO,
                     anchor="w").grid(row=n, column=0, sticky="w", padx=(0, 12))
        return panel

    def _crear_vista_parametros(self, padre: tk.Frame) -> tk.Frame:
        """RF-10: formulario con los seis parámetros de la ejecución."""
        vista = tk.Frame(padre, bg=COLOR_FONDO)
        tarjeta = tk.Frame(vista, bg=COLOR_TARJETA, padx=28, pady=24)
        tarjeta.pack(anchor="nw")
        tk.Label(tarjeta, text="Se aplican a la próxima ejecución.", font=(FUENTE, 10),
                 bg=COLOR_TARJETA, fg=COLOR_TEXTO_SUAVE).grid(row=0, column=0, columnspan=2,
                                                              sticky="w", pady=(0, 14))
        self.campos_parametros: dict[str, tk.Entry] = {}
        for fila, (campo, etiqueta) in enumerate(ETIQUETAS_PARAMETROS.items(), start=1):
            tk.Label(tarjeta, text=etiqueta, font=(FUENTE, 10), bg=COLOR_TARJETA,
                     fg=COLOR_TEXTO).grid(row=fila, column=0, sticky="w", pady=4, padx=(0, 18))
            entrada = tk.Entry(tarjeta, width=10, font=(FUENTE, 10), bg=COLOR_SUPERFICIE,
                               fg=COLOR_TEXTO, insertbackground=COLOR_TEXTO, relief="flat")
            entrada.grid(row=fila, column=1, sticky="w", pady=4, ipady=3)
            self.campos_parametros[campo] = entrada
        acciones = tk.Frame(tarjeta, bg=COLOR_TARJETA)
        acciones.grid(row=len(ETIQUETAS_PARAMETROS) + 1, column=0, columnspan=2, sticky="w",
                      pady=(16, 0))
        BotonPlano(acciones, "Guardar parámetros", self.guardar_parametros,
                   primario=True).pack(side="left")
        self._estado_parametros = tk.Label(acciones, font=(FUENTE, 9), bg=COLOR_TARJETA,
                                           fg=COLOR_TEXTO_SUAVE)
        self._estado_parametros.pack(side="left", padx=14)
        self._parametros = PARAMETROS_INICIALES
        self._mostrar_parametros(self._parametros)
        return vista

    @property
    def parametros(self) -> Parametros:
        """RF-10: parámetros vigentes para la próxima ejecución."""
        return self._parametros

    def guardar_parametros(self) -> None:
        """RF-10 (CP-10): guarda los válidos; ante uno inválido avisa y conserva los anteriores."""
        textos = {campo: entrada.get() for campo, entrada in self.campos_parametros.items()}
        try:
            self._parametros = configurar_parametros(textos)
        except ErrorConfiguracion as error:
            registro.warning("%s", error)
            messagebox.showerror("Parámetro inválido", str(error))
            return
        self._mostrar_parametros(self._parametros)
        self._estado_parametros.configure(text="Parámetros guardados",
                                          fg=LUZ_ENCENDIDA[EstadoSemaforo.VERDE])

    def _mostrar_parametros(self, parametros: Parametros) -> None:
        for campo, entrada in self.campos_parametros.items():
            entrada.delete(0, "end")
            entrada.insert(0, str(getattr(parametros, campo)))

    def _crear_vista_resultados(self, padre: tk.Frame) -> tk.Frame:
        """CU-03: ejecuciones guardadas y, de la elegida, parámetros y videos (RF-13), conteos (HU-08) y eventos de
        fase de ambos planes (RF-12). Solo lectura."""
        vista = tk.Frame(padre, bg=COLOR_FONDO)
        vista.columnconfigure(1, weight=1)
        vista.rowconfigure(1, weight=1)
        lista = tk.Frame(vista, bg=COLOR_TARJETA, padx=16, pady=12)
        lista.grid(row=0, column=0, columnspan=2, sticky="ew")
        encabezado = tk.Frame(lista, bg=COLOR_TARJETA)
        encabezado.pack(fill="x", pady=(0, 8))
        tk.Label(encabezado, text="Ejecuciones guardadas", font=(FUENTE, 11, "bold"), bg=COLOR_TARJETA,
                 fg=COLOR_TEXTO).pack(side="left")
        tk.Label(encabezado, text="elegí una para ver lo registrado · la más reciente primero", font=(FUENTE, 8),
                 bg=COLOR_TARJETA, fg=COLOR_TEXTO_SUAVE).pack(side="left", padx=12)
        BotonPlano(encabezado, "⟳  Actualizar", self.actualizar_resultados).pack(side="right")
        BotonPlano(encabezado, "⤓  Exportar CSV", self.exportar_csv).pack(side="right", padx=(0, 8))
        self.tabla_ejecuciones = self._crear_tabla(lista, COLUMNAS_EJECUCIONES, FILAS_TABLA_EJECUCIONES)
        self.tabla_ejecuciones.bind("<<TreeviewSelect>>", lambda _evento: self._mostrar_detalle_seleccionado())

        tarjeta = tk.Frame(vista, bg=COLOR_TARJETA, padx=20, pady=14)
        tarjeta.grid(row=1, column=0, sticky="nsw", pady=(12, 0), padx=(0, 12))
        tk.Label(tarjeta, text="Parámetros de la ejecución", font=(FUENTE, 11, "bold"), bg=COLOR_TARJETA,
                 fg=COLOR_TEXTO).grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 10))
        filas = [("fecha_hora", "Fecha y hora"), ("estado", "Estado"), ("version_modelo", "Versión del modelo"),
                 *((f"video_{p}", f"Video carril {p}") for p in POSICIONES_CARRIL), *ETIQUETAS_PARAMETROS.items()]
        self.textos_resultado: dict[str, tk.Label] = {}
        for fila, (campo, etiqueta) in enumerate(filas, start=1):
            tk.Label(tarjeta, text=etiqueta, font=(FUENTE, 9), bg=COLOR_TARJETA,
                     fg=COLOR_TEXTO_SUAVE).grid(row=fila, column=0, sticky="w", pady=2, padx=(0, 16))
            valor = tk.Label(tarjeta, text="—", font=(FUENTE, 9, "bold"), bg=COLOR_TARJETA, fg=COLOR_TEXTO)
            valor.grid(row=fila, column=1, sticky="w", pady=2)
            self.textos_resultado[campo] = valor

        cuaderno = ttk.Notebook(vista, style="Semaforo.TNotebook")
        cuaderno.grid(row=1, column=1, sticky="nsew", pady=(12, 0))
        tablas = []
        for titulo, columnas in (("Conteos por intervalo", COLUMNAS_CONTEOS), ("Eventos de fase", COLUMNAS_EVENTOS)):
            marco = tk.Frame(cuaderno, bg=COLOR_TARJETA, padx=8, pady=8)
            tablas.append(self._crear_tabla(marco, columnas, FILAS_TABLA_DETALLE))
            cuaderno.add(marco, text=titulo)
        self.tabla_conteos, self.tabla_eventos = tablas
        self._id_detalle: int | None = None
        return vista

    def _crear_tabla(self, padre: tk.Frame, columnas: Columnas, filas: int) -> ttk.Treeview:
        marco = tk.Frame(padre, bg=COLOR_TARJETA)
        marco.pack(fill="both", expand=True)
        tabla = ttk.Treeview(marco, columns=[clave for clave, _, _ in columnas], show="headings", height=filas,
                             style="Semaforo.Treeview", selectmode="browse")
        for clave, titulo, ancho in columnas:
            tabla.heading(clave, text=titulo)
            tabla.column(clave, width=round(ancho * self.escala), anchor="center")
        barra = ttk.Scrollbar(marco, orient="vertical", command=tabla.yview)
        tabla.configure(yscrollcommand=barra.set)
        tabla.pack(side="left", fill="both", expand=True)
        barra.pack(side="right", fill="y")
        return tabla

    @property
    def ejecucion_resultados(self) -> int | None:
        """CU-03: ejecución elegida en la vista Resultados (None si no hay ninguna)."""
        seleccion = self.tabla_ejecuciones.selection()
        return int(seleccion[0]) if seleccion else None

    def actualizar_resultados(self) -> None:
        """CU-03, RF-13: vuelve a leer las ejecuciones guardadas; conserva la elegida si sigue existiendo."""
        elegida = self.ejecucion_resultados
        resumenes = listar_ejecuciones(self._ruta_base)
        self.tabla_ejecuciones.delete(*self.tabla_ejecuciones.get_children())
        for resumen in resumenes:
            self.tabla_ejecuciones.insert("", "end", iid=str(resumen.id_ejecucion), values=(
                resumen.id_ejecucion, resumen.fecha_hora.replace("T", " "), ETIQUETA_ESTADO_EJECUCION[resumen.estado],
                *(resumen.videos.get(p, "—") for p in POSICIONES_CARRIL), resumen.version_modelo))
        self._mostrar_detalle(None)
        ids = [resumen.id_ejecucion for resumen in resumenes]
        if ids:
            self.seleccionar_ejecucion(elegida if elegida in ids else ids[0])

    def seleccionar_ejecucion(self, id_ejecucion: int) -> None:
        """CU-03: elige una ejecución de la lista y muestra lo registrado."""
        iid = str(id_ejecucion)
        self.tabla_ejecuciones.selection_set(iid)
        self.tabla_ejecuciones.see(iid)
        self._mostrar_detalle_seleccionado()

    def exportar_csv(self, ruta: Path | str | None = None) -> None:
        """RF-14: guarda los conteos de la ejecución elegida en un CSV; sin `ruta`, la pide con el diálogo."""
        id_ejecucion = self.ejecucion_resultados
        if id_ejecucion is None:
            messagebox.showwarning("Exportar CSV", "No hay ninguna ejecución elegida.")
            return
        if ruta is None:
            RUTA_EXPORTACIONES.mkdir(parents=True, exist_ok=True)
            ruta = filedialog.asksaveasfilename(
                title=f"Exportar los conteos de la ejecución {id_ejecucion}", initialdir=RUTA_EXPORTACIONES.resolve(),
                initialfile=nombre_exportacion(id_ejecucion), defaultextension=".csv",
                filetypes=[("CSV (separado por punto y coma)", "*.csv")])
            if not ruta:
                return  # el operador cerró el diálogo
        try:
            filas = exportar_conteos(id_ejecucion, ruta, self._ruta_base)
        except (OSError, ErrorConfiguracion) as error:  # p. ej. el archivo está abierto en Excel
            registro.warning("%s", error)
            messagebox.showerror("Exportar CSV", f"No se pudo guardar el archivo:\n{error}")
            return
        messagebox.showinfo("Exportar CSV", f"Ejecución {id_ejecucion}: {filas} filas de conteo guardadas en\n{ruta}")

    def _mostrar_detalle_seleccionado(self) -> None:
        id_ejecucion = self.ejecucion_resultados
        if id_ejecucion is None or id_ejecucion == self._id_detalle:
            return  # <<TreeviewSelect>> llega también después de seleccionar desde el código: no se relee
        try:
            detalle = detalle_ejecucion(id_ejecucion, self._ruta_base)
        except ErrorConfiguracion as error:
            registro.warning("%s", error)
            messagebox.showerror("Resultados", str(error))
            return
        self._mostrar_detalle(detalle)

    def _mostrar_detalle(self, detalle: DetalleEjecucion | None) -> None:
        self._id_detalle = None if detalle is None else detalle.resumen.id_ejecucion
        for tabla in (self.tabla_conteos, self.tabla_eventos):
            tabla.delete(*tabla.get_children())
        if detalle is None:
            for etiqueta in self.textos_resultado.values():
                etiqueta.configure(text="—")
            return
        resumen = detalle.resumen
        valores = {"fecha_hora": resumen.fecha_hora.replace("T", " "),
                   "estado": ETIQUETA_ESTADO_EJECUCION[resumen.estado], "version_modelo": resumen.version_modelo,
                   **{f"video_{p}": resumen.videos.get(p, "—") for p in POSICIONES_CARRIL},
                   **{campo: str(getattr(resumen.parametros, campo)) for campo in ETIQUETAS_PARAMETROS}}
        for campo, etiqueta in self.textos_resultado.items():
            etiqueta.configure(text=valores[campo])
        for inicio, fin, posicion, cantidades in detalle.conteos:
            self.tabla_conteos.insert("", "end", values=(
                f"{inicio:g} – {fin:g}", posicion, *(cantidades[clase] for clase in Clase), sum(cantidades.values())))
        for tipo, eventos in detalle.planes.items():
            for evento in eventos:
                self.tabla_eventos.insert("", "end", values=(
                    ETIQUETA_PLAN[tipo], evento.marca_tiempo, evento.posicion, evento.estado.value.capitalize(),
                    evento.duracion, evento.demanda_asociada))

    def _crear_vista_validacion(self, padre: tk.Frame) -> tk.Frame:
        """RF-15: conteo manual de la ejecución elegida en Resultados; error y precisión por carril y clase."""
        vista = tk.Frame(padre, bg=COLOR_FONDO)
        tarjeta = tk.Frame(vista, bg=COLOR_TARJETA, padx=20, pady=14)
        tarjeta.pack(fill="x")
        self.etiqueta_validacion = tk.Label(tarjeta, font=(FUENTE, 11, "bold"), bg=COLOR_TARJETA, fg=COLOR_TEXTO)
        self.etiqueta_validacion.pack(anchor="w")
        tk.Label(tarjeta, justify="left", font=(FUENTE, 9), bg=COLOR_TARJETA, fg=COLOR_TEXTO_SUAVE,
                 text="1. En Resultados, elegí la ejecución y exportá sus conteos a CSV.\n"
                      "2. En ese archivo reemplazá la columna «cantidad» por el conteo manual: vehículos de cada clase "
                      "dentro de la zona en el cuadro de cierre de cada intervalo (mismo criterio que el sistema).\n"
                      "3. Cargalo acá. Se compara intervalo por intervalo y se guardan el conteo manual y las métricas."
                 ).pack(anchor="w", pady=(6, 10))
        acciones = tk.Frame(tarjeta, bg=COLOR_TARJETA)
        acciones.pack(fill="x")
        BotonPlano(acciones, "Cargar conteo manual y validar…", self.validar, primario=True).pack(side="left")
        self.resumen_validacion = tk.Label(acciones, font=(FUENTE, 9, "bold"), bg=COLOR_TARJETA,
                                           fg=COLOR_TEXTO_SUAVE, justify="left")
        self.resumen_validacion.pack(side="left", padx=14)
        marco = tk.Frame(vista, bg=COLOR_TARJETA, padx=8, pady=8)
        marco.pack(fill="both", expand=True, pady=(12, 0))
        self.tabla_validacion = self._crear_tabla(marco, COLUMNAS_VALIDACION, FILAS_TABLA_VALIDACION)
        return vista

    def _mostrar_ejecucion_a_validar(self) -> None:
        id_ejecucion = self.ejecucion_resultados
        self.etiqueta_validacion.configure(
            text="Sin ejecuciones guardadas" if id_ejecucion is None
            else f"Ejecución {id_ejecucion} (la elegida en Resultados)")

    def validar(self, ruta: Path | str | None = None) -> None:
        """RF-15 (CP-15): carga el conteo manual de la ejecución elegida y muestra error y precisión."""
        id_ejecucion = self.ejecucion_resultados
        if id_ejecucion is None:
            messagebox.showwarning("Validación", "No hay ninguna ejecución para validar.")
            return
        if ruta is None:
            ruta = filedialog.askopenfilename(
                title=f"Conteo manual de la ejecución {id_ejecucion}", initialdir=RUTA_EXPORTACIONES.resolve(),
                filetypes=[("CSV (separado por punto y coma)", "*.csv")])
            if not ruta:
                return  # el operador cerró el diálogo
        try:
            resultado = validar_ejecucion(id_ejecucion, ruta, self._ruta_base)
        except ErrorConfiguracion as error:
            registro.warning("%s", error)
            messagebox.showerror("Conteo manual no válido", str(error))
            return
        self._mostrar_validacion(resultado)

    def _mostrar_validacion(self, resultado: ResultadoValidacion) -> None:
        self.tabla_validacion.delete(*self.tabla_validacion.get_children())
        for metrica in (*resultado.metricas, resultado.total):
            self.tabla_validacion.insert("", "end", values=(
                "Total" if metrica.posicion is None else metrica.posicion,
                "" if metrica.clase is None else ETIQUETA_CLASE[metrica.clase],
                metrica.automatico, metrica.manual, metrica.error, formatear_precision(metrica.precision)))
        precision = resultado.total.precision
        texto = (f"{resultado.intervalos_comparados} intervalos comparados · precisión total "
                 f"{formatear_precision(precision)} (meta RNF-02: ≥ {META_PRECISION:g} %)")
        if resultado.intervalos_sin_par:
            texto += f"\n{resultado.intervalos_sin_par} intervalos del conteo manual no tienen conteo automático"
        cumple = precision is not None and precision >= META_PRECISION
        self.resumen_validacion.configure(
            text=texto, fg=LUZ_ENCENDIDA[EstadoSemaforo.VERDE if cumple else EstadoSemaforo.ROJO])

    def _crear_vista_pendiente(self, padre: tk.Frame, modulo: Modulo) -> tk.Frame:
        vista = tk.Frame(padre, bg=COLOR_FONDO)
        tarjeta = tk.Frame(vista, bg=COLOR_TARJETA, padx=28, pady=24)
        tarjeta.pack(fill="x", anchor="n")
        tk.Label(tarjeta, text="Módulo en desarrollo", font=(FUENTE, 9, "bold"), bg=COLOR_TARJETA,
                 fg=LUZ_ENCENDIDA[EstadoSemaforo.AMARILLO]).pack(anchor="w")
        tk.Label(tarjeta, text=modulo.titulo, font=(FUENTE, 15, "bold"), bg=COLOR_TARJETA,
                 fg=COLOR_TEXTO).pack(anchor="w", pady=(6, 4))
        tk.Label(tarjeta, text=modulo.descripcion, font=(FUENTE, 10), bg=COLOR_TARJETA,
                 fg=COLOR_TEXTO_SUAVE, justify="left",
                 wraplength=round(720 * self.escala)).pack(anchor="w")
        return vista

    # --- Navegación -----------------------------------------------------------
    def mostrar_vista(self, clave: str) -> None:
        """Muestra el módulo elegido en la barra lateral."""
        self._vista_actual = clave
        if clave in ("resultados", "validacion"):
            self.actualizar_resultados()  # CU-03: siempre lo último guardado (p. ej. tras un análisis)
        if clave == "validacion":
            self._mostrar_ejecucion_a_validar()
        self._vistas[clave].tkraise()
        titulos = {m.clave: m.titulo for m in MODULOS}
        self._titulo_vista.configure(text=titulos[clave])
        for otra in self._entradas_menu:
            self._resaltar_menu(otra, False)

    def _resaltar_menu(self, clave: str, hover: bool) -> None:
        entrada, indicador, texto = self._entradas_menu[clave]
        activa = clave == self._vista_actual
        fondo = COLOR_SUPERFICIE if activa or hover else COLOR_BARRA
        entrada.configure(bg=fondo)
        texto.configure(bg=fondo, fg=COLOR_TEXTO if activa or hover else COLOR_TEXTO_SUAVE,
                        font=(FUENTE, 10, "bold" if activa else "normal"))
        indicador.configure(bg=COLOR_ACENTO if activa else fondo)

    # --- Recepción de mensajes del núcleo ---------------------------------------
    def _procesar_cola(self) -> None:
        self.procesar_mensajes()
        self.after(PERIODO_COLA_MS, self._procesar_cola)

    def procesar_mensajes(self) -> None:
        """Vacía la cola en el hilo de tkinter (nunca se tocan widgets desde otro hilo).

        De los cuadros acumulados de un carril solo se dibuja el último: si el análisis va más rápido que la
        pantalla, se saltan imágenes pero nunca conteos ni avisos.
        """
        mensajes: list[MensajeInterfaz] = []
        try:
            while True:
                mensajes.append(self.cola.get_nowait())
        except queue.Empty:
            pass
        ultimo_cuadro = {m.posicion: i for i, m in enumerate(mensajes) if isinstance(m, CuadroCarril)}
        for i, mensaje in enumerate(mensajes):
            if not isinstance(mensaje, CuadroCarril) or ultimo_cuadro[mensaje.posicion] == i:
                self._aplicar_mensaje(mensaje)

    def _aplicar_mensaje(self, mensaje: MensajeInterfaz) -> None:
        match mensaje:
            case CambioFase(estados=estados):
                self.mostrar_estados(estados)
            case ActualizacionCarril():
                self.tarjetas[mensaje.posicion].mostrar_conteo(mensaje)
            case CuadroCarril():
                self.tarjetas[mensaje.posicion].mostrar_cuadro(mensaje.ppm)
            case ProgresoEjecucion():
                self._mostrar_progreso(mensaje)
            case ResultadoAnalisis():
                self._terminar_analisis(mensaje)

    def mostrar_estados(self, estados: dict[int, EstadoSemaforo]) -> None:
        """HU-09 CA-02: punto de conexión con el plan; muestra el estado de cada carril."""
        for posicion, estado in estados.items():
            self.tarjetas[posicion].mostrar_estado(estado)

    def _mostrar_progreso(self, progreso: ProgresoEjecucion) -> None:
        self._etiqueta_tiempo.configure(
            text=f"{formatear_tiempo(progreso.marca_tiempo)} / {formatear_tiempo(progreso.duracion)}")
        self._progreso.configure(value=progreso.marca_tiempo / progreso.duracion if progreso.duracion else 0)

    @property
    def estado_reproduccion(self) -> EstadoReproduccion:
        """RF-16: estado actual de la reproducción de la demostración."""
        return self._estado_reproduccion

    def _mostrar_reproduccion(self, estado: EstadoReproduccion) -> None:
        self._etiqueta_ejecucion.configure(text=f"●  {estado.value}",
                                           fg=COLOR_REPRODUCCION[estado])
        self._actualizar_botones(estado)

    def _actualizar_botones(self, estado: EstadoReproduccion) -> None:
        self._estado_reproduccion = estado
        activa = estado in REPRODUCCION_ACTIVA
        analizando = self._gestor_ejecucion is not None
        libre = not activa and not analizando
        self.boton_analizar.habilitar(libre and self._duracion_comun is not None)
        self.boton_cancelar_analisis.habilitar(analizando)
        self.boton_iniciar.habilitar(libre and self.id_ejecucion is not None)
        for opcion in self._opciones_plan:
            opcion.configure(state="normal" if libre else "disabled")  # HU-09 CA-04: se elige antes de iniciar
        self._boton_pausar.habilitar(activa)
        self._boton_pausar.configure(
            text="▶  Reanudar" if estado is EstadoReproduccion.PAUSADA else "⏸  Pausar")
        self._boton_detener.habilitar(activa)

    def destroy(self) -> None:
        """Cierra la base de datos junto con la ventana; un análisis en curso se cancela (queda Abortado)."""
        if self._gestor_ejecucion is not None:
            self._gestor_ejecucion.cancelar()
            self._gestor_ejecucion.esperar(ESPERA_CIERRE_SEG)
        self._cancelar_tick()
        self._demostracion.cerrar()
        self._gestor_zonas.cerrar()
        super().destroy()

    # --- Videos y zonas de los carriles ------------------------------------------
    def _nombres_otros_carriles(self, posicion: int) -> list[str]:
        """HU-02 CA-02: nombres ya usados por los otros carriles."""
        return [t.zona.nombre_carril for p, t in self.tarjetas.items()
                if p != posicion and t.zona is not None]

    def _revisar_videos(self) -> None:
        """HU-01 CA-05, CA-06: Iniciar se habilita solo con 3 videos de iguales fps."""
        cargados = {p: t.video.metadatos for p, t in self.tarjetas.items() if t.video is not None}
        self._mostrar_ejecucion(None)  # con otros videos, los planes anteriores ya no corresponden
        self._duracion_comun = None
        if len(cargados) == NUM_CARRILES:
            try:
                self._duracion_comun = validar_videos_carriles(cargados)
            except ErrorVideo as error:
                registro.warning("%s", error)
                messagebox.showerror("Videos incompatibles", str(error))
        duracion = self._duracion_comun or 0
        self._etiqueta_tiempo.configure(text=f"00:00 / {formatear_tiempo(duracion)}")
        self._actualizar_botones(self._estado_reproduccion)

    # --- Análisis (CU-02, HU-07) ---------------------------------------------------
    def iniciar_analisis(self) -> None:
        """CU-02, HU-07: analiza los tres videos en un hilo aparte y muestra sus cuadros anotados (sin semáforo)."""
        carriles = {p: CarrilAnalisis(t.video.metadatos, t.id_video, t.zona)
                    for p, t in self.tarjetas.items() if t.video is not None}
        if len(carriles) < NUM_CARRILES:
            return
        gestor = self._fabrica_ejecucion(self.cola.put)
        gc.collect()  # libera aquí las imágenes de ventanas cerradas: tkinter falla si se liberan desde otro hilo
        try:
            gestor.iniciar(carriles, self._parametros, {p: t.tamano_video() for p, t in self.tarjetas.items()})
        except (ErrorVideo, ErrorConfiguracion) as error:
            registro.warning("%s", error)
            messagebox.showerror("No se puede iniciar el análisis", str(error))
            return
        self._gestor_ejecucion = gestor
        self._mostrar_analisis(True)

    def cancelar_analisis(self) -> None:
        """CU-02: pide cancelar; al confirmarse llega el resultado Abortada (los conteos guardados se conservan)."""
        if self._gestor_ejecucion is not None:
            self._gestor_ejecucion.cancelar()
            self.boton_cancelar_analisis.habilitar(False)

    def _mostrar_analisis(self, en_curso: bool) -> None:
        for tarjeta in self.tarjetas.values():
            tarjeta.modo_analisis(en_curso)
        if en_curso:
            self._etiqueta_ejecucion.configure(text="●  Analizando", fg=COLOR_ACENTO)
            self._actualizar_botones(self._estado_reproduccion)
        else:
            self._mostrar_reproduccion(self._estado_reproduccion)

    def _terminar_analisis(self, resultado: ResultadoAnalisis) -> None:
        """CU-02: Finalizada (planes generados) o Abortada (se informa que el análisis se interrumpió)."""
        self._gestor_ejecucion = None
        if resultado.estado is EstadoEjecucion.FINALIZADA:
            self._mostrar_ejecucion(resultado.id_ejecucion)
            self._mostrar_analisis(False)
            messagebox.showinfo(f"Ejecución {resultado.id_ejecucion}", resultado.detalle)
        else:
            self._mostrar_analisis(False)
            messagebox.showwarning(f"Ejecución {resultado.id_ejecucion}: análisis interrumpido", resultado.detalle)

    # --- Demostración y comparación (CU-06, HU-09) -------------------------------------
    def _mostrar_ejecucion(self, id_ejecucion: int | None) -> None:
        """HU-09: la ejecución cuyos planes se pueden reproducir y comparar (None si no hay)."""
        self.id_ejecucion = id_ejecucion
        if id_ejecucion is None:
            self._etiqueta_plan_listo.configure(text="Sin ejecución analizada")
        else:
            self._etiqueta_plan_listo.configure(text=f"Ejecución {id_ejecucion} · planes RECOMENDADO y FIJO listos")
            try:
                self.mostrar_comparacion(comparar_planes(id_ejecucion, self._ruta_base))
            except ErrorConfiguracion as error:
                registro.warning("%s", error)
                messagebox.showerror("Comparación de planes", str(error))
        self._actualizar_botones(self._estado_reproduccion)

    def mostrar_comparacion(self, metricas: dict[TipoPlan, MetricasPlan]) -> None:
        """HU-09 CA-05 / RF-17: completa la tabla; resalta en verde el plan con el menor valor de cada fila."""
        valores: dict[tuple[int | str, str], dict[TipoPlan, int]] = {}
        for tipo, m in metricas.items():
            for posicion in POSICIONES_CARRIL:
                valores.setdefault((posicion, "verde"), {})[tipo] = m.verde_sin_demanda[posicion]
                valores.setdefault((posicion, "espera"), {})[tipo] = m.espera_acumulada[posicion]
            valores.setdefault((FILA_TOTAL, "verde"), {})[tipo] = m.total_verde_sin_demanda
            valores.setdefault((FILA_TOTAL, "espera"), {})[tipo] = m.total_espera_acumulada
        for (fila, metrica), por_plan in valores.items():
            menor = min(por_plan.values())
            empate = len(set(por_plan.values())) == 1
            for tipo, valor in por_plan.items():
                color = LUZ_ENCENDIDA[EstadoSemaforo.VERDE] if valor == menor and not empate else COLOR_TEXTO
                self.celdas_comparacion[(fila, metrica, tipo)].configure(text=str(valor), fg=color)

    def texto_comparacion(self, fila: int | str, metrica: str, tipo: TipoPlan) -> str:
        """Texto de una celda de la tabla de comparación (fila = posición del carril o FILA_TOTAL)."""
        return self.celdas_comparacion[(fila, metrica, tipo)].cget("text")

    @property
    def plan_elegido(self) -> TipoPlan:
        """HU-09 CA-04: plan que se reproducirá al iniciar."""
        return TipoPlan(self._plan.get())

    def elegir_plan(self, tipo: TipoPlan) -> None:
        """HU-09 CA-04: el operador elige el plan RECOMENDADO o el FIJO antes de iniciar."""
        self._plan.set(tipo.value)

    def iniciar_demostracion(self) -> None:
        """HU-09 CA-01, CA-04 / RF-16: reproduce desde el inicio el plan elegido, sin modelo y sin escribir."""
        if self.id_ejecucion is None:
            return
        carriles = {p: CarrilAnalisis(t.video.metadatos, t.id_video, t.zona) for p, t in self.tarjetas.items()}
        try:
            mensajes = self._demostracion.cargar_plan(self.id_ejecucion, self.plan_elegido, carriles,
                                                      {p: t.tamano_video() for p, t in self.tarjetas.items()})
        except (ErrorVideo, ErrorConfiguracion) as error:
            registro.warning("%s", error)
            messagebox.showerror("No se puede iniciar la demostración", str(error))
            return
        for tarjeta in self.tarjetas.values():
            tarjeta.habilitar_edicion(False)
        self._aplicar_mensajes(mensajes)
        self._mostrar_reproduccion(EstadoReproduccion.REPRODUCIENDO)
        self._programar_tick()

    def avanzar_demostracion(self) -> None:
        """RF-16: un tic de la reproducción (DEMO_TICK_MS de reloj × velocidad); al llegar al final termina."""
        self._aplicar_mensajes(self._demostracion.avanzar(DEMO_TICK_MS / 1000))
        if self._demostracion.terminado:
            self._terminar_reproduccion(EstadoReproduccion.TERMINADA)

    def _aplicar_mensajes(self, mensajes: list[MensajeInterfaz]) -> None:
        for mensaje in mensajes:
            self._aplicar_mensaje(mensaje)

    def _programar_tick(self) -> None:
        self._tick_pendiente = self.after(DEMO_TICK_MS, self._tick_demo)

    def _tick_demo(self) -> None:
        self._tick_pendiente = None
        if self._estado_reproduccion is not EstadoReproduccion.REPRODUCIENDO:
            return
        self.avanzar_demostracion()
        if self._estado_reproduccion is EstadoReproduccion.REPRODUCIENDO:
            self._programar_tick()

    def _cancelar_tick(self) -> None:
        if self._tick_pendiente is not None:
            self.after_cancel(self._tick_pendiente)
            self._tick_pendiente = None

    def alternar_pausa(self) -> None:
        """HU-09 CA-03: pausa o reanuda la reproducción sin tocar la ejecución ni la base."""
        if self._estado_reproduccion is EstadoReproduccion.REPRODUCIENDO:
            self._cancelar_tick()
            self._mostrar_reproduccion(EstadoReproduccion.PAUSADA)
        elif self._estado_reproduccion is EstadoReproduccion.PAUSADA:
            self._mostrar_reproduccion(EstadoReproduccion.REPRODUCIENDO)
            self._programar_tick()

    def detener_demo(self) -> None:
        """HU-09 CA-03: detiene la reproducción sin tocar la ejecución ni la base."""
        self._terminar_reproduccion(EstadoReproduccion.DETENIDA)

    def alternar_velocidad(self) -> None:
        """HU-09 CA-03: alterna entre velocidad normal (×1) y doble (×2), también durante la reproducción."""
        actual = VELOCIDADES_DEMOSTRACION.index(self._demostracion.velocidad)
        factor = VELOCIDADES_DEMOSTRACION[(actual + 1) % len(VELOCIDADES_DEMOSTRACION)]
        self._demostracion.cambiar_velocidad(factor)
        self.boton_velocidad.configure(text=f"×{factor}")

    def _terminar_reproduccion(self, estado: EstadoReproduccion) -> None:
        self._cancelar_tick()
        self._demostracion.cerrar()
        for tarjeta in self.tarjetas.values():
            tarjeta.habilitar_edicion(True)
        self._mostrar_reproduccion(estado)


def _activar_dpi() -> None:
    """Evita que Windows escale la ventana como mapa de bits (texto borroso)."""
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except (AttributeError, OSError):
        registro.debug("No se pudo activar el modo DPI (no es Windows 8.1+).")


def iniciar_interfaz() -> None:
    """Abre la ventana principal maximizada (más alto para los videos) y entrega el control al bucle de tkinter."""
    _activar_dpi()
    ventana = InterfazPrincipal()
    ventana.state("zoomed")
    ventana.mainloop()
