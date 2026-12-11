"""Validación de resultados (RF-15, RF-17): conteo frente al conteo manual y comparación de los planes.

RF-15: el conteo manual se carga con el formato del CSV de conteos (RF-14) y se compara, intervalo por intervalo, con
el conteo automático registrado: error = Σ|Ca − Cm| y precisión = (1 − error / ΣCm) × 100 por carril y clase.

RF-17: métricas de comparación de los planes RECOMENDADO y FIJO.
Se calculan sobre la ocupación registrada, no sobre la imagen: los vehículos grabados obedecen al semáforo real
(riesgo R-11). Se recorre cada plan de a 1 s de simulación; el tiempo de video de cada carril avanza solo en verde o
amarillo (RN-11) y su demanda es la del último intervalo cerrado en ese instante (diseno.md §4.1, regla 1).
El amarillo no suma a ninguna métrica (regla 6). Las métricas de validación del conteo (RF-15) se agregan al cierre.
"""

from __future__ import annotations

import csv
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path

from semaforo.modelos import (
    ENCABEZADO_CSV,
    POSICIONES_CARRIL,
    Clase,
    ClaveConteo,
    ErrorConfiguracion,
    EstadoSemaforo,
    EventoFase,
    MetricasPlan,
    MetricaValidacion,
    RegistroConteoManual,
    ResultadoValidacion,
    SerieDemanda,
    TipoPlan,
    demanda_en_instante,
)

PASO_SEG = 1
"""Las métricas se acumulan por segundo de simulación, el mismo paso con que se generan los planes."""

_, _, _, COLUMNA_VIDEO, COLUMNA_INICIO, COLUMNA_FIN, COLUMNA_CLASE, COLUMNA_CANTIDAD = ENCABEZADO_CSV
COLUMNAS_CONTEO_MANUAL = (COLUMNA_VIDEO, COLUMNA_INICIO, COLUMNA_FIN, COLUMNA_CLASE, COLUMNA_CANTIDAD)
"""RF-15: columnas que se leen del CSV; las demás (ejecución, carril, nombre) se ignoran."""
CODIFICACIONES_CSV = ("utf-8-sig", "cp1252")
"""El CSV exportado es utf-8 con BOM; Excel en español lo vuelve a guardar en Windows-1252."""
SEPARADOR_CSV = ";"
DECIMALES_INTERVALO = 6
"""Los límites se redondean para comparar los intervalos del CSV con los de la base sin errores de coma flotante."""


class ValidadorResultados:
    """RF-15: valida el conteo frente al conteo manual. RF-17: compara los planes sobre la demanda registrada."""

    @staticmethod
    def cargar_conteo_manual(ruta: Path | str) -> list[RegistroConteoManual]:
        """RF-15: lee el conteo manual (formato del CSV de conteos); ErrorConfiguracion con la fila que falla."""
        filas = _leer_csv(Path(ruta))
        faltantes = [c for c in COLUMNAS_CONTEO_MANUAL if c not in (filas[0] if filas else [])]
        if faltantes:
            raise ErrorConfiguracion(f"Al conteo manual le falta la columna: {', '.join(faltantes)}.")
        indices = [filas[0].index(columna) for columna in COLUMNAS_CONTEO_MANUAL]
        registros, vistos = [], set()
        for numero, fila in enumerate(filas[1:], start=2):
            if not any(celda.strip() for celda in fila):
                continue  # Excel deja filas vacías al final
            registro = _registro_manual([fila[i] if i < len(fila) else "" for i in indices], numero)
            clave = (registro.video, registro.intervalo_inicio, registro.intervalo_fin, registro.clase)
            if clave in vistos:
                raise ErrorConfiguracion(f"Fila {numero}: el intervalo y la clase ya figuran en otra fila.")
            vistos.add(clave)
            registros.append(registro)
        if not registros:
            raise ErrorConfiguracion("El archivo no tiene filas de conteo manual.")
        return registros

    @staticmethod
    def calcular_metricas(automatico: Mapping[ClaveConteo, int],
                          manual: Mapping[ClaveConteo, int]) -> ResultadoValidacion:
        """RF-15: error y precisión por carril y clase sobre los intervalos que tienen ambos conteos.

        Un intervalo manual sin conteo automático (p. ej. después del último intervalo analizado) no se compara;
        se informa en `intervalos_sin_par`.
        """
        intervalos_auto = {clave[:3] for clave in automatico}
        intervalos_manual = {clave[:3] for clave in manual}
        comparados = intervalos_manual & intervalos_auto
        posiciones = sorted({posicion for posicion, _, _ in comparados})
        metricas = tuple(_metrica(posicion, clase, [(posicion, i, f) for p, i, f in comparados if p == posicion],
                                  automatico, manual)
                         for posicion in posiciones for clase in Clase)
        total = MetricaValidacion(None, None, *(sum(getattr(m, campo) for m in metricas)
                                                for campo in ("automatico", "manual", "error")))
        return ResultadoValidacion(metricas, total, len(comparados), len(intervalos_manual - intervalos_auto))

    @staticmethod
    def calcular_comparacion_planes(planes: Mapping[TipoPlan, Sequence[EventoFase]],
                                    demanda: Mapping[int, SerieDemanda]) -> dict[TipoPlan, MetricasPlan]:
        """HU-09 CA-05 / RF-17: métricas de cada plan, por carril y en total."""
        return {tipo: ValidadorResultados.calcular_metricas_plan(eventos, demanda) for tipo, eventos in planes.items()}

    @staticmethod
    def calcular_metricas_plan(eventos: Sequence[EventoFase], demanda: Mapping[int, SerieDemanda]) -> MetricasPlan:
        """RF-17: tiempo de verde sin demanda y espera acumulada de cada carril en un plan."""
        verde_sin_demanda, espera = {}, {}
        for posicion in POSICIONES_CARRIL:
            propios = sorted((e for e in eventos if e.posicion == posicion), key=lambda e: e.marca_tiempo)
            verde_sin_demanda[posicion], espera[posicion] = _metricas_carril(propios, demanda.get(posicion, ()))
        duracion = max((e.marca_tiempo + e.duracion for e in eventos), default=0)
        return MetricasPlan(duracion, verde_sin_demanda, espera)


