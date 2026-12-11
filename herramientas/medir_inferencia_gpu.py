"""Etapa 4: mide el tiempo de inferencia de YOLO11s por imagen en la GPU disponible (Anexo, Evidencia 4).

Sirve para comparar la GPU de la notebook de referencia con la de Google Colab con el mismo procedimiento: el mismo
modelo, las mismas imágenes del conjunto de prueba, lote 1 y 640 px. Antes de medir hace 10 inferencias de
precalentamiento (la primera incluye la carga en la GPU) y después recorre 5 veces las imágenes. Informa la mediana,
que es menos sensible a los picos que la media, y la temperatura de la GPU al empezar y al terminar.

Uso (desde la raíz, con el entorno activado):
    python herramientas/medir_inferencia_gpu.py modelos/best.pt <carpeta con las imágenes de prueba>
En Colab el archivo se ejecuta igual, con las rutas de Drive.
"""

import glob
import statistics
import subprocess
import sys

import torch
from ultralytics import YOLO

PRECALENTAMIENTO = 10
PASADAS = 5


def temperatura_gpu():
    try:
        salida = subprocess.run(
            ["nvidia-smi", "--query-gpu=temperature.gpu,clocks.sm", "--format=csv,noheader"],
            capture_output=True, text=True, timeout=10, check=True,
        ).stdout.strip()
        temperatura, reloj = (valor.strip() for valor in salida.split(","))
        return f"{temperatura} °C, reloj {reloj}"
    except (OSError, subprocess.SubprocessError, ValueError):
        return "sin dato"


def main():
    if len(sys.argv) != 3:
        sys.exit("Uso: python herramientas/medir_inferencia_gpu.py <pesos .pt> <carpeta de imágenes>")
    if not torch.cuda.is_available():
        sys.exit("No hay una GPU con CUDA disponible.")
    pesos, carpeta = sys.argv[1], sys.argv[2]
    imagenes = sorted(glob.glob(f"{carpeta}/*.jpg"))
    if not imagenes:
        sys.exit(f"No hay imágenes .jpg en {carpeta}")

    modelo = YOLO(pesos)
    print(f"GPU: {torch.cuda.get_device_name(0)} | torch {torch.__version__}")
    print(f"Temperatura al empezar: {temperatura_gpu()}")
    for _ in range(PRECALENTAMIENTO):
        modelo.predict(imagenes[0], imgsz=640, verbose=False)
    tiempos = [
        modelo.predict(imagen, imgsz=640, verbose=False)[0].speed["inference"]
        for _ in range(PASADAS)
        for imagen in imagenes
    ]
    mediana = statistics.median(tiempos)
    print(f"Temperatura al terminar: {temperatura_gpu()}")
    print(f"Imágenes: {len(imagenes)} x {PASADAS} pasadas = {len(tiempos)} inferencias (lote 1, 640 px)")
    print(f"Inferencia por imagen: mediana {mediana:.1f} ms | media {statistics.mean(tiempos):.1f} ms")
    print(f"Imágenes por segundo (solo inferencia): {1000 / mediana:.1f}")


if __name__ == "__main__":
    main()
