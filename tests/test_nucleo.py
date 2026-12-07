"""Pruebas de nucleo.py: carga y validación de los tres videos (HU-01, RF-01), generación y registro de los planes
(HU-06, RF-12) y análisis de los tres videos con su visualización (CU-02, HU-07)."""

import csv
import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from semaforo.decision import MotorDecision, agrupar_demanda
from semaforo.modelos import (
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
    MetadatosVideo,
    Parametros,
    ProgresoEjecucion,
    ResultadoAnalisis,
    TipoPlan,
    Zona,
)
from semaforo.nucleo import (
    DETECTAR_CADA_CUADROS,
    CarrilAnalisis,
    GestorDemostracion,
    GestorEjecucion,
    cargar_video,
    comparar_planes,
    crear_gestor_zonas,
    detalle_ejecucion,
    exportar_conteos,
    generar_planes,
    listar_ejecuciones,
    validar_ejecucion,
    validar_videos_carriles,
)
from semaforo.persistencia import RepositorioSQLite
from tests.fabrica_videos import ALTO_PRUEBA, ANCHO_PRUEBA, CUADROS_PRUEBA, FPS_PRUEBA, crear_mp4
from tests.test_persistencia import PARAMETROS, VERSION_MODELO, preparar_carriles


def metadatos(fps: float = 30.0, cuadros: int = 300) -> MetadatosVideo:
    return MetadatosVideo(Path("carril.mp4"), fps, cuadros, 1920, 1080)


class TestValidarVideosCarriles(unittest.TestCase):
    def test_cp01_ca05_exige_video_en_los_tres_carriles(self):
        """HU-01 CA-05 / RN-01: la ejecución no se habilita hasta tener los tres videos."""
        with self.assertRaisesRegex(ErrorVideo, "3"):
            validar_videos_carriles({1: metadatos(), 2: metadatos()})

    def test_cp01_ca06_rechaza_fps_distintos(self):
        """HU-01 CA-06: fps distintos entre carriles → ErrorVideo con mensaje."""
        with self.assertRaisesRegex(ErrorVideo, "fps"):
            validar_videos_carriles({1: metadatos(30.0), 2: metadatos(30.0), 3: metadatos(25.0)})

    def test_cp01_ca06_duracion_comun_es_la_del_mas_corto(self):
        """HU-01 CA-06: si la duración difiere, se procesa hasta el final del más corto."""
        duracion = validar_videos_carriles(
            {1: metadatos(cuadros=300), 2: metadatos(cuadros=240), 3: metadatos(cuadros=270)})
        self.assertAlmostEqual(duracion, 8.0)

    def test_cp01_ca06_tolera_redondeo_de_fps(self):
        """HU-01 CA-06: 29.97 informado con distinto redondeo cuenta como el mismo fps."""
        duracion = validar_videos_carriles(
            {1: metadatos(29.97), 2: metadatos(29.97003), 3: metadatos(29.9700299)})
        self.assertGreater(duracion, 0)


class TestCargarVideo(unittest.TestCase):
    def test_cp01_ca03_cargar_video_devuelve_metadatos_y_primer_cuadro(self):
        """HU-01 CA-03: al cargar se obtienen los metadatos y el primer cuadro a mostrar."""
        with tempfile.TemporaryDirectory() as carpeta:
            cargado = cargar_video(crear_mp4(Path(carpeta) / "carril1.mp4"))
        self.assertAlmostEqual(cargado.metadatos.duracion, CUADROS_PRUEBA / FPS_PRUEBA, places=2)
        self.assertEqual(cargado.primer_cuadro.ndim, 3)


class TestGestorZonas(unittest.TestCase):
    TRIANGULO = ((0, 0), (100, 0), (50, 80))

    def setUp(self):
        self.gestor = crear_gestor_zonas(":memory:")
        self.id_video = self.gestor.registrar_video(metadatos())

    def tearDown(self):
        self.gestor.cerrar()

    def test_cp02_ca02_rechaza_zona_invalida_sin_guardarla(self):
        """HU-02 CA-02: con nombre repetido entre carriles no se guarda nada."""
        with self.assertRaises(ErrorConfiguracion):
            self.gestor.guardar_zona(self.id_video, Zona("Norte", self.TRIANGULO), ["Norte"])
        self.assertIsNone(self.gestor.zona_guardada(self.id_video))

    def test_cp03_ca03_zona_guardada_se_recupera_al_registrar_de_nuevo_el_video(self):
        """HU-02 CA-03 / RF-03: la zona queda asociada al video y se reutiliza."""
        guardada = self.gestor.guardar_zona(self.id_video, Zona(" Norte ", self.TRIANGULO), [])
        self.assertEqual(guardada.nombre_carril, "Norte")
        id_video = self.gestor.registrar_video(metadatos())
        self.assertEqual(self.gestor.zona_guardada(id_video), guardada)


DURACION_PLAN = 60
"""Segundos de simulación de los planes de prueba (= tramo analizado)."""

