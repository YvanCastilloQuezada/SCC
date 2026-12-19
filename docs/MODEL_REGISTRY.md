# SCC Model Registry — Documentación Técnica

## Decisión arquitectónica

SCC es propietario del catálogo de modelos. CAYU es consumidor.

- SCC decide qué modelo usar según tarea, capacidades verificadas y evidencia medida.
- CAYU consulta al Registry por HTTP y ejecuta con el modelo seleccionado.
- Si el Registry no responde, CAYU hace fallback al modelo configurado por defecto.

## Componentes del Registry (src/scc_core/)

| Archivo | Responsabilidad |
|---|---|
| model_registry_models.py | Dataclasses: RegisteredModel, ModelCapability |
| model_registry_store.py | Persistencia SQLite en var/model_registry/scc_model_registry.db |
| model_registry_discovery.py | Descubrimiento HTTP de endpoints /v1/models |
| model_registry.py | API pública: register, get, list, resolve, mark_verified, seed_gemma_models |
| model_registry_selection.py | Selección automática: select_for_task, rank_for_task, SelectionConstraints |
| model_registry_api.py | API HTTP con FastAPI en 127.0.0.1:11802 |

## API HTTP del Registry (puerto 11802)

| Endpoint | Método | Descripción |
|---|---|---|
| /registry/health | GET | Health check |
| /registry/models | GET | Lista todos los modelos |
| /registry/models/{model_id} | GET | Detalle de un modelo |
| /registry/models | POST | Registrar un modelo |
| /registry/models/{model_id}/verify | POST | Marcar capacidad como verificada |
| /registry/select | POST | Seleccionar modelo por tarea |
| /registry/rank | POST | Ranking de candidatos por tarea |

## Arrancar la API

cd /home/arki/SCC/src
nohup /home/arki/SCC-CAYU-CODING-SCAFFOLD/scc-coding-probe/.venv-py314/bin/python -m uvicorn scc_core.model_registry_api:build_default_app --factory --host 127.0.0.1 --port 11802 > /tmp/scc-registry-api.log 2>&1 &

Verificar: curl http://127.0.0.1:11802/registry/health

## Cliente de CAYU (configuration/registry_client.py)

| Función | Descripción |
|---|---|
| registry_health() | Comprueba si la API está viva |
| list_models() | Lista todos los modelos |
| get_model(model_id) | Detalle de un modelo |
| resolve_model_for_task(task_type, ...) | Selecciona el mejor modelo para una tarea |
| rank_models_for_task(task_type, ...) | Ranking completo de candidatos |

## Integración en CAYU

- configuration/providers.py: resolved_agent_model(role) consulta al Registry con fallback a configured_agent_model(role).
- agents/agent.py: AgentSpec(model=resolved_agent_model("primary"))
- agents/reviewer.py: AgentSpec(model=resolved_agent_model("reviewer"))

## Modelos registrados

| Modelo | Provider | Context | Max Out | Capacidades verificadas |
|---|---|---|---|---|
| gemma-4-12B-coder | scc_local_coder (11800) | 98304 | 4096 | text_generation, long_context, coding, tool_calling |
| gemma-4-E2B-it | scc_local_reviewer (11801) | 98304 | 2048 | text_generation, review, reasoning_content, tool_calling |

## Evidencia registrada

- TPS sostenido: 12B = 23.17, E2B = 29.91 (256 tokens)
- Contexto largo: ambos procesaron 72473 prompt_tokens sin error
- Review: E2B detectó bug en add(a,b)=a-b con verdict=fail JSON
- Coding: 12B ejecutó ciclo agéntico completo (write_file + exec_command + recuperación de errores)
- Tool calling: ambos emiten tool_calls estructurados vía llama.cpp --jinja
