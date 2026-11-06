"""ZeroPrint FastAPI Server Package.

Provides zero-trace local ephemeral print server REST and WebSocket interfaces.
"""

from .app import app, create_app

__all__ = ["app", "create_app"]
