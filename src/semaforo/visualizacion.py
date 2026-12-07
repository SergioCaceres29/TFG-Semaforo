"""Visualización (HU-07, RF-09): prepara los cuadros que muestra la interfaz.

La interfaz es tkinter sin Pillow: los cuadros se entregan como bytes PPM para `tk.PhotoImage`.
Durante el análisis cada cuadro lleva las cajas con su clase, el contorno de la zona y el conteo vigente.
Primero se reduce el cuadro al tamaño de la tarjeta y después se dibuja con las coordenadas escaladas:
así los trazos se ven con el mismo grosor en cualquier resolución y el cuadro leído no se modifica.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

import cv2
import numpy as np

from semaforo.modelos import Clase, Deteccion, ErrorVideo, Zona

ColorBGR = tuple[int, int, int]

COLOR_CLASE: dict[Clase, ColorBGR] = {
    Clase.AUTO: (255, 140, 79),    # azul, #4f8cff
    Clase.MOTO: (51, 194, 255),    # ámbar, #ffc233
    Clase.CAMION: (230, 92, 214),  # violeta, #d65ce6
}
"""RN-02: un color por clase (BGR de OpenCV)."""
COLOR_ZONA: ColorBGR = (245, 217, 56)  # #38d9f5, el mismo de la interfaz
COLOR_TEXTO: ColorBGR = (255, 255, 255)
COLOR_TEXTO_ETIQUETA: ColorBGR = (20, 20, 20)
COLOR_FONDO_CONTEO: ColorBGR = (23, 18, 16)

FUENTE = cv2.FONT_HERSHEY_SIMPLEX
ESCALA_FUENTE = 0.45
GROSOR_TEXTO = 1
GROSOR_LINEA = 2
MARGEN_TEXTO = 3


class Visualizador:
    """RF-09: composición de los cuadros de cada carril."""

    @staticmethod
    def codificar_ppm(cuadro: np.ndarray, ancho_max: int, alto_max: int) -> bytes:
        """Escala el cuadro sin deformarlo para que entre en ancho_max × alto_max y lo pasa a PPM."""
        reducido, _ = _reducir(cuadro, ancho_max, alto_max)
        return _a_ppm(reducido)

    @staticmethod
    def componer_analisis(cuadro: np.ndarray, detecciones: Sequence[Deteccion], zona: Zona,
                          conteo: Mapping[Clase, int], ancho_max: int, alto_max: int) -> bytes:
        """HU-07 CA-01, CA-02: cuadro del análisis con cajas, zona y conteo vigente, en PPM (sin semáforo)."""
        imagen, escala = _reducir(cuadro, ancho_max, alto_max)
        Visualizador.dibujar_zonas(imagen, zona, escala)
        Visualizador.dibujar_detecciones(imagen, detecciones, escala)
        Visualizador.dibujar_conteos(imagen, conteo)
        return _a_ppm(imagen)

    @staticmethod
    def componer_demostracion(cuadro: np.ndarray, zona: Zona, conteo: Mapping[Clase, int], ancho_max: int,
                              alto_max: int) -> bytes:
        """HU-09 CA-02 / RF-16: cuadro de la demostración con la zona y el conteo registrado, sin cajas (sin modelo).

        El semáforo lo dibuja la tarjeta del carril en su propio Canvas.
        """
        return Visualizador.componer_analisis(cuadro, (), zona, conteo, ancho_max, alto_max)

    @staticmethod
    def dibujar_detecciones(imagen: np.ndarray, detecciones: Sequence[Deteccion], escala: float = 1.0) -> None:
        """HU-07 CA-01 / RN-02: caja de cada vehículo con el color y el nombre de su clase."""
        for deteccion in detecciones:
            color = COLOR_CLASE[deteccion.clase]
            x1, y1 = round(deteccion.x1 * escala), round(deteccion.y1 * escala)
            x2, y2 = round(deteccion.x2 * escala), round(deteccion.y2 * escala)
            cv2.rectangle(imagen, (x1, y1), (x2, y2), color, GROSOR_LINEA)
            _escribir(imagen, f"{deteccion.clase.descripcion} {deteccion.confianza:.2f}", x1, y1, color,
                      COLOR_TEXTO_ETIQUETA)

    @staticmethod
    def dibujar_zonas(imagen: np.ndarray, zona: Zona, escala: float = 1.0) -> None:
        """HU-07 CA-02: contorno de la zona virtual del carril."""
        contorno = np.array([(round(x * escala), round(y * escala)) for x, y in zona.vertices], dtype=np.int32)
        cv2.polylines(imagen, [contorno.reshape(-1, 1, 2)], True, COLOR_ZONA, GROSOR_LINEA)

    @staticmethod
    def dibujar_conteos(imagen: np.ndarray, conteo: Mapping[Clase, int]) -> None:
        """HU-07 CA-02: conteo vigente de la zona por clase y demanda total, en la esquina superior izquierda."""
        por_clase = "  ".join(f"{clase.descripcion} {conteo.get(clase, 0)}" for clase in Clase)
        texto = f"{por_clase}  demanda {sum(conteo.values())}"
        (_, alto), base = cv2.getTextSize(texto, FUENTE, ESCALA_FUENTE, GROSOR_TEXTO)
        _escribir(imagen, texto, 0, alto + base + 2 * MARGEN_TEXTO, COLOR_FONDO_CONTEO, COLOR_TEXTO)


def _reducir(cuadro: np.ndarray, ancho_max: int, alto_max: int) -> tuple[np.ndarray, float]:
    """Copia del cuadro escalada sin deformar para entrar en ancho_max × alto_max, y la escala usada."""
    alto, ancho = cuadro.shape[:2]
    escala = min(ancho_max / ancho, alto_max / alto)
    tamano = (max(1, round(ancho * escala)), max(1, round(alto * escala)))
    factor = int(1 / escala)
    if factor >= 2:  # RNF-03: INTER_AREA con factor entero es ~3 × más rápido y da casi la misma imagen
        cuadro = cv2.resize(cuadro, None, fx=1 / factor, fy=1 / factor, interpolation=cv2.INTER_AREA)
    return cv2.resize(cuadro, tamano, interpolation=cv2.INTER_AREA), escala


def _escribir(imagen: np.ndarray, texto: str, x: int, y_base: int, fondo: ColorBGR, color: ColorBGR) -> None:
    """Texto sobre un rectángulo de fondo cuyo borde inferior queda en y_base (dentro de la imagen)."""
    (ancho, alto), base = cv2.getTextSize(texto, FUENTE, ESCALA_FUENTE, GROSOR_TEXTO)
    y_inferior = max(y_base, alto + base + 2 * MARGEN_TEXTO)
    y_superior = y_inferior - alto - base - 2 * MARGEN_TEXTO
    cv2.rectangle(imagen, (x, y_superior), (x + ancho + 2 * MARGEN_TEXTO, y_inferior), fondo, cv2.FILLED)
    cv2.putText(imagen, texto, (x + MARGEN_TEXTO, y_inferior - base - MARGEN_TEXTO), FUENTE, ESCALA_FUENTE, color,
                GROSOR_TEXTO, cv2.LINE_AA)


def _a_ppm(imagen: np.ndarray) -> bytes:
    codificado, datos = cv2.imencode(".ppm", imagen)
    if not codificado:
        raise ErrorVideo("No se pudo preparar la imagen del cuadro.")
    return datos.tobytes()
