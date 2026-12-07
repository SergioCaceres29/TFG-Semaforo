# Diseño técnico (fuente: diagramas UML y modelo de datos del TFG)

En los diagramas aparece la palabra «acceso» (por ejemplo `seleccionarAccesoPrioritario`). En el código se usa siempre **carril**: `seleccionar_carril_prioritario`, `obtener_demanda_por_carril`.

## 1. Clases de diseño (métodos en snake_case)

```
InterfazPrincipal: seleccionar_archivo(posicion), trazar_zonas(posicion), configurar_parametros(), iniciar_analisis(),
                   cancelar_analisis(), elegir_plan(tipo_plan), reproducir(), pausar(), detener(), cambiar_velocidad(factor),
                   mostrar_estados(estados), mostrar_comparacion(metricas)
GestorEjecucion  (-id_ejecucion: int): analizar(videos, parametros), cancelar(), generar_planes()
                   (implementado en HU-07: GestorEjecucion(publicar, ruta_base, fabrica_detector);
                   iniciar(carriles, parametros, tamanos) valida y lanza analizar(...) en un hilo aparte; cancelar(),
                   esperar(); al terminar llama a la función generar_planes(repositorio, id_ejecucion, parametros,
                   duracion) de RF-12. Publica CuadroCarril, ActualizacionCarril, ProgresoEjecucion y ResultadoAnalisis)
GestorDemostracion: cargar_plan(id_ejecucion, tipo_plan), reproducir(), pausar(), detener(), cambiar_velocidad(factor)
                   (implementado en HU-09: GestorDemostracion(ruta_base); cargar_plan(id_ejecucion, tipo_plan,
                   carriles, tamanos) -> mensajes iniciales; avanzar(segundos_reloj) -> mensajes (t_sim += reloj ×
                   velocidad); cambiar_velocidad(1 | 2); cerrar() = detener; pausar = la interfaz deja de llamar a
                   avanzar. t_video(p), cuadro_actual(p), estados_en(t). Los videos salen de los carriles que tiene
                   cargados la interfaz: la tabla video guarda el nombre del archivo, no la ruta.
                   + comparar_planes(id_ejecucion, ruta_base) -> {TipoPlan: MetricasPlan}, solo lectura)
LectorVideo      : abrir(ruta) -> bool, leer_cuadro() -> (cuadro, marca_tiempo), ir_a_cuadro(n), obtener_metadatos(), cerrar()
Detector         (-umbral_confianza: float): cargar_modelo(pesos), detectar(cuadros) -> list[list[Deteccion]], filtrar_por_clase()
ContadorZonas    : cargar_zonas(id_video), evaluar_pertenencia(deteccion), acumular_por_intervalo(), obtener_demanda_por_carril()
MotorDecision    (parametros: Parametros): generar_plan_recomendado(demanda, duracion) -> list[EventoFase],
                   generar_plan_fijo(demanda, duracion) -> list[EventoFase], seleccionar_carril_prioritario(demandas,
                   tiempos_rojo), resolver_empate(empatados, tiempos_rojo), aplicar_ciclo_por_defecto(carril_actual)
                   (+ funciones agrupar_demanda(conteos, posicion_por_zona), demanda_en_instante(serie, t_video))
ControladorSemaforo (parametros, carril_inicial=1): solicitar_transicion(carril) -> bool, avanzar(), verificar_tiempos(),
                   obtener_estados(), tiempos_rojo(); atributos t_sim, t_video[p], cambios: list[CambioEstado]
Visualizador     : dibujar_detecciones(), dibujar_zonas(), dibujar_conteos(), dibujar_estado_semaforico()
                   (HU-07: componer_analisis(cuadro, detecciones, zona, conteo, ancho_max, alto_max) -> bytes PPM)
RepositorioSQLite: insertar_ejecucion(), actualizar_estado_ejecucion(), insertar_conteo(),
                   insertar_evento_fase(id_ejecucion, eventos) (ambos planes en una transacción), consultar_conteos(),
                   consultar_plan(id_ejecucion, tipo_plan) -> list[EventoFase], zonas_por_posicion(id_ejecucion), exportar_csv(id_ejecucion, ruta) -> filas (RF-14)
ValidadorResultados: cargar_conteo_manual(ruta) -> list[RegistroConteoManual], calcular_metricas(automatico, manual)
                   -> ResultadoValidacion (RF-15; claves (posición, inicio, fin, clase)), calcular_comparacion_planes(),
                   generar_reporte()
                   (HU-09: calcular_comparacion_planes(planes, demanda) -> {TipoPlan: MetricasPlan} y
                   calcular_metricas_plan(eventos, demanda); demanda_en_instante y SerieDemanda pasaron a modelos.py
                   para que la usen decision.py y validacion.py sin romper las reglas de dependencia)
```

