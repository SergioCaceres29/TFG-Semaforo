"""Pruebas de validacion.py: métricas de comparación de planes (RF-17, HU-09 CA-05 · CP-27) y métricas de validación
del conteo frente al conteo manual (RF-15 · CP-15).

Plan y demanda armados a mano para comparar con un cálculo manual segundo a segundo (diseno.md §4.1, reglas 1 y 6).
"""

import csv
import tempfile
import unittest
from pathlib import Path

import semaforo.validacion
from semaforo.modelos import (
    ENCABEZADO_CSV,
    Clase,
    ErrorConfiguracion,
    EstadoSemaforo,
    EventoFase,
    MetricasPlan,
    RegistroConteoManual,
    TipoPlan,
)
from semaforo.validacion import ValidadorResultados
from tests.auditoria import modulos_importados

V, A, R = EstadoSemaforo.VERDE, EstadoSemaforo.AMARILLO, EstadoSemaforo.ROJO


def plan(tipo: TipoPlan, fases: dict[int, list[tuple[EstadoSemaforo, int]]]) -> list[EventoFase]:
    """Eventos de un plan a partir de la secuencia (estado, duración) de cada carril; la demanda asociada no se usa."""
    eventos = []
    for posicion, secuencia in fases.items():
        inicio = 0
        for estado, duracion in secuencia:
            eventos.append(EventoFase(tipo, posicion, estado, inicio, duracion, 0))
            inicio += duracion
    return sorted(eventos, key=lambda e: (e.marca_tiempo, e.posicion))


DEMANDA = {
    1: ((1.0, 2), (3.0, 0), (4.0, 7), (5.0, 4)),
    2: ((1.0, 3), (2.0, 1)),
    3: ((1.0, 2),),
}
"""(intervalo_fin en s del video, demanda) de cada carril."""

RECOMENDADO = plan(TipoPlan.RECOMENDADO, {1: [(V, 4), (A, 1), (R, 5)], 2: [(R, 5), (V, 4), (A, 1)], 3: [(R, 10)]})
"""Cálculo manual (t_video avanza solo en verde y amarillo, RN-11):
carril 1: verde con t_video 0, 1, 2, 3 → demanda 0, 2, 2, 0 → 2 s sin demanda; amarillo en t_video 4 (demanda 7) no
suma; rojo 5 s congelado en t_video 5 → demanda 4 → espera 20.
carril 2: rojo 5 s en t_video 0 → demanda 0 → espera 0; verde con t_video 0..3 → 0, 3, 1, 1 → 1 s sin demanda.
carril 3: rojo 10 s en t_video 0 (antes del primer cierre) → espera 0."""

FIJO = plan(TipoPlan.FIJO, {1: [(V, 3), (A, 1), (R, 6)], 2: [(R, 4), (V, 3), (A, 1), (R, 2)], 3: [(R, 8), (V, 2)]})
"""carril 1: verde t_video 0..2 → 0, 2, 2 → 1 s; amarillo en 3; rojo 6 s en t_video 4 → demanda 7 → espera 42.
carril 2: rojo 4 s en 0 → 0; verde 0..2 → 0, 3, 1 → 1 s; amarillo en 3; rojo 2 s en t_video 4 → demanda 1 → espera 2.
carril 3: rojo 8 s en 0 → 0; verde t_video 0, 1 → 0, 2 → 1 s."""


