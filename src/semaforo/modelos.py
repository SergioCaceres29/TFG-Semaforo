"""Tipos compartidos por todos los módulos: enums, mensajes y excepciones propias."""

from __future__ import annotations

from bisect import bisect_right
from collections.abc import Sequence
from dataclasses import dataclass
from enum import Enum, IntEnum
from pathlib import Path

NUM_CARRILES = 3
POSICIONES_CARRIL: tuple[int, ...] = tuple(range(1, NUM_CARRILES + 1))


def siguiente_carril(posicion: int) -> int:
    """RN-05, RN-08: siguiente carril del ciclo fijo por posición, 1 → 2 → 3 → 1."""
    return POSICIONES_CARRIL[posicion % NUM_CARRILES]


SerieDemanda = tuple[tuple[float, int], ...]
"""Demanda de un carril por intervalo cerrado: (intervalo_fin en s del video, demanda), ordenada por fin."""


def valor_en_instante[T](serie: Sequence[tuple[float, T]], t_video: float, inicial: T) -> T:
    """RN-11 (regla 1a, 20/11/2026): valor del último intervalo con fin ≤ t_video; `inicial` antes del primer cierre.

    `serie` está ordenada por intervalo_fin (s del video). La usan la generación de planes, la demostración y las
    métricas de comparación, para que las tres lean la demanda registrada con el mismo criterio.
    """
    cerrados = bisect_right(serie, t_video, key=lambda intervalo: intervalo[0])
    return serie[cerrados - 1][1] if cerrados else inicial


def demanda_en_instante(serie: SerieDemanda, t_video: float) -> int:
    """RN-11 (regla 1a): demanda del último intervalo con fin ≤ t_video; 0 antes del primer cierre."""
    return valor_en_instante(serie, t_video, 0)


class Clase(IntEnum):
    """RN-02: únicas clases admitidas. El valor es el índice del modelo (dataset/data.yaml).

    Roboflow exporta las clases en orden alfabético (auto, camion, moto); el orden de
    definición se mantiene auto, moto, camión para la presentación.
    """

    AUTO = 0
    MOTO = 2
    CAMION = 1

    @property
    def descripcion(self) -> str:
        """Nombre tal como figura en la tabla clase_vehiculo."""
        return self.name.lower()


class EstadoSemaforo(Enum):
    """RF-08: estado visible de un carril (el que se guarda en evento_fase)."""

    VERDE = "VERDE"
    AMARILLO = "AMARILLO"
    ROJO = "ROJO"


class TipoPlan(Enum):
    """RF-08, RF-17: plan del motor de reglas o plan de ciclo fijo para comparar."""

    RECOMENDADO = "RECOMENDADO"
    FIJO = "FIJO"


class EstadoEjecucion(Enum):
    """Figura 10: ciclo de vida de una ejecución. La demostración no lo modifica (sin Pausada)."""

    CREADA = "Creada"
    EN_EJECUCION = "EnEjecucion"
    FINALIZADA = "Finalizada"
    ABORTADA = "Abortada"


class ErrorVideo(Exception):
    """RNF-05: video inexistente, corrupto, no mp4 o incompatible con los otros carriles."""


class ErrorConfiguracion(Exception):
    """RF-02, RF-10: zona o parámetro inválido."""


@dataclass(frozen=True)
class MetadatosVideo:
    """RF-01 (HU-01 CA-03): datos de un video cargado, los mismos de la tabla video."""

    ruta: Path
    fps: float
    total_cuadros: int
    ancho: int
    alto: int

    @property
    def duracion(self) -> float:
        """Segundos del video (total_cuadros / fps)."""
        return self.total_cuadros / self.fps

    @property
    def resolucion(self) -> str:
        """Resolución con el formato de video.resolucion, ej. '1920x1080'."""
        return f"{self.ancho}x{self.alto}"


@dataclass(frozen=True)
class Parametros:
    """RF-10: parámetros de una ejecución (mismas columnas que la tabla ejecucion).

    Los tiempos son segundos enteros; las reglas de validación están en configuracion.py.
    """

    umbral_demanda: int
    umbral_confianza: float
    intervalo_seg: int
    verde_min: int
    verde_max: int
    amarillo: int


@dataclass(frozen=True)
class ResumenEjecucion:
    """RF-13 (CP-13): lo que se guardó de una ejecución: fecha, versión del modelo, parámetros, estado y videos.

    `videos` asocia cada posición de carril (1, 2, 3) con el nombre de archivo de su video.
    """

    id_ejecucion: int
    fecha_hora: str
    version_modelo: str
    parametros: Parametros
    estado: EstadoEjecucion
    videos: dict[int, str]


@dataclass(frozen=True)
class RegistroConteo:
    """RF-11, RN-03: ocupación de una zona y clase en el cuadro de cierre de un intervalo.

    Los límites del intervalo están en segundos del video.
    """

    id_zona: int
    clase: Clase
    cantidad: int
    intervalo_inicio: float
    intervalo_fin: float


