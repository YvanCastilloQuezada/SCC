# SCC — Software Creator Core

**Autonomous software engineering platform**

SCC es una plataforma independiente para dirigir, planificar,
ejecutar, verificar y documentar procesos de ingeniería de software
mediante agentes especializados, modelos de IA y herramientas
externas integradas bajo contratos controlados.

## Objetivo

Construir un núcleo de ingeniería de software autónomo que pueda:

- Comprender objetivos y convertirlos en planes ejecutables.
- Crear y administrar agentes especializados.
- Seleccionar modelos según capacidad y recursos disponibles.
- Mantener memoria persistente por proyecto.
- Analizar, crear, modificar y probar código.
- Gestionar repositorios Git de forma controlada.
- Operar navegadores y escritorios mediante adaptadores.
- Registrar evidencias verificables de cada operación.
- Recuperarse de fallos sin perder el estado del trabajo.

## Principio de autoridad

SCC es la autoridad sobre proyectos, tareas, permisos, estados,
políticas, memoria y evidencias.

Los componentes externos son herramientas sustituibles.
Ningún runtime externo debe convertirse en la fuente de verdad
del sistema.

## Arquitectura

- SCC Director
- Execution Runtime
- Agent Factory
- Model Gateway
- Memory & Knowledge
- Planning Engine
- Code Factory
- Git Factory
- Browser Agent
- Desktop Agent
- Evidence Engine
- Security & Governance
- MCP/API Integration Layer

## Estado del proyecto

Fase inicial: F0 — Auditoría y selección tecnológica.

No se declara ningún componente integrado, validado o certificado
hasta disponer de evidencia reproducible.

## Roadmap

- F0: Auditoría y adopción tecnológica.
- F1: Runtime.
- F2: Comunicación MCP/API.
- F3: Memoria y planificación.
- F4: Code Factory y Git Factory.
- F5: Browser Agent.
- F6: Desktop Agent.
- F7: Evidencia y seguridad.
- F8: Director y Dashboard.

## Principios

1. CERO DEUDA.
2. No evidence = No done.
3. Una sola fuente de verdad.
4. Persistencia verificable.
5. Seguridad por defecto.
6. Componentes sustituibles.
7. Pruebas reproducibles.
8. Ningún PASS sin evidencia.

## Documentación

Consultar `docs/` para arquitectura, seguridad, ejecución,
adopción tecnológica, roadmap y criterios de aceptación.

## Licencia

Pendiente de decisión formal. No se debe asumir una licencia
de distribución hasta aprobarla explícitamente.
