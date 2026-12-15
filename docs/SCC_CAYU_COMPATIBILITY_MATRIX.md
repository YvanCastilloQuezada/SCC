# SCC–Cayu Compatibility Matrix

**Estado:** DOCUMENTO DE DISEÑO — PENDIENTE DE VALIDACIÓN CONTRACTUAL
**Ámbito:** Integración de Cayu como runtime de ejecución subordinado a SCC.
**Principio:** SCC dirige y gobierna; Cayu ejecuta capacidades delegadas.

---

## 1. Objetivo

Definir qué capacidades de Cayu pueden ser utilizadas por Software Creator
Core (SCC), qué responsabilidades deben permanecer en SCC y qué capacidades
requieren pruebas adicionales antes de autorizar su integración.

Esta matriz no declara que la integración esté implementada ni que las
capacidades hayan superado pruebas dentro de SCC.

## 2. Principios no negociables

1. SCC Project Director conserva la autoridad sobre el proyecto.
2. Cayu no puede aprobar sus propias órdenes ni modificar la gobernanza SCC.
3. Toda ejecución debe proceder de una orden autorizada por SCC.
4. La identidad de una operación debe mantenerse durante reintentos.
5. Los resultados de Cayu no equivalen automáticamente a entregables aceptados.
6. SCC debe verificar los resultados y conservar sus evidencias.
7. La integración no debe duplicar módulos existentes de SCC.
8. Una capacidad no verificada no se considera habilitada.
9. Los servicios y workers permanecen desactivados hasta superar sus gates.
10. La versión y el artefacto de Cayu deben estar fijados y ser reproducibles.

## 3. Matriz de capacidades

| Dominio Cayu | Capacidad identificada | Uso previsto en SCC | Autoridad que conserva SCC | Estado |
|---|---|---|---|---|
| Runtime | Ejecución de agentes y sesiones | Motor de ejecución delegado | Project Director | CANDIDATO |
| Sessions | Persistencia y recuperación | Continuidad de ejecuciones | SCC controla la autorización | CANDIDATO |
| Tasks | Creación y consulta de tareas | Despacho de órdenes aprobadas | Planificación SCC | CANDIDATO |
| Workers | Consumo de tareas | Ejecución controlada | SCC autoriza su activación | BLOQUEADO |
| Scheduling | Programación de tareas | Ejecución diferida autorizada | SCC define prioridades y fechas | CANDIDATO |
| Task graphs | Dependencias y secuencias | Ejecución de planes descompuestos | SCC aprueba el plan | CANDIDATO |
| Tools | Herramientas invocables | Capacidades técnicas delegadas | SCC define permisos | CANDIDATO |
| Approvals | Políticas de aprobación | Controles internos de ejecución | Aprobación de negocio SCC | COMPLEMENTARIO |
| Budgets | Límites de consumo | Límites técnicos de ejecución | Presupuesto del proyecto SCC | COMPLEMENTARIO |
| Providers | Proveedores de modelos | Inferencia y selección técnica | Model Gateway SCC | SELECTIVO |
| Agents | Agentes especializados | Ejecutores por tarea | SCC define roles y alcance | SELECTIVO |
| Collaboration | Coordinación multiagente | Colaboración técnica acotada | SCC conserva coordinación de proyecto | DIFERIDO |
| Memory | Recuperación de contexto | Contexto de ejecución | Memoria de proyecto SCC | SELECTIVO |
| Knowledge | Fuentes, documentos y chunks | Contexto documental | SCC conserva fuentes canónicas | SELECTIVO |
| Workspaces | Espacios de trabajo | Entornos de ejecución | SCC controla el proyecto | CANDIDATO |
| Runners | Local, Docker y otros | Aislamiento de ejecución | SCC define nivel de confianza | BLOQUEADO |
| Verification | Verificación técnica | Evidencias auxiliares | SCC determina aceptación | COMPLEMENTARIO |
| Evals | Evaluaciones y escenarios | Pruebas del runtime y agentes | SCC define criterios de calidad | CANDIDATO |
| Delivery | Entrega y cambios Git | Automatización técnica controlada | SCC autoriza integración y entrega | BLOQUEADO |
| Server | API y dashboard | Interfaz operativa de Cayu | SCC conserva su API y UI | DIFERIDO |
| CLI | Administración y diagnóstico | Operación técnica controlada | SCC define procedimientos | COMPLEMENTARIO |
| Cloud | Ejecución remota | Posible expansión futura | SCC controla autorización y datos | DIFERIDO |

Los estados son decisiones de arquitectura, no resultados de pruebas.

## 4. Capacidades que SCC no debe duplicar

Cayu puede aportar mecanismos de ejecución que SCC no necesita reimplementar:

- Persistencia de sesiones de agentes.
- Recuperación de ejecuciones.
- Cola y almacenamiento de tareas.
- Reclamación y procesamiento de tareas.
- Ejecución de workers.
- Eventos de ejecución.
- Adaptadores de proveedores.
- Invocación controlada de herramientas.
- Ejecución en workspaces.
- Adaptadores de runners.
- Coordinación técnica de agentes.
- Evaluaciones específicas del runtime.

