import asyncio

import pytest

from app.core.config import get_settings
from app.services.llm_service import create_llm_provider


def test_configured_llm_provider_smoke() -> None:
    settings = get_settings()
    if settings.llm_provider == "none":
        pytest.skip(
            "Set LLM_PROVIDER and its model configuration to run the real-model smoke test."
        )

    result = asyncio.run(
        create_llm_provider(settings).complete(
            [{"role": "user", "content": "Reply with a short greeting."}],
            max_tokens=64,
        )
    )

    assert result.content
    assert result.model
