import os

import uvicorn

from ocean.api import app_factory
from ocean.config import Settings

if __name__ == "__main__":
    os.umask(0o077)
    app = app_factory(Settings.read())
    uvicorn.run(app, host="127.0.0.1", port=int(os.getenv("OCEAN_PORT", "8765")), access_log=False)
