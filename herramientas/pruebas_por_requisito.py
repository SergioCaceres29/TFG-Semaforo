"""Etapa 4: corre solo las pruebas automáticas de un requisito y muestra una línea por prueba (Anexo, Evidencia 4).

Elige las pruebas cuyo nombre o descripción contiene el texto pedido (sin distinguir mayúsculas), por ejemplo
"RNF-05" o "cp23". Los mensajes que las pruebas provocan a propósito (registros de error, avisos de OpenCV) se
ocultan para que la salida muestre solo el resultado de cada prueba; las pruebas son las mismas de `python -m unittest`.

Uso (desde la raíz, con el entorno activado):  python herramientas/pruebas_por_requisito.py RNF-05
"""

import logging
import os
import sys
import time
import unittest
from pathlib import Path

os.environ.setdefault("OPENCV_LOG_LEVEL", "SILENT")
os.environ.setdefault("OPENCV_FFMPEG_LOGLEVEL", "-8")

RAIZ = Path(__file__).resolve().parent.parent


def aplanar(suite):
    for prueba in suite:
        if isinstance(prueba, unittest.TestSuite):
            yield from aplanar(prueba)
        else:
            yield prueba


class ResultadoResumido(unittest.TestResult):
    """Guarda el estado de cada prueba para imprimirlo en una línea."""

    def __init__(self):
        super().__init__()
        self.lineas = []

    def _anotar(self, prueba, estado):
        modulo = type(prueba).__module__.removeprefix("tests.")
        descripcion = (prueba._testMethodDoc or prueba._testMethodName).strip().splitlines()[0]
        self.lineas.append(f"{estado:<6}{modulo:<18}{descripcion}")

    def addSuccess(self, prueba):
        super().addSuccess(prueba)
        self._anotar(prueba, "ok")

    def addFailure(self, prueba, error):
        super().addFailure(prueba, error)
        self._anotar(prueba, "FALLA")

    def addError(self, prueba, error):
        super().addError(prueba, error)
        self._anotar(prueba, "ERROR")

    def addSkip(self, prueba, motivo):
        super().addSkip(prueba, motivo)
        self._anotar(prueba, "omit.")


def main():
    if len(sys.argv) != 2:
        sys.exit("Uso: python herramientas/pruebas_por_requisito.py <RNF-xx o cpNN>")
    filtro = sys.argv[1].lower()
    os.chdir(RAIZ)
    todas = unittest.defaultTestLoader.discover("tests", top_level_dir=str(RAIZ))
    elegidas = [
        p for p in aplanar(todas)
        if filtro in p._testMethodName.lower() or filtro in (p._testMethodDoc or "").lower()
    ]
    if not elegidas:
        sys.exit(f"No hay pruebas que mencionen «{sys.argv[1]}».")

    logging.disable(logging.CRITICAL)
    resultado = ResultadoResumido()
    resultado.buffer = True  # la salida que imprimen las pruebas no se muestra
    # OpenCV escribe sus avisos ("moov atom not found") directo en el descriptor 2: se silencia mientras corren
    error_original = os.dup(2)
    with open(os.devnull, "w") as nulo:
        os.dup2(nulo.fileno(), 2)
        try:
            inicio = time.perf_counter()
            unittest.TestSuite(elegidas)(resultado)
            duracion = time.perf_counter() - inicio
        finally:
            os.dup2(error_original, 2)
            os.close(error_original)

    print(f"Pruebas que mencionan {sys.argv[1]}: {len(elegidas)}")
    print("-" * 70)
    print("\n".join(resultado.lineas))
    print("-" * 70)
    fallas = len(resultado.failures) + len(resultado.errors)
    estado = "OK" if fallas == 0 else f"FALLAN {fallas}"
    omitidas = f", {len(resultado.skipped)} omitidas (manuales)" if resultado.skipped else ""
    print(f"Ran {resultado.testsRun} tests in {duracion:.2f} s: {estado}{omitidas}")
    sys.exit(0 if fallas == 0 else 1)


if __name__ == "__main__":
    main()