La adopción de estas capacidades debe hacerse mediante interfaces públicas y contratos verificables.

## 5. Responsabilidades que permanecen en SCC

SCC conserva:

- Project Director.
- Identidad y expediente del proyecto.
- Ciclo de vida del producto de software.
- Objetivos, alcance y restricciones.
- Plan de negocio y viabilidad.
- Planificación y priorización.
- Arquitectura y decisiones del proyecto.
- Gobernanza.
- Aprobaciones de negocio.
- Presupuesto global.
- Criterios de aceptación.
- Gestión de riesgos.
- Gestión de cambios.
- Control de entregables.
- Verificación independiente.
- Aceptación y cierre de fases.
- Comercialización, operación y evolución del producto.

Cayu no sustituye estas responsabilidades.

## 6. Arquitectura objetivo

    PROPIETARIO
         |
         v
    SCC PROJECT DIRECTOR
         |
         v
    SCC PLANNING / GOVERNANCE
         |
         v
    SCC APPROVAL GATE
         |
         v
    SCC GOVERNED DISPATCH
         |
         v
    SCC-CAYU ADAPTER
         |
         v
    CAYU APP / TASK STORE
         |
         v
    CAYU RUNTIME / WORKERS
         |
         v
    AGENTS / TOOLS / PROVIDERS
         |
         v
    EXECUTION EVENTS / ARTIFACTS
         |
         v
    SCC VERIFICATION
         |
         v
    SCC ACCEPTANCE / RECONCILIATION

Cayu no debe tener una ruta alternativa que permita saltarse el despacho
gobernado de SCC.

## 7. Versionado y reproducibilidad

La distribución local previamente cualificada se identifica como:

- Versión: 0.27.0
- Revisión: 5f3fc996a87376cbdae3e32df09d515582d8a3ea
- Ruta de referencia:
  /home/arki/SCC-F0-QUALIFICATION/cayu-0.27.0-5f3fc996a87376cbdae3e32df09d515582d8a3ea

Esta identificación es una referencia de trabajo, no una verificación ejecutada
por este documento.

No actualizar la distribución ni sustituirla por la rama principal del
repositorio sin una decisión explícita y una nueva cualificación.

La cualificación de un artefacto debe registrar:

- Revisión Git exacta.
- Hash del artefacto instalado.
- Versión y dependencias.
- Configuración de ejecución.
- Fixtures de prueba.
- Resultados de aceptación.
- Identidad del entorno.
- Evidencias reproducibles.

## 8. Riesgos y controles

| Riesgo | Control requerido |
|---|---|
| Cayu ejecuta una orden no aprobada | Despacho exclusivo desde SCC |
| Reintentos duplican trabajo | operation_id e idempotencia |
| Resultado incierto tras desconexión | Estado UNKNOWN y reconciliación |
| Worker ejecuta tareas fuera de alcance | Claims y validación de contrato |
| Acceso excesivo por token | Credenciales aisladas y mínimo privilegio |
| Herramienta peligrosa | Allowlist y aprobación explícita |
| Agente modifica archivos no autorizados | Workspace restringido |
| Runner local sin aislamiento | No ejecutar código no confiable |
| Aceptación basada solo en respuesta del modelo | Verificación independiente |
| Diferencias entre versiones | Artefacto fijado y cualificado |
| Pérdida de evidencia | Registro persistente y trazabilidad |

## 9. Fases de integración

| Fase | Alcance | Gate |
|---|---|---|
| C1 | Congelar versión y artefacto | Identidad reproducible |
| C2 | Verificar APIs públicas | Contratos confirmados |
| C3 | Crear adaptador SCC-Cayu | Pruebas de interfaz |
| C4 | Integrar gobernanza y autorizaciones | Ningún bypass |
| C5 | Integrar tasks y recuperación | Pruebas de persistencia |
| C6 | Integrar providers y agentes | Contratos de inferencia |
| C7 | Integrar workspace y runners | Seguridad y aislamiento |
| C8 | Integrar memoria y knowledge | Fuentes y permisos |
| C9 | Integrar verificación y evals | Evidencia reproducible |
| C10 | Validación integral SCC | Gate de aceptación completo |

No se habilita una fase posterior por el mero hecho de terminar la anterior.
Cada gate requiere evidencia.

## 10. Condición de aceptación arquitectónica

La integración será aceptable cuando se demuestre que:

1. SCC controla todas las órdenes.
2. Cayu solo ejecuta tareas autorizadas.
3. La ejecución puede recuperarse sin duplicación indebida.
4. Los fallos ambiguos pueden reconciliarse.
5. Los permisos se aplican en cada frontera.
6. Los artefactos quedan asociados a una operación y proyecto.
7. SCC puede verificar independientemente los resultados.
8. La integración no duplica ni debilita la gobernanza SCC.

**Estado global: DESIGN_ONLY — NO HABILITADO PARA PRODUCCIÓN.**
