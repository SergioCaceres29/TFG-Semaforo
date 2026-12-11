"""Pruebas de visualizacion.py (RF-09, HU-07 · CP-09) con cuadros sintéticos y detecciones simuladas."""

import unittest

import cv2
import numpy as np

from semaforo.modelos import Clase, Deteccion, Zona
from semaforo.visualizacion import COLOR_CLASE, COLOR_ZONA, Visualizador, _se_solapan

ANCHO, ALTO = 640, 360
ZONA = Zona("Ruta 14", ((100, 100), (500, 100), (500, 300), (100, 300)), id_zona=1)
AUTO = Deteccion(Clase.AUTO, 0.9, 200, 150, 300, 250)
CAMION = Deteccion(Clase.CAMION, 0.8, 350, 120, 450, 280)


def cuadro_negro() -> np.ndarray:
    return np.zeros((ALTO, ANCHO, 3), dtype=np.uint8)


def decodificar(ppm: bytes) -> np.ndarray:
    return cv2.imdecode(np.frombuffer(ppm, dtype=np.uint8), cv2.IMREAD_COLOR)


class TestCodificarPpm(unittest.TestCase):
    def test_cuadro_se_escala_sin_deformar_y_se_codifica_en_ppm(self):
        """HU-01 CA-03: el primer cuadro 16:9 entra en el área disponible en formato PPM."""
        cuadro = np.zeros((1080, 1920, 3), dtype=np.uint8)
        ppm = Visualizador.codificar_ppm(cuadro, 400, 400)
        self.assertTrue(ppm.startswith(b"P6"))
        ancho, alto = (int(v) for v in ppm.split()[1:3])
        self.assertEqual((ancho, alto), (400, 225))