ENCABEZADO_CSV = ("ejecución", "carril", "nombre del carril", "video", "intervalo inicio (s del video)",
                  "intervalo fin (s del video)", "clase", "cantidad")
"""RF-14, RF-15: columnas del CSV de conteos. El conteo manual se carga con el mismo formato (se exporta la ejecución
y se reemplaza la columna cantidad), así comparte intervalos con el conteo automático."""

ClaveConteo = tuple[int, float, float, Clase]
"""RF-15: (posición del carril, intervalo_inicio, intervalo_fin, clase), con los límites en segundos del video."""


@dataclass(frozen=True)
class RegistroConteoManual:
    """RF-15: conteo de referencia de un video, contado a mano con el mismo criterio que RN-03."""

    video: str
    clase: Clase
    cantidad: int
    intervalo_inicio: float
    intervalo_fin: float


@dataclass(frozen=True)
class MetricaValidacion:
    """RF-15: Σ del conteo automático (Ca) y manual (Cm) de un carril y clase sobre los intervalos comparados.

    En el total de la validación, posición y clase son None.

    error = Σ|Ca − Cm| (por intervalo); precisión = (1 − error / ΣCm) × 100, None si ΣCm = 0 (no está definida).
    """

    posicion: int | None
    clase: Clase | None
    automatico: int
    manual: int
    error: int

    @property
    def precision(self) -> float | None:
        """RF-15: (1 − Σ|Ca − Cm| / ΣCm) × 100."""
        return None if self.manual == 0 else (1 - self.error / self.manual) * 100


@dataclass(frozen=True)
class ResultadoValidacion:
    """RF-15: métricas por carril y clase, total y cuántos intervalos se compararon o quedaron sin par automático."""

    metricas: tuple[MetricaValidacion, ...]
    total: MetricaValidacion
    intervalos_comparados: int
    intervalos_sin_par: int


@dataclass(frozen=True)
class Deteccion:
    """RF-04, RF-05: vehículo detectado en un cuadro, con su caja en píxeles de ese cuadro."""

    clase: Clase
    confianza: float
    x1: float
    y1: float
    x2: float
    y2: float


Vertice = tuple[int, int]


@dataclass(frozen=True)
class Zona:
    """RF-02: zona virtual del video de un carril, con vértices en píxeles del video."""

    nombre_carril: str
    vertices: tuple[Vertice, ...]
    id_zona: int | None = None


@dataclass(frozen=True)
class CambioFase:
    """RF-08, RF-16: estados de los tres carriles después de una transición (segundos de simulación)."""

    marca_tiempo: float
    estados: dict[int, EstadoSemaforo]


@dataclass(frozen=True)
class EventoFase:
    """RF-08, RF-12: un estado de un carril dentro de un plan, en segundos de simulación.

    La demanda asociada es la del carril en el instante de su video (RN-11). El núcleo traduce
    la posición a id_zona al guardarlo.
    """

    tipo_plan: TipoPlan
    posicion: int
    estado: EstadoSemaforo
    marca_tiempo: int
    duracion: int
    demanda_asociada: int


@dataclass(frozen=True)
class ActualizacionCarril:
    """RF-06, RF-09: conteo vigente de un carril por clase."""

    posicion: int
    conteo: dict[Clase, int]

    @property
    def demanda(self) -> int:
        """Demanda del carril = suma de las tres clases."""
        return sum(self.conteo.values())


@dataclass(frozen=True)
class ProgresoEjecucion:
    """CU-02, RF-16: avance en segundos (del video en el análisis, de simulación en la demostración)."""

    marca_tiempo: float
    duracion: float
    estado: EstadoEjecucion


@dataclass(frozen=True)
class CuadroCarril:
    """RF-09 (HU-07 CA-03): cuadro anotado del video de un carril, en PPM listo para `tk.PhotoImage`."""

    posicion: int
    ppm: bytes


@dataclass(frozen=True)
class ResultadoAnalisis:
    """CU-02: fin del análisis; Finalizada (planes generados) o Abortada (cancelado o error), con el motivo."""

    id_ejecucion: int | None
    estado: EstadoEjecucion
    detalle: str


@dataclass(frozen=True)
class MetricasPlan:
    """RF-17: métricas de un plan sobre la ocupación registrada, por carril. En ambas, menor es mejor.

    verde_sin_demanda: segundos en verde con ocupación cero. espera_acumulada: suma, por cada segundo en rojo,
    de la ocupación del carril (vehículos·s). El amarillo no suma a ninguna (diseno.md §4.1, regla 6).
    """

    duracion: int
    verde_sin_demanda: dict[int, int]
    espera_acumulada: dict[int, int]

    @property
    def total_verde_sin_demanda(self) -> int:
        """RF-17: suma de los tres carriles."""
        return sum(self.verde_sin_demanda.values())

    @property
    def total_espera_acumulada(self) -> int:
        """RF-17: suma de los tres carriles."""
        return sum(self.espera_acumulada.values())


MensajeInterfaz = CambioFase | ActualizacionCarril | ProgresoEjecucion | CuadroCarril | ResultadoAnalisis
