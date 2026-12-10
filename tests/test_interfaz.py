"""Pruebas de la interfaz del operador.

Las de presentación no abren ventana. Las demás crean la ventana oculta (se saltan si no hay entorno gráfico) y
cargan mp4 sintéticos; el análisis usa un detector simulado y una base en un archivo temporal.
"""

import csv
import tempfile
import threading
import tkinter as tk
from tkinter import font as tkfont
import unittest
from pathlib import Path
from unittest import mock

from semaforo.interfaz import (
    FILA_TOTAL,
    LUZ_APAGADA,
    LUZ_ENCENDIDA,
    MODULOS,
    TAM_TEXTO,
    EstadoReproduccion,
    InterfazPrincipal,
    color_luz,
    formatear_tiempo,
    rectangulo_video,
    registrar_fuentes,
)
from semaforo.nucleo import PARAMETROS_INICIALES, GestorEjecucion, comparar_planes, crear_gestor_zonas
from semaforo.modelos import POSICIONES_CARRIL, Clase, EstadoEjecucion, EstadoSemaforo, TipoPlan
from semaforo.persistencia import RepositorioSQLite
from tests.fabrica_videos import CUADROS_PRUEBA, FPS_PRUEBA, crear_corrupto, crear_mp4
from tests.test_nucleo import PARAMETROS_ANALISIS, ZONA_COMPLETA, DetectorFalso


class TestPresentacion(unittest.TestCase):
    def test_solo_la_luz_del_estado_vigente_esta_encendida(self):
        """RF-16: el semáforo muestra un único estado."""
        for luz in EstadoSemaforo:
            esperado = LUZ_ENCENDIDA[luz] if luz is EstadoSemaforo.AMARILLO else LUZ_APAGADA[luz]
            self.assertEqual(color_luz(luz, EstadoSemaforo.AMARILLO), esperado)

    def test_formatea_segundos_del_video(self):
        self.assertEqual(formatear_tiempo(0), "00:00")
        self.assertEqual(formatear_tiempo(151.7), "02:31")

    def test_video_conserva_relacion_16_9_centrado(self):
        self.assertEqual(rectangulo_video(400, 400), (0, 87, 400, 312))
        self.assertEqual(rectangulo_video(1000, 180), (340, 0, 660, 180))

    def test_video_vertical_usa_su_propia_relacion(self):
        """Un video 1080×1920 ocupa un rectángulo 9:16, así la zona coincide con la imagen."""
        self.assertEqual(rectangulo_video(400, 320, 1080 / 1920), (110, 0, 290, 320))

    def test_barra_lateral_solo_con_modulos_que_tienen_datos(self):
        """Videos, análisis y demostración están en el panel de carriles: no tienen vista propia vacía."""
        self.assertEqual([m.clave for m in MODULOS], ["panel", "parametros", "resultados", "validacion"])

    def test_sin_fuentes_en_la_carpeta_no_carga_ninguna(self):
        """Sin Roboto en la carpeta, la interfaz sigue con la fuente del sistema."""
        with tempfile.TemporaryDirectory() as carpeta:
            self.assertEqual(registrar_fuentes(Path(carpeta)), 0)


class VentanaOculta(unittest.TestCase):
    """Ventana del operador oculta, con base en memoria y mensajes de error interceptados."""

    def setUp(self):
        self._temporal = tempfile.TemporaryDirectory()
        self.addCleanup(self._temporal.cleanup)
        self.carpeta = Path(self._temporal.name)
        try:
            self.ventana = self.crear_ventana()
        except tk.TclError as error:
            self.skipTest(f"Sin entorno gráfico: {error}")
        self.ventana.withdraw()
        parche = mock.patch("semaforo.interfaz.messagebox.showerror")
        self.mostrar_error = parche.start()
        self.addCleanup(parche.stop)

    def crear_ventana(self) -> InterfazPrincipal:
        return InterfazPrincipal(crear_gestor_zonas(":memory:"))

    def tearDown(self):
        self.ventana.destroy()

    def cargar(self, posicion: int, ruta: Path) -> None:
        tarjeta = self.ventana.tarjetas[posicion]
        tarjeta.seleccionar_archivo(ruta)
        tarjeta.cargar_video()


