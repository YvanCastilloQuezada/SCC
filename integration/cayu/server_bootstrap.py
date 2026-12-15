"""Cayu API process bootstrap. Importing this module does not start a server."""
from __future__ import annotations

import os

import uvicorn
from cayu.server import ServerConfig, create_server

from integration.cayu.cayu_app_factory import build_cayu_app, server_auth


def main() -> None:
    app, _task_store = build_cayu_app()
    server = create_server(
        app,
        config=ServerConfig.protected(
            server_auth(),
            deployment_name=os.environ.get("CAYU_SERVER_DEPLOYMENT_NAME", "scc-local"),
        ),
    )
    uvicorn.run(
        server,
        host=os.environ.get("CAYU_HOST", "127.0.0.1"),
        port=int(os.environ.get("CAYU_PORT", "8000")),
        log_level=os.environ.get("CAYU_LOG_LEVEL", "info"),
    )


if __name__ == "__main__":
    main()
