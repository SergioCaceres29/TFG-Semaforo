"""Pruebas de persistencia.py: zonas (HU-02, RF-03), ejecuciones y conteos (HU-08, RF-11, RNF-09), eventos de
fase de los planes (RF-12), exportación CSV (RF-14, RNF-10) y conteo manual y métricas de validación (RF-15)."""

import codecs
import csv
import sqlite3
import tempfile
import unittest
from pathlib import Path

from semaforo.modelos import (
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
    TipoPlan,
    Zona,
)
from semaforo.persistencia import ENCABEZADO_CSV, RepositorioSQLite

TRIANGULO = ((0, 0), (100, 0), (50, 80))
CUADRADO = ((10, 10), (200, 10), (200, 200), (10, 200))


def metadatos(nombre: str) -> MetadatosVideo:
    return MetadatosVideo(Path("C:/videos") / nombre, 30.0, 300, 1920, 1080)


class TestRepositorioZonas(unittest.TestCase):
    def setUp(self):
        self.repo = RepositorioSQLite()

    def tearDown(self):
        self.repo.cerrar()

    def test_cp03_ca03_zona_se_guarda_asociada_al_video_y_se_reutiliza(self):
        """HU-02 CA-03 / RF-03: la zona persiste y se recupera al reabrir la base."""
        with tempfile.TemporaryDirectory() as carpeta:
            ruta = Path(carpeta) / "db" / "semaforo.db"
            repo = RepositorioSQLite(ruta)
            id_video = repo.registrar_video(metadatos("carril1.mp4"))
            repo.guardar_zona(id_video, Zona("Norte", TRIANGULO))
            repo.cerrar()
            repo = RepositorioSQLite(ruta)
            id_otra_vez = repo.registrar_video(metadatos("carril1.mp4"))
            zona = repo.obtener_zona(id_otra_vez)
            repo.cerrar()
        self.assertEqual(id_otra_vez, id_video)
        self.assertEqual((zona.nombre_carril, zona.vertices), ("Norte", TRIANGULO))

    def test_cp03_mismo_archivo_en_otra_carpeta_es_el_mismo_video(self):
        """RF-03: el video se reconoce por nombre y resolución, no por la ruta completa."""
        primero = self.repo.registrar_video(metadatos("carril1.mp4"))
        otra_carpeta = MetadatosVideo(Path("D:/otra/carril1.mp4"), 30.0, 300, 1920, 1080)
        self.assertEqual(self.repo.registrar_video(otra_carpeta), primero)
        self.assertNotEqual(self.repo.registrar_video(metadatos("carril2.mp4")), primero)

    def test_cp03_ca02_una_sola_zona_por_video(self):
        """HU-02 CA-02: guardar otra zona en el mismo video reemplaza la anterior."""
        id_video = self.repo.registrar_video(metadatos("carril1.mp4"))
        id_zona = self.repo.guardar_zona(id_video, Zona("Norte", TRIANGULO))
        self.assertEqual(self.repo.guardar_zona(id_video, Zona("Sur", CUADRADO)), id_zona)
        self.assertEqual(self.repo.obtener_zona(id_video), Zona("Sur", CUADRADO, id_zona))

    def test_cp03_ca04_modificar_o_eliminar_una_zona_no_afecta_las_demas(self):
        """HU-02 CA-04: se edita o elimina una zona sin redefinir las otras."""
        ids = [self.repo.registrar_video(metadatos(f"carril{n}.mp4")) for n in (1, 2, 3)]
        for id_video, nombre in zip(ids, ("Norte", "Sur", "Este")):
            self.repo.guardar_zona(id_video, Zona(nombre, TRIANGULO))
        self.repo.guardar_zona(ids[0], Zona("Norte", CUADRADO))
        self.repo.eliminar_zona(ids[1])
        self.assertEqual(self.repo.obtener_zona(ids[0]).vertices, CUADRADO)
        self.assertIsNone(self.repo.obtener_zona(ids[1]))
        self.assertEqual(self.repo.obtener_zona(ids[2]).nombre_carril, "Este")

    def test_cp03_no_elimina_zona_con_conteos_registrados(self):
        """RN-09: una zona con conteos históricos no se borra; error controlado."""
        id_video = self.repo.registrar_video(metadatos("carril1.mp4"))
        id_zona = self.repo.guardar_zona(id_video, Zona("Norte", TRIANGULO))
        self.repo._conexion.execute(
            "INSERT INTO ejecucion (fecha_hora, version_modelo, umbral_demanda, umbral_confianza,"
            " intervalo_seg, verde_min, verde_max, amarillo, estado)"
            " VALUES ('2026-11-03', 'best.pt', 5, 0.5, 10, 10, 60, 3, 'Finalizada')")
        self.repo._conexion.execute(
            "INSERT INTO conteo (id_ejecucion, id_zona, id_clase, cantidad, intervalo_inicio,"
            " intervalo_fin) VALUES (1, ?, 1, 4, 0, 10)", (id_zona,))
        with self.assertRaisesRegex(ErrorConfiguracion, "conteos"):
            self.repo.eliminar_zona(id_video)
        self.assertIsNotNone(self.repo.obtener_zona(id_video))


