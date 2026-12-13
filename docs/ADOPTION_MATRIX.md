# SCC — Technology Adoption Matrix

| Componente | Función | Estado |
|---|---|---|
| Cayu | Runtime de agentes | Candidato F0 |
| LangGraph | Runtime alternativo | Comparación F0 |
| MCP | Integración de herramientas | Adoptar como estándar |
| FastAPI | API de SCC | Adoptar |
| Playwright MCP | Automatización web | Adoptar, validar |
| computer-use-linux | Automatización desktop | Candidato, validar |
| SQLite | Persistencia inicial | Adoptar |
| PostgreSQL | Persistencia escalable | Diferido |
| pytest | Pruebas | Adoptar |
| Docker/Linux isolation | Sandbox | Evaluación obligatoria |
| Temporal | Workflows durables | Diferido |
| agent-bus | Mensajería entre agentes | No incorporar inicialmente |
| Agent Mind Bridge | Memoria/coordinación | No incorporar inicialmente |
| ARKI-BRIDGE | Compatibilidad externa | Opcional |

## Reglas de adopción

No se considera aprobada una tecnología por su popularidad
o por disponer de documentación.

F0 debe verificar:
- Licencia.
- Actividad y mantenimiento.
- Arquitectura interna.
- Dependencias.
- API real.
- Persistencia.
- Recuperación.
- Seguridad.
- Pruebas.
- Integración local.

## Decisión de runtime

Comparar Cayu y LangGraph con una misma batería de pruebas.
Elegir uno. No mantener dos runtimes primarios sin una razón
técnica y económica demostrable.

## Nota

Esta matriz expresa decisiones iniciales y candidatos.
No constituye evidencia de instalación o integración.