`GestorDemostracion` vive en `nucleo.py` (Tabla 28: el núcleo coordina el análisis **y** la demostración). Los nombres de métodos nuevos son propuesta: confirmarlos en el plan de cada HU.

Tres carriles, un video por carril: `GestorEjecucion` crea un `LectorVideo` por carril (posiciones 1, 2, 3) y comparte un único `Detector`, `ContadorZonas`, `MotorDecision` y `ControladorSemaforo`. Cada video tiene una sola zona virtual, la de su carril.

Dependencias (del diagrama): InterfazPrincipal → GestorEjecucion, GestorDemostracion, ValidadorResultados. GestorEjecucion → LectorVideo, Detector, ContadorZonas, MotorDecision, Visualizador, RepositorioSQLite. GestorDemostracion → LectorVideo, Visualizador, RepositorioSQLite (lee videos, conteos y eventos de fase; **no** usa Detector ni escribe en la base). MotorDecision → ControladorSemaforo. ContadorZonas, ControladorSemaforo y ValidadorResultados → RepositorioSQLite (en la implementación, a través de lo que el núcleo les pase; ellos no abren la base).

## 2. Flujo de una ejecución (diagrama de secuencia, CU-02 y CU-06)

### 2.1 Análisis (sin semáforo)

```
iniciar_analisis(videos[1..3], parametros)
  validar: mismos fps en los 3 videos (si no, ErrorVideo)
  id_ejecucion = repo.insertar_ejecucion(parametros, videos)  # Creada → EnEjecucion (RF-13) + ejecucion_video
  lectores[p].abrir(videos[p]) para p = 1, 2, 3
  mientras los 3 lectores tengan cuadros y no se canceló:     # termina con el video más corto
      para cada carril p: cuadros[p], t = lectores[p].leer_cuadro()   # mismo n → mismo t = n / fps (s del video)
      detecciones = detector.detectar(cuadros[1..3])          # en lote; ya filtradas por clase y confianza
      ocupacion[p] = contador.acumular(detecciones[p], zona[p])  # cada video solo contra su zona
      si t cierra un intervalo:
          repo.insertar_conteo(id_ejecucion, zona, clase, cantidad, inicio, fin)   # por zona y clase; commit
      para cada carril p: imagen[p] = visualizador.componer(cuadros[p], detecciones[p], conteos[p])  # bytes PPM
      cola.put(cuadros anotados, conteos, t)                  # la interfaz la lee con after(); sin estados de semáforo
  lectores.cerrar()
  si se canceló o hubo error de lectura: estado Abortada (los conteos guardados se conservan) y terminar
  generar_planes()                                            # 2.2
  estado Finalizada; devolver resumen
```

### 2.2 Generación de planes (Python puro, después del análisis)

```
demanda_registrada = repo.consultar_conteos(id_ejecucion)     # por carril e intervalo, en s del video
duracion = duración del tramo analizado (s)
para tipo_plan en (RECOMENDADO, FIJO):
    t_sim = 0; t_video[p] = 0 para p = 1, 2, 3                # cada carril tiene su propio tiempo de video
    mientras t_sim < duracion:                                # HU-06 CA-05
        demanda[p] = demanda del último intervalo cerrado en t_video[p]   # RN-11 (§4.1, regla 1)
        si t_sim cierra un intervalo de evaluación:
            RECOMENDADO → motor.evaluar(demanda, estados)  └─ controlador.solicitar_transicion(carril)
            FIJO        → turno del ciclo 1 → 2 → 3 con verde_max + amarillo (RN-08)
        controlador.avanzar(t_sim)                            # vencimientos de amarillo / verde mín / verde máx
        para cada carril p en VERDE o AMARILLO: t_video[p] avanza; en ROJO queda congelado
    eventos del plan → repo.insertar_evento_fase(id_ejecucion, tipo_plan, zona, estado, marca_tiempo=t_sim, duracion, demanda)
```

- Los planes se generan completos antes de insertarse, así cada evento ya conoce su `duracion` (compatible con solo inserción).
- Los dos planes usan los mismos videos, la misma duración y los mismos tiempos de fase (CP-27).

### 2.3 Demostración (sin modelo, sin escritura en la base)

