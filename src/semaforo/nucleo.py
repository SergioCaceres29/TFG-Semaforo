"""Núcleo (CU-02): único módulo que coordina a los demás.

Cubre la carga y validación de los tres videos (HU-01), la definición y persistencia de sus zonas (HU-02), la
configuración de parámetros (RF-10), el análisis de los tres videos con su visualización (CU-02, HU-07), la
generación y registro de los planes al terminar el análisis (HU-06, RF-12) y la demostración de un plan con la
comparación de ambos (CU-06, HU-09).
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
from semaforo.conteo import ContadorZonas, ocupacion_vacia
from semaforo.decision import MotorDecision, agrupar_demanda
from semaforo.deteccion import RUTA_PESOS, Detector
from semaforo.modelos import (
    NUM_CARRILES,
    POSICIONES_CARRIL,
    ActualizacionCarril,
    CambioFase,
    Clase,
    CuadroCarril,
    Deteccion,
    ErrorConfiguracion,
    ErrorVideo,
    EstadoEjecucion,
    EstadoSemaforo,
    EventoFase,
    MensajeInterfaz,
    MetadatosVideo,
    MetricasPlan,
    Parametros,
    ProgresoEjecucion,
    RegistroConteo,
    ResultadoAnalisis,
    ResultadoValidacion,
    ResumenEjecucion,
    TipoPlan,
    Zona,
    valor_en_instante,
)
from semaforo.persistencia import RepositorioSQLite
from semaforo.validacion import DECIMALES_INTERVALO, ValidadorResultados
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
    demanda = agrupar_demanda(repositorio.consultar_conteos(id_ejecucion),
                              _posicion_por_zona(repositorio, id_ejecucion))
    motor = MotorDecision(parametros)
    planes = {TipoPlan.RECOMENDADO: motor.generar_plan_recomendado(demanda, duracion),
              TipoPlan.FIJO: motor.generar_plan_fijo(demanda, duracion)}
    repositorio.insertar_evento_fase(id_ejecucion, [evento for eventos in planes.values() for evento in eventos])
    repositorio.actualizar_estado_ejecucion(id_ejecucion, EstadoEjecucion.FINALIZADA)
    registro.info("Ejecución %d: planes generados (%s) y ejecución finalizada", id_ejecucion,
                  ", ".join(f"{tipo.value} {len(eventos)} eventos" for tipo, eventos in planes.items()))
    return planes


def _posicion_por_zona(repositorio: RepositorioSQLite, id_ejecucion: int) -> dict[int, int]:
    """RN-09: posición del carril (1..3) de cada id_zona de la ejecución."""
    return {zona: posicion for posicion, zona in repositorio.zonas_por_posicion(id_ejecucion).items()}


def comparar_planes(id_ejecucion: int, ruta_base: Path | str = RUTA_BASE_DATOS) -> dict[TipoPlan, MetricasPlan]:
    """HU-09 CA-05 / RF-17: métricas de los planes RECOMENDADO y FIJO sobre la demanda registrada (solo lectura)."""
    repositorio = RepositorioSQLite(ruta_base)
    try:
        planes = {tipo: repositorio.consultar_plan(id_ejecucion, tipo) for tipo in TipoPlan}
        if not all(planes.values()):
            raise ErrorConfiguracion(f"La ejecución {id_ejecucion} no tiene sus dos planes generados.")
        demanda = agrupar_demanda(repositorio.consultar_conteos(id_ejecucion),
                                  _posicion_por_zona(repositorio, id_ejecucion))
    finally:
        repositorio.cerrar()
    return ValidadorResultados.calcular_comparacion_planes(planes, demanda)


FilaConteo = tuple[float, float, int, dict[Clase, int]]
"""CU-03: (intervalo_inicio, intervalo_fin, posición del carril, cantidad por clase), en segundos del video."""


@dataclass(frozen=True)
class DetalleEjecucion:
    """CU-03, HU-08, RF-12, RF-13: lo guardado de una ejecución para la vista Resultados."""

    resumen: ResumenEjecucion
    conteos: tuple[FilaConteo, ...]
    planes: dict[TipoPlan, list[EventoFase]]


def listar_ejecuciones(ruta_base: Path | str = RUTA_BASE_DATOS) -> list[ResumenEjecucion]:
    """RF-13, CU-03: ejecuciones guardadas, de la más reciente a la más antigua (solo lectura)."""
    repositorio = RepositorioSQLite(ruta_base)
    try:
        return repositorio.consultar_ejecuciones()
    finally:
        repositorio.cerrar()


def detalle_ejecucion(id_ejecucion: int, ruta_base: Path | str = RUTA_BASE_DATOS) -> DetalleEjecucion:
    """CU-03: parámetros (RF-13), conteos por intervalo y carril (HU-08) y eventos de ambos planes (RF-12).

    Solo lectura. Una ejecución abortada puede no tener conteos ni planes: se devuelven vacíos.
    """
    repositorio = RepositorioSQLite(ruta_base)
    try:
        resumen = repositorio.consultar_ejecucion(id_ejecucion)
        conteos = repositorio.consultar_conteos(id_ejecucion)
        posicion_por_zona = _posicion_por_zona(repositorio, id_ejecucion) if conteos else {}
        planes = {tipo: repositorio.consultar_plan(id_ejecucion, tipo) for tipo in TipoPlan}
    finally:
        repositorio.cerrar()
    filas: dict[tuple[float, float, int], dict[Clase, int]] = {}
    for conteo in conteos:
        clave = (conteo.intervalo_inicio, conteo.intervalo_fin, posicion_por_zona[conteo.id_zona])
        filas.setdefault(clave, ocupacion_vacia())[conteo.clase] = conteo.cantidad
    return DetalleEjecucion(resumen, tuple((*clave, cantidades) for clave, cantidades in sorted(filas.items())),
                            planes)


RUTA_EXPORTACIONES = Path("datos") / "exportaciones"
"""RF-14: carpeta que se propone al guardar el CSV."""


def nombre_exportacion(id_ejecucion: int) -> str:
    """RF-14: nombre de archivo que se propone para los conteos de una ejecución."""
    return f"conteos_ejecucion_{id_ejecucion}.csv"


def exportar_conteos(id_ejecucion: int, ruta: Path | str, ruta_base: Path | str = RUTA_BASE_DATOS) -> int:
    """RF-14, RNF-10: conteos de la ejecución a CSV; devuelve las filas de datos escritas (solo lee la base)."""
    repositorio = RepositorioSQLite(ruta_base)
    try:
        return repositorio.exportar_csv(id_ejecucion, ruta)
    finally:
        repositorio.cerrar()


def validar_ejecucion(id_ejecucion: int, ruta_csv: Path | str,
                      ruta_base: Path | str = RUTA_BASE_DATOS) -> ResultadoValidacion:
    """RF-15: carga el conteo manual (CSV con el formato de RF-14) y lo compara con el conteo de la ejecución.

    Cada fila se ubica en su carril por el nombre del video. Guarda el conteo manual de cada video (reemplaza el
    anterior) y las métricas de esta validación. ErrorConfiguracion si el archivo no sirve para esta ejecución.
    """
    registros = ValidadorResultados.cargar_conteo_manual(ruta_csv)
    repositorio = RepositorioSQLite(ruta_base)
    try:
        repositorio.consultar_ejecucion(id_ejecucion)
        videos = repositorio.videos_por_posicion(id_ejecucion)
        posicion_por_video = {nombre: posicion for posicion, (_, nombre) in videos.items()}
        ajenos = sorted({r.video for r in registros} - set(posicion_por_video))
        if ajenos:
            raise ErrorConfiguracion(f"El conteo manual tiene videos que no son de la ejecución {id_ejecucion}: "
                                     f"{', '.join(ajenos)}.")
        conteos = repositorio.consultar_conteos(id_ejecucion)
        posicion_por_zona = _posicion_por_zona(repositorio, id_ejecucion) if conteos else {}
        automatico = {(posicion_por_zona[c.id_zona], round(c.intervalo_inicio, DECIMALES_INTERVALO),
                       round(c.intervalo_fin, DECIMALES_INTERVALO), c.clase): c.cantidad for c in conteos}
        manual = {(posicion_por_video[r.video], r.intervalo_inicio, r.intervalo_fin, r.clase): r.cantidad
                  for r in registros}
        resultado = ValidadorResultados.calcular_metricas(automatico, manual)
        if resultado.intervalos_comparados == 0:
            raise ErrorConfiguracion("Ningún intervalo del conteo manual coincide con los conteos de la ejecución "
                                     f"{id_ejecucion}. Exportá sus conteos y usá ese archivo como plantilla.")
        for id_video, nombre in videos.values():
            propios = [r for r in registros if r.video == nombre]
            if propios:
                repositorio.guardar_conteo_manual(id_video, propios)
        repositorio.insertar_metricas_validacion(id_ejecucion, resultado.metricas)
    finally:
        repositorio.cerrar()
    registro.info("Ejecución %d validada: %d intervalos comparados", id_ejecucion, resultado.intervalos_comparados)
    return resultado


VELOCIDADES_DEMOSTRACION = (1, 2)
"""HU-09 CA-03: velocidad normal o doble."""
EPSILON_CUADRO = 1e-9
"""Tolerancia al pasar t_video a número de cuadro (sumas de pasos decimales del reloj)."""
DECIMALES_T_SIM = 6
"""t_sim se redondea en cada paso: diez pasos de 0,2 s suman 2,0 y no 1,9999… (no queda un tic de más)."""

ConteoClases = dict[Clase, int]
SerieConteo = tuple[tuple[float, ConteoClases], ...]
"""Conteo de un carril por intervalo cerrado: (intervalo_fin en s del video, cantidad por clase)."""


def _conteos_por_carril(conteos: Iterable[RegistroConteo], posicion_por_zona: Mapping[int, int]
                        ) -> dict[int, SerieConteo]:
    """RF-16: conteo registrado de cada carril por intervalo y clase, ordenado por fin del intervalo."""
    por_carril: dict[int, dict[float, ConteoClases]] = {p: {} for p in POSICIONES_CARRIL}
    for conteo in conteos:
        intervalo = por_carril[posicion_por_zona[conteo.id_zona]].setdefault(conteo.intervalo_fin, ocupacion_vacia())
        intervalo[conteo.clase] = conteo.cantidad
    return {p: tuple(sorted(por_fin.items())) for p, por_fin in por_carril.items()}


class GestorDemostracion:
    """CU-06, HU-09 (diseno.md §2.3): reproduce un plan guardado sobre los tres videos, sin modelo y sin escribir.

    La interfaz llama a `avanzar` con los segundos de reloj de cada tic: el reloj solo marca el ritmo, la lógica usa
    `t_sim`. El video de cada carril avanza solo en verde o amarillo y en rojo repite su último cuadro (RN-11).
    Pausar es no llamar a `avanzar`; detener es `cerrar` (los registros guardados no cambian).
    """

    def __init__(self, ruta_base: Path | str = RUTA_BASE_DATOS) -> None:
        self._ruta_base = ruta_base
        self._lectores: dict[int, LectorVideo] = {}
        self._eventos: dict[int, list[EventoFase]] = {}
        self._limites: list[int] = []
        self._conteos: dict[int, SerieConteo] = {}
        self._carriles: Mapping[int, CarrilAnalisis] = {}
        self._tamanos: Mapping[int, TamanoVista] = {}
        self._cuadros: dict[int, np.ndarray] = {}
        self._n_cuadro: dict[int, int] = {}
        self._ultimo_conteo: dict[int, ConteoClases] = {}
        self._ultimos_estados: dict[int, EstadoSemaforo] = {}
        self.velocidad = VELOCIDADES_DEMOSTRACION[0]
        self.t_sim = 0.0
        self.duracion = 0

    @property
    def terminado(self) -> bool:
        """HU-06 CA-05: el plan terminó al llegar a su duración."""
        return self.t_sim >= self.duracion

    def cargar_plan(self, id_ejecucion: int, tipo_plan: TipoPlan, carriles: Mapping[int, CarrilAnalisis],
                    tamanos: Mapping[int, TamanoVista]) -> list[MensajeInterfaz]:
        """HU-09 CA-04: prepara el plan elegido desde t_sim = 0 y devuelve lo que se muestra al inicio."""
        repositorio = RepositorioSQLite(self._ruta_base)
        try:
            eventos = repositorio.consultar_plan(id_ejecucion, tipo_plan)
            if not eventos:
                raise ErrorConfiguracion(f"La ejecución {id_ejecucion} no tiene plan {tipo_plan.value}.")
            conteos = _conteos_por_carril(repositorio.consultar_conteos(id_ejecucion),
                                          _posicion_por_zona(repositorio, id_ejecucion))
        finally:
            repositorio.cerrar()
        self.cerrar()
        self._eventos = {p: sorted((e for e in eventos if e.posicion == p), key=lambda e: e.marca_tiempo)
                         for p in POSICIONES_CARRIL}
        self._limites = sorted({e.marca_tiempo for e in eventos})
        self.duracion = max(e.marca_tiempo + e.duracion for e in eventos)
        self._conteos, self._carriles, self._tamanos = conteos, carriles, tamanos
        for posicion in POSICIONES_CARRIL:
            self._lectores[posicion] = LectorVideo()
            self._lectores[posicion].abrir(carriles[posicion].metadatos.ruta)
            self._n_cuadro[posicion] = -1
        self.t_sim = 0.0
        registro.info("Demostración del plan %s de la ejecución %d (%d s)", tipo_plan.value, id_ejecucion,
                      self.duracion)
        return [*self._cambios_de_fase(-1.0, 0.0), *self._mensajes_carriles()]

    def cambiar_velocidad(self, factor: int) -> None:
        """HU-09 CA-03: velocidad normal (×1) o doble (×2); cambia el ritmo, no la lógica."""
        if factor not in VELOCIDADES_DEMOSTRACION:
            raise ErrorConfiguracion(f"Velocidad no admitida: ×{factor}.")
        self.velocidad = factor

    def avanzar(self, segundos_reloj: float) -> list[MensajeInterfaz]:
        """RF-16: avanza t_sim (segundos de reloj × velocidad, sin pasar la duración) y devuelve lo que cambió."""
        anterior = self.t_sim
        siguiente = round(self.t_sim + segundos_reloj * self.velocidad, DECIMALES_T_SIM)
        self.t_sim = min(siguiente, self.duracion)
        return [*self._cambios_de_fase(anterior, self.t_sim), *self._mensajes_carriles()]

    def estados_en(self, t: float) -> dict[int, EstadoSemaforo]:
        """RF-08: estado de cada carril en t (al final del plan, el de su último evento)."""
        estados = {}
        for posicion, eventos in self._eventos.items():
            vigentes = [e for e in eventos if e.marca_tiempo <= t]
            estados[posicion] = (vigentes or eventos)[-1].estado
        return estados

    def t_video(self, posicion: int) -> float:
        """RN-11: segundos del video del carril = tiempo en verde o amarillo dentro de [0, t_sim]."""
        return sum(max(0.0, min(self.t_sim, e.marca_tiempo + e.duracion) - e.marca_tiempo)
                   for e in self._eventos[posicion] if e.estado is not EstadoSemaforo.ROJO)

    def cuadro_actual(self, posicion: int) -> int:
        """RN-11: número del cuadro que se muestra del video del carril."""
        return self._n_cuadro[posicion]

    def cerrar(self) -> None:
        """HU-09 CA-03 (detener): libera los videos; la ejecución y sus registros no cambian."""
        for lector in self._lectores.values():
            lector.cerrar()
        self._lectores.clear()
        self._cuadros.clear()
        self._ultimo_conteo.clear()
        self._ultimos_estados = {}

    def _cambios_de_fase(self, desde: float, hasta: float) -> list[MensajeInterfaz]:
        """HU-09 CA-02: un CambioFase por cada instante del plan en (desde, hasta], con su marca de tiempo exacta."""
        mensajes: list[MensajeInterfaz] = []
        for instante in (t for t in self._limites if desde < t <= hasta):
            estados = self.estados_en(instante)
            if estados != self._ultimos_estados:
                mensajes.append(CambioFase(float(instante), estados))
                self._ultimos_estados = estados
        return mensajes

    def _mensajes_carriles(self) -> list[MensajeInterfaz]:
        """RF-16: cuadro y conteo registrado de los carriles que cambiaron, y el avance del plan."""
        mensajes: list[MensajeInterfaz] = []
        for posicion in POSICIONES_CARRIL:
            t_video = self.t_video(posicion)
            conteo = valor_en_instante(self._conteos[posicion], t_video, ocupacion_vacia())
            conteo_nuevo = conteo != self._ultimo_conteo.get(posicion)
            if self._leer_hasta(posicion, t_video) or conteo_nuevo:
                ancho, alto = self._tamanos[posicion]
                ppm = Visualizador.componer_demostracion(self._cuadros[posicion], self._carriles[posicion].zona,
                                                         conteo, max(1, ancho), max(1, alto))
                mensajes.append(CuadroCarril(posicion, ppm))
            if conteo_nuevo:
                self._ultimo_conteo[posicion] = conteo
                mensajes.append(ActualizacionCarril(posicion, conteo))
        estado = EstadoEjecucion.FINALIZADA if self.terminado else EstadoEjecucion.EN_EJECUCION
        mensajes.append(ProgresoEjecucion(self.t_sim, self.duracion, estado))
        return mensajes

    def _leer_hasta(self, posicion: int, t_video: float) -> bool:
        """RN-11: lee hasta el cuadro de t_video; en rojo t_video no cambia y queda el último cuadro."""
        objetivo = int(t_video * self._carriles[posicion].metadatos.fps + EPSILON_CUADRO)
        leyo = False
        while self._n_cuadro[posicion] < objetivo:
            leido = self._lectores[posicion].leer_cuadro()
            if leido is None:  # el plan nunca pasa del video más corto; por si el contenedor informa de más
                break
            self._cuadros[posicion] = leido[0]
            self._n_cuadro[posicion] += 1
            leyo = True
        return leyo


VERSION_MODELO = RUTA_PESOS.name
"""RF-13: versión del modelo que se guarda con cada ejecución (nombre del archivo de pesos)."""

DETECTAR_CADA_CUADROS = 20
"""RNF-03 (decidido 02/12/2026): se detecta 1 de cada 20 cuadros y siempre el cuadro de cierre del intervalo.