class TestEsquema(unittest.TestCase):
    def test_cp25_conteo_es_de_solo_insercion(self):
        """RNF-09: los triggers bloquean UPDATE y DELETE sobre conteo."""
        repo = RepositorioSQLite()
        conexion = repo._conexion
        conexion.execute("INSERT INTO video (nombre_archivo, duracion_seg, fps, resolucion)"
                         " VALUES ('a.mp4', 10, 30, '1920x1080')")
        conexion.execute("INSERT INTO zona_virtual (id_video, nombre_carril, vertices)"
                         " VALUES (1, 'Norte', '[[0,0],[1,0],[0,1]]')")
        conexion.execute(
            "INSERT INTO ejecucion (fecha_hora, version_modelo, umbral_demanda, umbral_confianza,"
            " intervalo_seg, verde_min, verde_max, amarillo, estado)"
            " VALUES ('2026-11-03', 'best.pt', 5, 0.5, 10, 10, 60, 3, 'Finalizada')")
        conexion.execute("INSERT INTO conteo (id_ejecucion, id_zona, id_clase, cantidad,"
                         " intervalo_inicio, intervalo_fin) VALUES (1, 1, 1, 4, 0, 10)")
        for sentencia in ("UPDATE conteo SET cantidad = 9", "DELETE FROM conteo"):
            with self.assertRaisesRegex(sqlite3.IntegrityError, "RNF-09"):
                conexion.execute(sentencia)
        repo.cerrar()


PARAMETROS = Parametros(umbral_demanda=5, umbral_confianza=0.5, intervalo_seg=10,
                        verde_min=10, verde_max=28, amarillo=3)
VERSION_MODELO = "best.pt"


def preparar_carriles(repo: RepositorioSQLite) -> tuple[dict[int, int], dict[int, int]]:
    """Tres videos con su zona: devuelve {posición: id_video} y {posición: id_zona}."""
    videos, zonas = {}, {}
    for posicion, nombre in zip((1, 2, 3), ("Ruta 14", "Sagrado Corazón", "Carril 3")):
        videos[posicion] = repo.registrar_video(metadatos(f"carril{posicion}.mp4"))
        zonas[posicion] = repo.guardar_zona(videos[posicion], Zona(nombre, TRIANGULO))
    return videos, zonas