CONTEO_POR_CARRIL = {1: {Clase.AUTO: 6, Clase.MOTO: 2}, 2: {Clase.AUTO: 1}, 3: {Clase.CAMION: 3}}
"""Demanda simulada por intervalo: solo el carril 1 supera el umbral (8 > 5). Cede en verde_max (28 s) y, con su video
congelado en 31 s (RN-11), recupera el verde cuando el carril 2 cumple verde_min: el RECOMENDADO difiere del FIJO."""


class TestGenerarPlanes(unittest.TestCase):
    """HU-06, RF-12 (CP-12, diseno.md §2.2): al terminar el análisis se generan y guardan ambos planes."""

    def setUp(self):
        self.repo = RepositorioSQLite()
        videos, self.zonas = preparar_carriles(self.repo)
        self.id_ejecucion = self.repo.insertar_ejecucion(PARAMETROS, videos, VERSION_MODELO)
        self.repo.actualizar_estado_ejecucion(self.id_ejecucion, EstadoEjecucion.EN_EJECUCION)
        for inicio in range(0, DURACION_PLAN, PARAMETROS.intervalo_seg):
            for posicion, conteo in CONTEO_POR_CARRIL.items():
                self.repo.insertar_conteo(self.id_ejecucion, self.zonas[posicion], conteo, inicio,
                                          inicio + PARAMETROS.intervalo_seg)

    def tearDown(self):
        self.repo.cerrar()

    def test_cp12_genera_y_guarda_ambos_planes_y_finaliza(self):
        """RF-12: los dos planes quedan en evento_fase tal como se generaron y la ejecución pasa a Finalizada."""
        planes = generar_planes(self.repo, self.id_ejecucion, PARAMETROS, DURACION_PLAN)
        for tipo in TipoPlan:
            self.assertTrue(planes[tipo])
            self.assertEqual(self.repo.consultar_plan(self.id_ejecucion, tipo), planes[tipo])
        self.assertIs(self.repo.estado_ejecucion(self.id_ejecucion), EstadoEjecucion.FINALIZADA)

    def test_cp12_planes_sobre_la_demanda_registrada_de_cada_carril(self):
        """HU-06, RN-11: los planes salen del motor con la demanda guardada, cada zona en la posición de su carril."""
        demanda = agrupar_demanda(self.repo.consultar_conteos(self.id_ejecucion),
                                  {zona: posicion for posicion, zona in self.zonas.items()})
        motor = MotorDecision(PARAMETROS)
        planes = generar_planes(self.repo, self.id_ejecucion, PARAMETROS, DURACION_PLAN)
        self.assertEqual(planes[TipoPlan.RECOMENDADO], motor.generar_plan_recomendado(demanda, DURACION_PLAN))
        self.assertEqual(planes[TipoPlan.FIJO], motor.generar_plan_fijo(demanda, DURACION_PLAN))
        fases = {tipo: [(e.posicion, e.estado, e.marca_tiempo, e.duracion) for e in planes[tipo]] for tipo in TipoPlan}
        self.assertNotEqual(fases[TipoPlan.RECOMENDADO], fases[TipoPlan.FIJO])  # el carril 1 supera el umbral

    def test_cp12_ejecucion_abortada_no_genera_planes(self):
        """Regla 5 (diseno.md §4.1): una ejecución abortada no genera planes y conserva su estado."""
        self.repo.actualizar_estado_ejecucion(self.id_ejecucion, EstadoEjecucion.ABORTADA)
        with self.assertRaisesRegex(ErrorConfiguracion, "interrumpi"):
            generar_planes(self.repo, self.id_ejecucion, PARAMETROS, DURACION_PLAN)
        for tipo in TipoPlan:
            self.assertEqual(self.repo.consultar_plan(self.id_ejecucion, tipo), [])
        self.assertIs(self.repo.estado_ejecucion(self.id_ejecucion), EstadoEjecucion.ABORTADA)

    def test_cp12_ejecucion_finalizada_no_vuelve_a_generar(self):
        """RNF-09: los planes se generan una sola vez por ejecución; repetirlo no duplica eventos."""
        generar_planes(self.repo, self.id_ejecucion, PARAMETROS, DURACION_PLAN)
        guardado = self.repo.consultar_plan(self.id_ejecucion, TipoPlan.RECOMENDADO)
        with self.assertRaises(ErrorConfiguracion):
            generar_planes(self.repo, self.id_ejecucion, PARAMETROS, DURACION_PLAN)
        self.assertEqual(self.repo.consultar_plan(self.id_ejecucion, TipoPlan.RECOMENDADO), guardado)


ZONA_COMPLETA = ((0, 0), (ANCHO_PRUEBA - 1, 0), (ANCHO_PRUEBA - 1, ALTO_PRUEBA - 1), (0, ALTO_PRUEBA - 1))
PARAMETROS_ANALISIS = Parametros(umbral_demanda=1, umbral_confianza=0.5, intervalo_seg=1, verde_min=1, verde_max=2,
                                 amarillo=1)
