"""Persistencia (HU-08, RF-03, RF-11..14): único módulo con acceso a SQLite.

Cubre videos y zonas virtuales (HU-02), ejecuciones y conteos (HU-08), eventos de fase de los planes (RF-12),
la consulta de lo guardado de cada ejecución (RF-13), la exportación de los conteos a CSV (RF-14) y el conteo manual
con las métricas de validación (RF-15).
`conteo` y `evento_fase` son de solo inserción (RNF-09); los triggers del esquema lo garantizan.
"""

from __future__ import annotations

import csv
import json
import logging
import sqlite3
from collections.abc import Iterable, Mapping
from dataclasses import astuple
from datetime import datetime
from pathlib import Path

from semaforo.modelos import (
    ENCABEZADO_CSV,
    POSICIONES_CARRIL,
    Clase,
    ErrorConfiguracion,
    EstadoEjecucion,
    EstadoSemaforo,
    EventoFase,
    MetadatosVideo,
    MetricaValidacion,
    Parametros,
    RegistroConteo,
    RegistroConteoManual,
    ResumenEjecucion,
    TipoPlan,
    Zona,
)

registro = logging.getLogger(__name__)

RUTA_ESQUEMA = Path(__file__).with_name("esquema.sql")
BASE_EN_MEMORIA = ":memory:"

SEPARADOR_CSV = ";"
"""RNF-10: Excel en español usa la coma como separador decimal y espera ';' entre columnas."""
CLASE_CSV = {"auto": "auto", "moto": "moto", "camion": "camión"}
"""Descripción de clase_vehiculo → texto del CSV (la base la guarda sin tilde)."""