def _metricas_carril(eventos: Sequence[EventoFase], serie: SerieDemanda) -> tuple[int, int]:
    """Segundos en verde con ocupación 0 y suma de la ocupación en cada segundo en rojo, para un carril."""
    t_video = 0
    verde_sin_demanda = espera = 0
    for evento in eventos:
        for _ in range(0, evento.duracion, PASO_SEG):
            ocupacion = demanda_en_instante(serie, t_video)
            if evento.estado is EstadoSemaforo.ROJO:
                espera += ocupacion
                continue
            if evento.estado is EstadoSemaforo.VERDE and ocupacion == 0:
                verde_sin_demanda += PASO_SEG
            t_video += PASO_SEG  # RN-11: avanza en verde y en amarillo; el amarillo no suma (regla 6)
    return verde_sin_demanda, espera


def _leer_csv(ruta: Path) -> list[list[str]]:
    """Filas del CSV con la primera codificación que lo decodifica (utf-8 con BOM o Windows-1252)."""
    for codificacion in CODIFICACIONES_CSV:
        try:
            with ruta.open(encoding=codificacion, newline="") as archivo:
                return list(csv.reader(archivo, delimiter=SEPARADOR_CSV))
        except UnicodeDecodeError:
            continue
        except OSError as error:
            raise ErrorConfiguracion(f"No se pudo abrir el conteo manual: {error}") from error
    raise ErrorConfiguracion("El conteo manual no está en utf-8 ni en Windows-1252.")


def _registro_manual(celdas: Sequence[str], numero: int) -> RegistroConteoManual:
    """Una fila del CSV (video, inicio, fin, clase, cantidad) → registro; ErrorConfiguracion si algo no es válido."""
    video, inicio, fin, clase, cantidad = (celda.strip() for celda in celdas)
    try:
        inicio_seg, fin_seg = (round(float(valor.replace(",", ".")), DECIMALES_INTERVALO) for valor in (inicio, fin))
        cantidad_int = int(cantidad)
    except ValueError as error:
        raise ErrorConfiguracion(f"Fila {numero}: el intervalo y la cantidad deben ser números.") from error
    nombre_clase = clase.lower().replace("ó", "o")
    if nombre_clase not in {c.descripcion for c in Clase}:
        raise ErrorConfiguracion(f"Fila {numero}: la clase «{clase}» no es auto, moto ni camión (RN-02).")
    if not video or cantidad_int < 0 or fin_seg <= inicio_seg:
        raise ErrorConfiguracion(f"Fila {numero}: falta el video, la cantidad es negativa o el intervalo no es válido.")
    return RegistroConteoManual(video, Clase[nombre_clase.upper()], cantidad_int, inicio_seg, fin_seg)


def _metrica(posicion: int, clase: Clase, intervalos: Iterable[tuple[int, float, float]],
             automatico: Mapping[ClaveConteo, int], manual: Mapping[ClaveConteo, int]) -> MetricaValidacion:
    """RF-15: Σ Ca, Σ Cm y Σ|Ca − Cm| de un carril y clase; una clase ausente en un intervalo cuenta 0."""
    pares = [(automatico.get((*intervalo, clase), 0), manual.get((*intervalo, clase), 0)) for intervalo in intervalos]
    return MetricaValidacion(posicion, clase, sum(a for a, _ in pares), sum(m for _, m in pares),
                             sum(abs(a - m) for a, m in pares))