"""Intervalo de 1 s: los videos de prueba (20 cuadros a 10 fps) cierran [0, 1) en t = 1,0 y descartan [1, 2)."""
TAMANOS_VISTA = {posicion: (ANCHO_PRUEBA, ALTO_PRUEBA) for posicion in POSICIONES_CARRIL}
DETECCIONES = {
    1: [Deteccion(Clase.AUTO, 0.9, 10, 5, 30, 30)],
    2: [Deteccion(Clase.AUTO, 0.8, 5, 5, 20, 20), Deteccion(Clase.MOTO, 0.7, 30, 10, 40, 30)],
    3: [],
}
"""Detecciones simuladas de cada cuadro (todas con el centro inferior dentro de la zona de su video)."""
INTERVALOS_CERRADOS = 1


class DetectorFalso:
    """Reemplaza al modelo: devuelve DETECCIONES en cada lote y permite actuar en un lote dado."""

    def __init__(self, al_detectar=None):
        self.lotes = 0
        self._al_detectar = al_detectar

    def detectar(self, cuadros):
        self.lotes += 1
        if len(cuadros) != len(POSICIONES_CARRIL):
            raise AssertionError("La detección debe recibir en lote un cuadro por carril.")
        if self._al_detectar is not None:
            self._al_detectar(self.lotes)
        return [list(DETECCIONES[posicion]) for posicion in POSICIONES_CARRIL]


CUADRO_DE_CIERRE = int(PARAMETROS_ANALISIS.intervalo_seg * FPS_PRUEBA)
"""Primer cuadro con t ≥ 1 s: cierra el intervalo [0, 1)."""


class DetectorPorCuadro:
    """Detector simulado cuyo resultado depende del cuadro: en el cuadro n hay n % CICLO autos en cada zona.

    Los videos de prueba tienen en el cuadro n el color liso n · 10 (fabrica_videos), así se recupera n.
    """

    CICLO = 4

    def __init__(self):
        self.cuadros = []

    def detectar(self, cuadros):
        n = round(float(cuadros[0].mean()) / 10)
        self.cuadros.append(n)
        autos = [Deteccion(Clase.AUTO, 0.9, 10, 5, 30, 30)] * (n % self.CICLO)
        return [list(autos) for _ in cuadros]


