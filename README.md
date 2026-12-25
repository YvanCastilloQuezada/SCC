# SCC — Software Creator Core

**Autonomous software engineering platform**

SCC dirige, planifica, gobierna, verifica y acepta procesos de ingeniería de software mediante agentes, modelos y herramientas externas bajo contratos controlados.

## Autoridad y arquitectura

SCC conserva la autoridad canónica sobre proyectos, objetivos, tareas, planes, permisos, memoria, decisiones, presupuestos y evidencias. CAYU 0.28.0 es el único motor operativo; ejecuta trabajo delegado y no es fuente de autoridad de SCC.

Consultar:
- [Arquitectura maestra](docs/SCC_MASTER_ARCHITECTURE.md)
- [Contrato Runtime Adapter](docs/SCC_RUNTIME_ADAPTER_CONTRACT.md)
- [Modelo lógico](docs/SCC_DOMAIN_DATA_MODEL.md)
- [Escenarios de aceptación](docs/SCC_ACCEPTANCE_SCENARIOS.md)
- [Contrato SCC-CAYU](docs/SCC_CAYU_ADAPTER_CONTRACT.md)
- [Runbook SCC-CAYU 0.28.0](docs/SCC_CAYU_INTEGRATION_RUNBOOK.md)

## Código principal

La base ejecutable vive en `src/scc_core`:
- `SQLiteStore`: persistencia canónica y auditoría.
- `SCCService`: coordinación de dominio y dispatch autorizado.
- `RuntimeAdapter`: puerto neutral conectado al cliente IPC nativo.
- `CayuIPCTransport`: único transporte admitido hacia CAYU 0.28.0.
- `NativeCayuSCCIntegration`: integración gobernada y verificación de evidencia.
- `OpportunityEvaluationPolicy`: política acotada y verificación obligatoria de autorización.
- `api.py`: API autenticada SCC; los clientes no operan directamente sobre CAYU.
- `copilot.py`, `copilot_memory.py`: Copilot y memoria persistente aislada por principal.
- `project_director.py`, `project_memory.py`: dirección y memoria institucional del proyecto.
- `model_gateway.py`, `model_registry.py`: selección y acceso gobernado a modelos.
- [Contrato de memoria y Copilot](docs/SCC_PROJECT_MEMORY_AND_COPILOT_CONTRACT.md).
- [API HTTP SCC](docs/SCC_HTTP_API.md).

## Binding único CAYU 0.28.0

La integración soportada es:

```text
SCC governance
  -> governed dispatch
  -> Unix IPC
  -> CAYU 0.28.0 task store / workers
  -> agents / tools / model providers
  -> CAYU ArtifactStore
  -> SCC evidence verification
  -> reconciliation
  -> human acceptance
```

SCC no contiene una copia vendorizada de CAYU, una fábrica embebida, un transporte HTTP alternativo ni una capa de compatibilidad con versiones anteriores. El código ejecutor, gateway y workers viven en el repositorio SCC-CAYU.

## Estado

Las pruebas unitarias y CI validan contratos de software; no demuestran por sí solas inferencia real, ejecución de workers ni operación GPU E2E. La habilitación productiva permanece bloqueada hasta completar la cualificación local descrita en el runbook.

## Desarrollo local

Requiere Python 3.11 o superior para el núcleo SCC:

```bash
python -m venv .venv
. .venv/bin/activate
PYTHONPATH=src python -m pytest -q
```

La licencia de distribución continúa pendiente de decisión formal.
