# SCC–CAYU 0.28.0 — Setup y operación

La única integración admitida es el gateway Unix IPC nativo descrito en [el runbook SCC–CAYU](SCC_CAYU_INTEGRATION_RUNBOOK.md). El código del runtime CAYU, su servidor y sus workers pertenecen al repositorio `SCC-CAYU`; SCC no mantiene una copia vendorizada ni una fábrica embebida.

## Reglas operativas

- Ejecutar el gateway y el worker desde el checkout canónico de `SCC-CAYU`.
- Compartir la misma base de datos CAYU entre gateway y worker.
- Ejecutar SCC y CAYU bajo el mismo usuario de servicio, con socket Unix `0600`.
- Configurar `CAYU_IPC_SOCKET` con la misma ruta en ambos procesos.
- Mantener `execution_enabled=False` y política `DenyByDefaultExecutionPolicy` hasta completar la autorización real.
- No habilitar dispatch por el solo hecho de que las pruebas unitarias pasen.

## Verificación

```bash
PYTHONPATH=src python -m pytest -q
```

La cualificación E2E debe comprobar gateway, worker, persistencia, recuperación, inferencia real, evidencias, digests y conciliación de tokens en el host. El CI no sustituye esa prueba.
