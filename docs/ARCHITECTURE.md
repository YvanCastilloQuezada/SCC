# SCC — Architecture

## 1. Principio arquitectónico

SCC es el sistema de autoridad. Los runtimes, modelos y agentes
externos son proveedores de capacidades.

## 2. Componentes

### SCC Director
Interpreta objetivos, crea planes, delega, supervisa y replanifica.

### Execution Runtime
Administra sesiones, ejecución de agentes, herramientas,
persistencia y recuperación.

### Agent Factory
Define, configura, versiona y administra agentes especializados.

### Model Gateway
Abstrae modelos locales y remotos. Enruta solicitudes según
capacidad, latencia, coste y recursos disponibles.

### Memory & Knowledge
Administra memoria de sesión, proyecto, decisiones y conocimiento.

### Planning Engine
Mantiene proyectos, objetivos, tareas, dependencias y workflows.

### Code Factory
Inventaría, analiza, genera, modifica, refactoriza y repara código.

### Git Factory
Controla ramas, diffs, commits, revisiones y recuperación.

### Browser Agent
Automatización web mediante Playwright MCP u otro adaptador.

### Desktop Agent
Automatización de escritorio mediante adaptadores controlados.

### Evidence Engine
Registra eventos, resultados, hashes, verificaciones y recibos.

### Security & Governance
Gestiona identidad, autorización, aprobaciones, aislamiento y secretos.

### Integration Layer
Expone API y MCP, además de conectores externos.

## 3. Flujo lógico

Usuario
  -> SCC API/MCP
  -> SCC Director
  -> Planning Engine
  -> Agent Factory
  -> Execution Runtime
  -> Herramientas / Model Gateway
  -> Evidence Engine
  -> Memory & Knowledge

## 4. Fuente de verdad

SCC conserva la autoridad sobre:
- Identificadores de proyectos.
- Objetivos y tareas.
- Estados de ejecución.
- Permisos y aprobaciones.
- Memoria y decisiones.
- Evidencias y auditoría.

Un runtime externo no puede redefinir estos elementos.

## 5. Integraciones

Cada proveedor debe implementarse mediante un adaptador.
Los contratos deben evitar dependencias directas del núcleo
respecto de APIs particulares.

## 6. Persistencia

La persistencia inicial puede utilizar SQLite.
PostgreSQL se evaluará cuando exista una necesidad demostrable
de concurrencia, operación distribuida o escala.

## 7. Runtime

Cayu es candidato de evaluación, no una dependencia aprobada.
LangGraph es alternativa para comparar en F0.
No se integrarán ambos runtimes en paralelo sin justificación.

## 8. Seguridad

La ejecución de código no confiable requiere aislamiento real:
filesystem, procesos, CPU, RAM, tiempo, red y secretos.

## 9. Evolución

La arquitectura se implementará incrementalmente.
No se crearán módulos vacíos que aparenten capacidades existentes.
