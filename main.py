"""OS Copilot CLI entry point and JSON tool-calling orchestrator."""

from __future__ import annotations

import argparse
import json
import logging
import os
import re
import sys
from pathlib import Path
from typing import Any

from llm_client import LLMClient, LLMError, OpenRouterClient, OpenRouterConfig
from plugin_loaded import get_plugin_registry
from plugin_registry import PluginRegistry

logger = logging.getLogger("os_copilot")

SYSTEM_PROMPT = """You are an OS Copilot Automation Agent.
You do NOT respond with conversation, apologies, or explanations.
You ONLY respond with executable JSON.

Available tools:
{tools}

Return exactly this format:
{
    "tool": "<tool name>",
    "parameters": {
        "<parameter>": "<value>"
    }
}

If the user input is not a command (e.g., "Hi"), return:
{
    "tool": "none",
    "parameters": {}
}
"""

_FENCED_JSON_RE = re.compile(r"```(?:json)?\s*(.*?)\s*```", re.DOTALL | re.IGNORECASE)


def _load_dotenv_if_present(env_path: Path = Path(".env")) -> None:
    """Populate os.environ from a local .env file without overriding existing vars."""
    if not env_path.is_file():
        return
    try:
        for raw_line in env_path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip()
            value = value.strip().strip('"').strip("'")
            if key and key not in os.environ:
                os.environ[key] = value
    except OSError as exc:
        logger.warning("Could not read %s: %s", env_path, exc)


def configure_logging() -> None:
    """Configure application logging using LOG_LEVEL environment variable."""
    level_name = os.getenv("LOG_LEVEL", "INFO").strip().upper()
    level = getattr(logging, level_name, logging.INFO)
    logging.basicConfig(
        level=level,
        format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
        stream=sys.stderr,
        force=True,
    )


def parse_command(reply: str) -> dict[str, Any]:
    """Parse and structurally validate the JSON command returned by the model."""
    if not isinstance(reply, str) or not reply.strip():
        raise ValueError("LLM returned an empty response.")

    candidate = reply.strip()
    fence_match = _FENCED_JSON_RE.search(candidate)
    if fence_match:
        candidate = fence_match.group(1).strip()

    try:
        command = json.loads(candidate)
    except json.JSONDecodeError as exc:
        raise ValueError(f"LLM failed to generate valid JSON: {exc.msg}") from exc

    if not isinstance(command, dict):
        raise ValueError("LLM response must be a JSON object.")

    tool_name = command.get("tool")
    if not isinstance(tool_name, str) or not tool_name.strip():
        raise ValueError("LLM response must contain a non-empty string 'tool' field.")

    if "parameters" in command:
        parameters = command["parameters"]
        if not isinstance(parameters, dict):
            raise ValueError("Tool 'parameters' must be a JSON object.")
    else:
        parameters = {}

    return {"tool": tool_name.strip(), "parameters": parameters}


def process_command(
    user_input: str,
    registry: PluginRegistry | None = None,
    llm_client: LLMClient | None = None,
) -> Any:
    """Route a single natural-language request through the LLM and plugin registry."""
    if not isinstance(user_input, str) or not user_input.strip():
        raise ValueError("Prompt must be a non-empty string.")

    active_registry = registry or get_plugin_registry()
    client = llm_client or OpenRouterClient(OpenRouterConfig.from_env())

    logger.info("Processing user request")
    system_prompt = SYSTEM_PROMPT.replace("{tools}", active_registry.describe())
    reply = client.complete(system_prompt=system_prompt, user_prompt=user_input.strip())
    logger.debug("Raw LLM reply received (%d chars)", len(reply))

    command = parse_command(reply)
    tool_name = command["tool"]
    parameters = command["parameters"]

    if tool_name == "none":
        logger.info("Model classified input as non-command ('none').")
        return {"tool": "none", "result": None}

    if not active_registry.has_tool(tool_name):
        raise ValueError(f"Unknown tool selected by LLM: {tool_name}")

    logger.info("Executing registered tool '%s'", tool_name)
    result = active_registry.execute(tool_name, parameters)
    return {"tool": tool_name, "parameters": parameters, "result": result}


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="OS Copilot - read-only filesystem agent backed by OpenRouter"
    )
    parser.add_argument(
        "prompt",
        nargs="?",
        help="Natural-language command to execute (or set OS_COPILOT_PROMPT).",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    """CLI entry point returning POSIX exit codes."""
    _load_dotenv_if_present()
    configure_logging()

    parser = _build_arg_parser()
    args = parser.parse_args(argv)
    prompt = (args.prompt or os.getenv("OS_COPILOT_PROMPT", "")).strip()
    if not prompt:
        logger.error(
            "No prompt provided. Pass a prompt argument or set OS_COPILOT_PROMPT."
        )
        return 2

    try:
        output = process_command(prompt)
    except (LLMError, ValueError, FileNotFoundError, NotADirectoryError, TypeError) as exc:
        logger.error("Execution failed: %s", exc)
        return 1
    except Exception:
        logger.exception("Unexpected error during execution")
        return 1

    print(json.dumps(output, indent=2, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
