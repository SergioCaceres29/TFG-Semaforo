"""Validación de resultados (RF-15, RF-17): métricas de comparación de los planes RECOMENDADO y FIJO.

Se calculan sobre la ocupación registrada, no sobre la imagen: los vehículos grabados obedecen al semáforo real
(riesgo R-11). Se recorre cada plan de a 1 s de simulación; el tiempo de video de cada carril avanza solo en verde o
amarillo (RN-11) y su demanda es la del último intervalo cerrado en ese instante (diseno.md §4.1, regla 1).
El amarillo no suma a ninguna métrica (regla 6). Las métricas de validación del conteo (RF-15) se agregan al cierre.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from semaforo.modelos import (
    POSICIONES_CARRIL,
    EstadoSemaforo,
    EventoFase,
    MetricasPlan,
    SerieDemanda,
    TipoPlan,
    demanda_en_instante,
)

PASO_SEG = 1
"""Las métricas se acumulan por segundo de simulación, el mismo paso con que se generan los planes."""


class ValidadorResultados:
    """RF-17: compara los planes sobre la demanda registrada de cada carril."""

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