```
elegir_plan(tipo_plan); eventos = repo.consultar_plan(id_ejecucion, tipo_plan)
por cada tic de reproducción (after(); el reloj del sistema solo marca el ritmo):
    t_sim += paso × velocidad (1 o 2)
    estados = estado de cada carril en t_sim según eventos
    para cada carril p: si VERDE o AMARILLO → leer el siguiente cuadro; si ROJO → repetir el último cuadro (RN-11)
    imagen[p] = visualizador.componer(cuadro[p], zona[p], conteo registrado en t_video[p], estado[p])  # sin cajas
pausar / detener: solo cambian la reproducción; la ejecución y sus registros no cambian
```

- Debajo de las tarjetas, panel con las métricas de comparación de ambos planes (RF-17), calculadas por `validacion.py` sobre la ocupación registrada.

## 3. Máquina de estados de un carril (RN-05, RN-06, RN-08)

Todo el tiempo de esta sección es **tiempo de simulación** (`t_sim`), no tiempo del video.

Estados: `ROJO`, `VERDE_MINIMO`, `VERDE_EXTENDIDO`, `AMARILLO` (en la base se guarda VERDE, AMARILLO o ROJO).

| Desde | Evento [condición] / acción | Hacia |
|---|---|---|
| (inicio) | — | ROJO |
| ROJO | evaluación periódica [no seleccionado] / incrementar tiempo en rojo | ROJO |
| ROJO | asignar prioridad [demanda > umbral y seleccionado, o turno del ciclo fijo] / iniciar temporizador de verde | VERDE_MINIMO |
| VERDE_MINIMO | fin del tiempo mínimo [conserva la mayor demanda] / continuar temporizador | VERDE_EXTENDIDO |
| VERDE_MINIMO | fin del tiempo mínimo [otro carril tiene mayor demanda] / iniciar amarillo | AMARILLO |
| VERDE_EXTENDIDO | evaluación periódica [otro supera la demanda o se alcanzó el máximo] / registrar evento de fase | AMARILLO |
| AMARILLO | fin del tiempo de amarillo / liberar prioridad; el carril entrante pasa a VERDE_MINIMO | ROJO |

Invariantes que las pruebas deben verificar:
- Nunca hay más de un carril en VERDE_* (decisión de diseño: un solo carril en verde a la vez).
- Ningún verde dura menos que `verde_min` ni más que `verde_max`.
- No existe transición directa de VERDE_* a ROJO.
- El tiempo en rojo acumulado de cada carril se reinicia al pasar a verde.
- El tiempo de video de un carril (`t_video[p]`) solo avanza en VERDE_* o AMARILLO (RN-11); en ROJO queda congelado. Siempre `t_video[p] ≤ t_sim`.

## 4. Decisión de prioridad (diagrama de actividades, Figura 6)

```
recibir la demanda de cada carril en el instante de su video (RN-11)
si algún carril supera el umbral (>):
    elegir el de mayor demanda
    si hay empate: elegir el de mayor tiempo acumulado en rojo        # RN-07
    si también empatan en rojo: la menor posición                      # §4.1, regla 7
sino:
    elegir el siguiente carril del ciclo fijo                          # RN-08
controlador:
    si el elegido ya tiene verde: ¿alcanzó verde_max? -> si sí, cede al SIGUIENTE CARRIL DEL CICLO FIJO   # RN-05 (Word nov/2026)
    si no lo tiene: ¿el verde vigente cumplió verde_min?
    si la transición se autoriza: amarillo al saliente -> rojo al saliente y verde al entrante
    si no: mantener el verde vigente
agregar el evento al plan (con su tipo de plan y la demanda asociada) para registrarlo (RF-12)
```

### 4.1 Reglas de la generación de planes (confirmadas por el autor el 20/11/2026, antes de HU-05)

