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
- `CayuHTTPTransport`: adaptador histórico para CAYU 0.27.0; no es el binding vigente para CAYU 0.28.0.
- `CayuIPCTransport`: cliente Unix IPC para CAYU 0.28.0; inspección y lectura de artefactos con identidad resuelta desde el registro persistente de SCC.
- `NativeCayuSCCIntegration`: constructor del runtime, dispatch gobernado y verificador de evidencia de oportunidad.
- `OpportunityEvaluationPolicy`: política de acción única, reserva explícita de tokens y verificación obligatoria de `authorization_ref`.
- `api.py`: API WSGI autenticada para proyectos, tareas y operaciones; los clientes hablan con SCC, nunca directamente con Cayu.
- `copilot.py`: capa conversacional conectada al Core y Project Director mediante herramientas SCC de solo lectura; consulta proyectos, tareas, objetivos, revisiones y dependencias; no ejecuta ni modifica estado.
- `model_gateway.py`: adaptador HTTP OpenAI-compatible para modelos locales/hosted; SCC conserva la ejecución de herramientas.
- `copilot_memory.py`: sesiones persistentes aisladas por principal, memoria conversacional acotada y mensajes append-only.
- [Fundación SCC Copilot](docs/SCC_COPILOT.md): contrato de modelo, gateway compatible, Project Intelligence, memoria persistente y límites de seguridad.
- [Contrato de memoria de proyectos y Copilot](docs/SCC_PROJECT_MEMORY_AND_COPILOT_CONTRACT.md): implementación, persistencia, procedencia, límites y contraste con CAYU.
- Consultas paginadas y acotadas: proyectos, tareas, operaciones, objetivos y revisiones de planes; recuperación de tareas ordenadas por dependencias.
- [Binding HTTP Cayu 0.27.0](docs/CAYU_0.27_HTTP_ADAPTER.md): referencia histórica; no usar para la integración 0.28.0.
- [Contrato SCC-CAYU](docs/SCC_CAYU_ADAPTER_CONTRACT.md): autoridad, IPC nativo, artefactos y verificación.
- [Runbook SCC-CAYU 0.28.0](docs/SCC_CAYU_INTEGRATION_RUNBOOK.md): despliegue y cualificación E2E.
- [Ejemplo dual-GPU de cinco agentes](examples/run_dual_gpu_opportunity.py): demo gobernada con aprobación humana explícita, inferencia en RTX 3060 y RTX A400, verificación de artefactos y conciliación de tokens.
- [API HTTP SCC](docs/SCC_HTTP_API.md): rutas, identidad de servicio y límites de seguridad.
- [Worker de reconciliación SCC](docs/SCC_OPPORTUNITY_RECONCILIATION_WORKER.md): sondeo durable de tareas CAYU, verificación de evidencia y liquidación gobernada.
- `DenyByDefaultAuthorizer`: impide dispatch hasta conectar gobernanza real.

## Estado

F1-F27 operativos con evidencia reproducible en `var/evidence/`.

- **F24**: Contrato nativo de ejecucion Cayu.
- **F26**: Evidencia y consumo verificable (F26B_v12_*: actual_tokens=357, SETTLED, SUCCEEDED).
- **F27**: Reconciliacion integral con recovery (F27_v3_*: actual_tokens=356, submit_calls=2).
- **F28**: Demostracion operativa consolidada (F28_OPERATIONAL_DEMO_*).

verify_f1.sh: 336 tests OK. pytest: 377 passed, 31 subtests passed.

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

### Estado de la migración CAYU 0.28.0

La evidencia F24-F27 corresponde al binding histórico CAYU 0.27.0. No
cualifica la nueva ruta IPC nativa 0.28.0.

La ruta 0.28.0 implementada en la rama de integración es:

dispatch gobernado SCC -> Unix IPC -> tarea CAYU -> worker -> ArtifactStore
-> inspect_task/read_artifact -> verificación independiente SCC
-> conciliación de tokens -> decisión humana pendiente.

La ruta nueva dispone de verificación de autorización conectada al
`ExecutionGovernanceStore`, preflight de ambos endpoints GPU y un ejemplo
reproducible de cinco agentes. Sigue **pendiente de cualificación E2E local**:
el CI no puede probar las GPU del host, la inferencia real, el uso medido ni la
recuperación del worker bajo carga.