class TestRegistroConteos(unittest.TestCase):
    """HU-08 con conteos simulados (todavía no hay detector)."""

    def setUp(self):
        self.repo = RepositorioSQLite()
        self.videos, self.zonas = preparar_carriles(self.repo)

    def tearDown(self):
        self.repo.cerrar()

    def nueva_ejecucion(self) -> int:
        return self.repo.insertar_ejecucion(PARAMETROS, self.videos, VERSION_MODELO)

    def test_cp11_ca01_un_registro_por_zona_y_clase_con_marca_de_tiempo(self):
        """HU-08 CA-01 / RF-11: al cierre de un intervalo se guarda una fila por clase."""
        id_ejecucion = self.nueva_ejecucion()
        self.repo.insertar_conteo(id_ejecucion, self.zonas[1], {Clase.AUTO: 4, Clase.MOTO: 2},
                                  0.0, 10.0)
        registros = self.repo.consultar_conteos(id_ejecucion)
        self.assertEqual(registros, [
            RegistroConteo(self.zonas[1], Clase.AUTO, 4, 0.0, 10.0),
            RegistroConteo(self.zonas[1], Clase.MOTO, 2, 0.0, 10.0),
            RegistroConteo(self.zonas[1], Clase.CAMION, 0, 0.0, 10.0),
        ])

    def test_cp11_ca02_registros_asociados_a_la_ejecucion_y_a_la_zona(self):
        """HU-08 CA-02 / RN-09: cada registro lleva el id de su ejecución y de su zona."""
        primera, segunda = self.nueva_ejecucion(), self.nueva_ejecucion()
        self.repo.insertar_conteo(primera, self.zonas[1], {Clase.AUTO: 1}, 0.0, 10.0)
        self.repo.insertar_conteo(segunda, self.zonas[3], {Clase.CAMION: 2}, 0.0, 10.0)
        self.assertEqual({r.id_zona for r in self.repo.consultar_conteos(primera)},
                         {self.zonas[1]})
        self.assertEqual({r.id_zona for r in self.repo.consultar_conteos(segunda)},
                         {self.zonas[3]})

    def test_cp25_ca03_nueva_ejecucion_crea_registros_independientes(self):
        """HU-08 CA-03 / RNF-09: repetir los mismos videos no sobrescribe lo anterior."""
        primera = self.nueva_ejecucion()
        self.repo.insertar_conteo(primera, self.zonas[1], {Clase.AUTO: 3}, 0.0, 10.0)
        segunda = self.nueva_ejecucion()
        self.repo.insertar_conteo(segunda, self.zonas[1], {Clase.AUTO: 7}, 0.0, 10.0)
        self.assertNotEqual(primera, segunda)
        self.assertEqual(self.repo.consultar_conteos(primera)[0].cantidad, 3)
        self.assertEqual(self.repo.consultar_conteos(segunda)[0].cantidad, 7)

    def test_cp11_ca04_interrupcion_conserva_lo_ya_guardado(self):
        """HU-08 CA-04: si el proceso se corta, los intervalos confirmados siguen en la base."""
        with tempfile.TemporaryDirectory() as carpeta:
            ruta = Path(carpeta) / "semaforo.db"
            repo = RepositorioSQLite(ruta)
            videos, zonas = preparar_carriles(repo)
            id_ejecucion = repo.insertar_ejecucion(PARAMETROS, videos, VERSION_MODELO)
            for inicio in (0.0, 10.0):
                repo.insertar_conteo(id_ejecucion, zonas[1], {Clase.AUTO: 1}, inicio, inicio + 10)
            with self.assertRaises(sqlite3.IntegrityError):  # falla a mitad del 3.er intervalo
                repo.insertar_conteo(id_ejecucion, zonas[1], {Clase.AUTO: 1, Clase.MOTO: -1},
                                     20.0, 30.0)
            repo.actualizar_estado_ejecucion(id_ejecucion, EstadoEjecucion.ABORTADA)
            repo._conexion.close()  # cierre abrupto, sin pasar por cerrar()
            repo = RepositorioSQLite(ruta)
            registros = repo.consultar_conteos(id_ejecucion)
            estado = repo.estado_ejecucion(id_ejecucion)
            repo.cerrar()
        self.assertEqual(len(registros), 6)  # 2 intervalos × 3 clases; el 3.º no quedó a medias
        self.assertEqual({r.intervalo_fin for r in registros}, {10.0, 20.0})
        self.assertIs(estado, EstadoEjecucion.ABORTADA)

    def test_cp13_ejecucion_guarda_parametros_y_los_tres_videos(self):
        """RF-13 / RN-09: la ejecución nace Creada con sus parámetros y un video por posición."""
        id_ejecucion = self.nueva_ejecucion()
        self.assertIs(self.repo.estado_ejecucion(id_ejecucion), EstadoEjecucion.CREADA)
        fila = self.repo._conexion.execute(
            "SELECT version_modelo, umbral_demanda, umbral_confianza, intervalo_seg, verde_min,"
            " verde_max, amarillo FROM ejecucion WHERE id_ejecucion = ?", (id_ejecucion,)).fetchone()
        self.assertEqual(fila, (VERSION_MODELO, 5, 0.5, 10, 10, 28, 3))
        posiciones = self.repo._conexion.execute(
            "SELECT posicion, id_video FROM ejecucion_video WHERE id_ejecucion = ?"
            " ORDER BY posicion", (id_ejecucion,)).fetchall()
        self.assertEqual(dict(posiciones), self.videos)

    def test_cp13_consulta_parametros_modelo_estado_y_videos(self):
        """RF-13 (CP-13): lo guardado de la ejecución se puede consultar: parámetros, modelo, estado y videos."""
        id_ejecucion = self.nueva_ejecucion()
        self.repo.actualizar_estado_ejecucion(id_ejecucion, EstadoEjecucion.ABORTADA)
        resumen = self.repo.consultar_ejecucion(id_ejecucion)
        self.assertEqual(resumen.id_ejecucion, id_ejecucion)
        self.assertEqual(resumen.parametros, PARAMETROS)
        self.assertEqual(resumen.version_modelo, VERSION_MODELO)
        self.assertIs(resumen.estado, EstadoEjecucion.ABORTADA)
        self.assertEqual(resumen.videos, {p: f"carril{p}.mp4" for p in (1, 2, 3)})
        self.assertTrue(resumen.fecha_hora)

    def test_cp13_lista_de_la_mas_reciente_a_la_mas_antigua(self):
        """RF-13, CU-03: todas las ejecuciones guardadas, cada una con sus tres videos."""
        primera, segunda = self.nueva_ejecucion(), self.nueva_ejecucion()
        resumenes = self.repo.consultar_ejecuciones()
        self.assertEqual([r.id_ejecucion for r in resumenes], [segunda, primera])
        self.assertTrue(all(len(r.videos) == 3 for r in resumenes))

    def test_cp13_sin_ejecuciones_y_ejecucion_inexistente(self):
        """CU-03: base sin ejecuciones → lista vacía; una ejecución que no existe es un error controlado."""
        self.assertEqual(self.repo.consultar_ejecuciones(), [])
        with self.assertRaises(ErrorConfiguracion):
            self.repo.consultar_ejecucion(99)

    def test_ejecucion_requiere_los_tres_videos(self):
        """RN-01: una ejecución procesa siempre los tres carriles."""
        with self.assertRaises(ErrorConfiguracion):
            self.repo.insertar_ejecucion(PARAMETROS, {1: self.videos[1]}, VERSION_MODELO)

    def test_estados_de_la_ejecucion_sin_pausada(self):
        """Figura 10: la ejecución pasa a EnEjecucion y Finalizada; la base rechaza 'Pausada'."""
        id_ejecucion = self.nueva_ejecucion()
        for estado in (EstadoEjecucion.EN_EJECUCION, EstadoEjecucion.FINALIZADA):
            self.repo.actualizar_estado_ejecucion(id_ejecucion, estado)
            self.assertIs(self.repo.estado_ejecucion(id_ejecucion), estado)
        with self.assertRaises(sqlite3.IntegrityError):
            self.repo._conexion.execute(
                "UPDATE ejecucion SET estado = 'Pausada' WHERE id_ejecucion = ?", (id_ejecucion,))

    def test_zona_con_conteos_no_se_puede_eliminar(self):
        """HU-02 CA-04 + RN-09: una zona con conteos registrados se conserva."""
        id_ejecucion = self.nueva_ejecucion()
        self.repo.insertar_conteo(id_ejecucion, self.zonas[2], {Clase.AUTO: 1}, 0.0, 10.0)
        with self.assertRaises(ErrorConfiguracion):
            self.repo.eliminar_zona(self.videos[2])


