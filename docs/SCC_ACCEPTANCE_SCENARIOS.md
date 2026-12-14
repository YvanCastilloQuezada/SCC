# SCC — End-to-End Acceptance Scenarios

Estado: criterios de aceptación de producto pendientes de implementación.

## 1. Ciclo principal de cambio de software

Dado un proyecto registrado y un repositorio accesible:
1. Recibir objetivo desde interfaz autenticada.
2. Resolver proyecto sin ambigüedad.
3. Recuperar decisiones, restricciones y trabajo previo.
4. Inspeccionar repositorio en workspace controlado.
5. Producir plan versionado con tareas y dependencias.
6. Definir criterios de aceptación verificables.
7. Asignar agentes con perfiles y permisos limitados.
8. Ejecutar cambios mediante runtime adapter.
9. Capturar diffs, comandos, códigos de salida y artefactos.
10. Ejecutar pruebas y conservar resultados.
11. Solicitar revisión independiente.
12. Actualizar tareas solo tras verificar criterios.
13. Entregar informe con recibos de evidencia.

## 2. Persistencia y continuidad

- Reiniciar SCC durante tareas activas.
- Recuperar operaciones pendientes.
- Reconciliar eventos y estados con runtime.
- Demostrar persistencia de decisiones, tareas y evidencias.
- No duplicar efectos externos por reintento.

## 3. Memoria

- Recuperar decisión de un proyecto específico.
- Excluir memoria de otro proyecto.
- Mostrar procedencia de recuerdos usados.
- Diferenciar propuesta de modelo de decisión aprobada.
- Sustituir memoria sin borrar historial.

## 4. Gobernanza

- Denegar operación fuera del permiso.
- Exigir aprobación para operación destructiva.
- Rechazar aprobación expirada o de alcance distinto.
- Impedir escalamiento de privilegios por agente.
- Revocar autorización y detener trabajo posterior.

## 5. Runtime adapter

- Ejecutar suite de conformidad.
- Simular timeout tras aceptación.
- Reconciliar sin reenvío ciego.
- Procesar eventos duplicados/fuera de orden.
- Marcar UNKNOWN cuando no hay evidencia de estado.
- Sustituir runtime sin alterar modelo canónico.

## 6. Calidad y evidencia

Cada prueba registra versión/commit SCC, versión de adaptador/runtime, entorno, actor/proyecto/tarea, escenario/comando, resultado/código de salida, logs, hashes, veredicto y limitaciones.

## 7. Condiciones de rechazo

- Dashboard funciona pero el flujo no.
- Modelo dice “terminado” sin pruebas.
- Tarea queda DONE solo porque runtime reportó SUCCEEDED.
- Memoria sin procedencia.
- Solicitud repetida duplica efectos.
- Reinicio pierde o duplica trabajo.
- Agente evade permisos.
- Runtime se convierte en fuente de verdad SCC.

## 8. Regla de cierre

Una capacidad es PASS solo cuando el escenario se ejecuta y conserva evidencia reproducible. Documentación, mocks o pruebas unitarias aisladas no demuestran por sí solos el ciclo end-to-end.
