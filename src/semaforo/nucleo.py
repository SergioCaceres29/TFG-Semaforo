"""Núcleo (CU-02): único módulo que coordina a los demás.

Cubre la carga y validación de los tres videos (HU-01), la definición y persistencia de sus zonas (HU-02), la
configuración de parámetros (RF-10), el análisis de los tres videos con su visualización (CU-02, HU-07) y la
generación y registro de los planes al terminar el análisis (HU-06, RF-12). La demostración llega con HU-09.
"""

from __future__ import annotations

import logging
import math
import threading
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Protocol

import numpy as np

from semaforo.captura import LectorVideo
from semaforo import configuracion
from semaforo.configuracion import leer_parametros, validar_zona
from semaforo.conteo import ContadorZonas
from semaforo.decision import MotorDecision, agrupar_demanda
from semaforo.deteccion import RUTA_PESOS, Detector
from semaforo.modelos import (
    NUM_CARRILES,
    POSICIONES_CARRIL,
    ActualizacionCarril,
    Clase,
    CuadroCarril,
    Deteccion,
    ErrorConfiguracion,
    ErrorVideo,
    EstadoEjecucion,
    EventoFase,
    MensajeInterfaz,
    MetadatosVideo,
    Parametros,
    ProgresoEjecucion,
    RegistroConteo,
    ResultadoAnalisis,
    TipoPlan,
    Zona,
)
from semaforo.persistencia import RepositorioSQLite
from semaforo.visualizacion import Visualizador

registro = logging.getLogger(__name__)

RUTA_BASE_DATOS = Path("datos") / "db" / "semaforo.db"

TOLERANCIA_FPS = 1e-3
"""Diferencia relativa de fps que se considera redondeo del contenedor (29.97 ≈ 29.97003)."""


@dataclass(frozen=True)
class VideoCargado:
    """HU-01 CA-03: video validado de un carril, listo para mostrar y trazar su zona."""

    metadatos: MetadatosVideo
    primer_cuadro: np.ndarray


def cargar_video(ruta: Path) -> VideoCargado:
    """HU-01 CA-02..CA-04: valida el mp4 y devuelve sus metadatos y su primer cuadro."""
    lector = LectorVideo()
    try:
        lector.abrir(ruta)
        cargado = VideoCargado(lector.obtener_metadatos(), lector.primer_cuadro)
    finally:
        lector.cerrar()
    metadatos = cargado.metadatos
    registro.info("Video cargado %s: %s, %.2f fps, %.1f s", ruta.name, metadatos.resolucion,
                  metadatos.fps, metadatos.duracion)
    return cargado


def vista_previa(cuadro: np.ndarray, ancho: int, alto: int) -> bytes:
    """HU-01 CA-03: cuadro en PPM ajustado al área de la tarjeta del carril."""
    return Visualizador.codificar_ppm(cuadro, ancho, alto)


def validar_videos_carriles(metadatos: Mapping[int, MetadatosVideo]) -> float:
    """HU-01 CA-05, CA-06: un video por carril con iguales fps.

    Devuelve la duración a procesar: la del video más corto.
    """
    faltantes = [str(p) for p in POSICIONES_CARRIL if p not in metadatos]
    if faltantes:
        raise ErrorVideo(f"Se necesitan los {NUM_CARRILES} videos; falta el de los carriles "
                         f"{', '.join(faltantes)}.")
    videos = [metadatos[p] for p in POSICIONES_CARRIL]
    referencia = videos[0].fps
    if not all(math.isclose(v.fps, referencia, rel_tol=TOLERANCIA_FPS) for v in videos):
        detalle = ", ".join(f"carril {p}: {v.fps:.2f}" for p, v in zip(POSICIONES_CARRIL, videos))
        raise ErrorVideo(f"Los videos de los tres carriles deben tener los mismos fps ({detalle}).")
    duracion = min(v.duracion for v in videos)
    if any(not math.isclose(v.duracion, duracion) for v in videos):
        registro.info("Duraciones distintas: se procesará hasta %.1f s (el video más corto).",
                      duracion)
    return duracion


ETIQUETAS_PARAMETROS = configuracion.ETIQUETAS_PARAMETROS
"""RF-10: etiquetas del formulario (la interfaz no importa configuracion.py)."""
PARAMETROS_INICIALES = configuracion.PARAMETROS_INICIALES
"""RF-10: valores con los que arranca el formulario."""


def configurar_parametros(textos: Mapping[str, str]) -> Parametros:
    """RF-10: valida los parámetros del formulario antes de ejecutar (ErrorConfiguracion si no)."""
    parametros = leer_parametros(textos)
    registro.info("Parámetros configurados: %s", parametros)
    return parametros