class TestExportacionCsv(unittest.TestCase):
    """RF-14 (CP-14) y RNF-10 (CP-26): conteos de una ejecución a CSV, legible en Excel en español."""

    def setUp(self):
        self.repo = RepositorioSQLite()
        self.videos, self.zonas = preparar_carriles(self.repo)
        carpeta = tempfile.TemporaryDirectory()
        self.addCleanup(carpeta.cleanup)
        self.carpeta = Path(carpeta.name)
        self.ruta = self.carpeta / "conteos.csv"

    def tearDown(self):
        self.repo.cerrar()

    def leer(self) -> list[list[str]]:
        with self.ruta.open(encoding="utf-8-sig", newline="") as archivo:
            return list(csv.reader(archivo, delimiter=";"))

    def test_cp14_csv_con_una_fila_por_intervalo_carril_y_clase(self):
        """RF-14: encabezado y una fila por intervalo, carril y clase, ordenadas por intervalo y carril."""
        id_ejecucion = self.repo.insertar_ejecucion(PARAMETROS, self.videos, VERSION_MODELO)
        self.repo.insertar_conteo(id_ejecucion, self.zonas[2], {Clase.AUTO: 3, Clase.CAMION: 1}, 0.0, 10.0)
        self.repo.insertar_conteo(id_ejecucion, self.zonas[1], {Clase.MOTO: 2}, 0.0, 10.0)
        self.repo.insertar_conteo(id_ejecucion, self.zonas[1], {}, 10.0, 20.5)
        filas = self.repo.exportar_csv(id_ejecucion, self.ruta)
        contenido = self.leer()
        self.assertEqual(filas, 9)
        self.assertEqual(contenido[0], list(ENCABEZADO_CSV))
        self.assertEqual(contenido[1:4], [
            [str(id_ejecucion), "1", "Ruta 14", "carril1.mp4", "0", "10", "auto", "0"],
            [str(id_ejecucion), "1", "Ruta 14", "carril1.mp4", "0", "10", "moto", "2"],
            [str(id_ejecucion), "1", "Ruta 14", "carril1.mp4", "0", "10", "camión", "0"],
        ])
        self.assertEqual([fila[1] for fila in contenido[4:7]], ["2", "2", "2"])
        self.assertEqual(contenido[-1][4:6], ["10", "20,5"])  # coma decimal, como la lee Excel en español

    def test_cp14_solo_exporta_la_ejecucion_pedida(self):
        """RF-14, RN-09: otra ejecución con los mismos videos no se mezcla en el archivo."""
        primera = self.repo.insertar_ejecucion(PARAMETROS, self.videos, VERSION_MODELO)
        segunda = self.repo.insertar_ejecucion(PARAMETROS, self.videos, VERSION_MODELO)
        self.repo.insertar_conteo(primera, self.zonas[1], {Clase.AUTO: 1}, 0.0, 10.0)
        self.repo.insertar_conteo(segunda, self.zonas[1], {Clase.AUTO: 7}, 0.0, 10.0)
        self.repo.exportar_csv(segunda, self.ruta)
        self.assertEqual({fila[0] for fila in self.leer()[1:]}, {str(segunda)})

    def test_cp14_sin_conteos_solo_encabezado_y_ejecucion_inexistente(self):
        """RF-14: una ejecución abortada sin conteos da un CSV con el encabezado; una inexistente, error controlado."""
        id_ejecucion = self.repo.insertar_ejecucion(PARAMETROS, self.videos, VERSION_MODELO)
        self.assertEqual(self.repo.exportar_csv(id_ejecucion, self.ruta), 0)
        self.assertEqual(self.leer(), [list(ENCABEZADO_CSV)])
        with self.assertRaises(ErrorConfiguracion):
            self.repo.exportar_csv(99, self.carpeta / "otra.csv")

    def test_cp26_csv_conserva_tildes_y_estructura(self):
        """RNF-10: BOM utf-8 (Excel detecta la codificación), separador ';' y todas las filas con 8 columnas."""
        id_ejecucion = self.repo.insertar_ejecucion(PARAMETROS, self.videos, VERSION_MODELO)
        self.repo.insertar_conteo(id_ejecucion, self.zonas[2], {Clase.CAMION: 2}, 0.0, 10.0)
        self.repo.exportar_csv(id_ejecucion, self.ruta)
        self.assertTrue(self.ruta.read_bytes().startswith(codecs.BOM_UTF8))
        contenido = self.leer()
        self.assertEqual({len(fila) for fila in contenido}, {len(ENCABEZADO_CSV)})
        self.assertIn("ejecución", contenido[0])
        self.assertEqual({fila[2] for fila in contenido[1:]}, {"Sagrado Corazón"})
        self.assertIn("camión", {fila[6] for fila in contenido[1:]})