class TestGestorEjecucion(unittest.TestCase):
    """CU-02, HU-07 (diseno.md §2.1): análisis de los tres videos sin semáforo, con detector simulado."""

    def setUp(self):
        self._temporal = tempfile.TemporaryDirectory()
        carpeta = Path(self._temporal.name)
        self.ruta_base = carpeta / "semaforo.db"
        repo = RepositorioSQLite(self.ruta_base)
        self.carriles = {}
        for posicion in POSICIONES_CARRIL:
            datos = cargar_video(crear_mp4(carpeta / f"carril{posicion}.mp4")).metadatos
            id_video = repo.registrar_video(datos)
            repo.guardar_zona(id_video, Zona(f"Carril {posicion}", ZONA_COMPLETA))
            self.carriles[posicion] = CarrilAnalisis(datos, id_video, repo.obtener_zona(id_video))
        repo.cerrar()
        self.mensajes = []
        self.detector = DetectorFalso()

    def tearDown(self):
        self._temporal.cleanup()

    def gestor(self, fabrica_detector=None, detectar_cada: int = 1) -> GestorEjecucion:
        """Por defecto detecta todos los cuadros, para contar lotes cuadro a cuadro; las pruebas de RNF-03 usan
        DETECTAR_CADA_CUADROS."""
        return GestorEjecucion(self.mensajes.append, self.ruta_base,
                               fabrica_detector or (lambda _umbral: self.detector), detectar_cada)

    def analizar(self, gestor: GestorEjecucion | None = None) -> tuple[GestorEjecucion, EstadoEjecucion]:
        gestor = gestor or self.gestor()
        return gestor, gestor.analizar(self.carriles, PARAMETROS_ANALISIS, TAMANOS_VISTA)

    def de_tipo(self, tipo):
        return [m for m in self.mensajes if isinstance(m, tipo)]

    def consultar(self, consulta):
        repo = RepositorioSQLite(self.ruta_base)
        try:
            return consulta(repo)
        finally:
            repo.cerrar()

    def test_cp09_ca03_cuadro_anotado_de_los_tres_carriles_en_cada_cuadro(self):
        """HU-07 CA-01, CA-03 / RF-09: por cada cuadro se publica la imagen anotada de los tres carriles."""
        self.analizar()
        cuadros = self.de_tipo(CuadroCarril)
        self.assertEqual(len(cuadros), CUADROS_PRUEBA * len(POSICIONES_CARRIL))
        for n in range(CUADROS_PRUEBA):
            lote = cuadros[n * 3:(n + 1) * 3]
            self.assertEqual([c.posicion for c in lote], list(POSICIONES_CARRIL))
            self.assertTrue(all(c.ppm.startswith(b"P6") for c in lote))
        self.assertEqual(self.detector.lotes, CUADROS_PRUEBA)

    def test_cp09_ca02_conteo_vigente_de_la_zona_de_cada_carril(self):
        """HU-07 CA-02 / RF-06: cada carril publica la ocupación de su zona en el cuadro, por clase."""
        self.analizar()
        ultimos = {m.posicion: m for m in self.de_tipo(ActualizacionCarril)}
        self.assertEqual(ultimos[1].conteo, {Clase.AUTO: 1, Clase.MOTO: 0, Clase.CAMION: 0})
        self.assertEqual(ultimos[2].demanda, 2)
        self.assertEqual(ultimos[3].demanda, 0)

    def test_cp09_analisis_sin_semaforo_con_progreso_en_segundos_del_video(self):
        """CLAUDE.md §6: durante el análisis no hay estados de semáforo; el avance va en s del video (n / fps)."""
        self.analizar()
        self.assertEqual(self.de_tipo(CambioFase), [])
        progresos = self.de_tipo(ProgresoEjecucion)
        self.assertAlmostEqual(progresos[-1].marca_tiempo, (CUADROS_PRUEBA - 1) / FPS_PRUEBA)
        self.assertAlmostEqual(progresos[-1].duracion, CUADROS_PRUEBA / FPS_PRUEBA)
        self.assertTrue(all(p.estado is EstadoEjecucion.EN_EJECUCION for p in progresos))

    def test_cp11_guarda_el_conteo_de_cada_intervalo_cerrado(self):
        """HU-08 CA-01 / RN-03: una fila por zona y clase al cierre; el intervalo incompleto se descarta."""
        gestor, _ = self.analizar()
        conteos = self.consultar(lambda repo: repo.consultar_conteos(gestor.id_ejecucion))
        self.assertEqual(len(conteos), INTERVALOS_CERRADOS * len(POSICIONES_CARRIL) * len(Clase))
        zona_1 = self.carriles[1].zona.id_zona
        autos_1 = [c for c in conteos if c.id_zona == zona_1 and c.clase is Clase.AUTO]
        self.assertEqual([(c.cantidad, c.intervalo_inicio, c.intervalo_fin) for c in autos_1], [(1, 0.0, 1.0)])

    def test_cp12_al_terminar_genera_ambos_planes_y_finaliza(self):
        """HU-06, RF-12: al terminar se generan los dos planes con la duración del tramo analizado."""
        gestor, estado = self.analizar()
        self.assertIs(estado, EstadoEjecucion.FINALIZADA)
        self.assertIs(self.consultar(lambda repo: repo.estado_ejecucion(gestor.id_ejecucion)), estado)
        for tipo in TipoPlan:
            plan = self.consultar(lambda repo, tipo=tipo: repo.consultar_plan(gestor.id_ejecucion, tipo))
            self.assertTrue(plan)
            self.assertEqual(max(e.marca_tiempo + e.duracion for e in plan), int(CUADROS_PRUEBA / FPS_PRUEBA))
        resultado = self.mensajes[-1]
        self.assertIsInstance(resultado, ResultadoAnalisis)
        self.assertEqual((resultado.id_ejecucion, resultado.estado), (gestor.id_ejecucion, estado))

    def test_cp11_cancelar_aborta_conserva_conteos_y_no_genera_planes(self):
        """CU-02, regla 5: cancelar deja la ejecución Abortada, con sus conteos y sin planes."""
        gestor = self.gestor()
        self.detector = DetectorFalso(lambda lote: gestor.cancelar() if lote == 15 else None)
        _, estado = self.analizar(gestor)
        self.assertIs(estado, EstadoEjecucion.ABORTADA)
        self.assertEqual(self.detector.lotes, 15)
        self.assertIs(self.consultar(lambda repo: repo.estado_ejecucion(gestor.id_ejecucion)), estado)
        conteos = self.consultar(lambda repo: repo.consultar_conteos(gestor.id_ejecucion))
        self.assertEqual(len(conteos), INTERVALOS_CERRADOS * len(POSICIONES_CARRIL) * len(Clase))
        for tipo in TipoPlan:
            plan = self.consultar(lambda repo, tipo=tipo: repo.consultar_plan(gestor.id_ejecucion, tipo))
            self.assertEqual(plan, [])
        self.assertIs(self.mensajes[-1].estado, EstadoEjecucion.ABORTADA)
        self.assertIn("interrumpió", self.mensajes[-1].detalle)

    def test_cp21_modelo_no_disponible_aborta_con_mensaje(self):
        """RNF-05: si el modelo no carga, la ejecución queda Abortada y se informa el motivo sin cerrar el programa."""
        def sin_modelo(_umbral):
            raise ErrorConfiguracion("No se encontró el modelo en «modelos/best.pt».")

        _, estado = self.analizar(self.gestor(sin_modelo))
        self.assertIs(estado, EstadoEjecucion.ABORTADA)
        self.assertIn("best.pt", self.mensajes[-1].detalle)
        self.assertEqual(self.de_tipo(CuadroCarril), [])

    def test_cp21_error_inesperado_en_el_bucle_aborta(self):
        """RNF-05: un error de la GPU u OpenCV en medio del análisis no deja la ejecución EnEjecucion."""
        def falla(lote):
            if lote == 3:
                raise RuntimeError("CUDA out of memory")

        self.detector = DetectorFalso(falla)
        gestor, estado = self.analizar()
        self.assertIs(estado, EstadoEjecucion.ABORTADA)
        self.assertIs(self.consultar(lambda repo: repo.estado_ejecucion(gestor.id_ejecucion)), estado)

    def test_cp02_zona_sin_guardar_no_inicia_el_analisis(self):
        """HU-02 CA-03: sin la zona guardada de un carril no se crea la ejecución ni se lanza el hilo."""
        self.carriles[2] = CarrilAnalisis(self.carriles[2].metadatos, self.carriles[2].id_video, None)
        gestor = self.gestor()
        with self.assertRaisesRegex(ErrorConfiguracion, "carril 2"):
            gestor.iniciar(self.carriles, PARAMETROS_ANALISIS, TAMANOS_VISTA)
        self.assertFalse(gestor.en_curso)
        self.assertIsNone(gestor.id_ejecucion)
        self.assertEqual(self.mensajes, [])

    def test_cp01_ca06_fps_distintos_no_inicia_el_analisis(self):
        """HU-01 CA-06: con fps distintos entre carriles el análisis no arranca."""
        distinto = MetadatosVideo(self.carriles[3].metadatos.ruta, 25.0, 50, ANCHO_PRUEBA, ALTO_PRUEBA)
        self.carriles[3] = CarrilAnalisis(distinto, self.carriles[3].id_video, self.carriles[3].zona)
        with self.assertRaisesRegex(ErrorVideo, "fps"):
            self.gestor().iniciar(self.carriles, PARAMETROS_ANALISIS, TAMANOS_VISTA)

    def test_cp27_comparacion_de_los_planes_generados(self):
        """HU-09 CA-05 / RF-17: tras el análisis se comparan ambos planes, de igual duración, con la demanda grabada."""
        gestor, _ = self.analizar()
        metricas = comparar_planes(gestor.id_ejecucion, self.ruta_base)
        self.assertEqual(set(metricas), set(TipoPlan))
        self.assertEqual({m.duracion for m in metricas.values()}, {int(CUADROS_PRUEBA / FPS_PRUEBA)})
        for m in metricas.values():
            self.assertEqual(set(m.verde_sin_demanda), set(POSICIONES_CARRIL))

    def test_cp13_detalle_de_la_ejecucion_para_resultados(self):
        """CU-03, RF-13: parámetros, videos, conteos por intervalo y carril (3 clases por fila) y ambos planes."""
        gestor, _ = self.analizar()
        self.assertEqual([r.id_ejecucion for r in listar_ejecuciones(self.ruta_base)], [gestor.id_ejecucion])
        detalle = detalle_ejecucion(gestor.id_ejecucion, self.ruta_base)
        self.assertIs(detalle.resumen.estado, EstadoEjecucion.FINALIZADA)
        self.assertEqual(detalle.resumen.parametros, PARAMETROS_ANALISIS)
        self.assertEqual(set(detalle.resumen.videos), set(POSICIONES_CARRIL))
        conteos = self.consultar(lambda repo: repo.consultar_conteos(gestor.id_ejecucion))
        self.assertEqual(len(detalle.conteos) * len(Clase), len(conteos))
        self.assertEqual({posicion for _, _, posicion, _ in detalle.conteos}, set(POSICIONES_CARRIL))
        inicio, fin, _, cantidades = detalle.conteos[0]
        self.assertEqual((inicio, fin), (0.0, PARAMETROS_ANALISIS.intervalo_seg))
        self.assertEqual(set(cantidades), set(Clase))
        self.assertTrue(all(detalle.planes[tipo] for tipo in TipoPlan))

    def test_cp13_detalle_de_una_ejecucion_abortada_sin_conteos(self):
        """CU-03: una ejecución sin conteos ni planes se muestra igual, con las listas vacías."""
        videos = {p: carril.id_video for p, carril in self.carriles.items()}

        def abortar(repo):
            id_ejecucion = repo.insertar_ejecucion(PARAMETROS, videos, VERSION_MODELO)
            repo.actualizar_estado_ejecucion(id_ejecucion, EstadoEjecucion.ABORTADA)
            return id_ejecucion
        detalle = detalle_ejecucion(self.consultar(abortar), self.ruta_base)
        self.assertIs(detalle.resumen.estado, EstadoEjecucion.ABORTADA)
        self.assertEqual(detalle.conteos, ())
        self.assertEqual(detalle.planes, {tipo: [] for tipo in TipoPlan})
        with self.assertRaises(ErrorConfiguracion):
            detalle_ejecucion(999, self.ruta_base)

    def conteo_manual_desde_exportacion(self, id_ejecucion: int, cambiar) -> Path:
        """RF-15: exporta los conteos (RF-14) y reemplaza la cantidad de cada fila por cambiar(fila)."""
        ruta = Path(self._temporal.name) / "manual.csv"
        exportar_conteos(id_ejecucion, ruta, self.ruta_base)
        with ruta.open(encoding="utf-8-sig", newline="") as archivo:
            encabezado, *filas = list(csv.reader(archivo, delimiter=";"))
        with ruta.open("w", encoding="utf-8-sig", newline="") as archivo:
            escritor = csv.writer(archivo, delimiter=";")
            escritor.writerow(encabezado)
            escritor.writerows([*fila[:-1], cambiar(fila)] for fila in filas)
        return ruta

    def test_cp15_validacion_con_el_csv_exportado_como_plantilla(self):
        """RF-15: con un auto de más por intervalo en el conteo manual, el error de autos es 1 por intervalo."""
        gestor, _ = self.analizar()
        ruta = self.conteo_manual_desde_exportacion(
            gestor.id_ejecucion, lambda fila: str(int(fila[-1]) + (fila[6] == "auto")))
        resultado = validar_ejecucion(gestor.id_ejecucion, ruta, self.ruta_base)
        intervalos = len(self.consultar(lambda repo: repo.consultar_conteos(gestor.id_ejecucion))) // len(Clase)
        self.assertEqual(resultado.intervalos_comparados, intervalos)
        self.assertEqual(resultado.intervalos_sin_par, 0)
        self.assertEqual(resultado.total.error, intervalos)
        self.assertEqual(resultado.total.manual - resultado.total.automatico, intervalos)
        for metrica in resultado.metricas:
            self.assertEqual(metrica.error, intervalos // len(POSICIONES_CARRIL) if metrica.clase is Clase.AUTO else 0)
        guardadas = self.consultar(lambda repo: repo._conexion.execute(
            "SELECT (SELECT COUNT(*) FROM conteo_manual), (SELECT COUNT(*) FROM metrica_validacion)").fetchone())
        self.assertEqual(guardadas[0], intervalos * len(Clase))
        self.assertEqual(guardadas[1], sum(m.precision is not None for m in resultado.metricas))

    def test_cp15_conteo_manual_que_no_corresponde_a_la_ejecucion(self):
        """RNF-05: un video de otra ejecución o intervalos que no coinciden → mensaje controlado, sin guardar nada."""
        gestor, _ = self.analizar()
        ruta = self.conteo_manual_desde_exportacion(gestor.id_ejecucion, lambda fila: fila[-1])
        texto = ruta.read_text(encoding="utf-8-sig")
        corridos = re.sub(r";(\d+);(\d+);(auto|moto|camión);",
                          lambda m: f";{int(m[1]) + 50};{int(m[2]) + 50};{m[3]};", texto)  # ningún intervalo coincide
        for cambio in (texto.replace("carril1.mp4", "otro.mp4"), corridos):
            ruta.write_text(cambio, encoding="utf-8-sig")
            with self.subTest(cambio=cambio.splitlines()[1]), self.assertRaises(ErrorConfiguracion):
                validar_ejecucion(gestor.id_ejecucion, ruta, self.ruta_base)
        sin_cambios = self.consultar(lambda repo: repo._conexion.execute(
            "SELECT COUNT(*) FROM conteo_manual").fetchone()[0])
        self.assertEqual(sin_cambios, 0)

    def test_cp19_detecta_cada_20_cuadros_y_siempre_en_el_de_cierre(self):
        """RNF-03 (02/12/2026): se detecta 1 de cada DETECTAR_CADA_CUADROS cuadros y siempre el cuadro de cierre;
        los cuadros sin detección se muestran igual, con las últimas detecciones."""
        detector = DetectorPorCuadro()
        self.analizar(self.gestor(lambda _umbral: detector, DETECTAR_CADA_CUADROS))
        self.assertEqual(detector.cuadros, [0, CUADRO_DE_CIERRE])
        self.assertEqual(len(self.de_tipo(CuadroCarril)), CUADROS_PRUEBA * len(POSICIONES_CARRIL))

    def test_cp19_conteo_guardado_igual_que_detectando_todos_los_cuadros(self):
        """RNF-03, RN-03: saltear cuadros no cambia lo registrado, porque el cuadro de cierre siempre se detecta."""
        guardados = {}
        for cada in (1, DETECTAR_CADA_CUADROS):
            gestor, _ = self.analizar(self.gestor(lambda _umbral: DetectorPorCuadro(), cada))
            conteos = self.consultar(lambda repo, id_=gestor.id_ejecucion: repo.consultar_conteos(id_))
            guardados[cada] = [(c.id_zona, c.clase, c.cantidad, c.intervalo_inicio, c.intervalo_fin) for c in conteos]
        self.assertEqual(guardados[DETECTAR_CADA_CUADROS], guardados[1])
        autos_cierre = CUADRO_DE_CIERRE % DetectorPorCuadro.CICLO
        self.assertIn((self.carriles[1].zona.id_zona, Clase.AUTO, autos_cierre, 0.0, 1.0), guardados[1])

    def test_cp19_detectar_cada_por_defecto_y_validacion(self):
        """RNF-03: por defecto se detecta cada 20 cuadros; un valor menor que 1 es un error de configuración."""
        self.assertEqual(DETECTAR_CADA_CUADROS, 20)
        self.assertEqual(GestorEjecucion(self.mensajes.append, self.ruta_base).detectar_cada, DETECTAR_CADA_CUADROS)
        with self.assertRaises(ErrorConfiguracion):
            GestorEjecucion(self.mensajes.append, self.ruta_base, detectar_cada=0)

    def test_cp09_iniciar_analiza_en_un_hilo_aparte(self):
        """CLAUDE.md §6: el análisis corre en un hilo aparte y avisa al terminar."""
        gestor = self.gestor()
        gestor.iniciar(self.carriles, PARAMETROS_ANALISIS, TAMANOS_VISTA)
        gestor.esperar(60)
        self.assertFalse(gestor.en_curso)
        self.assertIs(self.mensajes[-1].estado, EstadoEjecucion.FINALIZADA)


FPS_DEMO = 10.0
CUADROS_DEMO = 60
"""Videos de 6 s para la demostración."""
V, A, R = EstadoSemaforo.VERDE, EstadoSemaforo.AMARILLO, EstadoSemaforo.ROJO
FASES_DEMO = {
    TipoPlan.RECOMENDADO: {1: [(V, 2), (A, 1), (R, 3)], 2: [(R, 3), (V, 2), (A, 1)], 3: [(R, 6)]},
    TipoPlan.FIJO: {1: [(R, 6)], 2: [(R, 6)], 3: [(V, 5), (A, 1)]},
}
"""Planes conocidos de 6 s de simulación: (estado, duración) de cada carril."""
CONTEOS_DEMO = {
    1: [{Clase.AUTO: 2}, {Clase.AUTO: 1, Clase.MOTO: 1}, {}],
    2: [{Clase.CAMION: 1}, {}, {}],
    3: [{}, {}, {}],
}
"""Conteo registrado de cada carril en los intervalos [0, 2), [2, 4) y [4, 6) (s del video)."""


class TestGestorDemostracion(unittest.TestCase):
    """CU-06, HU-09 (CP-16, diseno.md §2.3): reproducción de un plan guardado, sin modelo y sin escribir en la base."""

    def setUp(self):
        self._temporal = tempfile.TemporaryDirectory()
        self.addCleanup(self._temporal.cleanup)  # se ejecuta después de cerrar los videos (orden inverso)
        carpeta = Path(self._temporal.name)
        self.ruta_base = carpeta / "semaforo.db"
        repo = RepositorioSQLite(self.ruta_base)
        self.carriles, videos, zonas = {}, {}, {}
        for posicion in POSICIONES_CARRIL:
            ruta = crear_mp4(carpeta / f"carril{posicion}.mp4", fps=FPS_DEMO, cuadros=CUADROS_DEMO)
            datos = cargar_video(ruta).metadatos
            videos[posicion] = repo.registrar_video(datos)
            zonas[posicion] = repo.guardar_zona(videos[posicion], Zona(f"Carril {posicion}", ZONA_COMPLETA))
            self.carriles[posicion] = CarrilAnalisis(datos, videos[posicion], repo.obtener_zona(videos[posicion]))
        self.id_ejecucion = repo.insertar_ejecucion(PARAMETROS_ANALISIS, videos, "best.pt")
        for posicion, intervalos in CONTEOS_DEMO.items():
            for n, conteo in enumerate(intervalos):
                repo.insertar_conteo(self.id_ejecucion, zonas[posicion], conteo, 2.0 * n, 2.0 * (n + 1))
        repo.insertar_evento_fase(self.id_ejecucion, [
            EventoFase(tipo, posicion, estado, inicio, duracion, 0)
            for tipo, fases in FASES_DEMO.items() for posicion, secuencia in fases.items()
            for estado, duracion, inicio in _con_inicio(secuencia)])
        repo.actualizar_estado_ejecucion(self.id_ejecucion, EstadoEjecucion.FINALIZADA)
        repo.cerrar()
        self.registros_antes = self.registros()
        self.gestor = GestorDemostracion(self.ruta_base)
        self.addCleanup(self.gestor.cerrar)

    def registros(self):
        repo = RepositorioSQLite(self.ruta_base)
        try:
            return (repo.consultar_conteos(self.id_ejecucion), repo.estado_ejecucion(self.id_ejecucion),
                    [repo.consultar_plan(self.id_ejecucion, tipo) for tipo in TipoPlan])
        finally:
            repo.cerrar()

    def cargar(self, tipo=TipoPlan.RECOMENDADO):
        return self.gestor.cargar_plan(self.id_ejecucion, tipo, self.carriles, TAMANOS_VISTA)

    def test_cp16_ca04_se_elige_el_plan_antes_de_iniciar(self):
        """HU-09 CA-04: la demostración reproduce el plan elegido, RECOMENDADO o FIJO."""
        inicio = [m for m in self.cargar(TipoPlan.FIJO) if isinstance(m, CambioFase)]
        self.assertEqual(inicio[0].estados, {1: R, 2: R, 3: V})
        self.assertEqual(self.gestor.duracion, 6)
        inicio = [m for m in self.cargar(TipoPlan.RECOMENDADO) if isinstance(m, CambioFase)]
        self.assertEqual(inicio[0].estados, {1: V, 2: R, 3: R})

    def test_cp16_ca01_video_avanza_en_verde_y_amarillo_y_se_congela_en_rojo(self):
        """HU-09 CA-01 / RN-11: cada video avanza solo en verde o amarillo; en rojo repite su último cuadro."""
        self.cargar()
        self.assertEqual({p: self.gestor.cuadro_actual(p) for p in POSICIONES_CARRIL}, {1: 0, 2: 0, 3: 0})
        mensajes = self.gestor.avanzar(2.5)  # carril 1: verde 2 s + amarillo 0,5 s; carriles 2 y 3 en rojo
        self.assertEqual(self.gestor.cuadro_actual(1), int(2.5 * FPS_DEMO))
        self.assertEqual((self.gestor.cuadro_actual(2), self.gestor.cuadro_actual(3)), (0, 0))
        self.assertEqual({m.posicion for m in mensajes if isinstance(m, CuadroCarril)}, {1})
        self.gestor.avanzar(2.5)  # t_sim = 5: carril 1 congelado desde t = 3; carril 2 en verde desde t = 3
        self.assertEqual(self.gestor.t_video(1), 3.0)
        self.assertEqual(self.gestor.cuadro_actual(1), int(3 * FPS_DEMO))
        self.assertEqual(self.gestor.cuadro_actual(2), int(2 * FPS_DEMO))
        self.assertEqual(self.gestor.cuadro_actual(3), 0)

    def test_cp16_ca02_refleja_cada_cambio_de_fase_en_su_instante(self):
        """HU-09 CA-02: cada cambio de fase se publica en el t_sim en que ocurre."""
        self.cargar()
        cambios = []
        for _ in range(60):
            cambios += [m for m in self.gestor.avanzar(0.1) if isinstance(m, CambioFase)]
        self.assertEqual([(round(c.marca_tiempo, 6), c.estados) for c in cambios],
                         [(2.0, {1: A, 2: R, 3: R}), (3.0, {1: R, 2: V, 3: R}), (5.0, {1: R, 2: A, 3: R})])

    def test_cp16_ca02_conteo_registrado_en_el_instante_del_video(self):
        """HU-09 CA-02 / RN-11: cada carril muestra el conteo registrado del último intervalo cerrado en su t_video."""
        inicio = {m.posicion: m.conteo for m in self.cargar() if isinstance(m, ActualizacionCarril)}
        self.assertEqual(inicio[1], {Clase.AUTO: 0, Clase.MOTO: 0, Clase.CAMION: 0})
        conteos = {m.posicion: m.conteo for m in self.gestor.avanzar(2.0) if isinstance(m, ActualizacionCarril)}
        self.assertEqual(conteos, {1: {Clase.AUTO: 2, Clase.MOTO: 0, Clase.CAMION: 0}})  # carril 2 sigue congelado

    def test_cp16_pasos_decimales_terminan_justo_en_la_duracion(self):
        """RF-16: con pasos de reloj decimales (0,1 s a ×2) el plan termina en su duración, sin un tic de más."""
        self.cargar()
        self.gestor.cambiar_velocidad(2)
        tics = 0
        while not self.gestor.terminado:
            self.gestor.avanzar(0.1)
            tics += 1
        self.assertEqual(tics, int(self.gestor.duracion / 0.2))

    def test_cp16_ca03_velocidad_doble_y_terminado(self):
        """HU-09 CA-03: a ×2 el plan avanza el doble por segundo de reloj; termina en la duración del plan."""
        self.cargar()
        self.gestor.cambiar_velocidad(2)
        self.gestor.avanzar(1.0)
        self.assertEqual(self.gestor.t_sim, 2.0)
        progreso = [m for m in self.gestor.avanzar(10.0) if isinstance(m, ProgresoEjecucion)][-1]
        self.assertEqual((self.gestor.t_sim, progreso.marca_tiempo), (6, 6))
        self.assertTrue(self.gestor.terminado)
        self.assertIs(progreso.estado, EstadoEjecucion.FINALIZADA)
        with self.assertRaises(ErrorConfiguracion):
            self.gestor.cambiar_velocidad(3)

    def test_cp16_ca03_reproducir_pausar_y_detener_no_modifican_los_registros(self):
        """HU-09 CA-03 / RNF-09: la demostración solo lee; conteos, planes y estado de la ejecución quedan iguales."""
        self.cargar()
        self.gestor.avanzar(1.5)
        self.gestor.cerrar()  # detener
        self.cargar(TipoPlan.FIJO)
        self.gestor.avanzar(10.0)
        self.assertEqual(self.registros(), self.registros_antes)

    def test_cp16_no_usa_el_modelo(self):
        """CLAUDE.md §2: la demostración no crea ni usa el Detector."""
        with mock.patch("semaforo.nucleo.Detector", side_effect=AssertionError("la demostración usó el modelo")):
            self.cargar()
            self.gestor.avanzar(6.0)

    def test_cp16_ejecucion_sin_plan_avisa(self):
        """RNF-05: si la ejecución no tiene el plan pedido se informa con un mensaje controlado."""
        with self.assertRaisesRegex(ErrorConfiguracion, "plan"):
            self.gestor.cargar_plan(self.id_ejecucion + 1, TipoPlan.FIJO, self.carriles, TAMANOS_VISTA)


def _con_inicio(secuencia):
    inicio = 0
    for estado, duracion in secuencia:
        yield estado, duracion, inicio
        inicio += duracion


if __name__ == "__main__":
    unittest.main()