class TestLegibilidad(VentanaOculta):
    """Todo texto de la interfaz se lee a 14 puntos o más."""

    def test_ningun_texto_menor_al_tamano_minimo(self):
        chicos = []
        pendientes = [self.ventana]
        while pendientes:
            widget = pendientes.pop()
            pendientes.extend(widget.winfo_children())
            fuentes = []
            if "font" in widget.keys():
                fuentes.append(widget.cget("font"))
            if isinstance(widget, tk.Canvas):
                fuentes += [widget.itemcget(i, "font") for i in widget.find_all() if widget.type(i) == "text"]
            for fuente in fuentes:
                if tkfont.Font(root=self.ventana, font=fuente).actual("size") < TAM_TEXTO:
                    chicos.append((str(widget), fuente))
        self.assertEqual(chicos, [])


class TestParametrosVentana(VentanaOculta):
    """RF-10 desde la ventana del operador."""

    def escribir(self, campo: str, texto: str) -> None:
        entrada = self.ventana.campos_parametros[campo]
        entrada.delete(0, "end")
        entrada.insert(0, texto)

    def test_cp10_formulario_arranca_con_los_valores_iniciales(self):
        """RF-10: la vista muestra los seis parámetros con sus valores iniciales."""
        self.assertEqual(self.ventana.parametros, PARAMETROS_INICIALES)
        self.assertEqual(self.ventana.campos_parametros["verde_max"].get(),
                         str(PARAMETROS_INICIALES.verde_max))
        self.assertEqual(len(self.ventana.campos_parametros), 6)

    def test_cp10_guarda_valores_validos(self):
        """RF-10: al guardar valores válidos quedan vigentes para la próxima ejecución."""
        self.escribir("verde_max", "45")
        self.escribir("umbral_confianza", "0,6")
        self.ventana.guardar_parametros()
        self.mostrar_error.assert_not_called()
        self.assertEqual((self.ventana.parametros.verde_max,
                          self.ventana.parametros.umbral_confianza), (45, 0.6))

    def test_cp10_rechaza_invalidos_y_conserva_los_anteriores(self):
        """RF-10 / RNF-05: un valor inválido muestra un mensaje y no cambia lo vigente."""
        self.escribir("verde_max", "5")
        self.ventana.guardar_parametros()
        self.mostrar_error.assert_called_once()
        self.assertEqual(self.ventana.parametros, PARAMETROS_INICIALES)