class TestComparacionPlanes(unittest.TestCase):
    def setUp(self):
        self.metricas = ValidadorResultados.calcular_comparacion_planes(
            {TipoPlan.RECOMENDADO: RECOMENDADO, TipoPlan.FIJO: FIJO}, DEMANDA)

    def test_cp27_ca05_metricas_por_carril_coinciden_con_el_calculo_manual(self):
        """HU-09 CA-05 / RF-17: verde sin demanda y espera acumulada por carril, como en el cálculo manual."""
        self.assertEqual(self.metricas[TipoPlan.RECOMENDADO],
                         MetricasPlan(10, {1: 2, 2: 1, 3: 0}, {1: 20, 2: 0, 3: 0}))
        self.assertEqual(self.metricas[TipoPlan.FIJO],
                         MetricasPlan(10, {1: 1, 2: 1, 3: 1}, {1: 42, 2: 2, 3: 0}))

    def test_cp27_ca05_totales_de_ambos_planes(self):
        """HU-09 CA-05: el total es la suma de los tres carriles, para cada plan."""
        recomendado, fijo = self.metricas[TipoPlan.RECOMENDADO], self.metricas[TipoPlan.FIJO]
        self.assertEqual((recomendado.total_verde_sin_demanda, recomendado.total_espera_acumulada), (3, 20))
        self.assertEqual((fijo.total_verde_sin_demanda, fijo.total_espera_acumulada), (3, 44))

    def test_cp27_ambos_planes_duran_lo_mismo(self):
        """RF-17: la comparación es sobre planes de la misma duración."""
        self.assertEqual(self.metricas[TipoPlan.RECOMENDADO].duracion, self.metricas[TipoPlan.FIJO].duracion)

    def test_cp27_amarillo_no_suma_a_ninguna_metrica(self):
        """Regla 6 (confirmada 02/12/2026): el amarillo no es verde sin demanda ni espera, aunque haya o no demanda."""
        solo_amarillo = plan(TipoPlan.FIJO, {1: [(A, 5)], 2: [(A, 5)], 3: [(A, 5)]})
        metricas = ValidadorResultados.calcular_metricas_plan(solo_amarillo, DEMANDA)
        self.assertEqual((metricas.total_verde_sin_demanda, metricas.total_espera_acumulada), (0, 0))

    def test_cp27_rojo_usa_la_demanda_congelada_en_el_instante_del_video(self):
        """RN-11: en rojo la ocupación es la del instante en que el video del carril quedó detenido."""
        rojo_tras_verde = plan(TipoPlan.FIJO, {1: [(V, 5), (R, 3)], 2: [(R, 8)], 3: [(R, 8)]})
        metricas = ValidadorResultados.calcular_metricas_plan(rojo_tras_verde, DEMANDA)
        self.assertEqual(metricas.espera_acumulada[1], 3 * 4)  # t_video congelado en 5 → demanda 4

AUTO, MOTO, CAMION = Clase.AUTO, Clase.MOTO, Clase.CAMION


def conteos(por_intervalo: dict[tuple[int, float, float], tuple[int, int, int]]) -> dict:
    """{(carril, inicio, fin): (autos, motos, camiones)} → {(carril, inicio, fin, clase): cantidad}."""
    return {(p, i, f, clase): n for (p, i, f), cantidades in por_intervalo.items()
            for clase, n in zip((AUTO, MOTO, CAMION), cantidades)}


AUTOMATICO = conteos({(1, 0.0, 10.0): (4, 1, 0), (1, 10.0, 20.0): (2, 0, 1), (2, 0.0, 10.0): (0, 0, 0),
                      (2, 10.0, 20.0): (3, 0, 0), (3, 0.0, 10.0): (3, 0, 0), (3, 10.0, 20.0): (1, 0, 0)})
MANUAL = conteos({(1, 0.0, 10.0): (5, 1, 0), (1, 10.0, 20.0): (2, 1, 1), (1, 20.0, 30.0): (3, 0, 0),
                  (2, 0.0, 10.0): (2, 0, 0), (3, 0.0, 10.0): (2, 0, 0), (3, 10.0, 20.0): (2, 0, 0)})
"""Cálculo manual (error = Σ por intervalo de |Ca − Cm|; el intervalo 20–30 del carril 1 no tiene conteo automático):
carril 1 auto: Ca 4+2 = 6, Cm 5+2 = 7, error 1+0 = 1 → (1 − 1/7) × 100 = 85,71 %
carril 1 moto: Ca 1, Cm 2, error 0+1 = 1 → 50 % · carril 1 camión: Ca 1, Cm 1, error 0 → 100 %
carril 2 auto: Ca 0, Cm 2, error 2 → 0 % (el intervalo 10–20 del carril 2 no tiene conteo manual)
carril 3 auto: Ca 3+1 = 4, Cm 2+2 = 4, error 1+1 = 2 → 50 % (las sumas coinciden, pero el error no se compensa)
motos y camiones de los carriles 2 y 3: Cm = 0 → precisión no definida
total: Ca 12, Cm 16, error 6 → (1 − 6/16) × 100 = 62,5 %"""


