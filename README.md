# TFG-Semaforo

Prototipo de escritorio que cuenta vehículos (autos, motos y camiones) en tres videos, uno por carril, y con esos
conteos arma un plan de semáforo que se compara con un ciclo de tiempos fijos. Trabajo Final de Grado, UNAE, 2026.

## Requisitos

- Windows 10 u 11.
- Python 3.13 ([python.org](https://www.python.org/downloads/)): al instalarlo, marcar «Add python.exe to PATH».
- Unos 6 GB libres en el disco (PyTorch ocupa la mayor parte).
- Opcional: placa NVIDIA con el controlador al día. Sin placa el programa funciona igual, pero el análisis es más lento.
- Los archivos que no están en el repositorio:
  - `best.pt`, el modelo entrenado en Google Colab;
  - los tres videos mp4, uno por carril, con los mismos cuadros por segundo.

## Instalación (una sola vez)

Abrir PowerShell en la carpeta del proyecto y ejecutar:

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
pip install -e .
```

Si PowerShell no deja ejecutar `Activate.ps1`, correr una vez
`Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` y volver a intentar.

Después:

1. Copiar `best.pt` a la carpeta `modelos/`.
2. Copiar los tres videos a `datos/videos/`.
3. Comprobar que el modelo carga: `python herramientas/verificar_modelo.py`

Para repetir exactamente las versiones de la notebook de referencia, usar `pip install -r requirements-lock.txt`
en lugar de `requirements.txt`.

## Uso

Cada vez que se abre una terminal nueva, desde la carpeta del proyecto:

```powershell
.\.venv\Scripts\Activate.ps1
python -m semaforo
```

En la ventana:

1. **Panel de carriles**: en cada carril, «Elegir mp4», «Cargar» y «Trazar zona» (clic izquierdo agrega o mueve un
   vértice, clic derecho lo quita; mínimo 3 vértices).
2. **Parámetros**: revisar los valores y «Guardar parámetros» (opcional, ya vienen cargados).
3. «Iniciar análisis»: detecta y cuenta en los tres videos. Al terminar quedan listos los planes RECOMENDADO y FIJO.
4. Elegir el plan e «Iniciar demostración». Abajo se ve la comparación de los dos planes (menor es mejor).
5. **Resultados**: ejecuciones guardadas, conteos por intervalo, eventos de fase y «Exportar CSV».
6. **Validación**: cargar el CSV con el conteo manual para obtener el error y la precisión.

La base de datos queda en `datos/db/` y los CSV en `datos/exportaciones/`.

## Pruebas

```powershell
python -m unittest discover -s tests -v
pip install -e ".[dev]"
ruff check src tests
```

## Estructura

```
src/semaforo/    paquete de la aplicación (python -m semaforo)
src/semaforo/fuentes/  fuente Roboto de la interfaz (licencia Apache 2.0)
tests/           pruebas unittest (test_cpXX_...)
modelos/         best.pt (no versionado)
dataset/         data.yaml (imágenes no versionadas)
datos/videos/    videos de entrada (no versionados)
datos/db/        base SQLite
datos/exportaciones/  CSV (RF-14)
datos/validacion/     conteo manual de referencia
docs/specs/      requisitos.md y diseno.md
.claude/rules/   reglas de la IA por módulo (decisión, persistencia, pruebas)
notebooks/       reservado para el notebook de entrenamiento (se ejecutó en Google Colab)
herramientas/    scripts auxiliares (verificar_modelo.py; medir_rendimiento.py: tiempo y RAM del análisis;
                 medir_inferencia_gpu.py: tiempo de inferencia por imagen; pruebas_por_requisito.py: pruebas de un requisito)
tests/fabrica_videos.py  genera los videos de prueba (mp4 corto, mp4 corrupto y .avi) en una carpeta temporal
```
