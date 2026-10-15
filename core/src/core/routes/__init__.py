"""Every router the app includes, in one list. One module per area, each with its own router."""

from core.routes import catalog, health

ROUTERS = [health.router, catalog.router]
