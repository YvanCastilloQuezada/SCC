# SCC — Project Status

Fecha de actualización documental: 2026-12-14.

Repositorio: YvanCastilloQuezada/SCC
Rama principal: main
Rama de trabajo de esta propuesta: architecture/scc-master-architecture

## Estado general

BASE ARQUITECTÓNICA Y CALIFICACIÓN FOCALIZADA. No es una implementación funcional completa.

## Decisiones vigentes

- SCC es el producto independiente y autoridad canónica.
- Project Director Core se incorpora como SCC Director; no se crea un segundo producto.
- Cayu 0.27.0 está seleccionado para la primera integración controlada mediante SCC Runtime Adapter.
- LangGraph queda como referencia comparativa, no como runtime paralelo.
- Memoria, proyectos, tareas, permisos y evidencias son propiedad de SCC.
- SQLite es la dirección inicial de persistencia, sujeta a pruebas de recuperación.
- MCP/API propia es la frontera para clientes externos.

## Evidencia disponible

Existe una calificación local focalizada de Cayu 0.27.0 documentada en la rama de calificación correspondiente. Sus límites están descritos allí: no es perfil completo de release, no prueba proveedor live, no certifica sandbox de producción y no demuestra integración end-to-end de SCC.

## No declarado como terminado

- SCC Runtime Adapter.
- Backend operativo de SCC.
- Modelo físico/migraciones de datos.
- Memoria persistente implementada.
- SCC Director funcional.
- Agent Factory funcional.
- Model Gateway integrado.
- Sandbox certificado.
- Flujo end-to-end de creación y verificación de software.
- Dashboard.

## Próximo objetivo

Implementar y probar el primer vertical slice: crear proyecto y tarea en SCC, autorizar una ejecución, despacharla mediante Cayu Adapter, recibir eventos, reconciliar estado y registrar un recibo de evidencia sin perder autoridad canónica.
