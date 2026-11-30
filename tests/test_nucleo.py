"""Pruebas de nucleo.py: carga y validación de los tres videos (HU-01, RF-01) y generación y registro de los planes
(HU-06, RF-12)."""

import tempfile
import unittest
from pathlib import Path

from semaforo.decision import MotorDecision, agrupar_demanda
from semaforo.modelos import Clase, ErrorConfiguracion, ErrorVideo, EstadoEjecucion, MetadatosVideo, TipoPlan, Zona
from semaforo.nucleo import cargar_video, crear_gestor_zonas, generar_planes, validar_videos_carriles
from semaforo.persistencia import RepositorioSQLite
from tests.fabrica_videos import CUADROS_PRUEBA, FPS_PRUEBA, crear_mp4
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


if __name__ == "__main__":
    unittest.main()
