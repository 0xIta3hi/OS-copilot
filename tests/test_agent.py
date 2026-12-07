"""Tests for OpenRouter client integration, command parsing, and CLI behavior."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

import main
from llm_client import LLMError, OpenRouterClient, OpenRouterConfig
from plugin_registry import create_default_registry


class StubLLMClient:
    def __init__(self, reply: str) -> None:
        self.reply = reply
        self.calls: list[tuple[str, str]] = []

    def complete(self, system_prompt: str, user_prompt: str) -> str:
        self.calls.append((system_prompt, user_prompt))
        return self.reply


def test_parse_command_accepts_plain_and_fenced_json() -> None:
    plain = '{"tool": "file_search", "parameters": {"keyword": "Docker"}}'
    assert main.parse_command(plain) == {
        "tool": "file_search",
        "parameters": {"keyword": "Docker"},
    }

    fenced = '```json\n{"tool": "none", "parameters": {}}\n```'
    assert main.parse_command(fenced) == {"tool": "none", "parameters": {}}


@pytest.mark.parametrize(
    "bad_reply",
    [
        "",
        "not json at all",
        '["list", "not", "object"]',
        '{"parameters": {}}',
        '{"tool": "", "parameters": {}}',
        '{"tool": "file_search", "parameters": ["bad"]}',
    ],
)
def test_parse_command_rejects_malformed_responses(bad_reply: str) -> None:
    with pytest.raises(ValueError):
        main.parse_command(bad_reply)


def test_openrouter_config_requires_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    with pytest.raises(LLMError, match="OPENROUTER_API_KEY"):
        OpenRouterConfig.from_env()


def test_openrouter_config_validates_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    monkeypatch.setenv("OPENROUTER_TIMEOUT", "-5")
    with pytest.raises(LLMError, match="OPENROUTER_TIMEOUT"):
        OpenRouterConfig.from_env()


def test_openrouter_client_success_and_headers() -> None:
    captured: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["auth"] = request.headers.get("Authorization")
        captured["body"] = json.loads(request.content.decode("utf-8"))
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": '{"tool": "none", "parameters": {}}'
                        }
                    }
                ]
            },
        )

    transport = httpx.MockTransport(handler)
    with httpx.Client(transport=transport) as http_client:
        client = OpenRouterClient(
            OpenRouterConfig(api_key="secret-token", model="openai/gpt-4o-mini"),
            http_client=http_client,
        )
        reply = client.complete("sys", "hi")

    assert reply == '{"tool": "none", "parameters": {}}'
    assert captured["auth"] == "Bearer secret-token"
    assert captured["body"]["model"] == "openai/gpt-4o-mini"


def test_openrouter_client_handles_http_errors_and_timeouts() -> None:
    def error_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"error": {"message": "Invalid API key"}})

    with httpx.Client(transport=httpx.MockTransport(error_handler)) as http_client:
        client = OpenRouterClient(
            OpenRouterConfig(api_key="bad"), http_client=http_client
        )
        with pytest.raises(LLMError, match="HTTP 401: Invalid API key"):
            client.complete("sys", "hi")

    def timeout_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out", request=request)

    with httpx.Client(transport=httpx.MockTransport(timeout_handler)) as http_client:
        client = OpenRouterClient(
            OpenRouterConfig(api_key="ok", timeout_seconds=1.5),
            http_client=http_client,
        )
        with pytest.raises(LLMError, match="timed out"):
            client.complete("sys", "hi")


def test_process_command_executes_validated_plugin(tmp_path: Path) -> None:
    (tmp_path / "Dockerfile").write_text("FROM python:3.12-slim\n", encoding="utf-8")
    registry = create_default_registry(root=tmp_path)
    stub = StubLLMClient('{"tool": "file_search", "parameters": {"keyword": "Docker"}}')

    result = main.process_command(
        "Find the Dockerfile", registry=registry, llm_client=stub
    )
    assert result["tool"] == "file_search"
    assert len(result["result"]) == 1
    assert result["result"][0].endswith("Dockerfile")


def test_process_command_blocks_unknown_tool_and_invalid_params(tmp_path: Path) -> None:
    registry = create_default_registry(root=tmp_path)

    unknown_tool = StubLLMClient('{"tool": "shell_exec", "parameters": {"cmd": "id"}}')
    with pytest.raises(ValueError, match="Unknown tool"):
        main.process_command("run id", registry=registry, llm_client=unknown_tool)

    bad_params = StubLLMClient(
        '{"tool": "open_file", "parameters": {"filename": "a.txt", "evil": true}}'
    )
    with pytest.raises(ValueError, match="Unexpected parameter"):
        main.process_command("open a.txt", registry=registry, llm_client=bad_params)


def test_cli_exit_codes(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(tmp_path)  # avoid reading repo .env
    monkeypatch.delenv("OS_COPILOT_PROMPT", raising=False)
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)

    assert main.main([]) == 2
    assert main.main(["List files"]) == 1

    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    monkeypatch.setenv("FILESYSTEM_ROOT", str(tmp_path))
    monkeypatch.setattr(
        main,
        "OpenRouterClient",
        lambda config: StubLLMClient('{"tool": "none", "parameters": {}}'),
    )
    assert main.main(["Hello"]) == 0
    stdout = capsys.readouterr().out
    assert json.loads(stdout)["tool"] == "none"
