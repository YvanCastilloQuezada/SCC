# SCC — Product Vision

## 1. Propósito

SCC busca convertirse en un núcleo de ingeniería de software
capaz de dirigir equipos de agentes y herramientas para ejecutar
trabajos complejos de desarrollo con persistencia, control y evidencia.

## 2. Problema

Los sistemas basados en agentes suelen fragmentar el trabajo:
memoria, ejecución, tareas, permisos y resultados pueden quedar
distribuidos entre herramientas independientes.

Esto produce duplicación de estado, pérdida de contexto,
operaciones no reproducibles y dificultad para auditar resultados.

## 3. Propuesta

SCC centraliza la autoridad y coordina componentes externos
mediante contratos explícitos.

## 4. Usuarios y escenarios

- Arquitectos de software.
- Equipos de desarrollo.
- Operadores de plataformas locales de IA.
- Responsables de mantenimiento y recuperación de código.
- Organizaciones que requieren trazabilidad de ejecución.

## 5. Capacidades esenciales

- Dirección autónoma supervisada.
- Planificación y replanificación.
- Gestión de agentes.
- Enrutamiento de modelos.
- Memoria de largo plazo.
- Ingeniería de código.
- Operaciones Git.
- Automatización de navegador y escritorio.
- Evidencia y auditoría.
- Seguridad y permisos.

## 6. Límites

SCC no debe ejecutar código no confiable sin aislamiento.
No debe asumir que una respuesta del modelo equivale a una
operación completada.
No debe permitir que un agente se otorgue permisos a sí mismo.

## 7. Indicadores de éxito

- Recuperación de sesiones después de reinicios.
- Tareas reproducibles.
- Operaciones idempotentes.
- Cambios de código con diff verificable.
- Pruebas ejecutadas con resultados registrados.
- Ausencia de contaminación entre proyectos.
- Rechazo efectivo de operaciones no autorizadas.
