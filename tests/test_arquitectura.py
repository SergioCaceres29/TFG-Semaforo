"""Pruebas de arquitectura (RNF-07 · CP-23): reglas de dependencia entre módulos de CLAUDE.md §2 (§4.1 del TFG).

CP-23 abarca a todos los módulos, por eso va en un archivo propio. Se analiza el código fuente con `ast` (también los
import dentro de funciones), sin importar ultralytics ni torch.
"""

import ast
import unittest
from pathlib import Path

import semaforo
from tests.auditoria import PROHIBIDOS_EN_PURO

CARPETA_PAQUETE = Path(semaforo.__file__).parent
MODULOS = {ruta.stem: ruta for ruta in CARPETA_PAQUETE.glob("*.py") if ruta.stem != "__init__"}

INTERNOS_PERMITIDOS = {
    "modelos": set(),
    "captura": {"modelos"},
    "configuracion": {"modelos"},
    "deteccion": {"modelos"},
    "conteo": {"modelos"},
    "control_fases": {"modelos"},
    "decision": {"modelos", "control_fases"},  # única excepción documentada
    "visualizacion": {"modelos"},
    "persistencia": {"modelos"},
    "validacion": {"modelos"},
    "nucleo": set(MODULOS) - {"nucleo", "interfaz", "__main__"},  # solo el núcleo coordina módulos
    "interfaz": {"modelos", "nucleo"},  # la interfaz pide todo al núcleo
    "__main__": {"interfaz"},
}
"""Módulos del paquete que puede importar cada módulo."""

EXCLUSIVOS = {"sqlite3": {"persistencia"}, "ultralytics": {"deteccion"}, "torch": {"deteccion"},
              "tkinter": {"interfaz"}}
"""Bibliotecas que solo puede importar un módulo (CLAUDE.md §2 y §6)."""


def importados(modulo: str) -> set[str]:
    """Nombres completos importados por el módulo; `from semaforo import x` cuenta como `semaforo.x`."""
    arbol = ast.parse(MODULOS[modulo].read_text(encoding="utf-8"))
    nombres = set()
    for nodo in ast.walk(arbol):
        if isinstance(nodo, ast.Import):
            nombres |= {alias.name for alias in nodo.names}
        elif isinstance(nodo, ast.ImportFrom) and nodo.module == "semaforo":
            nombres |= {f"semaforo.{alias.name}" for alias in nodo.names}
        elif isinstance(nodo, ast.ImportFrom) and nodo.module:
            nombres.add(nodo.module)
    return nombres


def internos(modulo: str) -> set[str]:
    return {n.split(".")[1] for n in importados(modulo) if n.startswith("semaforo.")}


def raices(modulo: str) -> set[str]:
    return {n.split(".")[0] for n in importados(modulo)}


class TestReglasDeDependencia(unittest.TestCase):
    def test_cp23_todos_los_modulos_tienen_regla(self):
        """RNF-07: cada archivo del paquete tiene su regla (un archivo nuevo obliga a decidirla)."""
        self.assertEqual(set(MODULOS), set(INTERNOS_PERMITIDOS))

    def test_cp23_cada_modulo_importa_solo_lo_permitido(self):
        """RNF-07: solo nucleo.py coordina módulos; los demás importan modelos.py (decision.py además control_fases)."""
        for modulo, permitidos in INTERNOS_PERMITIDOS.items():
            with self.subTest(modulo=modulo):
                self.assertLessEqual(internos(modulo), permitidos)

    def test_cp23_bibliotecas_exclusivas_de_un_modulo(self):
        """RNF-07: sqlite3 solo en persistencia; ultralytics y torch solo en deteccion; tkinter solo en interfaz."""
        for biblioteca, duenos in EXCLUSIVOS.items():
            usan = {modulo for modulo in MODULOS if biblioteca in raices(modulo)}
            with self.subTest(biblioteca=biblioteca):
                self.assertLessEqual(usan, duenos)

    def test_cp23_decision_y_control_fases_son_python_puro(self):
        """RNF-07: sin imagen, I/O, base ni reloj, para probarlos de forma determinista sobre la demanda registrada."""
        for modulo in ("decision", "control_fases"):
            with self.subTest(modulo=modulo):
                self.assertFalse(raices(modulo) & PROHIBIDOS_EN_PURO)

    def test_cp23_interfaz_sin_paquetes_de_imagen(self):
        """CLAUDE.md §6: la interfaz usa tk.PhotoImage con PPM de visualizacion.py; no importa cv2, numpy ni Pillow."""
        self.assertFalse(raices("interfaz") & {"cv2", "numpy", "PIL"})

    def test_cp23_la_demostracion_no_usa_el_detector(self):
        """CLAUDE.md §2: GestorDemostracion no crea ni usa Detector (la demostración no ejecuta el modelo)."""
        arbol = ast.parse(MODULOS["nucleo"].read_text(encoding="utf-8"))
        clase = next(n for n in arbol.body if isinstance(n, ast.ClassDef) and n.name == "GestorDemostracion")
        nombres = {n.id for n in ast.walk(clase) if isinstance(n, ast.Name)}
        self.assertFalse(nombres & {"Detector", "crear_detector"})


class TestInstalacion(unittest.TestCase):
    @unittest.skip("Manual: instalación desde cero en un entorno virtual nuevo")
    def test_cp24_instalacion_limpia(self):
        """RNF-08: instalación limpia en Windows 11 con entorno virtual y requirements.txt.

        Procedimiento: copiar los archivos versionados a una carpeta nueva, seguir el README (`py -3.13 -m venv .venv`,
        `pip install -r requirements.txt`, `pip install -e .`), copiar `best.pt`, correr
        `python herramientas/verificar_modelo.py` y `python -m unittest discover -s tests`.
        Resultado 07/12/2026: instalación en 198 s; PyTorch 2.14.1+cu126 con CUDA en la GTX 1050 Ti; mapeo de clases
        correcto; 206 pruebas OK (4 manuales saltadas).
        """


if __name__ == "__main__":
    unittest.main()
