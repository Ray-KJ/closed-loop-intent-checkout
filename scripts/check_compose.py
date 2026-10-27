"""Validate rendered Compose on stdin without printing its secrets. No Docker socket needed."""

import json
import sys


def check(config: dict, native: bool = False) -> None:
    services = config["services"]
    db = services["db"]
    core = services["core"]
    llm = services["llm"]
    password = db["environment"].get("POSTGRES_PASSWORD")
    assert password and password != "dev", "Database password must be set and non-default"
    assert password in core["environment"]["DATABASE_URL"], "Core and DB credentials differ"
    assert "@db:5432/" in core["environment"]["DATABASE_URL"], "Core needs the internal DB"
    assert "database" not in llm["networks"], "LLM must not join the database network"
    assert "database_access" not in llm["networks"], "LLM must not join native DB access"
    for service in (llm, services["frontend"]):
        assert not any(
            key.startswith(("POSTGRES_", "CORE_DB_")) or key == "DATABASE_URL"
            for key in service.get("environment", {})
        ), "DB credentials must only go to db/Core"
    assert config["networks"]["database"]["internal"], "Database network must be internal"
    for name in ("db", "core", "frontend"):
        assert not any(
            key.startswith("GROQ_") for key in services[name].get("environment", {})
        ), "Groq configuration must only go to LLM"
    assert not any(
        volume.get("source", "").endswith(("/.env", "/core")) for volume in llm.get("volumes", [])
    ), "LLM must not mount Core source or root credentials"
    for name in ("db", "core", "llm"):
        ports = services[name].get("ports", [])
        if native:
            assert len(ports) == 1, "Native mode must expose each selected backend once"
            assert ports[0]["host_ip"] == "127.0.0.1", "Native ports must stay on localhost"
        else:
            assert not ports, "Default mode must not publish backend ports"
    if native:
        assert "database_access" in db["networks"], "Native DB needs a localhost bridge"
    else:
        assert set(db["networks"]) == {"database"}, "Default DB must have no egress bridge"
    print(
        "Compose: credentials and native opt-in verified"
        if native
        else "Compose: default isolation verified"
    )


if __name__ == "__main__":
    check(json.load(sys.stdin), "--native" in sys.argv)