class TestMetricasValidacion(unittest.TestCase):
    def setUp(self):
        self.resultado = ValidadorResultados.calcular_metricas(AUTOMATICO, MANUAL)
        self.por_clave = {(m.posicion, m.clase): m for m in self.resultado.metricas}

    def test_cp15_error_y_precision_por_carril_y_clase(self):
        """RF-15: error = Σ|Ca − Cm| y precisión = (1 − error/ΣCm) × 100, como en el cálculo manual."""
        esperado = {(1, AUTO): (6, 7, 1, 100 * 6 / 7), (1, MOTO): (1, 2, 1, 50.0), (1, CAMION): (1, 1, 0, 100.0),
                    (2, AUTO): (0, 2, 2, 0.0), (3, AUTO): (4, 4, 2, 50.0)}
        for clave, (automatico, manual, error, precision) in esperado.items():
            metrica = self.por_clave[clave]
            self.assertEqual((metrica.automatico, metrica.manual, metrica.error), (automatico, manual, error), clave)
            self.assertAlmostEqual(metrica.precision, precision, places=6, msg=clave)

    def test_cp15_sin_conteo_manual_la_precision_no_esta_definida(self):
        """RF-15: con ΣCm = 0 la fórmula divide por cero: la precisión queda sin valor (no se inventa un 100 %)."""
        self.assertIsNone(self.por_clave[(2, MOTO)].precision)
        self.assertIsNone(self.por_clave[(3, CAMION)].precision)

    def test_cp15_total_e_intervalos_comparados(self):
        """RF-15 / RNF-02: total sobre todos los carriles y clases; solo cuentan los intervalos con ambos conteos."""
        total = self.resultado.total
        self.assertEqual((total.posicion, total.clase, total.automatico, total.manual, total.error),
                         (None, None, 12, 16, 6))
        self.assertAlmostEqual(total.precision, 62.5)
        self.assertEqual((self.resultado.intervalos_comparados, self.resultado.intervalos_sin_par), (5, 1))
        self.assertEqual(len(self.resultado.metricas), 3 * 3)  # tres carriles con conteo manual × tres clases


