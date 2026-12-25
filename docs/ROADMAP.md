# SCC — Roadmap

Fecha de reconciliación: 2026-12-24 (Perú).  
Este roadmap distingue implementación en ramas abiertas, validación CI por SHA y aceptación E2E. Los checks no se trasladan automáticamente entre commits.

## F0 — Arquitectura y calificación tecnológica

Estado: arquitectura y decisiones documentadas en PRs abiertos. No marcar como fusionado mientras los PRs sigan abiertos.

- [x] SCC como autoridad de gobierno y CAYU 0.28.0 como único motor operativo seleccionado.
- [x] LangGraph y runtimes alternativos fuera del camino operativo primario.
- [x] Contratos de identidad, Snapshot, autorización y dispatch definidos en ramas de integración.
- [ ] Consolidar PRs y reconciliar contra main tras revisión; no fusionar automáticamente.

## F1 — Runtime Adapter y primer vertical slice

Estado: base de SCC y adaptador IPC implementados en ramas; aceptación live de CAYU no demostrada.

- [x] Modelos de proyecto, tarea y operación.
- [x] Persistencia SQLite y eventos de auditoría.
- [x] Idempotencia por proyecto/clave y digest.
- [x] Máquina de estados restringida.
- [x] RuntimeAdapter neutral y contrato IPC CAYU 0.28.0.
- [x] API SCC inicial y control de acceso.
- [x] Copilot, memoria de proyecto y Snapshot v1 en ramas de integración.
- [ ] Validar admisión de tarea contra host CAYU 0.28.0.
- [ ] Probar worker nativo, recibo durable y readback SCC en E2E real.
- [ ] Validar replay ambiguo, retry exacto y replay conflictivo a través del límite de procesos.

## F2 — Project Director y gobierno de ejecución

Estado: núcleo de planificación y gobierno persistente implementado en ramas abiertas; seguimiento transversal completo aún no acreditado.

- [x] Objetivos y baseline de proyecto versionados.
- [x] Aprobación de baseline con referencia y actor.
- [x] Revisiones de plan, tareas, dependencias, orden topológico y ondas.
- [x] Inmutabilidad de revisiones publicadas.
- [x] Readiness: no despachar una tarea con dependencias incompletas.
- [x] Autorización persistente, expiración/revocación, dispatch intent, claims/leases y fencing en la rama de gobierno.
- [x] Reutilización de autorización preaprobada para el Snapshot/digest exactos; no crear una segunda autorización independiente en retry.
- [x] BudgetLedger: reserva, límites, liquidación y retención ante uso UNKNOWN.
- [x] Reconciliación y verificación de evidencia/artefacto antes de cerrar ejecución.
- [ ] Conectar eventos CAYU al Project Director para seguimiento continuo de actividad y avance.
- [ ] Registrar hitos, plazos, bloqueos y desviaciones con evidencia y correlación.
- [ ] Política de escalamiento/pausa/reasignación/replanificación, con decisiones de alcance y presupuesto reservadas a SCC.
- [ ] E2E completo en CAYU 0.28.0 y CI actualizado al HEAD final.

## F3 — Memoria y conocimiento

Estado: componentes de memoria de proyecto, fuentes, candidatos, procedencia, contradicciones y Copilot existen en ramas SCC; la aceptación operativa completa depende de pruebas de flujo integrado.

- [x] Memoria de proyecto y registro de fuentes.
- [x] Candidatos, aceptación y trazabilidad de procedencia.
- [x] Dossier/evaluación de contradicciones y evidencia.
- [ ] Validar continuidad y recuperación de contexto en ciclo de vida completo.
- [ ] Confirmar reconciliación de memoria con decisiones y snapshots aprobados.

## F4 — Agent Factory y equipo de especialistas

Estado: catálogo OPC y orquestación de comité presentes en SCC-CAYU PR #1; PR abierto y no fusionado.

- [x] Perfiles de dirección general, Chief of Staff, COO, CFO, Contabilidad y Administración declarados en catálogo.
- [x] Roles mínimos de comité y mecanismo de selección de especialistas documentados.
- [x] Comité ampliable por complejidad/riesgo; cinco roles base no son un máximo.
- [ ] Conectar perfiles administrativos con permisos y capacidades SCC concretas.
- [ ] Verificar invocación runtime y selección dinámica en CAYU.
- [ ] Mantener independencia de Red Team y moderación.

## F5 — Gateway de modelos y fábricas de ingeniería

- [x] Model Registry y Model Gateway en ramas SCC.
- [x] Descubrimiento/selección de modelos con trazabilidad.
- [ ] Verificar políticas, credenciales, cuotas y fallos en despliegue integrado.
- [ ] Acreditar ejecución real de OpenCode/ECC como workers bajo autoridad SCC y coordinación CAYU.

## F6 — Browser y Desktop Agents

- [ ] Validar proveedores web/desktop, aislamiento, permisos y evidencia.
- [ ] No conceder acceso al host por la sola existencia de un perfil de agente.

## F7 — QCID, evidencia, seguridad y recuperación

- [x] Evidencia de ejecución y verificador de artefactos en ramas.
- [x] Reconciliación de ejecuciones inciertas y control de presupuesto en ramas.
- [x] QCID como función transversal diferenciada de Project Director y Copilot en el diseño integrado.
- [ ] E2E real de recibo, readback, recuperación y reconciliación.
- [ ] CI actualizado y reproducible sobre el HEAD final.

## F8 — Copilot y cockpit

- [x] Copilot HTTP y memoria contextual en ramas SCC.
- [x] Contratos de Snapshot para contexto gobernado.
- [ ] Demostrar en un E2E que el Copilot consulta estado real, Project Director y QCID sin saltarse la autoridad SCC.
- [ ] Exponer dashboard con estado observado, no estado inferido.

## Regla de avance

- Catálogo ≠ runtime conectado.
- Código en PR ≠ código fusionado.
- Test escrito ≠ test ejecutado.
- CI PASS en SHA anterior ≠ CI PASS del HEAD actual.
- Despacho a CAYU ≠ worker ejecutado.
- Artefacto creado ≠ recibo verificado y leído de vuelta.
- Plan publicado ≠ autorización de ejecución.
- Project Director, Copilot y QCID son responsabilidades distintas; no crear implementaciones paralelas.