class TestDibujos(unittest.TestCase):
    def test_cp09_ca01_caja_con_el_color_de_su_clase(self):
        """HU-07 CA-01: cada detección se dibuja como caja con el color de su clase."""
        imagen = cuadro_negro()
        Visualizador.dibujar_detecciones(imagen, [AUTO, CAMION])
        self.assertEqual(tuple(imagen[200, 200]), COLOR_CLASE[Clase.AUTO])   # borde izquierdo del auto
        self.assertEqual(tuple(imagen[200, 450]), COLOR_CLASE[Clase.CAMION])  # borde derecho del camión
        self.assertFalse(imagen[200, 250].any())  # el interior de la caja queda sin pintar

    def test_cp09_ca01_caja_lleva_la_etiqueta_de_la_clase(self):
        """HU-07 CA-01 / RN-02: sobre la caja se escribe la clase (fondo del color de la clase)."""
        imagen = cuadro_negro()
        Visualizador.dibujar_detecciones(imagen, [AUTO])
        etiqueta = imagen[130:149, 201:260]
        self.assertTrue((etiqueta == COLOR_CLASE[Clase.AUTO]).all(axis=2).any())
        self.assertTrue((etiqueta != COLOR_CLASE[Clase.AUTO]).any(axis=2).any())  # texto sobre el fondo

    def test_cp09_ca01_etiquetas_de_vehiculos_contiguos_no_se_tapan(self):
        """HU-07 CA-01: en una fila de vehículos cada etiqueta busca lugar (arriba, dentro o debajo de su caja)."""
        fila = [Deteccion(Clase.AUTO, 0.55 + i / 100, 100 + 30 * i, 150, 160 + 30 * i, 220) for i in range(4)]
        etiquetas = Visualizador.dibujar_detecciones(cuadro_negro(), fila)
        self.assertEqual(len(etiquetas), len(fila))
        self.assertFalse(any(_se_solapan(a, b) for i, a in enumerate(etiquetas) for b in etiquetas[i + 1:]))

    def test_cp09_ca01_sin_lugar_la_etiqueta_se_omite_pero_la_caja_queda(self):
        """HU-07 CA-01: con cajas superpuestas, la de mayor confianza conserva la etiqueta arriba; el resto, si no hay
        lugar libre, queda sin texto pero con su caja del color de la clase."""
        iguales = [Deteccion(Clase.MOTO, 0.5 + i / 10, 200, 150, 260, 200) for i in range(5)]
        imagen = cuadro_negro()
        etiquetas = Visualizador.dibujar_detecciones(imagen, iguales)
        self.assertEqual(len(etiquetas), 3)  # arriba, dentro y debajo de la caja
        self.assertLessEqual(etiquetas[0][3], 150)  # la de mayor confianza apoya sobre el borde superior de la caja
        self.assertFalse(any(_se_solapan(a, b) for i, a in enumerate(etiquetas) for b in etiquetas[i + 1:]))
        self.assertEqual(tuple(imagen[175, 200]), COLOR_CLASE[Clase.MOTO])

    def test_cp09_ca01_las_tres_clases_se_distinguen_por_color(self):
        """RN-02: auto, moto y camión tienen colores distintos."""
        self.assertEqual(set(COLOR_CLASE), set(Clase))
        self.assertEqual(len(set(COLOR_CLASE.values())), len(Clase))

    def test_cp09_ca02_contorno_de_la_zona(self):
        """HU-07 CA-02: se dibuja el contorno (no el relleno) de la zona virtual."""
        imagen = cuadro_negro()
        Visualizador.dibujar_zonas(imagen, ZONA)
        self.assertEqual(tuple(imagen[100, 300]), COLOR_ZONA)
        self.assertEqual(tuple(imagen[300, 300]), COLOR_ZONA)
        self.assertFalse(imagen[200, 300].any())

    def test_cp09_ca02_conteo_vigente_sobre_el_cuadro(self):
        """HU-07 CA-02: el conteo vigente de la zona se escribe en el cuadro; cambia si cambia el conteo."""
        con_dos, con_cinco = cuadro_negro(), cuadro_negro()
        Visualizador.dibujar_conteos(con_dos, {Clase.AUTO: 2, Clase.MOTO: 0, Clase.CAMION: 0})
        Visualizador.dibujar_conteos(con_cinco, {Clase.AUTO: 5, Clase.MOTO: 0, Clase.CAMION: 0})
        self.assertTrue(con_dos[:40].any())
        self.assertFalse(con_dos[ALTO // 2:].any())
        self.assertFalse(np.array_equal(con_dos, con_cinco))


class TestComponerAnalisis(unittest.TestCase):
    def test_cp09_cuadro_anotado_en_ppm_escalado_sin_deformar(self):
        """RF-09: el cuadro anotado entra en el área de la tarjeta conservando la relación del video."""
        ppm = Visualizador.componer_analisis(cuadro_negro(), [AUTO], ZONA, {Clase.AUTO: 1}, 320, 320)
        self.assertTrue(ppm.startswith(b"P6"))
        self.assertEqual(decodificar(ppm).shape[:2], (180, 320))

    def test_cp09_cajas_y_zona_siguen_al_cuadro_escalado(self):
        """RF-09: las coordenadas en píxeles del video se escalan junto con el cuadro (escala 0,5)."""
        imagen = decodificar(Visualizador.componer_analisis(cuadro_negro(), [AUTO], ZONA, {}, 320, 180))
        self.assertEqual(tuple(imagen[150, 50]), COLOR_ZONA)  # borde izquierdo de la zona: x = 100 · 0,5
        self.assertEqual(tuple(imagen[100, 100]), COLOR_CLASE[Clase.AUTO])  # borde izquierdo del auto: x = 200 · 0,5

    def test_cp16_demostracion_muestra_zona_y_conteo_sin_cajas(self):
        """HU-09 CA-02 / RF-16: en la demostración se ven la zona y el conteo registrado, sin cajas de detección."""
        cuadro = cuadro_negro()
        demo = Visualizador.componer_demostracion(cuadro, ZONA, {Clase.AUTO: 2}, 320, 180)
        self.assertEqual(demo, Visualizador.componer_analisis(cuadro, [], ZONA, {Clase.AUTO: 2}, 320, 180))
        self.assertEqual(tuple(decodificar(demo)[150, 50]), COLOR_ZONA)

    def test_cp09_no_modifica_el_cuadro_original(self):
        """RF-09: se dibuja sobre una copia reducida; el cuadro leído del video queda intacto."""
        cuadro = cuadro_negro()
        Visualizador.componer_analisis(cuadro, [AUTO, CAMION], ZONA, {Clase.AUTO: 1}, 320, 180)
        self.assertFalse(cuadro.any())


if __name__ == "__main__":
    unittest.main()