class TestConteoManualYMetricas(unittest.TestCase):
    """RF-15: conteo manual de referencia por video y métricas de validación por ejecución."""

    def setUp(self):
        self.repo = RepositorioSQLite()
        self.videos, self.zonas = preparar_carriles(self.repo)
        self.id_ejecucion = self.repo.insertar_ejecucion(PARAMETROS, self.videos, VERSION_MODELO)

    def tearDown(self):
        self.repo.cerrar()

    def manuales(self, id_video: int) -> list[tuple]:
        return self.repo._conexion.execute(
            "SELECT id_zona, id_clase, intervalo_inicio, intervalo_fin, cantidad_referencia FROM conteo_manual"
            " WHERE id_video = ? ORDER BY id_conteo_manual", (id_video,)).fetchall()

    def test_cp15_videos_de_la_ejecucion_por_carril(self):
        """RF-15: el CSV identifica cada carril por el nombre de su video."""
        self.assertEqual(self.repo.videos_por_posicion(self.id_ejecucion),
                         {p: (self.videos[p], f"carril{p}.mp4") for p in (1, 2, 3)})

    def test_cp15_conteo_manual_en_la_zona_del_video_y_reemplazo(self):
        """RF-15: se guarda en la zona del carril del video; cargarlo de nuevo reemplaza el anterior."""
        primero = [RegistroConteoManual("carril2.mp4", Clase.AUTO, 5, 0.0, 10.0),
                   RegistroConteoManual("carril2.mp4", Clase.CAMION, 1, 0.0, 10.0)]
        self.repo.guardar_conteo_manual(self.videos[2], primero)
        self.assertEqual(self.manuales(self.videos[2]),
                         [(self.zonas[2], 1, 0.0, 10.0, 5), (self.zonas[2], 3, 0.0, 10.0, 1)])
        self.repo.guardar_conteo_manual(self.videos[2], [RegistroConteoManual("carril2.mp4", Clase.MOTO, 2, 0.0, 10.0)])
        self.assertEqual(self.manuales(self.videos[2]), [(self.zonas[2], 2, 0.0, 10.0, 2)])

    def test_cp15_video_sin_zona_no_admite_conteo_manual(self):
        """RN-09: el conteo manual va asociado a una zona; sin zona es un error controlado."""
        sin_zona = self.repo.registrar_video(metadatos("sin_zona.mp4"))
        with self.assertRaises(ErrorConfiguracion):
            self.repo.guardar_conteo_manual(sin_zona, [RegistroConteoManual("sin_zona.mp4", Clase.AUTO, 1, 0.0, 10.0)])

    def test_cp15_metricas_por_zona_y_clase_sin_las_no_definidas(self):
        """RF-15: una fila por carril y clase con precisión y error; con ΣCm = 0 no hay precisión y no se guarda."""
        metricas = [MetricaValidacion(1, Clase.AUTO, 6, 7, 1), MetricaValidacion(3, Clase.MOTO, 0, 0, 0)]
        self.assertEqual(self.repo.insertar_metricas_validacion(self.id_ejecucion, metricas), 1)
        filas = self.repo._conexion.execute(
            "SELECT id_ejecucion, id_zona, id_clase, precision, error_conteo FROM metrica_validacion").fetchall()
        self.assertEqual(len(filas), 1)
        self.assertEqual(filas[0][:3], (self.id_ejecucion, self.zonas[1], 1))
        self.assertAlmostEqual(filas[0][3], 100 * 6 / 7)
        self.assertEqual(filas[0][4], 1)


