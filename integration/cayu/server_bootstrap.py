"""Cayu API and native IPC process bootstrap."""
from __future__ import annotations

import asyncio
import os
from pathlib import Path
import stat

import uvicorn

from cayu.server import ServerConfig, create_server
from integration.cayu.cayu_app_factory import build_cayu_app, server_auth
from integration.cayu.ipc_gateway import (
    remove_owned_socket,
    start_ipc_gateway,
)


async def _serve(app, task_store) -> None:
    socket_path = os.environ.get(
        "CAYU_IPC_SOCKET",
        "/home/arki/SCC/var/cayu/cayu.sock",
    )

    http_app = create_server(
        app,
        config=ServerConfig.protected(
            server_auth(),
            deployment_name=os.environ.get(
                "CAYU_SERVER_DEPLOYMENT_NAME",
                "scc-local",
            ),
        ),
    )

    config = uvicorn.Config(
        http_app,
        host=os.environ.get("CAYU_HOST", "127.0.0.1"),
        port=int(os.environ.get("CAYU_PORT", "8000")),
        log_level=os.environ.get("CAYU_LOG_LEVEL", "info"),
    )
    server = uvicorn.Server(config)

    ipc_server = await start_ipc_gateway(task_store, socket_path)
    print("CAYU_IPC_READY:", socket_path, flush=True)

    try:
        await server.serve()
    finally:
        ipc_server.close()
        await ipc_server.wait_closed()
        remove_owned_socket(socket_path)


def main() -> None:
    app, task_store = build_cayu_app()
    asyncio.run(_serve(app, task_store))


if __name__ == "__main__":
    main()