Con los videos reales (GTX 1050 Ti, imgsz 1280) el análisis pasó de 37× a 1,68× la duración del video. Lo registrado
no cambia, porque el cuadro de cierre siempre se detecta; entre detecciones se muestran las últimas cajas.
"""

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

    Los tres cuadros se detectan en lote cada `detectar_cada` cuadros y siempre en el cuadro de cierre (RNF-03); cada
    cuadro se cuenta contra la zona de su carril, se guarda al cierre del intervalo y se publica anotado (cajas, zona y
    conteo). `publicar` debe ser seguro entre hilos (la interfaz usa `queue.Queue.put`). El análisis abre su propia
    conexión a la base porque SQLite no comparte conexiones entre hilos.
    """

    def __init__(self, publicar: Publicar, ruta_base: Path | str = RUTA_BASE_DATOS,
                 fabrica_detector: Callable[[float], DetectorLote] = crear_detector,
                 detectar_cada: int = DETECTAR_CADA_CUADROS) -> None:
        if detectar_cada < 1:
            raise ErrorConfiguracion(f"Hay que detectar al menos 1 de cada N cuadros (se pidió {detectar_cada}).")
        self.detectar_cada = detectar_cada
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
            detecciones: dict[int, list[Deteccion]] = {}
            while not self._cancelado.is_set():
                leidos = [lectores[p].leer_cuadro() for p in POSICIONES_CARRIL]
                if any(leido is None for leido in leidos):
                    break
                cuadros = [cuadro for cuadro, _ in leidos]
                t = leidos[0][1]
                if procesados % self.detectar_cada == 0 or contador.cierra_intervalo(t):  # RNF-03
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
