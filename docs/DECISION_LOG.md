# SCC — Decision Log

Las decisiones vigentes se interpretan junto con SCC_MASTER_ARCHITECTURE.md y los contratos asociados. Los documentos de calificación delimitan qué está probado y qué sigue pendiente.

## ADR-001 — SCC como autoridad central
Estado: APROBADO.
SCC mantiene autoridad sobre proyectos, objetivos, tareas, estados, permisos, memoria, decisiones y evidencias.

## ADR-002 — Integraciones mediante adaptadores
Estado: APROBADO.
Proveedores externos se conectan mediante contratos y adaptadores sustituibles. El dominio SCC no expone tipos específicos de proveedores.

## ADR-003 — Cayu como runtime inicial
Estado: SELECCIONADO PARA INTEGRACIÓN CONTROLADA.
Cayu 0.27.0 es el runtime elegido para la primera integración SCC detrás de SCC Runtime Adapter. La calificación local focalizada permite avanzar al adaptador, pero no equivale a certificación de producción, validación completa de sandbox ni integración SCC terminada. LangGraph queda como referencia comparativa, no como runtime paralelo ni selección pendiente. La sustitución futura sigue siendo posible mediante el contrato.

## ADR-004 — Persistencia inicial
Estado: APROBADO COMO DIRECCIÓN.
SQLite para el primer despliegue local con transacciones, migraciones, backup y pruebas de recuperación. PostgreSQL se evaluará si concurrencia, operación multiusuario o distribución lo justifican. El índice semántico no será fuente de verdad.

## ADR-005 — MCP y API
Estado: APROBADO COMO DIRECCIÓN.
SCC expondrá sus capacidades mediante API propia y MCP. Los clientes no acceden directamente al runtime para operaciones gobernadas.

## ADR-006 — ARKI-BRIDGE
Estado: NO OBLIGATORIO.
Puede ser cliente/adaptador de compatibilidad si aporta una necesidad demostrable. SCC no depende de él.

## ADR-007 — Seguridad de ejecución
Estado: OBLIGATORIO.
Código no confiable requiere aislamiento real y límites verificables. Un contenedor estándar no se considera automáticamente sandbox seguro.

## ADR-008 — Licencia del proyecto
Estado: PENDIENTE.
No asumir licencia de distribución ni publicar licencia definitiva hasta decisión explícita.

## ADR-009 — Project Director como autoridad de SCC
Estado: APROBADO.
La visión de Project Director Core se incorpora a SCC Director y SCC Core. No se crea un segundo producto o base de autoridad. SCC es el producto independiente y reutilizable; su Director dirige proyectos mediante memoria, planificación, gobernanza, agentes y evidencias.

## ADR-010 — Memoria canónica
Estado: APROBADO COMO PRINCIPIO.
La persistencia transaccional de SCC es la fuente de verdad. La recuperación semántica es un índice derivado. Memoria global y memoria de proyecto tienen ámbitos y permisos separados; todo recuerdo debe conservar procedencia y estado de revisión.

## Registro de decisiones futuras
Toda decisión nueva indica contexto, opciones, decisión, justificación, consecuencias, evidencia y estado de aprobación.
