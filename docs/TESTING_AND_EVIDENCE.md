# SCC — Testing and Evidence

## 1. Principio

No evidence = No done.

## 2. Tipos de pruebas

- Unitarias.
- Integración.
- Contratos.
- Persistencia.
- Recuperación.
- Idempotencia.
- Seguridad.
- Rendimiento.
- Regresión.
- End-to-end.

## 3. Evidencia mínima

Cada ejecución debe conservar:
- Identificador.
- Fecha.
- Versión de SCC.
- Commit.
- Entorno.
- Comando o acción.
- Resultado.
- Código de salida.
- Logs.
- Hashes relevantes.

## 4. Criterios de aceptación

### Persistencia
El estado sobrevive al reinicio.

### Idempotencia
Una solicitud repetida no duplica efectos secundarios.

### Memoria
Los datos de un proyecto no contaminan otro proyecto.

### Código
Todo cambio dispone de diff y precondiciones.

### Git
Ramas y commits son verificables.

### Seguridad
Las operaciones no autorizadas son rechazadas.

### Recuperación
Los fallos controlados no destruyen el estado persistido.

## 5. Estados

- NOT_RUN
- RUNNING
- PASS
- FAIL
- BLOCKED
- NOT_APPLICABLE

No convertir NOT_RUN o BLOCKED en PASS.

## 6. Recibos

Los recibos deben ser estructurados, verificables y vinculados
a los artefactos y commits correspondientes.