class TestCargaVideos(VentanaOculta):
    """HU-01 desde la ventana del operador."""

    def test_cp01_ca01_seleccion_muestra_ruta_y_habilita_carga(self):
        """HU-01 CA-01 / RF-01: al seleccionar el archivo se ve la ruta y se habilita Cargar."""
        tarjeta = self.ventana.tarjetas[1]
        self.assertFalse(tarjeta.boton_cargar.habilitado)
        ruta = crear_mp4(self.carpeta / "carril1.mp4")
        tarjeta.seleccionar_archivo(ruta)
        self.assertEqual(tarjeta.texto_ruta, str(ruta))
        self.assertTrue(tarjeta.boton_cargar.habilitado)

    def test_cp01_ca03_carga_muestra_metadatos(self):
        """HU-01 CA-03: tras cargar se muestran duración, fps y resolución."""
        self.cargar(1, crear_mp4(self.carpeta / "carril1.mp4"))
        texto = self.ventana.tarjetas[1].texto_metadatos
        self.assertIn("64x36", texto)
        self.assertIn(f"{FPS_PRUEBA:.2f} fps", texto)
        self.assertIn(formatear_tiempo(CUADROS_PRUEBA / FPS_PRUEBA), texto)

    def test_cp21_ca02_ca04_video_invalido_muestra_error_y_sigue_operativa(self):
        """HU-01 CA-02, CA-04 / RNF-05: .avi o mp4 corrupto → mensaje; se puede cargar otro."""
        for invalido in (crear_mp4(self.carpeta / "c.avi"), crear_corrupto(self.carpeta / "r.mp4")):
            self.cargar(1, invalido)
        self.assertEqual(self.mostrar_error.call_count, 2)
        self.assertIsNone(self.ventana.tarjetas[1].video)
        self.cargar(1, crear_mp4(self.carpeta / "carril1.mp4"))
        self.assertIsNotNone(self.ventana.tarjetas[1].video)

    def test_cp01_ca05_iniciar_se_habilita_solo_con_los_tres_videos(self):
        """HU-01 CA-05: la ejecución (el análisis) no se habilita hasta tener un video en cada carril."""
        for posicion in POSICIONES_CARRIL:
            self.assertFalse(self.ventana.boton_analizar.habilitado)
            self.cargar(posicion, crear_mp4(self.carpeta / f"carril{posicion}.mp4"))
        self.assertTrue(self.ventana.boton_analizar.habilitado)

    def test_cp01_ca06_fps_distintos_muestra_error_y_no_habilita(self):
        """HU-01 CA-06: con fps distintos se informa el error y no se habilita Iniciar."""
        for posicion, fps in zip(POSICIONES_CARRIL, (10.0, 10.0, 15.0)):
            self.cargar(posicion, crear_mp4(self.carpeta / f"carril{posicion}.mp4", fps=fps))
        self.mostrar_error.assert_called_once()
        self.assertFalse(self.ventana.boton_analizar.habilitado)

    def test_cp16_ca04_sin_planes_no_hay_demostracion(self):
        """HU-09 CA-04: la demostración necesita un plan generado; con solo los videos cargados no se habilita."""
        for posicion in POSICIONES_CARRIL:
            self.cargar(posicion, crear_mp4(self.carpeta / f"carril{posicion}.mp4"))
        self.assertFalse(self.ventana.boton_iniciar.habilitado)