1. **Demanda en `t_video[p]`** (RN-11): la del **último intervalo cerrado** (`intervalo_fin ≤ t_video`); 0 antes del primer cierre. Un carril congelado antes de su primer cierre queda con demanda 0 y solo recibe verde por ciclo fijo o por RN-05.
2. **Reloj**: la simulación avanza de a **1 s** de `t_sim`; el motor evalúa cada `intervalo_seg` de `t_sim` (HU-05 CA-01). Los vencimientos de `verde_min`, `verde_max` y amarillo se procesan en su segundo exacto, sin esperar la evaluación: al cumplirse `verde_max` se cede en ese instante; al cumplirse `verde_min` se decide con la demanda de ese instante.
3. **Estado inicial del plan RECOMENDADO**: en `t_sim = 0` el carril 1 arranca en verde por ciclo fijo y el resto en rojo; desde la primera evaluación decide la demanda (respetando `verde_min`).
4. **Un solo verde a la vez** (RN-06): los tres carriles son conflictivos entre sí.
5. **Ejecución abortada**: no genera planes; la interfaz informa que el análisis se interrumpió.
6. **Amarillo en las métricas** (RF-17, HU-09): no suma a ninguna (confirmado por el autor el 02/12/2026). En amarillo el `t_video` sí avanza (RN-11).
7. **Empate total** (RN-07): a igual demanda e igual tiempo en rojo gana la **menor posición**, con un verde de `verde_min`; al cumplirse se reevalúa.
8. **Tiempo en rojo**: segundos de `t_sim` desde que el carril pasó a rojo; se reinicia al pasar a verde.
9. **RN-08 dentro del RECOMENDADO**: mientras nadie supere el umbral sigue el ciclo fijo normal (cada verde hasta `verde_max`, amarillo y siguiente por posición desde el carril actual, 1 → 2 → 3 → 1). En la primera evaluación en que alguien supere el umbral manda la demanda, respetando `verde_min` del verde vigente.
10. **Evaluación durante un amarillo**: se ignora; el carril entrante quedó elegido al iniciar el amarillo.
11. **Fin del plan**: si `t_sim` alcanza la duración en medio de una fase, el último evento se trunca en la duración (HU-06 CA-05).

## 5. Esquema SQLite (diccionario de datos, Tabla 18)

