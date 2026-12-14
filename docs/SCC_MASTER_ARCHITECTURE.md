# SCC — Master Architecture

Estado: arquitectura objetivo para orientar implementación. No equivale a implementación ni certificación.

## 1. Propósito y autoridad

SCC es una plataforma independiente de ingeniería de software que comprende objetivos, dirige proyectos, planifica trabajo, crea y coordina agentes, ejecuta operaciones mediante proveedores sustituibles, verifica resultados y conserva memoria y evidencias persistentes.

SCC es la única autoridad sobre identidad de proyectos, objetivos, entregables, tareas, dependencias, estado oficial, decisiones aprobadas, permisos, aprobaciones, criterios de terminación, memoria canónica y evidencias. Un runtime, modelo o agente puede ejecutar y reportar; no puede redefinir el estado oficial de SCC.

## 2. Capas arquitectónicas

### SCC Copilot / Interfaces
Clientes conversacionales y operativos: ChatGPT, interfaz web, CLI, API y MCP. Presentan solicitudes y resultados. No poseen autoridad directa sobre runtimes ni almacenamiento interno.

### SCC Core
- SCC Director: interpreta objetivos, decide el siguiente paso permitido, supervisa y replanifica.
- Project Intelligence: inspecciona el estado y construye contexto fundamentado.
- Planning Engine: objetivos, entregables, tareas, dependencias, prioridades y criterios de aceptación.
- Agent Factory: define, instancia, configura, versiona y retira perfiles de agentes.
- Memory & Knowledge: memoria global, memoria de proyecto, decisiones, documentos y recuperación.
- Governance: identidad, autorización, aprobaciones, presupuestos y políticas.
- Model Gateway: selección de modelos y proveedores mediante contratos neutrales.
- Evidence Engine: eventos, recibos, hashes, pruebas y verificación independiente.

### SCC Runtime Adapter
Frontera anticorrupción entre el dominio SCC y el runtime. Traduce contratos, correlaciona operaciones, normaliza estados y errores, controla reintentos e idempotencia y recoge eventos. No traslada la autoridad de SCC al runtime.

### Execution Providers
Cayu es el runtime seleccionado para la primera integración controlada. Modelos, herramientas, Git, navegador y escritorio son proveedores o adaptadores adicionales, sustituibles.

### Persistent Data
Almacenamiento propiedad de SCC para proyectos, tareas, decisiones, permisos, eventos, memoria y evidencias. La persistencia del runtime es operacional y no sustituye el estado canónico de SCC.

## 3. Flujo de control

1. Un cliente entrega una solicitud a SCC.
2. SCC autentica al actor y resuelve el proyecto.
3. Project Intelligence recupera contexto y estado canónico.
4. SCC Director decide si debe preguntar, planificar, aprobar o ejecutar.
5. Planning Engine crea o actualiza un plan versionado.
6. Governance autoriza cada operación según actor, recurso, alcance y riesgo.
7. Agent Factory selecciona o instancia un perfil.
8. SCC Runtime Adapter solicita la ejecución al runtime.
9. El runtime ejecuta herramientas y reporta eventos/resultados.
10. SCC verifica precondiciones, efectos, pruebas y evidencias.
11. SCC actualiza el estado canónico mediante transacciones.
12. SCC comunica resultado y bloqueos al cliente.

El modelo no puede saltarse autorización ni marcar tareas como completadas por mera generación de texto.

## 4. SCC frente a Cayu

| Dominio | Autoridad SCC | Capacidad delegada al runtime |
|---|---|---|
| Proyecto | Identidad, estado y objetivos | Ninguna autoridad canónica |
| Plan | Plan aprobado y criterios | Ejecución de unidades delegadas |
| Agente | Perfil, propósito, límites y asignación | Ciclo de agente y herramientas |
| Tarea | Identidad, aceptación y estado oficial | Estado operativo |
| Permiso | Política y autorización SCC | Enforcement local adicional |
| Memoria | Memoria global y de proyecto | Contexto operacional propio |
| Evidencia | Recibo oficial y verificación | Eventos y artefactos |
| Recuperación | Decisión de reanudar/cancelar/replanificar | Mecanismos internos de recovery |

## 5. Memoria y persistencia

Memoria global: metodología, patrones verificados y conocimiento reutilizable. Memoria de proyecto: objetivos, restricciones, arquitectura, decisiones, tareas y problemas. Memoria episódica: interacciones y eventos con atribución. Memoria técnica: repositorios, módulos, símbolos, dependencias y hallazgos. Memoria experimental: pruebas y benchmarks. Memoria evidencial: recibos, hashes, logs y aprobaciones.

La base transaccional es la fuente de verdad. La búsqueda semántica es un índice derivado y reconstruible, nunca la autoridad. Las memorias generadas por modelos deben tener procedencia, estado de revisión y vínculo a la evidencia fuente.

## 6. Estados y terminación

SCC mantiene estados propios de proyecto, plan, tarea, aprobación y ejecución. Los estados del runtime se conservan como observaciones externas y se mapean explícitamente. Toda operación tiene identificador estable, clave de idempotencia, actor, proyecto, tarea, política aplicada, límites y correlación con la ejecución del runtime.

SUCCEEDED del runtime no equivale a DONE de SCC. Una tarea solo alcanza DONE cuando se satisfacen sus criterios de aceptación y existe evidencia suficiente. NOT_RUN, BLOCKED, UNKNOWN y FAILED nunca se interpretan como PASS.

## 7. Model Gateway y GPU

SCC no depende de Gemma, llama.cpp, Ollama, una GPU o un proveedor específico. El Gateway enruta según capacidad, contexto, disponibilidad, latencia, coste, política y recursos medidos. Las GPU se administran como dispositivos independientes. No se presupone suma de VRAM. Los perfiles se validan con mediciones reales. El sistema puede elegir CPU, proveedor remoto o diferir una tarea.

## 8. Seguridad

Mínimo privilegio; permisos por proyecto/recurso/operación; aprobación explícita para acciones destructivas, irreversibles o externas sensibles; separación entre planificación, autorización y ejecución; secretos fuera de prompts y logs; límites de filesystem, procesos, CPU, RAM, tiempo y red. Un contenedor estándar no se considera automáticamente sandbox de código hostil. Agentes y modelos no pueden concederse privilegios.

## 9. Persistencia inicial

SQLite puede servir para el primer despliegue local con transacciones, migraciones, backups y pruebas de recuperación. PostgreSQL se adopta cuando concurrencia, operación multiusuario o despliegue distribuido lo justifiquen. No se introducen servicios adicionales sin necesidad demostrada.

## 10. Portabilidad y fuera de alcance

Los contratos SCC no exponen tipos específicos de Cayu. La sustitución del runtime no debe perder proyectos, decisiones, permisos, tareas canónicas o evidencias.

Fuera del alcance inicial: entrenar modelos fundacionales; ejecución sin límites; microservicios/Kubernetes/Kafka/Redis sin necesidad; múltiples runtimes primarios; dashboard antes del ciclo funcional; memoria vectorial como base transaccional; conexión cliente→Cayu que omita SCC.

## 11. Criterio de éxito y estado

SCC debe recibir una meta, comprender un proyecto, recuperar memoria, producir un plan, autorizar y distribuir trabajo, ejecutar cambios, probarlos, recuperarse de interrupciones, rechazar acciones prohibidas y entregar un informe trazable. La prueba debe repetirse desde un proceso nuevo.

Este documento define arquitectura objetivo. No afirma que los módulos estén implementados. Cayu 0.27.0 cuenta con calificación local focalizada documentada; el adaptador SCC y la integración end-to-end siguen pendientes.
