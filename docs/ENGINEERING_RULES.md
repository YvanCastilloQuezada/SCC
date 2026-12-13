# SCC — Engineering Rules

## Principios obligatorios

1. CERO DEUDA.
2. No evidence = No done.
3. No duplicar fuentes de verdad.
4. No integrar dependencias sin auditoría.
5. No modificar upstream para facilitar una integración local.
6. No ocultar errores.
7. No declarar PASS sin salida verificable.
8. No perder datos ni historial.
9. No ejecutar acciones privilegiadas sin autorización.
10. Toda operación crítica debe ser auditable.

## Cambios de código

Todo cambio debe contar con:
- Objetivo.
- Alcance.
- Archivos afectados.
- Preconditions.
- Diff.
- Pruebas.
- Resultado.
- Evidencia.

## Dependencias

Cada dependencia debe registrar:
- Nombre y versión.
- Repositorio.
- Licencia.
- Commit o release.
- Función dentro de SCC.
- Riesgos.
- Alternativas.
- Decisión de adopción.

## Agentes

Los agentes no son autoridades independientes.
Deben operar con permisos limitados y contratos definidos.

## Errores

Los errores deben conservarse como errores.
No se permite convertir una ejecución fallida en PASS por normalización.

## Persistencia

Toda información necesaria para recuperar una operación
debe sobrevivir al reinicio del proceso.

## Git

No se permiten commits destructivos ni force-push sin aprobación.
Los cambios deben ser revisables y reproducibles.