class RepositorioSQLite:
    """Abre la base, aplica el esquema y resuelve las consultas de los demás módulos."""

    def __init__(self, ruta: Path | str = BASE_EN_MEMORIA) -> None:
        if str(ruta) != BASE_EN_MEMORIA:
            Path(ruta).parent.mkdir(parents=True, exist_ok=True)
        self._conexion = sqlite3.connect(str(ruta))
        self._conexion.execute("PRAGMA foreign_keys = ON")
        self._conexion.executescript(RUTA_ESQUEMA.read_text(encoding="utf-8"))

    def registrar_video(self, metadatos: MetadatosVideo) -> int:
        """RF-03: id del video; se reconoce por nombre de archivo y resolución, no por la ruta."""
        fila = self._conexion.execute(
            "SELECT id_video FROM video WHERE nombre_archivo = ? AND resolucion = ?",
            (metadatos.ruta.name, metadatos.resolucion)).fetchone()
        if fila is not None:
            return fila[0]
        with self._conexion:
            cursor = self._conexion.execute(
                "INSERT INTO video (nombre_archivo, duracion_seg, fps, resolucion) VALUES (?, ?, ?, ?)",
                (metadatos.ruta.name, metadatos.duracion, metadatos.fps, metadatos.resolucion))
        return cursor.lastrowid

    def guardar_zona(self, id_video: int, zona: Zona) -> int:
        """HU-02 CA-02, CA-03: una sola zona por video; si ya existe se actualiza."""
        vertices = json.dumps([list(v) for v in zona.vertices])
        existente = self._id_zona(id_video)
        with self._conexion:
            if existente is None:
                cursor = self._conexion.execute(
                    "INSERT INTO zona_virtual (id_video, nombre_carril, vertices) VALUES (?, ?, ?)",
                    (id_video, zona.nombre_carril, vertices))
                return cursor.lastrowid
            self._conexion.execute(
                "UPDATE zona_virtual SET nombre_carril = ?, vertices = ? WHERE id_zona = ?",
                (zona.nombre_carril, vertices, existente))
        return existente

    def obtener_zona(self, id_video: int) -> Zona | None:
        """RF-03: zona guardada del video, o None si todavía no tiene."""
        fila = self._conexion.execute(
            "SELECT id_zona, nombre_carril, vertices FROM zona_virtual WHERE id_video = ?",
            (id_video,)).fetchone()
        if fila is None:
            return None
        id_zona, nombre, vertices = fila
        return Zona(nombre, tuple((x, y) for x, y in json.loads(vertices)), id_zona)

    def eliminar_zona(self, id_video: int) -> None:
        """HU-02 CA-04: borra la zona del video; si tiene conteos registrados no se borra (RN-09)."""
        try:
            with self._conexion:
                self._conexion.execute("DELETE FROM zona_virtual WHERE id_video = ?", (id_video,))
        except sqlite3.IntegrityError as error:
            raise ErrorConfiguracion("La zona tiene conteos registrados y no se puede eliminar; "
                                     "podés modificar sus vértices.") from error

    def insertar_ejecucion(self, parametros: Parametros, videos: Mapping[int, int],
                           version_modelo: str) -> int:
        """RF-13, RN-09: crea la ejecución (estado Creada) con sus parámetros y sus 3 videos.

        `videos` asocia cada posición de carril (1, 2, 3) con el id del video.
        """
        if set(videos) != set(POSICIONES_CARRIL):
            raise ErrorConfiguracion("Una ejecución necesita un video en cada uno de los tres "
                                     "carriles.")
        fecha_hora = datetime.now().isoformat(timespec="seconds")  # solo registro, no lógica
        with self._conexion:
            cursor = self._conexion.execute(
                "INSERT INTO ejecucion (fecha_hora, version_modelo, umbral_demanda,"
                " umbral_confianza, intervalo_seg, verde_min, verde_max, amarillo, estado)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (fecha_hora, version_modelo, *astuple(parametros), EstadoEjecucion.CREADA.value))
            id_ejecucion = cursor.lastrowid
            self._conexion.executemany(
                "INSERT INTO ejecucion_video (id_ejecucion, id_video, posicion) VALUES (?, ?, ?)",
                [(id_ejecucion, videos[p], p) for p in POSICIONES_CARRIL])
        registro.info("Ejecución %d creada", id_ejecucion)
        return id_ejecucion

    def actualizar_estado_ejecucion(self, id_ejecucion: int, estado: EstadoEjecucion) -> None:
        """Figura 10: cambia el estado de la ejecución (la única tabla de resultados que se actualiza)."""
        with self._conexion:
            self._conexion.execute("UPDATE ejecucion SET estado = ? WHERE id_ejecucion = ?",
                                   (estado.value, id_ejecucion))

    def estado_ejecucion(self, id_ejecucion: int) -> EstadoEjecucion:
        """Figura 10: estado guardado de la ejecución."""
        fila = self._conexion.execute("SELECT estado FROM ejecucion WHERE id_ejecucion = ?",
                                      (id_ejecucion,)).fetchone()
        return EstadoEjecucion(fila[0])

    def consultar_ejecuciones(self) -> list[ResumenEjecucion]:
        """RF-13, CU-03: ejecuciones guardadas, de la más reciente a la más antigua, con parámetros y videos."""
        return self._resumenes(None)

    def consultar_ejecucion(self, id_ejecucion: int) -> ResumenEjecucion:
        """RF-13 (CP-13): parámetros, versión del modelo, estado y videos de una ejecución."""
        resumenes = self._resumenes(id_ejecucion)
        if not resumenes:
            raise ErrorConfiguracion(f"No existe la ejecución {id_ejecucion}.")
        return resumenes[0]

    def _resumenes(self, id_ejecucion: int | None) -> list[ResumenEjecucion]:
        """Una ejecución, o todas si `id_ejecucion` es None (`? IS NULL` evita armar la consulta con texto)."""
        filas = self._conexion.execute(
            "SELECT id_ejecucion, fecha_hora, version_modelo, umbral_demanda, umbral_confianza, intervalo_seg,"
            " verde_min, verde_max, amarillo, estado FROM ejecucion"
            " WHERE ? IS NULL OR id_ejecucion = ? ORDER BY id_ejecucion DESC",
            (id_ejecucion, id_ejecucion)).fetchall()
        videos: dict[int, dict[int, str]] = {}
        for id_fila, posicion, nombre in self._conexion.execute(
                "SELECT ev.id_ejecucion, ev.posicion, v.nombre_archivo FROM ejecucion_video ev"
                " JOIN video v ON v.id_video = ev.id_video"
                " WHERE ? IS NULL OR ev.id_ejecucion = ? ORDER BY ev.posicion", (id_ejecucion, id_ejecucion)):
            videos.setdefault(id_fila, {})[posicion] = nombre
        return [ResumenEjecucion(id_fila, fecha_hora, version, Parametros(*valores), EstadoEjecucion(estado),
                                 videos.get(id_fila, {}))
                for id_fila, fecha_hora, version, *valores, estado in filas]

    def insertar_conteo(self, id_ejecucion: int, id_zona: int, conteo: Mapping[Clase, int],
                        intervalo_inicio: float, intervalo_fin: float) -> None:
        """HU-08 CA-01, CA-04 / RF-11: una fila por clase al cierre del intervalo.

        Las clases ausentes se guardan con 0. Las tres filas se confirman juntas: ante
        un corte, el intervalo queda completo o no queda.
        """
        filas = [(id_ejecucion, id_zona, clase.descripcion, conteo.get(clase, 0),
                  intervalo_inicio, intervalo_fin) for clase in Clase]
        with self._conexion:
            self._conexion.executemany(
                "INSERT INTO conteo (id_ejecucion, id_zona, id_clase, cantidad, intervalo_inicio,"
                " intervalo_fin) VALUES (?, ?,"
                " (SELECT id_clase FROM clase_vehiculo WHERE descripcion = ?), ?, ?, ?)",
                filas)

    def consultar_conteos(self, id_ejecucion: int) -> list[RegistroConteo]:
        """RF-11, CU-03: conteos de una ejecución, ordenados por intervalo, zona y clase."""
        filas = self._conexion.execute(
            "SELECT c.id_zona, cv.descripcion, c.cantidad, c.intervalo_inicio, c.intervalo_fin"
            " FROM conteo c JOIN clase_vehiculo cv ON cv.id_clase = c.id_clase"
            " WHERE c.id_ejecucion = ?"
            " ORDER BY c.intervalo_inicio, c.id_zona, c.id_clase", (id_ejecucion,)).fetchall()
        return [RegistroConteo(id_zona, Clase[descripcion.upper()], cantidad, inicio, fin)
                for id_zona, descripcion, cantidad, inicio, fin in filas]

    def zonas_por_posicion(self, id_ejecucion: int) -> dict[int, int]:
        """RN-09: id_zona de cada carril (posición 1..3) de la ejecución, según la zona de su video."""
        filas = self._conexion.execute(
            "SELECT ev.posicion, z.id_zona FROM ejecucion_video ev"
            " JOIN zona_virtual z ON z.id_video = ev.id_video WHERE ev.id_ejecucion = ?",
            (id_ejecucion,)).fetchall()
        zonas = dict(filas)
        faltantes = [str(p) for p in POSICIONES_CARRIL if p not in zonas]
        if faltantes:
            raise ErrorConfiguracion(f"Falta la zona virtual del carril {', '.join(faltantes)}.")
        return zonas

    def insertar_evento_fase(self, id_ejecucion: int, eventos: Iterable[EventoFase]) -> None:
        """RF-12, RNF-09: inserta los eventos de los planes en una sola transacción y solo por inserción.

        Cada posición de carril se guarda como el id_zona de su video (RN-09); marca_tiempo va en s de simulación.
        """
        zonas = self.zonas_por_posicion(id_ejecucion)
        filas = [(id_ejecucion, e.tipo_plan.value, zonas[e.posicion], e.estado.value, e.marca_tiempo, e.duracion,
                  e.demanda_asociada) for e in eventos]
        with self._conexion:
            self._conexion.executemany(
                "INSERT INTO evento_fase (id_ejecucion, tipo_plan, id_zona, estado, marca_tiempo, duracion,"
                " demanda_asociada) VALUES (?, ?, ?, ?, ?, ?, ?)", filas)

    def consultar_plan(self, id_ejecucion: int, tipo_plan: TipoPlan) -> list[EventoFase]:
        """RF-12, CU-06: eventos de un plan en el orden en que se generaron, con la posición de cada carril."""
        filas = self._conexion.execute(
            "SELECT ev.posicion, ef.estado, ef.marca_tiempo, ef.duracion, ef.demanda_asociada"
            " FROM evento_fase ef"
            " JOIN zona_virtual z ON z.id_zona = ef.id_zona"
            " JOIN ejecucion_video ev ON ev.id_ejecucion = ef.id_ejecucion AND ev.id_video = z.id_video"
            " WHERE ef.id_ejecucion = ? AND ef.tipo_plan = ? ORDER BY ef.id_evento",
            (id_ejecucion, tipo_plan.value)).fetchall()
        return [EventoFase(tipo_plan, posicion, EstadoSemaforo(estado), int(marca), duracion, demanda)
                for posicion, estado, marca, duracion, demanda in filas]

    def videos_por_posicion(self, id_ejecucion: int) -> dict[int, tuple[int, str]]:
        """RF-15: (id_video, nombre de archivo) de cada carril (posición 1..3) de la ejecución."""
        filas = self._conexion.execute(
            "SELECT ev.posicion, v.id_video, v.nombre_archivo FROM ejecucion_video ev"
            " JOIN video v ON v.id_video = ev.id_video WHERE ev.id_ejecucion = ?", (id_ejecucion,)).fetchall()
        return {posicion: (id_video, nombre) for posicion, id_video, nombre in filas}

    def guardar_conteo_manual(self, id_video: int, registros: Iterable[RegistroConteoManual]) -> None:
        """RF-15: guarda el conteo manual del video en la zona de su carril; uno nuevo reemplaza al anterior.

        `conteo_manual` es la referencia del video (no un resultado de la ejecución), así que no es de solo inserción.
        """
        id_zona = self._id_zona(id_video)
        if id_zona is None:
            raise ErrorConfiguracion("El video no tiene zona virtual: no se puede asociar el conteo manual.")
        filas = [(id_video, id_zona, r.clase.descripcion, r.intervalo_inicio, r.intervalo_fin, r.cantidad)
                 for r in registros]
        with self._conexion:
            self._conexion.execute("DELETE FROM conteo_manual WHERE id_video = ?", (id_video,))
            self._conexion.executemany(
                "INSERT INTO conteo_manual (id_video, id_zona, id_clase, intervalo_inicio, intervalo_fin,"
                " cantidad_referencia) VALUES (?, ?, (SELECT id_clase FROM clase_vehiculo WHERE descripcion = ?),"
                " ?, ?, ?)", filas)

    def insertar_metricas_validacion(self, id_ejecucion: int, metricas: Iterable[MetricaValidacion]) -> int:
        """RF-15: guarda precisión y error por carril y clase; las de precisión no definida (ΣCm = 0) no se guardan.

        Cada validación agrega filas nuevas (historial). Devuelve cuántas se guardaron.
        """
        zonas = self.zonas_por_posicion(id_ejecucion)
        filas = [(id_ejecucion, zonas[m.posicion], m.clase.descripcion, m.precision, m.error) for m in metricas
                 if m.precision is not None and m.posicion is not None and m.clase is not None]
        with self._conexion:
            self._conexion.executemany(
                "INSERT INTO metrica_validacion (id_ejecucion, id_zona, id_clase, precision, error_conteo)"
                " VALUES (?, ?, (SELECT id_clase FROM clase_vehiculo WHERE descripcion = ?), ?, ?)", filas)
        return len(filas)

    def exportar_csv(self, id_ejecucion: int, ruta: Path | str) -> int:
        """RF-14, RNF-10: escribe los conteos de la ejecución en `ruta` y devuelve cuántas filas de datos tiene.

        Una fila por intervalo, carril y clase, ordenadas por intervalo y carril. utf-8 con BOM, separador ';' y coma
        decimal para que Excel en español lo abra con sus columnas y tildes. Solo lee la base.
        """
        self.consultar_ejecucion(id_ejecucion)  # ErrorConfiguracion si no existe
        filas = self._conexion.execute(
            "SELECT ev.posicion, z.nombre_carril, v.nombre_archivo, c.intervalo_inicio, c.intervalo_fin,"
            " cv.descripcion, c.cantidad FROM conteo c"
            " JOIN zona_virtual z ON z.id_zona = c.id_zona"
            " JOIN ejecucion_video ev ON ev.id_ejecucion = c.id_ejecucion AND ev.id_video = z.id_video"
            " JOIN video v ON v.id_video = z.id_video"
            " JOIN clase_vehiculo cv ON cv.id_clase = c.id_clase"
            " WHERE c.id_ejecucion = ? ORDER BY c.intervalo_inicio, ev.posicion, c.id_clase",
            (id_ejecucion,)).fetchall()
        ruta = Path(ruta)
        ruta.parent.mkdir(parents=True, exist_ok=True)
        with ruta.open("w", encoding="utf-8-sig", newline="") as archivo:
            escritor = csv.writer(archivo, delimiter=SEPARADOR_CSV)
            escritor.writerow(ENCABEZADO_CSV)
            escritor.writerows(
                (id_ejecucion, posicion, nombre, video, _decimal(inicio), _decimal(fin), CLASE_CSV[clase], cantidad)
                for posicion, nombre, video, inicio, fin, clase, cantidad in filas)
        registro.info("Ejecución %d exportada a %s (%d filas)", id_ejecucion, ruta, len(filas))
        return len(filas)

    def cerrar(self) -> None:
        """Cierra la conexión con la base."""
        self._conexion.close()

    def _id_zona(self, id_video: int) -> int | None:
        fila = self._conexion.execute("SELECT id_zona FROM zona_virtual WHERE id_video = ?",
                                      (id_video,)).fetchone()
        return None if fila is None else fila[0]


def _decimal(segundos: float) -> str:
    """RNF-10: número con coma decimal (20.5 → '20,5'; 10.0 → '10')."""
    return f"{segundos:g}".replace(".", ",")