class GestorZonas:
    """HU-02 (RF-02, RF-03): valida las zonas del operador y las guarda por video."""

    def __init__(self, repositorio: RepositorioSQLite) -> None:
        self._repositorio = repositorio

    def registrar_video(self, metadatos: MetadatosVideo) -> int:
        """RF-03: id del video en la base (lo da de alta la primera vez)."""
        return self._repositorio.registrar_video(metadatos)

    def zona_guardada(self, id_video: int) -> Zona | None:
        """RF-03: zona definida antes para el video, para reutilizarla sin redefinirla."""
        return self._repositorio.obtener_zona(id_video)

    def guardar_zona(self, id_video: int, zona: Zona, nombres_otros_carriles: Iterable[str]) -> Zona:
        """HU-02 CA-02, CA-03: valida la zona y la guarda asociada al video."""
        valida = validar_zona(zona, nombres_otros_carriles)
        id_zona = self._repositorio.guardar_zona(id_video, valida)
        registro.info("Zona «%s» guardada (video %d, %d vértices)", valida.nombre_carril, id_video,
                      len(valida.vertices))
        return replace(valida, id_zona=id_zona)

    def eliminar_zona(self, id_video: int) -> None:
        """HU-02 CA-04: elimina la zona del video sin tocar las demás."""
        self._repositorio.eliminar_zona(id_video)
        registro.info("Zona del video %d eliminada", id_video)

    def cerrar(self) -> None:
        """Cierra la base de datos."""
        self._repositorio.cerrar()


def crear_gestor_zonas(ruta: Path | str = RUTA_BASE_DATOS) -> GestorZonas:
    """Gestor de zonas sobre la base indicada (las pruebas usan ":memory:")."""
    return GestorZonas(RepositorioSQLite(ruta))


def generar_planes(repositorio: RepositorioSQLite, id_ejecucion: int, parametros: Parametros,
                   duracion: int) -> dict[TipoPlan, list[EventoFase]]:
    """HU-06, RF-12 (diseno.md §2.2): al terminar el análisis genera los planes RECOMENDADO y FIJO.

    Usa la demanda registrada de cada carril, guarda ambos planes en una sola transacción y recién entonces
    pasa la ejecución a Finalizada. `duracion` = tramo analizado, en segundos de simulación. Solo se genera
    desde EnEjecucion: una ejecución abortada no genera planes (regla 5) y una finalizada ya los tiene.
    """
    estado = repositorio.estado_ejecucion(id_ejecucion)
    if estado is EstadoEjecucion.ABORTADA:
        raise ErrorConfiguracion("El análisis se interrumpió: no se generan planes.")
    if estado is not EstadoEjecucion.EN_EJECUCION:
        raise ErrorConfiguracion(f"Los planes se generan al terminar el análisis (estado actual: {estado.value}).")
    posicion_por_zona = {zona: posicion for posicion, zona in repositorio.zonas_por_posicion(id_ejecucion).items()}
    demanda = agrupar_demanda(repositorio.consultar_conteos(id_ejecucion), posicion_por_zona)
    motor = MotorDecision(parametros)
    planes = {TipoPlan.RECOMENDADO: motor.generar_plan_recomendado(demanda, duracion),
              TipoPlan.FIJO: motor.generar_plan_fijo(demanda, duracion)}
    repositorio.insertar_evento_fase(id_ejecucion, [evento for eventos in planes.values() for evento in eventos])
    repositorio.actualizar_estado_ejecucion(id_ejecucion, EstadoEjecucion.FINALIZADA)
    registro.info("Ejecución %d: planes generados (%s) y ejecución finalizada", id_ejecucion,
                  ", ".join(f"{tipo.value} {len(eventos)} eventos" for tipo, eventos in planes.items()))
    return planes


VERSION_MODELO = RUTA_PESOS.name
"""RF-13: versión del modelo que se guarda con cada ejecución (nombre del archivo de pesos)."""

TamanoVista = tuple[int, int]
"""Ancho × alto en píxeles del área de la tarjeta donde se muestra el video de un carril."""
Publicar = Callable[[MensajeInterfaz], None]


class DetectorLote(Protocol):
    """RF-04: lo que el análisis necesita del detector (las pruebas lo reemplazan por uno simulado)."""

    def detectar(self, cuadros: Sequence[np.ndarray]) -> list[list[Deteccion]]: ...


def crear_detector(umbral_confianza: float) -> DetectorLote:
    """RF-04: carga `best.pt` con el umbral de confianza de la ejecución (ErrorConfiguracion si no está)."""
    detector = Detector(umbral_confianza)
    detector.cargar_modelo()
    return detector


