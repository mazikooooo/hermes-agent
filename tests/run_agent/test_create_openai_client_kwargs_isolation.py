"""Guardrail: _create_openai_client must not mutate its input kwargs.

#10933 injected an httpx.Client directly into the caller's ``client_kwargs``.
When the dict was ``self._client_kwargs``, the shared transport was torn down
after the first request_complete close and subsequent request-scoped clients
wrapped a closed transport, raising ``APIConnectionError('Connection error.')``
with cause ``RuntimeError: Cannot send a request, as the client has been closed``
on every retry. That PR has since been reverted, but the underlying issue
(#10324, connections hanging in CLOSE-WAIT) is still open, so another transport
tweak inside this function is likely. This test pins the contract that the
function must treat its input dict as read-only.
"""
from unittest.mock import MagicMock, patch

from run_agent import AIAgent
from agent import auxiliary_client
from agent.cursor_agent_client import CursorAgentClient


@patch("run_agent.OpenAI")
def test_create_openai_client_does_not_mutate_input_kwargs(mock_openai):
    mock_openai.return_value = MagicMock()
    agent = AIAgent(
        api_key="test-key",
        base_url="https://openrouter.ai/api/v1",
        model="test/model",
        quiet_mode=True,
        skip_context_files=True,
        skip_memory=True,
    )

    kwargs = {"api_key": "test-key", "base_url": "https://api.example.com/v1"}
    snapshot = dict(kwargs)

    agent._create_openai_client(kwargs, reason="test", shared=False)

    assert kwargs == snapshot, (
        f"_create_openai_client mutated input kwargs; expected {snapshot}, got {kwargs}"
    )


@patch("run_agent.OpenAI")
def test_create_openai_client_routes_cursor_provider_to_cursor_agent_client(mock_openai):
    agent = AIAgent(
        provider="cursor",
        api_key="cursor-agent-login",
        base_url="cursor://agent",
        model="composer-2.5",
        quiet_mode=True,
        skip_context_files=True,
        skip_memory=True,
    )

    assert isinstance(agent.client, CursorAgentClient)
    mock_openai.assert_not_called()

    client = agent._create_openai_client(
        {"api_key": "cursor-agent-login", "base_url": "cursor://agent"},
        reason="test",
        shared=False,
    )
    assert isinstance(client, CursorAgentClient)
    mock_openai.assert_not_called()


@patch("agent.auxiliary_client.OpenAI")
def test_auxiliary_resolve_provider_client_routes_cursor_to_cursor_agent_client(mock_openai):
    client, model = auxiliary_client.resolve_provider_client(
        "cursor",
        "composer-2.5",
        explicit_base_url="cursor://agent",
        explicit_api_key="cursor-agent-login",
    )

    assert isinstance(client, CursorAgentClient)
    assert model == "composer-2.5"
    mock_openai.assert_not_called()


@patch("agent.auxiliary_client.OpenAI")
def test_auxiliary_auto_uses_cursor_main_runtime_for_title_generation(mock_openai):
    client, model = auxiliary_client._resolve_auto(
        main_runtime={
            "provider": "cursor",
            "model": "composer-2.5",
            "base_url": "cursor://agent",
            "api_key": "cursor-agent-login",
            "api_mode": "chat_completions",
        }
    )

    assert isinstance(client, CursorAgentClient)
    assert model == "composer-2.5"
    mock_openai.assert_not_called()