class TestZonasVirtuales(VentanaOculta):
    """HU-02 desde la ventana del operador, con un video cargado en cada carril."""

    TRIANGULO = ((100, 100), (1800, 100), (960, 1000))

    def setUp(self):
        super().setUp()
        for posicion in POSICIONES_CARRIL:
            self.cargar(posicion, crear_mp4(self.carpeta / f"carril{posicion}.mp4",
                                            ancho=1920, alto=1080, cuadros=3))

    def trazar(self, posicion: int, nombre: str, vertices=TRIANGULO):
        editor = self.ventana.tarjetas[posicion].abrir_editor_zona()
        for x, y in vertices:
            editor.agregar_vertice(x, y)
        editor.nombre_carril = nombre
        editor.confirmar()
        return editor

    def test_cp02_ca01_editor_dibuja_poligono_y_pide_nombre(self):
        """HU-02 CA-01 / RF-02: los vértices marcados forman el polígono; se pide el nombre."""
        tarjeta = self.ventana.tarjetas[1]
        self.assertTrue(tarjeta.boton_zona.habilitado)
        editor = tarjeta.abrir_editor_zona()
        for x, y in self.TRIANGULO:
            editor.agregar_vertice(x, y)
        self.assertEqual(editor.vertices, list(self.TRIANGULO))
        self.assertTrue(editor.lienzo.find_withtag("poligono"))
        self.assertTrue(editor.entrada_nombre.winfo_exists())
        editor.destroy()

    def test_cp02_ca02_ca03_confirmar_guarda_la_zona_del_carril(self):
        """HU-02 CA-03: al confirmar, la zona queda asociada al video del carril."""
        self.trazar(1, "Ruta 14")
        tarjeta = self.ventana.tarjetas[1]
        self.assertEqual(tarjeta.zona.vertices, self.TRIANGULO)
        self.assertIn("Ruta 14", tarjeta.texto_titulo)
        self.mostrar_error.assert_not_called()

    def test_cp02_ca02_nombre_repetido_o_pocos_vertices_no_se_guarda(self):
        """HU-02 CA-02: nombre repetido entre carriles o < 3 vértices → mensaje, sin guardar."""
        self.trazar(1, "Norte")
        repetido = self.trazar(2, "norte")
        corto = self.trazar(3, "Sur", vertices=self.TRIANGULO[:2])
        self.assertEqual(self.mostrar_error.call_count, 2)
        self.assertIsNone(self.ventana.tarjetas[2].zona)
        self.assertIsNone(self.ventana.tarjetas[3].zona)
        self.assertTrue(repetido.winfo_exists() and corto.winfo_exists())

    def test_cp02_ca04_editar_vertice_conserva_las_otras_zonas(self):
        """HU-02 CA-04: se mueve un vértice de una zona sin tocar las demás."""
        self.trazar(1, "Norte")
        self.trazar(2, "Sur")
        editor = self.ventana.tarjetas[1].abrir_editor_zona()
        self.assertEqual(editor.vertices, list(self.TRIANGULO))
        editor.mover_vertice(0, 300, 300)
        editor.confirmar()
        self.assertEqual(self.ventana.tarjetas[1].zona.vertices[0], (300, 300))
        self.assertEqual(self.ventana.tarjetas[2].zona.vertices, self.TRIANGULO)

    def test_cp02_ca04_eliminar_una_zona_conserva_las_demas(self):
        """HU-02 CA-04: se elimina la zona de un carril sin redefinir las otras."""
        self.trazar(1, "Norte")
        self.trazar(2, "Sur")
        with mock.patch("semaforo.interfaz.messagebox.askyesno", return_value=True):
            self.ventana.tarjetas[1].eliminar_zona()
        self.assertIsNone(self.ventana.tarjetas[1].zona)
        self.assertFalse(self.ventana.tarjetas[1].boton_eliminar_zona.habilitado)
        self.assertEqual(self.ventana.tarjetas[2].zona.nombre_carril, "Sur")

    def test_cp03_zona_guardada_reaparece_al_volver_a_cargar_el_video(self):
        """RF-03: al recargar el mismo video su zona se recupera sin redefinirla."""
        self.trazar(1, "Norte")
        self.cargar(1, self.carpeta / "carril1.mp4")
        self.assertEqual(self.ventana.tarjetas[1].zona.nombre_carril, "Norte")


class VentanaConVideos(VentanaOculta):
    """Ventana con los tres videos cargados, base en archivo temporal (el análisis usa su propia conexión) y detector
    simulado (DetectorFalso de test_nucleo)."""

    ESPERA_HILO_SEG = 60

    def crear_ventana(self) -> InterfazPrincipal:
        self.ruta_base = self.carpeta / "semaforo.db"
        self.detector = DetectorFalso()
        return InterfazPrincipal(crear_gestor_zonas(self.ruta_base),
                                 lambda publicar: GestorEjecucion(publicar, self.ruta_base, lambda _u: self.detector),
                                 self.ruta_base)

    def setUp(self):
        super().setUp()
        for nombre in ("showinfo", "showwarning"):
            parche = mock.patch(f"semaforo.interfaz.messagebox.{nombre}")
            setattr(self, nombre, parche.start())
            self.addCleanup(parche.stop)
        for posicion in POSICIONES_CARRIL:
            self.cargar(posicion, crear_mp4(self.carpeta / f"carril{posicion}.mp4"))

    def trazar_zonas(self) -> None:
        for posicion in POSICIONES_CARRIL:
            editor = self.ventana.tarjetas[posicion].abrir_editor_zona()
            for x, y in ZONA_COMPLETA:
                editor.agregar_vertice(x, y)
            editor.nombre_carril = f"Carril {posicion}"
            editor.confirmar()

    def terminar_analisis(self) -> None:
        self.ventana._gestor_ejecucion.esperar(self.ESPERA_HILO_SEG)
        self.ventana.procesar_mensajes()


