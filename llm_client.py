"""Modular LLM inference clients for OS Copilot."""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from typing import Protocol

import httpx

logger = logging.getLogger(__name__)

DEFAULT_OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"
DEFAULT_OPENROUTER_MODEL = "openai/gpt-4o-mini"
DEFAULT_TIMEOUT_SECONDS = 30.0


class LLMError(RuntimeError):
    """Raised when an inference provider fails or is misconfigured."""


class LLMClient(Protocol):
    """Minimal interface for chat-completion inference providers."""

    def complete(self, system_prompt: str, user_prompt: str) -> str:
        """Return the model's raw text response."""


@dataclass(frozen=True)
class OpenRouterConfig:
    """Configuration for the OpenRouter Chat Completions API."""

    api_key: str
    model: str = DEFAULT_OPENROUTER_MODEL
    base_url: str = DEFAULT_OPENROUTER_BASE_URL
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS
    app_name: str = "OS-Copilot"
    site_url: str | None = None

    @classmethod
    def from_env(cls) -> OpenRouterConfig:
        """Load and validate OpenRouter configuration from environment variables."""
        api_key = os.getenv("OPENROUTER_API_KEY", "").strip()
        if not api_key:
            raise LLMError(
                "OPENROUTER_API_KEY environment variable is required and not set."
            )

        model = os.getenv("OPENROUTER_MODEL", DEFAULT_OPENROUTER_MODEL).strip()
        if not model:
            raise LLMError("OPENROUTER_MODEL cannot be empty when specified.")

        base_url = os.getenv("OPENROUTER_BASE_URL", DEFAULT_OPENROUTER_BASE_URL).strip()
        if not base_url:
            base_url = DEFAULT_OPENROUTER_BASE_URL

        raw_timeout = os.getenv("OPENROUTER_TIMEOUT", str(DEFAULT_TIMEOUT_SECONDS)).strip()
        try:
            timeout_seconds = float(raw_timeout)
            if timeout_seconds <= 0:
                raise ValueError("timeout must be positive")
        except ValueError as exc:
            raise LLMError(
                f"Invalid OPENROUTER_TIMEOUT value '{raw_timeout}': must be a positive number."
            ) from exc

        site_url = os.getenv("OPENROUTER_SITE_URL", "").strip() or None
        app_name = os.getenv("OPENROUTER_APP_NAME", "OS-Copilot").strip() or "OS-Copilot"

        return cls(
            api_key=api_key,
            model=model,
            base_url=base_url.rstrip("/"),
            timeout_seconds=timeout_seconds,
            app_name=app_name,
            site_url=site_url,
        )


class OpenRouterClient:
    """HTTP client for OpenRouter's OpenAI-compatible chat completions endpoint."""

    def __init__(
        self,
        config: OpenRouterConfig,
        http_client: httpx.Client | None = None,
    ) -> None:
        self.config = config
        self._http_client = http_client

    def complete(self, system_prompt: str, user_prompt: str) -> str:
        """Send a single-turn chat completion request and return assistant content."""
        url = f"{self.config.base_url}/chat/completions"
        headers = {
            "Authorization": f"Bearer {self.config.api_key}",
            "Content-Type": "application/json",
            "X-Title": self.config.app_name,
        }
        if self.config.site_url:
            headers["HTTP-Referer"] = self.config.site_url

        payload = {
            "model": self.config.model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "temperature": 0,
        }

        logger.info("Sending inference request to OpenRouter model=%s", self.config.model)

        try:
            if self._http_client is not None:
                response = self._http_client.post(
                    url,
                    headers=headers,
                    json=payload,
                    timeout=self.config.timeout_seconds,
                )
            else:
                with httpx.Client(timeout=self.config.timeout_seconds) as client:
                    response = client.post(url, headers=headers, json=payload)
        except httpx.TimeoutException as exc:
            raise LLMError(
                f"OpenRouter request timed out after {self.config.timeout_seconds}s."
            ) from exc
        except httpx.RequestError as exc:
            raise LLMError(f"OpenRouter network request failed: {exc}") from exc

        if response.status_code >= 400:
            detail = _extract_error_message(response)
            raise LLMError(
                f"OpenRouter API returned HTTP {response.status_code}: {detail}"
            )

        try:
            body = response.json()
        except ValueError as exc:
            raise LLMError("OpenRouter returned invalid JSON in HTTP response.") from exc

        return _extract_completion_text(body)


def _extract_error_message(response: httpx.Response) -> str:
    try:
        data = response.json()
        if isinstance(data, dict):
            err = data.get("error")
            if isinstance(err, dict) and err.get("message"):
                return str(err["message"])
            if err:
                return str(err)
    except ValueError:
        pass
    text = response.text.strip()
    return text[:300] if text else "Unknown error"


def _extract_completion_text(body: object) -> str:
    if not isinstance(body, dict):
        raise LLMError("OpenRouter response body must be a JSON object.")

    choices = body.get("choices")
    if not isinstance(choices, list) or not choices:
        raise LLMError("OpenRouter response did not include any choices.")

    first_choice = choices[0]
    if not isinstance(first_choice, dict):
        raise LLMError("OpenRouter choice entry is malformed.")

    message = first_choice.get("message")
    if not isinstance(message, dict):
        raise LLMError("OpenRouter choice is missing a message object.")

    content = message.get("content")
    if not isinstance(content, str) or not content.strip():
        raise LLMError("OpenRouter returned empty message content.")

    return content
