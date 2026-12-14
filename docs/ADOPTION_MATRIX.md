# SCC — Technology Adoption Matrix

| Componente | Función | Decisión | Límite |
|---|---|---|---|
| Cayu 0.27.0 | Runtime de agentes | Seleccionado para primera integración controlada | No certificado para producción; requiere adapter y sandbox validado |
| LangGraph | Referencia de runtime | No incorporar como runtime paralelo | Comparación histórica/documental |
| MCP | Integración de herramientas/clientes | Adoptar | SCC controla autorización |
| FastAPI | API SCC | Dirección adoptada | Implementación y hardening pendientes |
| Playwright MCP | Automatización web | Adoptar como proveedor especializado, validar integración | No es autoridad de proyecto |
| computer-use-linux | Automatización desktop | Candidato para fase desktop | Aislamiento y permisos obligatorios |
| SQLite | Persistencia inicial | Dirección adoptada | Backup, concurrencia y recuperación por probar |
| PostgreSQL | Persistencia escalable | Diferido | Solo con necesidad demostrable |
| pytest | Pruebas | Adoptar | Evidencia por escenario |
| Docker/Linux isolation | Sandbox | Evaluación obligatoria | Docker estándar no equivale a frontera hostil |
| Temporal | Workflows durables | Diferido | Evitar duplicar runtime |
| agent-bus | Mensajería entre agentes | No incorporar inicialmente | Riesgo de duplicar estado/coordinación |
| Agent Mind Bridge | Memoria/coordinación | No incorporar como núcleo | Evitar segunda autoridad |
| ARKI-BRIDGE | Compatibilidad externa | Opcional | No es dependencia de SCC |

## Decisión de runtime

Cayu 0.27.0 se selecciona para la primera integración controlada detrás de SCC Runtime Adapter. La calificación local focalizada permite avanzar con el adaptador, pero no prueba perfil completo de release, proveedor live, sandbox de producción ni integración end-to-end.

LangGraph permanece como referencia comparativa. No se integran dos runtimes primarios en paralelo.

## Reglas de adopción

Toda adopción debe registrar licencia, revisión/commit, dependencias, API real, persistencia, recuperación, seguridad, pruebas, limitaciones y evidencia. No se considera validada una capacidad por popularidad o documentación.

## Estado

Esta matriz registra decisiones y límites. No afirma que los componentes estén instalados o integrados en SCC.