class TestAnalisisVentana(VentanaConVideos):
    """CU-02, HU-07 desde la ventana."""

    def test_cp09_ca03_muestra_los_tres_videos_anotados_con_su_conteo(self):
        """HU-07 CA-01..CA-03: cada tarjeta muestra el cuadro anotado de su carril y el conteo vigente."""
        self.trazar_zonas()
        self.ventana.boton_analizar.invoke()
        self.terminar_analisis()
        for tarjeta in self.ventana.tarjetas.values():
            self.assertTrue(tarjeta.cuadro_analisis.startswith(b"P6"))
        self.assertEqual(self.ventana.tarjetas[2].valor_conteo("Autos"), "1")
        self.assertEqual(self.ventana.tarjetas[2].valor_conteo("Demanda"), "2")
        self.assertEqual(self.ventana.tarjetas[3].valor_conteo("Demanda"), "0")

    def test_cp09_durante_el_analisis_no_hay_semaforo_ni_edicion(self):
        """CLAUDE.md §6: el semáforo se oculta en el análisis y vuelve al terminar; no se cambian videos ni zonas."""
        self.trazar_zonas()
        self.ventana.boton_analizar.invoke()
        tarjeta = self.ventana.tarjetas[1]
        self.assertEqual(tarjeta.semaforo.winfo_manager(), "")
        self.assertFalse(tarjeta.boton_elegir.habilitado or tarjeta.boton_zona.habilitado)
        self.assertFalse(self.ventana.boton_analizar.habilitado or self.ventana.boton_iniciar.habilitado)
        self.assertTrue(self.ventana.boton_cancelar_analisis.habilitado)
        self.terminar_analisis()
        self.assertEqual(tarjeta.semaforo.winfo_manager(), "grid")
        self.assertTrue(tarjeta.boton_elegir.habilitado and self.ventana.boton_analizar.habilitado)
        self.assertFalse(self.ventana.boton_cancelar_analisis.habilitado)
        self.showinfo.assert_called_once()

    def test_cp11_cancelar_informa_que_el_analisis_se_interrumpio(self):
        """CU-02, regla 5: al cancelar se informa la interrupción y la interfaz vuelve a quedar operativa."""
        liberar = threading.Event()
        self.detector = DetectorFalso(lambda _lote: liberar.wait(self.ESPERA_HILO_SEG))
        self.trazar_zonas()
        self.ventana.boton_analizar.invoke()
        self.ventana.cancelar_analisis()
        liberar.set()
        self.terminar_analisis()
        self.showwarning.assert_called_once()
        self.assertIn("interrumpió", self.showwarning.call_args.args[1])
        self.assertTrue(self.ventana.boton_analizar.habilitado)

    def test_cp02_sin_zonas_no_inicia_y_avisa(self):
        """HU-02 CA-03: sin las zonas guardadas se informa el motivo y el análisis no arranca."""
        self.ventana.boton_analizar.invoke()
        self.mostrar_error.assert_called_once()
        self.assertIsNone(self.ventana._gestor_ejecucion)
        self.assertEqual(self.detector.lotes, 0)