@dataclass(frozen=True)
class CarrilAnalisis:
    """CU-02: video de un carril listo para analizar: metadatos, id en la base y zona guardada (o None)."""

    metadatos: MetadatosVideo
    id_video: int
    zona: Zona | None


def validar_carriles_analisis(carriles: Mapping[int, CarrilAnalisis]) -> float:
    """HU-01 CA-05, CA-06 y HU-02 CA-03: tres videos de iguales fps, cada uno con su zona guardada.

    Devuelve la duración a analizar (la del video más corto).
    """
    duracion = validar_videos_carriles({p: c.metadatos for p, c in carriles.items()})
    sin_zona = [str(p) for p in POSICIONES_CARRIL if carriles[p].zona is None or carriles[p].zona.id_zona is None]
    if sin_zona:
        raise ErrorConfiguracion(f"Falta guardar la zona virtual del carril {', '.join(sin_zona)}.")
    return duracion


class GestorEjecucion:
    """CU-02, HU-07 (diseno.md §2.1): analiza los tres videos sin semáforo y al terminar genera los planes.

    Cada cuadro se detecta en lote, se cuenta contra la zona de su carril, se guarda al cierre del intervalo y se
    publica anotado (cajas, zona y conteo). `publicar` debe ser seguro entre hilos (la interfaz usa `queue.Queue.put`).
    El análisis abre su propia conexión a la base porque SQLite no comparte conexiones entre hilos.
    """

    def __init__(self, publicar: Publicar, ruta_base: Path | str = RUTA_BASE_DATOS,
                 fabrica_detector: Callable[[float], DetectorLote] = crear_detector) -> None:
        self._publicar = publicar
        self._ruta_base = ruta_base
        self._fabrica_detector = fabrica_detector
        self._cancelado = threading.Event()
        self._hilo: threading.Thread | None = None
        self.id_ejecucion: int | None = None

    @property
    def en_curso(self) -> bool:
        """CU-02: True mientras el hilo del análisis sigue trabajando."""
        return self._hilo is not None and self._hilo.is_alive()

    def iniciar(self, carriles: Mapping[int, CarrilAnalisis], parametros: Parametros,
                tamanos: Mapping[int, TamanoVista]) -> None:
        """CU-02: valida en el hilo que llama (errores inmediatos) y analiza en un hilo aparte."""
        if self.en_curso:
            raise ErrorConfiguracion("Ya hay un análisis en curso.")
        validar_carriles_analisis(carriles)
        self._cancelado.clear()
        self._hilo = threading.Thread(target=self.analizar, args=(carriles, parametros, tamanos),
                                      name="analisis", daemon=True)
        self._hilo.start()

    def cancelar(self) -> None:
        """CU-02: pide terminar el análisis; la ejecución pasa a Abortada y conserva los conteos guardados."""
        self._cancelado.set()

    def esperar(self, tiempo_max: float | None = None) -> None:
        """Espera a que termine el hilo del análisis (o hasta `tiempo_max` segundos)."""
        if self._hilo is not None:
            self._hilo.join(tiempo_max)

    def analizar(self, carriles: Mapping[int, CarrilAnalisis], parametros: Parametros,
                 tamanos: Mapping[int, TamanoVista]) -> EstadoEjecucion:
        """CU-02 (diseno.md §2.1): Creada → EnEjecucion → Finalizada (con planes) | Abortada."""
        duracion = validar_carriles_analisis(carriles)
        repositorio = RepositorioSQLite(self._ruta_base)
        try:
            self.id_ejecucion = repositorio.insertar_ejecucion(
                parametros, {p: c.id_video for p, c in carriles.items()}, VERSION_MODELO)
            repositorio.actualizar_estado_ejecucion(self.id_ejecucion, EstadoEjecucion.EN_EJECUCION)
            return self._analizar_y_generar(repositorio, carriles, parametros, tamanos, duracion)
        finally:
            repositorio.cerrar()

    def _analizar_y_generar(self, repositorio: RepositorioSQLite, carriles: Mapping[int, CarrilAnalisis],
                            parametros: Parametros, tamanos: Mapping[int, TamanoVista], duracion: float
                            ) -> EstadoEjecucion:
        try:
            procesados = self._recorrer(repositorio, carriles, parametros, tamanos, duracion)
            if self._cancelado.is_set():
                return self._abortar(repositorio, "El análisis se interrumpió por pedido del operador; "
                                                  "los conteos guardados se conservan.")
            duracion_plan = int(procesados / carriles[POSICIONES_CARRIL[0]].metadatos.fps)
            generar_planes(repositorio, self.id_ejecucion, parametros, duracion_plan)
        except (ErrorVideo, ErrorConfiguracion) as error:
            return self._abortar(repositorio, f"El análisis se interrumpió: {error}")
        except Exception as error:  # RNF-05: GPU u OpenCV pueden fallar con cualquier excepción; se informa y sigue
            registro.exception("Error inesperado en el análisis de la ejecución %d", self.id_ejecucion)
            return self._abortar(repositorio, f"El análisis se interrumpió por un error inesperado: {error}")
        self._publicar(ResultadoAnalisis(self.id_ejecucion, EstadoEjecucion.FINALIZADA,
                                         f"Análisis terminado ({duracion_plan} s): se generaron los planes "
                                         "RECOMENDADO y FIJO."))
        return EstadoEjecucion.FINALIZADA

    def _recorrer(self, repositorio: RepositorioSQLite, carriles: Mapping[int, CarrilAnalisis],
                  parametros: Parametros, tamanos: Mapping[int, TamanoVista], duracion: float) -> int:
        """Bucle de cuadros sincronizado (t = n / fps) hasta el final del video más corto; devuelve los procesados."""
        detector = self._fabrica_detector(parametros.umbral_confianza)
        contador = ContadorZonas({p: c.zona for p, c in carriles.items()}, parametros.intervalo_seg)
        lectores = {p: LectorVideo() for p in POSICIONES_CARRIL}
        try:
            for posicion, lector in lectores.items():
                lector.abrir(carriles[posicion].metadatos.ruta)
            procesados = 0
            while not self._cancelado.is_set():
                leidos = [lectores[p].leer_cuadro() for p in POSICIONES_CARRIL]
                if any(leido is None for leido in leidos):
                    break
                cuadros = [cuadro for cuadro, _ in leidos]
                t = leidos[0][1]
                detecciones = dict(zip(POSICIONES_CARRIL, detector.detectar(cuadros), strict=True))
                self._guardar_conteos(repositorio, contador.acumular_por_intervalo(t, detecciones))
                self._publicar_cuadros(cuadros, detecciones, contador, carriles, tamanos)
                self._publicar(ProgresoEjecucion(t, duracion, EstadoEjecucion.EN_EJECUCION))
                procesados += 1
            return procesados
        finally:
            for lector in lectores.values():
                lector.cerrar()

    def _guardar_conteos(self, repositorio: RepositorioSQLite, registros: Iterable[RegistroConteo]) -> None:
        """HU-08 CA-01: al cierre del intervalo, una inserción por zona con sus tres clases."""
        por_zona: dict[tuple[int, float, float], dict[Clase, int]] = {}
        for r in registros:
            por_zona.setdefault((r.id_zona, r.intervalo_inicio, r.intervalo_fin), {})[r.clase] = r.cantidad
        for (id_zona, inicio, fin), conteo in por_zona.items():
            repositorio.insertar_conteo(self.id_ejecucion, id_zona, conteo, inicio, fin)

    def _publicar_cuadros(self, cuadros: Sequence[np.ndarray], detecciones: Mapping[int, Sequence[Deteccion]],
                          contador: ContadorZonas, carriles: Mapping[int, CarrilAnalisis],
                          tamanos: Mapping[int, TamanoVista]) -> None:
        """HU-07 CA-01..CA-03: cuadro anotado y conteo vigente de cada carril (sin semáforo)."""
        ocupacion = contador.obtener_demanda_por_carril()
        for posicion, cuadro in zip(POSICIONES_CARRIL, cuadros):
            ancho, alto = tamanos[posicion]
            ppm = Visualizador.componer_analisis(cuadro, detecciones[posicion], carriles[posicion].zona,
                                                 ocupacion[posicion], max(1, ancho), max(1, alto))
            self._publicar(CuadroCarril(posicion, ppm))
            self._publicar(ActualizacionCarril(posicion, ocupacion[posicion]))

    def _abortar(self, repositorio: RepositorioSQLite, detalle: str) -> EstadoEjecucion:
        """Regla 5 (diseno.md §4.1): Abortada, sin planes; los conteos ya guardados se conservan."""
        repositorio.actualizar_estado_ejecucion(self.id_ejecucion, EstadoEjecucion.ABORTADA)
        registro.warning("Ejecución %d abortada: %s", self.id_ejecucion, detalle)
        self._publicar(ResultadoAnalisis(self.id_ejecucion, EstadoEjecucion.ABORTADA, detalle))
        return EstadoEjecucion.ABORTADA