class TestCargaConteoManual(unittest.TestCase):
    """RF-15: el conteo manual se carga con el formato del CSV exportado (RF-14), editado en Excel."""

    def setUp(self):
        carpeta = tempfile.TemporaryDirectory()
        self.addCleanup(carpeta.cleanup)
        self.ruta = Path(carpeta.name) / "manual.csv"

    def escribir(self, filas, encabezado=ENCABEZADO_CSV, codificacion="utf-8-sig") -> None:
        with self.ruta.open("w", encoding=codificacion, newline="") as archivo:
            escritor = csv.writer(archivo, delimiter=";")
            escritor.writerow(encabezado)
            escritor.writerows(filas)

    def test_cp15_lee_el_formato_exportado(self):
        """RF-15: video, intervalo (coma decimal), clase (con o sin tilde) y cantidad; el resto no se usa."""
        self.escribir([["1", "1", "Ruta 14", "VIDEO CARRIL 1.mp4", "0", "10", "auto", "5"],
                       ["1", "1", "Ruta 14", "VIDEO CARRIL 1.mp4", "10", "20,5", "camión", "2"],
                       ["7", "2", "Otro nombre", "VIDEO CARRIL 2.mp4", "0", "10", "Camion", "0"]])
        self.assertEqual(ValidadorResultados.cargar_conteo_manual(self.ruta), [
            RegistroConteoManual("VIDEO CARRIL 1.mp4", AUTO, 5, 0.0, 10.0),
            RegistroConteoManual("VIDEO CARRIL 1.mp4", CAMION, 2, 10.0, 20.5),
            RegistroConteoManual("VIDEO CARRIL 2.mp4", CAMION, 0, 0.0, 10.0)])

    def test_cp15_acepta_el_csv_guardado_por_excel_en_ansi(self):
        """RNF-10: Excel en español guarda «CSV (delimitado por comas)» en Windows-1252; se lee igual."""
        self.escribir([["1", "1", "Sagrado Corazón", "carril1.mp4", "0", "10", "camión", "3"]], codificacion="cp1252")
        self.assertEqual(ValidadorResultados.cargar_conteo_manual(self.ruta),
                         [RegistroConteoManual("carril1.mp4", CAMION, 3, 0.0, 10.0)])

    def test_cp15_errores_con_la_fila_que_falla(self):
        """RNF-05: columna faltante, clase fuera de RN-02, cantidad inválida o fila repetida → mensaje controlado."""
        fila = ["1", "1", "Ruta 14", "carril1.mp4", "0", "10", "auto", "5"]
        casos = {
            "falta la columna": ([fila[:7]], ENCABEZADO_CSV[:7]),
            "clase fuera de RN-02": ([[*fila[:6], "bicicleta", "1"]], ENCABEZADO_CSV),
            "cantidad negativa": ([[*fila[:7], "-1"]], ENCABEZADO_CSV),
            "cantidad vacía": ([[*fila[:7], ""]], ENCABEZADO_CSV),
            "intervalo no numérico": ([[*fila[:4], "a", *fila[5:]]], ENCABEZADO_CSV),
            "fila repetida": ([fila, fila], ENCABEZADO_CSV),
        }
        for caso, (filas, encabezado) in casos.items():
            with self.subTest(caso):
                self.escribir(filas, encabezado)
                with self.assertRaises(ErrorConfiguracion):
                    ValidadorResultados.cargar_conteo_manual(self.ruta)

    def test_cp15_archivo_inexistente_o_vacio(self):
        """RNF-05: sin archivo o sin filas de conteo → ErrorConfiguracion."""
        with self.assertRaises(ErrorConfiguracion):
            ValidadorResultados.cargar_conteo_manual(self.ruta)
        self.escribir([])
        with self.assertRaises(ErrorConfiguracion):
            ValidadorResultados.cargar_conteo_manual(self.ruta)

    def test_cp18_conteo_manual_de_referencia_se_carga(self):
        """RNF-02 (CP-18): el conteo manual de referencia de los tres carriles tiene el formato de RF-15."""
        ruta = Path(__file__).resolve().parent.parent / "datos" / "validacion" / "conteo_manual_referencia.csv"
        registros = ValidadorResultados.cargar_conteo_manual(ruta)
        totales = {}
        for registro in registros:
            self.assertEqual((registro.intervalo_inicio, registro.intervalo_fin), (0.0, 10.0))
            totales[(registro.video, registro.clase)] = registro.cantidad
        self.assertEqual(totales, {
            ("VIDEO CARRIL 1.mp4", AUTO): 13, ("VIDEO CARRIL 1.mp4", MOTO): 7, ("VIDEO CARRIL 1.mp4", CAMION): 0,
            ("VIDEO CARRIL 2.mp4", AUTO): 9, ("VIDEO CARRIL 2.mp4", MOTO): 2, ("VIDEO CARRIL 2.mp4", CAMION): 0,
            ("VIDEO CARRIL 3.mp4", AUTO): 7, ("VIDEO CARRIL 3.mp4", MOTO): 4, ("VIDEO CARRIL 3.mp4", CAMION): 0})

    def test_cp23_validacion_solo_importa_modelos(self):
        """RNF-07: validacion.py no importa otros módulos del paquete, ni la base, ni la imagen."""
        importados = modulos_importados(semaforo.validacion)
        self.assertEqual({m for m in importados if m.startswith("semaforo")}, {"semaforo.modelos"})
        self.assertFalse(importados & {"sqlite3", "cv2", "numpy"})


if __name__ == "__main__":
    unittest.main()