class TestDemostracionVentana(VentanaConVideos):
    """CU-06, HU-09 desde la ventana, sobre los planes que genera un análisis con el detector simulado."""

    DURACION_PLAN = int(CUADROS_PRUEBA / FPS_PRUEBA)

    def setUp(self):
        super().setUp()
        self.trazar_zonas()
        self.ventana.boton_analizar.invoke()
        self.terminar_analisis()
        self.registros_antes = self.registros()

    def registros(self):
        repo = RepositorioSQLite(self.ruta_base)
        try:
            id_ejecucion = self.ventana.id_ejecucion
            return (repo.consultar_conteos(id_ejecucion), repo.estado_ejecucion(id_ejecucion),
                    [repo.consultar_plan(id_ejecucion, tipo) for tipo in TipoPlan])
        finally:
            repo.cerrar()

    def reproducir_hasta_el_final(self) -> int:
        tics = 0
        while self.ventana.estado_reproduccion is EstadoReproduccion.REPRODUCIENDO:
            self.ventana.avanzar_demostracion()
            tics += 1
        return tics

    def test_cp27_ca05_comparacion_de_ambos_planes_al_terminar_el_analisis(self):
        """HU-09 CA-05 / RF-17: el panel muestra las métricas de los dos planes, por carril y en total."""
        metricas = comparar_planes(self.ventana.id_ejecucion, self.ruta_base)
        for tipo in TipoPlan:
            self.assertEqual(self.ventana.texto_comparacion(1, "verde", tipo),
                             str(metricas[tipo].verde_sin_demanda[1]))
            self.assertEqual(self.ventana.texto_comparacion(FILA_TOTAL, "espera", tipo),
                             str(metricas[tipo].total_espera_acumulada))

    def test_cp16_ca04_ca01_reproduce_el_plan_elegido_hasta_el_final(self):
        """HU-09 CA-01, CA-04: se elige el plan antes de iniciar y se reproduce hasta su duración con semáforos."""
        self.assertTrue(self.ventana.boton_iniciar.habilitado)
        self.ventana.elegir_plan(TipoPlan.FIJO)
        self.ventana.boton_iniciar.invoke()
        self.assertIs(self.ventana.estado_reproduccion, EstadoReproduccion.REPRODUCIENDO)
        self.assertEqual(self.ventana._opciones_plan[0].cget("state"), "disabled")  # no se cambia a mitad
        tarjeta = self.ventana.tarjetas[1]
        self.assertEqual(tarjeta.semaforo.winfo_manager(), "grid")
        self.assertFalse(tarjeta.boton_zona.habilitado)
        self.assertEqual(self.reproducir_hasta_el_final(), self.DURACION_PLAN * 1000 // 100)
        self.assertIs(self.ventana.estado_reproduccion, EstadoReproduccion.TERMINADA)
        self.assertTrue(tarjeta.boton_zona.habilitado and self.ventana.boton_iniciar.habilitado)

    def test_cp16_ca03_pausar_detener_y_velocidad_no_modifican_los_registros(self):
        """HU-09 CA-03: reproducir, pausar, reanudar, detener y ×2 solo cambian la reproducción, no la base."""
        self.ventana.boton_iniciar.invoke()
        self.ventana.avanzar_demostracion()
        self.ventana.alternar_pausa()
        self.assertIs(self.ventana.estado_reproduccion, EstadoReproduccion.PAUSADA)
        self.ventana.alternar_pausa()
        self.assertIs(self.ventana.estado_reproduccion, EstadoReproduccion.REPRODUCIENDO)
        self.ventana.detener_demo()
        self.assertIs(self.ventana.estado_reproduccion, EstadoReproduccion.DETENIDA)
        self.ventana.alternar_velocidad()
        self.assertEqual(self.ventana.boton_velocidad.cget("text"), "×2")
        self.ventana.boton_iniciar.invoke()
        self.assertEqual(self.reproducir_hasta_el_final(), self.DURACION_PLAN * 1000 // 200)  # el doble de rápido
        self.assertEqual(self.registros(), self.registros_antes)
        self.assertIs(self.registros()[1], EstadoEjecucion.FINALIZADA)

    def test_cp16_ca02_cada_tarjeta_muestra_su_estado_del_plan(self):
        """HU-09 CA-02: al iniciar, cada tarjeta muestra el estado de su carril según el plan (uno solo en verde)."""
        self.ventana.elegir_plan(TipoPlan.RECOMENDADO)
        self.ventana.boton_iniciar.invoke()
        estados = {p: t._etiqueta_estado.cget("text") for p, t in self.ventana.tarjetas.items()}
        self.assertEqual(list(estados.values()).count(EstadoSemaforo.VERDE.value), 1)
        self.assertEqual(estados[1], EstadoSemaforo.VERDE.value)  # regla 3: el carril 1 arranca en verde
        self.ventana.detener_demo()


class TestResultadosVentana(VentanaConVideos):
    """CU-03, RF-13 (CP-13): vista Resultados sobre las ejecuciones que deja el análisis con el detector simulado."""

    def setUp(self):
        """Intervalo de 1 s (PARAMETROS_ANALISIS): con el de 10 s el video sintético no cierra ningún intervalo."""
        super().setUp()
        for campo, entrada in self.ventana.campos_parametros.items():
            entrada.delete(0, "end")
            entrada.insert(0, str(getattr(PARAMETROS_ANALISIS, campo)))
        self.ventana.guardar_parametros()
        self.assertEqual(self.ventana.parametros, PARAMETROS_ANALISIS)

    def analizar(self) -> None:
        self.ventana.boton_analizar.invoke()
        self.terminar_analisis()

    def filas(self, tabla) -> list[tuple[str, ...]]:
        return [tuple(str(v) for v in tabla.item(iid, "values")) for iid in tabla.get_children()]

    def test_cp13_sin_ejecuciones_no_muestra_nada(self):
        """CU-03: con la base vacía la vista abre sin errores y sin filas."""
        self.ventana.mostrar_vista("resultados")
        self.assertEqual(self.ventana.tabla_ejecuciones.get_children(), ())
        self.assertIsNone(self.ventana.ejecucion_resultados)
        self.assertEqual(self.ventana.textos_resultado["estado"].cget("text"), "—")

    def test_cp13_muestra_parametros_videos_conteos_y_eventos(self):
        """RF-13: parámetros, modelo y los tres videos con su carril; HU-08: conteos; RF-12: eventos de fase."""
        self.trazar_zonas()
        self.analizar()
        self.ventana.mostrar_vista("resultados")
        self.assertEqual(self.ventana.ejecucion_resultados, self.ventana.id_ejecucion)
        textos = {campo: etiqueta.cget("text") for campo, etiqueta in self.ventana.textos_resultado.items()}
        self.assertEqual(textos["estado"], "Finalizada")
        self.assertEqual(textos["video_2"], "carril2.mp4")
        self.assertEqual(textos["verde_max"], str(PARAMETROS_ANALISIS.verde_max))
        self.assertEqual(textos["umbral_confianza"], str(PARAMETROS_ANALISIS.umbral_confianza))
        conteos = self.filas(self.ventana.tabla_conteos)
        self.assertEqual({fila[1] for fila in conteos}, {"1", "2", "3"})
        carril_2 = next(fila for fila in conteos if fila[1] == "2")
        self.assertEqual((carril_2[2], carril_2[-1]), ("1", "2"))  # DetectorFalso: 1 auto, demanda 2
        planes = {fila[0] for fila in self.filas(self.ventana.tabla_eventos)}
        self.assertEqual(planes, {"Recomendado", "Fijo"})

    def test_cp13_la_mas_reciente_primero_y_se_puede_elegir_otra(self):
        """CU-03: re-analizar crea otra ejecución (HU-08 CA-03); se muestra la última y se puede elegir la anterior."""
        self.trazar_zonas()
        self.analizar()
        primera = self.ventana.id_ejecucion
        self.analizar()
        segunda = self.ventana.id_ejecucion
        self.ventana.mostrar_vista("resultados")
        self.assertEqual(self.ventana.tabla_ejecuciones.get_children(), (str(segunda), str(primera)))
        self.assertEqual(self.ventana.ejecucion_resultados, segunda)
        self.ventana.seleccionar_ejecucion(primera)
        self.assertEqual(self.ventana._id_detalle, primera)
        self.ventana.actualizar_resultados()
        self.assertEqual(self.ventana.ejecucion_resultados, primera)  # al actualizar se conserva la elegida

    def test_cp14_exporta_los_conteos_de_la_ejecucion_elegida(self):
        """RF-14: Exportar CSV guarda los conteos de la ejecución elegida, uno por intervalo, carril y clase."""
        self.trazar_zonas()
        self.analizar()
        self.ventana.mostrar_vista("resultados")
        ruta = self.carpeta / "exportacion" / "conteos.csv"
        self.ventana.exportar_csv(ruta)
        with ruta.open(encoding="utf-8-sig", newline="") as archivo:
            filas = list(csv.reader(archivo, delimiter=";"))
        self.assertEqual(len(filas) - 1, len(self.filas(self.ventana.tabla_conteos)) * len(Clase))
        self.assertEqual({fila[0] for fila in filas[1:]}, {str(self.ventana.id_ejecucion)})
        self.assertEqual(self.showinfo.call_args.args[0], "Exportar CSV")  # el aviso anterior es el del análisis

    def test_cp14_sin_ejecucion_elegida_avisa_y_no_escribe(self):
        """RF-14: sin ejecuciones guardadas no se abre el diálogo ni se crea ningún archivo."""
        self.ventana.mostrar_vista("resultados")
        with mock.patch("semaforo.interfaz.filedialog.asksaveasfilename") as dialogo:
            self.ventana.exportar_csv()
        dialogo.assert_not_called()
        self.showwarning.assert_called_once()

    def test_cp15_valida_la_ejecucion_elegida_con_su_exportacion(self):
        """RF-15: el CSV exportado, usado como conteo manual sin cambios, da error 0 en cada carril y clase."""
        self.trazar_zonas()
        self.analizar()
        self.ventana.mostrar_vista("resultados")
        ruta = self.carpeta / "manual.csv"
        self.ventana.exportar_csv(ruta)
        self.ventana.mostrar_vista("validacion")
        self.assertIn(str(self.ventana.id_ejecucion), self.ventana.etiqueta_validacion.cget("text"))
        self.ventana.validar(ruta)
        filas = self.filas(self.ventana.tabla_validacion)
        self.assertEqual(len(filas), len(POSICIONES_CARRIL) * len(Clase) + 1)
        self.assertEqual(filas[-1][0], "Total")
        self.assertEqual({fila[4] for fila in filas}, {"0"})
        self.assertIn("intervalos comparados", self.ventana.resumen_validacion.cget("text"))

    def test_cp15_sin_ejecucion_avisa_y_archivo_invalido_informa(self):
        """RF-15, RNF-05: sin ejecución no abre el diálogo; un archivo que no es un conteo muestra un error."""
        self.ventana.mostrar_vista("validacion")
        with mock.patch("semaforo.interfaz.filedialog.askopenfilename") as dialogo:
            self.ventana.validar()
        dialogo.assert_not_called()
        self.showwarning.assert_called_once()
        self.trazar_zonas()
        self.analizar()
        self.ventana.mostrar_vista("validacion")
        basura = self.carpeta / "basura.csv"
        basura.write_text("no es un conteo", encoding="utf-8")
        with mock.patch("semaforo.interfaz.messagebox.showerror") as error:
            self.ventana.validar(basura)
        error.assert_called_once()
        self.assertEqual(self.ventana.tabla_validacion.get_children(), ())

    def test_cp14_error_al_escribir_se_informa(self):
        """RNF-05: si no se puede escribir (p. ej. el CSV está abierto en Excel) se informa y la app sigue."""
        self.trazar_zonas()
        self.analizar()
        self.ventana.mostrar_vista("resultados")
        with mock.patch("semaforo.interfaz.exportar_conteos", side_effect=PermissionError("archivo en uso")), \
                mock.patch("semaforo.interfaz.messagebox.showerror") as error:
            self.ventana.exportar_csv(self.carpeta / "conteos.csv")
        error.assert_called_once()


if __name__ == "__main__":
    unittest.main()
