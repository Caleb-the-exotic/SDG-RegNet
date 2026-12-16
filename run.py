from __future__ import annotations

import threading
import webbrowser
import uvicorn
from sdfreg.config import load_config
from sdfreg.api.server import create_app


def main() -> None:
    cfg = load_config("config.yaml")
    host = str(cfg["server"]["host"])
    port = int(cfg["server"]["port"])
    app = create_app("config.yaml")
    threading.Timer(1.2, lambda: webbrowser.open(f"http://localhost:{port}")).start()
    uvicorn.run(app, host=host, port=port)


if __name__ == "__main__":
    main()