```sql
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS video (
    id_video        INTEGER PRIMARY KEY,
    nombre_archivo  TEXT NOT NULL,
    duracion_seg    REAL NOT NULL,
    fps             REAL NOT NULL,
    resolucion      TEXT NOT NULL,          -- ej. '1920x1080'
    fecha_captura   TEXT
);

CREATE TABLE IF NOT EXISTS zona_virtual (
    id_zona         INTEGER PRIMARY KEY,
    id_video        INTEGER NOT NULL REFERENCES video(id_video),
    nombre_carril   TEXT NOT NULL,
    vertices        TEXT NOT NULL,          -- JSON: [[x, y], ...] con al menos 3 puntos
    UNIQUE (id_video, nombre_carril)
);

CREATE TABLE IF NOT EXISTS clase_vehiculo (
    id_clase        INTEGER PRIMARY KEY,
    descripcion     TEXT NOT NULL UNIQUE    -- 'auto', 'moto', 'camion'
);

CREATE TABLE IF NOT EXISTS ejecucion (
    id_ejecucion     INTEGER PRIMARY KEY,
    fecha_hora       TEXT NOT NULL,
    version_modelo   TEXT NOT NULL,
    umbral_demanda   INTEGER NOT NULL CHECK (umbral_demanda >= 0),
    umbral_confianza REAL NOT NULL CHECK (umbral_confianza BETWEEN 0 AND 1),
    intervalo_seg    INTEGER NOT NULL CHECK (intervalo_seg > 0),
    verde_min        INTEGER NOT NULL CHECK (verde_min > 0),
    verde_max        INTEGER NOT NULL CHECK (verde_max >= verde_min),
    amarillo         INTEGER NOT NULL CHECK (amarillo > 0),
    estado           TEXT NOT NULL CHECK (estado IN ('Creada','EnEjecucion','Finalizada','Abortada'))   -- sin 'Pausada' (Figura 10, nov/2026)
);

CREATE TABLE IF NOT EXISTS ejecucion_video (        -- los 3 videos de una ejecución, uno por carril
    id_ejecucion     INTEGER NOT NULL REFERENCES ejecucion(id_ejecucion),
    id_video         INTEGER NOT NULL REFERENCES video(id_video),
    posicion         INTEGER NOT NULL CHECK (posicion BETWEEN 1 AND 3),
    PRIMARY KEY (id_ejecucion, posicion)
);

CREATE TABLE IF NOT EXISTS conteo (                 -- solo inserción (RNF-09)
    id_conteo        INTEGER PRIMARY KEY,
    id_ejecucion     INTEGER NOT NULL REFERENCES ejecucion(id_ejecucion),
    id_zona          INTEGER NOT NULL REFERENCES zona_virtual(id_zona),
    id_clase         INTEGER NOT NULL REFERENCES clase_vehiculo(id_clase),
    cantidad         INTEGER NOT NULL CHECK (cantidad >= 0),
    intervalo_inicio REAL NOT NULL,
    intervalo_fin    REAL NOT NULL CHECK (intervalo_fin > intervalo_inicio)
);

CREATE TABLE IF NOT EXISTS evento_fase (            -- solo inserción (RNF-09)
    id_evento        INTEGER PRIMARY KEY,
    id_ejecucion     INTEGER NOT NULL REFERENCES ejecucion(id_ejecucion),
    tipo_plan        TEXT NOT NULL CHECK (tipo_plan IN ('RECOMENDADO','FIJO')),   -- RF-12, RF-17 (aplicado en RF-12)
    id_zona          INTEGER NOT NULL REFERENCES zona_virtual(id_zona),
    estado           TEXT NOT NULL CHECK (estado IN ('VERDE','AMARILLO','ROJO')),
    marca_tiempo     REAL NOT NULL,          -- segundos de SIMULACIÓN del plan (no del video)
    duracion         INTEGER NOT NULL CHECK (duracion >= 0),
    demanda_asociada INTEGER NOT NULL CHECK (demanda_asociada >= 0)   -- demanda en el instante del video del carril (RN-11)
);

CREATE TABLE IF NOT EXISTS conteo_manual (
    id_conteo_manual    INTEGER PRIMARY KEY,
    id_video            INTEGER NOT NULL REFERENCES video(id_video),
    id_zona             INTEGER NOT NULL REFERENCES zona_virtual(id_zona),
    id_clase            INTEGER NOT NULL REFERENCES clase_vehiculo(id_clase),
    intervalo_inicio    REAL NOT NULL,
    intervalo_fin       REAL NOT NULL CHECK (intervalo_fin > intervalo_inicio),
    cantidad_referencia INTEGER NOT NULL CHECK (cantidad_referencia >= 0)
);

CREATE TABLE IF NOT EXISTS metrica_validacion (
    id_metrica    INTEGER PRIMARY KEY,
    id_ejecucion  INTEGER NOT NULL REFERENCES ejecucion(id_ejecucion),
    id_zona       INTEGER NOT NULL REFERENCES zona_virtual(id_zona),
    id_clase      INTEGER NOT NULL REFERENCES clase_vehiculo(id_clase),
    precision     REAL NOT NULL,     -- (1 - Σ|Ca - Cm| / ΣCm) × 100
    error_conteo  REAL NOT NULL      -- Σ|Ca - Cm|
);

-- RNF-09: bloqueo de UPDATE y DELETE en tablas históricas
CREATE TRIGGER IF NOT EXISTS conteo_sin_update BEFORE UPDATE ON conteo
BEGIN SELECT RAISE(ABORT, 'conteo es de solo insercion (RNF-09)'); END;
CREATE TRIGGER IF NOT EXISTS conteo_sin_delete BEFORE DELETE ON conteo
BEGIN SELECT RAISE(ABORT, 'conteo es de solo insercion (RNF-09)'); END;
CREATE TRIGGER IF NOT EXISTS evento_sin_update BEFORE UPDATE ON evento_fase
BEGIN SELECT RAISE(ABORT, 'evento_fase es de solo insercion (RNF-09)'); END;
CREATE TRIGGER IF NOT EXISTS evento_sin_delete BEFORE DELETE ON evento_fase
BEGIN SELECT RAISE(ABORT, 'evento_fase es de solo insercion (RNF-09)'); END;

INSERT OR IGNORE INTO clase_vehiculo (id_clase, descripcion) VALUES (1,'auto'), (2,'moto'), (3,'camion');
```