VERDE, AMARILLO, ROJO = EstadoSemaforo.VERDE, EstadoSemaforo.AMARILLO, EstadoSemaforo.ROJO


def plan_corto(tipo: TipoPlan) -> list[EventoFase]:
    """Plan de 20 s de simulación armado a mano: el carril 1 cede el verde al 2 a los 10 s (7 s + 3 s de amarillo)."""
    return [EventoFase(tipo, 1, VERDE, 0, 7, 4), EventoFase(tipo, 2, ROJO, 0, 10, 0),
            EventoFase(tipo, 3, ROJO, 0, 20, 1), EventoFase(tipo, 1, AMARILLO, 7, 3, 4),
            EventoFase(tipo, 1, ROJO, 10, 10, 4), EventoFase(tipo, 2, VERDE, 10, 10, 6)]


class TestRegistroEventosFase(unittest.TestCase):
    """RF-12 (CP-12): los planes generados se guardan en evento_fase, solo por inserción."""

    def setUp(self):
        self.repo = RepositorioSQLite()
        self.videos, self.zonas = preparar_carriles(self.repo)
        self.id_ejecucion = self.repo.insertar_ejecucion(PARAMETROS, self.videos, VERSION_MODELO)

    def tearDown(self):
        self.repo.cerrar()

    def test_cp12_cada_cambio_con_tipo_carril_instante_duracion_y_demanda(self):
        """RF-12: cada evento guarda tipo de plan, zona del carril, estado, instante (s de simulación),
        duración y demanda asociada, asociado a su ejecución (RN-09)."""
        self.repo.insertar_evento_fase(self.id_ejecucion, plan_corto(TipoPlan.RECOMENDADO))
        filas = self.repo._conexion.execute(
            "SELECT id_ejecucion, tipo_plan, id_zona, estado, marca_tiempo, duracion, demanda_asociada"
            " FROM evento_fase ORDER BY id_evento").fetchall()
        self.assertEqual(len(filas), 6)
        self.assertEqual(filas[0], (self.id_ejecucion, "RECOMENDADO", self.zonas[1], "VERDE", 0.0, 7, 4))
        self.assertEqual(filas[-1], (self.id_ejecucion, "RECOMENDADO", self.zonas[2], "VERDE", 10.0, 10, 6))

    def test_cp12_plan_guardado_se_recupera_igual(self):
        """RF-12, CU-06: consultar_plan devuelve los eventos tal como se generaron, en el mismo orden."""
        plan = plan_corto(TipoPlan.RECOMENDADO)
        self.repo.insertar_evento_fase(self.id_ejecucion, plan)
        self.assertEqual(self.repo.consultar_plan(self.id_ejecucion, TipoPlan.RECOMENDADO), plan)

    def test_cp12_ambos_planes_se_consultan_por_tipo_y_ejecucion(self):
        """RF-12, RF-17: los dos planes de una ejecución conviven y se consultan por separado."""
        recomendado, fijo = plan_corto(TipoPlan.RECOMENDADO), plan_corto(TipoPlan.FIJO)
        self.repo.insertar_evento_fase(self.id_ejecucion, recomendado + fijo)
        otra = self.repo.insertar_ejecucion(PARAMETROS, self.videos, VERSION_MODELO)
        self.assertEqual(self.repo.consultar_plan(self.id_ejecucion, TipoPlan.RECOMENDADO), recomendado)
        self.assertEqual(self.repo.consultar_plan(self.id_ejecucion, TipoPlan.FIJO), fijo)
        self.assertEqual(self.repo.consultar_plan(otra, TipoPlan.FIJO), [])

    def test_cp12_plan_se_guarda_completo_o_no_se_guarda(self):
        """RF-12, RNF-09: el plan se inserta en una sola transacción; si un evento falla no queda a medias."""
        plan = plan_corto(TipoPlan.FIJO) + [EventoFase(TipoPlan.FIJO, 3, VERDE, 20, 0, -1)]
        with self.assertRaises(sqlite3.IntegrityError):
            self.repo.insertar_evento_fase(self.id_ejecucion, plan)
        self.assertEqual(self.repo.consultar_plan(self.id_ejecucion, TipoPlan.FIJO), [])

    def test_cp12_tipo_plan_invalido_lo_rechaza_la_base(self):
        """RF-12: la base solo admite los tipos de plan RECOMENDADO y FIJO."""
        with self.assertRaises(sqlite3.IntegrityError):
            self.repo._conexion.execute(
                "INSERT INTO evento_fase (id_ejecucion, tipo_plan, id_zona, estado, marca_tiempo, duracion,"
                " demanda_asociada) VALUES (?, 'OTRO', ?, 'VERDE', 0, 10, 0)",
                (self.id_ejecucion, self.zonas[1]))

    def test_cp12_carril_sin_zona_no_se_registra(self):
        """RN-09: cada evento necesita la zona de su carril; si falta, error controlado y nada guardado."""
        sin_zona = self.repo.registrar_video(metadatos("carril4.mp4"))
        id_ejecucion = self.repo.insertar_ejecucion(PARAMETROS, {**self.videos, 3: sin_zona}, VERSION_MODELO)
        with self.assertRaisesRegex(ErrorConfiguracion, "carril 3"):
            self.repo.insertar_evento_fase(id_ejecucion, plan_corto(TipoPlan.FIJO))
        self.assertEqual(self.repo.consultar_plan(id_ejecucion, TipoPlan.FIJO), [])

    def test_cp25_evento_fase_es_de_solo_insercion(self):
        """RNF-09: los triggers bloquean UPDATE y DELETE sobre evento_fase."""
        self.repo.insertar_evento_fase(self.id_ejecucion, plan_corto(TipoPlan.FIJO))
        for sentencia in ("UPDATE evento_fase SET duracion = 99", "DELETE FROM evento_fase"):
            with self.assertRaisesRegex(sqlite3.IntegrityError, "RNF-09"):
                self.repo._conexion.execute(sentencia)


if __name__ == "__main__":
    unittest.main()
