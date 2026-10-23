"""Every router the app includes, in one list. One module per area, each with its own router."""

from core.routes import catalog, demo, health, intents, orders, passkeys, wallet

ROUTERS = [
    health.router,
    catalog.router,
    passkeys.router,
    intents.router,
    demo.router,
    wallet.router,
    orders.router,
]
