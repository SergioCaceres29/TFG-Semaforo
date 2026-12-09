"""Etapa 4: mide RNF-03 (CP-19, tiempo del análisis) y RNF-04 (CP-20, RAM) con los tres videos reales.

Herramienta de medición, fuera del paquete `semaforo` y de las pruebas automáticas (necesita `modelos/best.pt` y los
videos de `datos/videos/`). Corre el mismo análisis que la interfaz (`GestorEjecucion`, detección cada 20 cuadros y
publicación de los cuadros anotados) sobre una COPIA de la base, así no agrega ejecuciones a la base real:
- si la base real ya tiene la zona de un video, se usa esa zona;
- si no, se usa una zona provisional: la mitad inferior del cuadro.

Uso (desde la raíz, con el entorno activado):  python herramientas/medir_rendimiento.py
"""

import ctypes
import logging
import shutil
import sys
import tempfile
import time
from ctypes import wintypes
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ / "src"))

from semaforo.modelos import POSICIONES_CARRIL, EstadoEjecucion, Zona  # noqa: E402
from semaforo.nucleo import (  # noqa: E402
    PARAMETROS_INICIALES,
    RUTA_BASE_DATOS,
    CarrilAnalisis,
    GestorEjecucion,
    cargar_video,
    crear_detector,
    validar_carriles_analisis,
)
from semaforo.persistencia import RepositorioSQLite  # noqa: E402

VIDEOS = {p: RAIZ / "datos" / "videos" / f"VIDEO CARRIL {p}.mp4" for p in POSICIONES_CARRIL}
TAMANO_TARJETA = (404, 302)
"""Tamaño del video de cada tarjeta con la ventana maximizada (prueba del 02/12/2026)."""
META_TIEMPO = 2.0
"""RNF-03: análisis ≤ 2 × la duración de los videos."""
META_RAM_GB = 8.0
"""RNF-04: ≤ 8 GB de RAM."""
BYTES_POR_GB = 1024 ** 3

registro = logging.getLogger(__name__)


class ContadoresMemoria(ctypes.Structure):
    """PROCESS_MEMORY_COUNTERS de la API de Windows (psapi)."""

    _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t)]


def pico_ram_gb() -> float:
    """RNF-04: pico del conjunto de trabajo del proceso («Espacio de trabajo máximo» del Administrador de tareas)."""
    kernel32, psapi = ctypes.WinDLL("kernel32"), ctypes.WinDLL("psapi")
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE  # sin esto el handle se trunca y la consulta devuelve 0
    psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(ContadoresMemoria), wintypes.DWORD]
    contadores = ContadoresMemoria(cb=ctypes.sizeof(ContadoresMemoria))
    if not psapi.GetProcessMemoryInfo(kernel32.GetCurrentProcess(), ctypes.byref(contadores), contadores.cb):
        raise OSError(ctypes.get_last_error(), "GetProcessMemoryInfo falló")
    return contadores.PeakWorkingSetSize / BYTES_POR_GB


def preparar_carriles(repositorio: RepositorioSQLite) -> dict[int, CarrilAnalisis]:
    """Registra los tres videos en la copia de la base y usa su zona guardada o la provisional."""
    carriles = {}
    for posicion, ruta in VIDEOS.items():
        datos = cargar_video(ruta).metadatos
        id_video = repositorio.registrar_video(datos)
        zona = repositorio.obtener_zona(id_video)
        if zona is None:
            mitad = datos.alto // 2
            vertices = ((0, mitad), (datos.ancho - 1, mitad), (datos.ancho - 1, datos.alto - 1), (0, datos.alto - 1))
            repositorio.guardar_zona(id_video, Zona(f"Carril {posicion} (zona provisional)", vertices))
            zona = repositorio.obtener_zona(id_video)
            registro.warning("Carril %d: sin zona guardada, se usa la mitad inferior del cuadro", posicion)
        carriles[posicion] = CarrilAnalisis(datos, id_video, zona)
    return carriles


def medir(ruta_base: Path) -> bool:
    """Analiza los tres videos y compara tiempo y RAM con las metas; True si cumple ambas."""
    repositorio = RepositorioSQLite(ruta_base)
    try:
        carriles = preparar_carriles(repositorio)
    finally:
        repositorio.cerrar()
    duracion = validar_carriles_analisis(carriles)
    cuadros, carga = [], []

    def detector_cronometrado(umbral: float):
        inicio_carga = time.perf_counter()
        detector = crear_detector(umbral)
        carga.append(time.perf_counter() - inicio_carga)
        return detector

    gestor = GestorEjecucion(cuadros.append, ruta_base, detector_cronometrado)
    inicio = time.perf_counter()
    estado = gestor.analizar(carriles, PARAMETROS_INICIALES, {p: TAMANO_TARJETA for p in POSICIONES_CARRIL})
    tiempo = time.perf_counter() - inicio
    ram = pico_ram_gb()
    if estado is not EstadoEjecucion.FINALIZADA:
        registro.error("El análisis terminó %s: %s", estado.value, cuadros[-1] if cuadros else "sin detalle")
        return False
    relacion = tiempo / duracion
    registro.info("Videos: %s", ", ".join(c.metadatos.ruta.name for c in carriles.values()))
    registro.info("Duración analizada (el video más corto): %.1f s", duracion)
    registro.info("RNF-03 (CP-19): análisis %.1f s = %.2f × la duración (meta ≤ %g ×) → %s",
                  tiempo, relacion, META_TIEMPO, "CUMPLE" if relacion <= META_TIEMPO else "NO CUMPLE")
    registro.info("  de esos, carga del modelo %.1f s; sin la carga: %.2f × la duración",
                  carga[0], (tiempo - carga[0]) / duracion)
    registro.info("RNF-04 (CP-20): pico de RAM %.2f GB (meta ≤ %g GB) → %s",
                  ram, META_RAM_GB, "CUMPLE" if ram <= META_RAM_GB else "NO CUMPLE")
    informar_gpu()
    return relacion <= META_TIEMPO and ram <= META_RAM_GB


def informar_gpu() -> None:
    """Dato complementario: dispositivo usado y pico de memoria de la GPU (no es parte de RNF-04)."""
    import torch

    if torch.cuda.is_available():
        registro.info("GPU %s: pico de memoria %.2f GB", torch.cuda.get_device_name(0),
                      torch.cuda.max_memory_allocated() / BYTES_POR_GB)
    else:
        registro.info("Sin CUDA: la detección corrió en CPU")


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    with tempfile.TemporaryDirectory() as carpeta:
        copia = Path(carpeta) / "semaforo.db"
        base_real = RAIZ / RUTA_BASE_DATOS
        if base_real.is_file():
            shutil.copy2(base_real, copia)
        cumple = medir(copia)
    sys.exit(0 if cumple else 1)
