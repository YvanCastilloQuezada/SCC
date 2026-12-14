# SCC — Software Creator Core

**Autonomous software engineering platform**

SCC es una plataforma independiente para dirigir, planificar, ejecutar,
verificar y documentar procesos de ingeniería de software mediante agentes,
modelos y herramientas externas bajo contratos controlados.

## Autoridad

SCC es la autoridad canónica sobre proyectos, objetivos, tareas, planes,
permisos, memoria, decisiones y evidencias. Los runtimes externos ejecutan
trabajo delegado; no son la fuente de verdad de SCC.

## Arquitectura

Consultar:
- [Arquitectura maestra](docs/SCC_MASTER_ARCHITECTURE.md)
- [Contrato Runtime Adapter](docs/SCC_RUNTIME_ADAPTER_CONTRACT.md)
- [Modelo lógico](docs/SCC_DOMAIN_DATA_MODEL.md)
- [Escenarios de aceptación](docs/SCC_ACCEPTANCE_SCENARIOS.md)

## Código inicial

La primera base ejecutable vive en `src/scc_core`:
- `SQLiteStore`: persistencia canónica local y auditoría.
- `SCCService`: coordinación de dominio y dispatch autorizado.
- `RuntimeAdapter`: puerto neutral para proveedores de ejecución.
- `CayuRuntimeAdapter`: traducción de estados Cayu → SCC.
- `CayuHTTPTransport`: integración con `GET /api/task-types`, `POST /api/tasks` y `GET /api/tasks/{id}` del contrato Cayu 0.27.0.
- `api.py`: API WSGI autenticada para proyectos, tareas y operaciones; los clientes hablan con SCC, nunca directamente con Cayu.
- `copilot.py`: capa conversacional conectada al Core y Project Director mediante herramientas SCC de solo lectura; consulta proyectos, tareas, objetivos, revisiones y dependencias; no ejecuta ni modifica estado.
- `model_gateway.py`: adaptador HTTP OpenAI-compatible para modelos locales/hosted; SCC conserva la ejecución de herramientas.
- `copilot_memory.py`: sesiones persistentes aisladas por principal, memoria conversacional acotada y mensajes append-only.
- [Fundación SCC Copilot](docs/SCC_COPILOT.md): contrato de modelo, gateway compatible, Project Intelligence, memoria persistente y límites de seguridad.
- Consultas paginadas y acotadas: proyectos, tareas, operaciones, objetivos y revisiones de planes; recuperación de tareas ordenadas por dependencias.
- [Binding HTTP Cayu 0.27.0](docs/CAYU_0.27_HTTP_ADAPTER.md): tipos declarados, autenticación y límites.
- [API HTTP SCC](docs/SCC_HTTP_API.md): rutas, identidad de servicio y límites de seguridad.
- `DenyByDefaultAuthorizer`: impide dispatch hasta conectar gobernanza real.

## Estado

F1 — fundación de dominio y persistencia en implementación inicial.
El transporte concreto de Cayu 0.27.0, la reconciliación de eventos,
la aprobación real, la sandbox y el flujo end-to-end siguen pendientes.
No declarar producción ni PASS sin pruebas reproducibles.

## Desarrollo local

Requiere Python 3.11 o superior. El núcleo usa biblioteca estándar.

```bash
python -m venv .venv
. .venv/bin/activate
bash scripts/verify_f1.sh

# Or run only the unit suite:
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

La licencia de distribución continúa pendiente de decisión formal.
