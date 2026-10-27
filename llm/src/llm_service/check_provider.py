"""One explicit live request with synthetic input; normal tests never call Groq."""

import sys
from typing import Literal

from pydantic import BaseModel, ConfigDict

from llm_service.provider import GroqClient, ProviderUnavailable
from llm_service.settings import GroqSettings


class ConnectionProbe(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    connected: Literal[True]


def main() -> int:
    try:
        settings = GroqSettings.from_env()
    except ValueError:
        print("Groq check failed: invalid provider configuration", file=sys.stderr)
        return 1
    try:
        with GroqClient(settings) as client:
            result = client.complete_json(
                [{"role": "user", "content": 'Return the JSON object {"connected": true}.'}],
                ConnectionProbe,
                name="connection_probe",
            )
    except ProviderUnavailable as error:
        status = f" (HTTP {error.status_code})" if error.status_code is not None else ""
        print(f"Groq check failed: {error.reason}{status}", file=sys.stderr)
        return 1
    print(f"Groq: authenticated; strict JSON validated; response model: {result.model}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
