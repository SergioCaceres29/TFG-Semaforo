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
Rectangulo = tuple[int, int, int, int]
"""(x1, y1, x2, y2) en píxeles de la imagen dibujada."""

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
    def dibujar_detecciones(imagen: np.ndarray, detecciones: Sequence[Deteccion], escala: float = 1.0
                            ) -> list[Rectangulo]:
        """HU-07 CA-01 / RN-02: caja de cada vehículo con el color de su clase y una etiqueta con clase y confianza.

        Las etiquetas no se tapan entre sí: de mayor a menor confianza, cada una va arriba de su caja, dentro (arriba)
        o debajo, en el primer lugar libre; si no hay ninguno se omite el texto y queda la caja. Devuelve los
        rectángulos de las etiquetas dibujadas.
        """
        cajas = [(d, round(d.x1 * escala), round(d.y1 * escala), round(d.x2 * escala), round(d.y2 * escala))
                 for d in sorted(detecciones, key=lambda d: d.confianza, reverse=True)]
        for deteccion, x1, y1, x2, y2 in cajas:
            cv2.rectangle(imagen, (x1, y1), (x2, y2), COLOR_CLASE[deteccion.clase], GROSOR_LINEA)
        etiquetas: list[Rectangulo] = []
        for deteccion, x1, y1, _, y2 in cajas:  # después de todas las cajas, para que ninguna tape una etiqueta
            texto = f"{deteccion.clase.descripcion} {deteccion.confianza:.2f}"
            alto = _rectangulo_texto(texto, 0, 0)[3]
            lugares = (_rectangulo_texto(texto, x1, y_base) for y_base in (y1, y1 + alto, y2 + alto))
            libre = next((r for r in lugares if not any(_se_solapan(r, otra) for otra in etiquetas)), None)
            if libre is not None:
                _escribir(imagen, texto, libre[0], libre[3], COLOR_CLASE[deteccion.clase], COLOR_TEXTO_ETIQUETA)
                etiquetas.append(libre)
        return etiquetas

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


def _rectangulo_texto(texto: str, x: int, y_base: int) -> Rectangulo:
    """(x1, y1, x2, y2) del fondo de un texto cuyo borde inferior queda en y_base, sin salirse por arriba."""
    (ancho, alto), base = cv2.getTextSize(texto, FUENTE, ESCALA_FUENTE, GROSOR_TEXTO)
    alto_total = alto + base + 2 * MARGEN_TEXTO
    y_inferior = max(y_base, alto_total)
    return x, y_inferior - alto_total, x + ancho + 2 * MARGEN_TEXTO, y_inferior


def _se_solapan(a: Rectangulo, b: Rectangulo) -> bool:
    """True si dos rectángulos (x1, y1, x2, y2) comparten área."""
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def _escribir(imagen: np.ndarray, texto: str, x: int, y_base: int, fondo: ColorBGR, color: ColorBGR) -> None:
    """Texto sobre un rectángulo de fondo cuyo borde inferior queda en y_base (dentro de la imagen)."""
    x1, y1, x2, y2 = _rectangulo_texto(texto, x, y_base)
    _, base = cv2.getTextSize(texto, FUENTE, ESCALA_FUENTE, GROSOR_TEXTO)
    cv2.rectangle(imagen, (x1, y1), (x2, y2), fondo, cv2.FILLED)
    cv2.putText(imagen, texto, (x1 + MARGEN_TEXTO, y2 - base - MARGEN_TEXTO), FUENTE, ESCALA_FUENTE, color,
                GROSOR_TEXTO, cv2.LINE_AA)


def _a_ppm(imagen: np.ndarray) -> bytes:
    codificado, datos = cv2.imencode(".ppm", imagen)
    if not codificado:
        raise ErrorVideo("No se pudo preparar la imagen del cuadro.")
    return datos.tobytes()