Notas:
- El esquema vive en `src/semaforo/esquema.sql` y `RepositorioSQLite` lo aplica al abrir la base (`datos/db/semaforo.db`).
- Cada conteo se confirma (`commit`) al cierre de su intervalo, para que una interrupción no pierda lo ya guardado (HU-08 CA-04).
- Cambio aprobado el 28/10/2026: `ejecucion` ya no tiene `id_video`; los tres videos se asocian en `ejecucion_video` (posición 1–3 = carril en la interfaz). Cada video tiene una sola fila en `zona_virtual`.
- `ejecucion.estado` sí se actualiza (Creada → EnEjecucion → Finalizada/Abortada); solo `conteo` y `evento_fase` son de solo inserción. Los controles de la demostración no cambian este estado.
- **Cambios del diccionario de datos del Word (Tabla 18, nov/2026)**: `evento_fase.tipo_plan` (RECOMENDADO/FIJO) y `marca_tiempo` en segundos de simulación; `ejecucion.estado` sin `Pausada`. Estado: `ejecucion.estado` sin `Pausada` **aplicado** en HU-08 (esquema.sql y `EstadoEjecucion`). `evento_fase.tipo_plan` y el comentario de `marca_tiempo` **aplicados** en RF-12 (27/11/2026, esquema.sql). Como `CREATE TABLE IF NOT EXISTS` no altera tablas existentes, una base `semaforo.db` creada antes de un cambio conserva la definición vieja: se recreó la base de desarrollo en RF-12 (solo tenía datos de desarrollo).
- Unidades de tiempo: `conteo`, `conteo_manual` y `video` en segundos del video; `evento_fase` en segundos de simulación.
- Mapeo índice del modelo → `clase_vehiculo.id_clase`: 0 → 1 (auto), 1 → 3 (camion), 2 → 2 (moto). El índice sigue el orden alfabético de Roboflow; `id_clase` se resuelve por `descripcion`, no por el índice.

## 6. Interfaz del operador (tkinter)

```
┌────────────┬───────────────────────────────────────────────────────────┐
│ Barra      │  Encabezado: título de la vista · estado de la ejecución  │
│ lateral    ├───────────────────────────────────────────────────────────┤
│            │  ┌ Carril 1 ──────┐ ┌ Carril 2 ──────┐ ┌ Carril 3 ──────┐ │
│ Panel      │  │ video  │ sem.* │ │ video  │ sem.* │ │ video  │ sem.* │ │
│ Videos y   │  │ conteo por clase│ │ conteo por clase│ │ conteo por clase│ │
│  zonas     │  │ [Cargar] [Zona] │ │ [Cargar] [Zona] │ │ [Cargar] [Zona] │ │
│ Parámetros │  └─────────────────┘ └─────────────────┘ └─────────────────┘ │
│ Análisis   ├───────────────────────────────────────────────────────────┤
│ Demostr.   │  Análisis:  ▶ Iniciar  ■ Cancelar   t del video · progreso │
│ Resultados │  Demo: plan [Recomendado|Fijo] ▶ ⏸ ■  ×1/×2   t de simul. │
│ Validación ├───────────────────────────────────────────────────────────┤
│ Exportar   │  Comparación: verde sin demanda · espera acumulada (por    │
│            │  carril y total) — Recomendado vs Fijo  (RF-17)           │
└────────────┴───────────────────────────────────────────────────────────┘
* el semáforo solo se muestra durante la demostración
```

- Solo biblioteca estándar (`tkinter`, `ttk`): sin Pillow. Los cuadros llegan como bytes PPM (`cv2.imencode` en `visualizacion.py`) y se muestran con `tk.PhotoImage`.
- Análisis: `GestorEjecucion` corre en un hilo aparte y envía mensajes (`ActualizacionCarril`, `ProgresoEjecucion` de `modelos.py`) por una `queue.Queue`. La interfaz la vacía con `after()`; nunca se toca un widget desde otro hilo. Durante el análisis se puede **cancelar** (→ Abortada), no pausar.
- Demostración: el ritmo lo marca `after()` (reloj del sistema solo para la cadencia); la lógica usa `t_sim`. Envía `CambioFase` al cambiar de estado un carril. Velocidad ×1 o ×2.
- La interfaz no decide nada: solo muestra los estados que recibe del plan (`mostrar_estados`).
- Mejoras futuras **fuera de alcance** (no implementar sin pedido): recalcular el plan con otros parámetros sin re-analizar, y línea de tiempo gráfica de fases.

## 7. Estructura del repositorio

```
semaforo-tfg/
├── CLAUDE.md
├── .claude/rules/            # reglas que se cargan solo al tocar ciertos archivos
├── docs/specs/               # requisitos.md, diseno.md
├── src/semaforo/             # un archivo por módulo (ver tabla en CLAUDE.md) + esquema.sql
├── tests/                    # test_<modulo>.py, una prueba por CA nombrada con su CP
├── notebooks/entrenamiento_colab.ipynb
├── herramientas/             # scripts auxiliares (verificar_modelo.py: versiones, CUDA y mapeo de clases — paso 5 del despliegue)
├── modelos/best.pt           # NO se versiona (.gitignore)
├── datos/videos/  datos/db/  # NO se versiona
├── dataset/                  # NO se versiona; respaldo en Google Drive
├── requirements.txt
└── README.md
```
