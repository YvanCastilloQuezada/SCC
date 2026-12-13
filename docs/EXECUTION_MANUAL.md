# SCC — Execution Manual

## Objetivo

Definir el procedimiento de desarrollo y validación de SCC.

## Preparación

1. Verificar sistema operativo y Python.
2. Verificar Git.
3. Crear entorno virtual.
4. Instalar dependencias fijadas.
5. Registrar versiones.
6. Ejecutar pruebas iniciales.

## Flujo de trabajo

1. Definir objetivo.
2. Crear tarea y criterios de aceptación.
3. Identificar componentes afectados.
4. Verificar precondiciones.
5. Preparar cambios.
6. Ejecutar pruebas.
7. Registrar resultados.
8. Revisar diff.
9. Solicitar aprobación cuando corresponda.
10. Confirmar commit.
11. Emitir recibo de evidencia.

## Operaciones

Cada ejecución debe registrar:
- execution_id
- project_id
- task_id
- actor
- operation
- timestamp
- input_digest
- output_digest
- status
- error
- evidence_refs

## Recuperación

Después de un reinicio:
- Recuperar sesiones pendientes.
- Verificar operaciones incompletas.
- No repetir efectos externos sin comprobar idempotencia.
- Registrar la recuperación.

## Publicación

- Ejecutar pruebas.
- Revisar diff.
- Verificar estado Git.
- Crear commit.
- Publicar mediante fast-forward.
- Verificar el commit remoto.

## Restricción

Este manual define el procedimiento objetivo.
Los comandos operativos definitivos se documentarán cuando
F0 y F1 establezcan las dependencias reales.
