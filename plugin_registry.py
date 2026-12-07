"""Plugin discovery, tool metadata, parameter validation, and execution."""

from __future__ import annotations

import inspect
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from plugins.local_files import LocalFileSystem


@dataclass(frozen=True)
class Tool:
    """Registered tool descriptor and callable handler."""

    name: str
    description: str
    handler: Callable[..., Any]


class PluginRegistry:
    """Keep platform plugins isolated from the agent and authentication code."""

    def __init__(self) -> None:
        self._tools: dict[str, Tool] = {}

    def register(self, plugin: object, tools: dict[str, str]) -> None:
        """Register public callable methods from a plugin instance."""
        for name, description in tools.items():
            handler = getattr(plugin, name, None)
            if handler is None or not callable(handler):
                raise ValueError(
                    f"Plugin {type(plugin).__name__} has no callable method '{name}'"
                )
            self._tools[name] = Tool(name, description, handler)

    def describe(self) -> str:
        """Return a human- and LLM-readable summary of registered tools."""
        return "\n".join(
            f"- {tool.name}: {tool.description}" for tool in self._tools.values()
        )

    def validate_parameters(self, name: str, parameters: dict[str, Any] | None) -> dict[str, Any]:
        """Validate tool parameters against the registered handler signature."""
        if name not in self._tools:
            raise ValueError(f"Unknown tool: {name}")

        if parameters is None:
            params: dict[str, Any] = {}
        elif isinstance(parameters, dict):
            params = parameters
        else:
            raise ValueError("Tool parameters must be a JSON object.")

        handler = self._tools[name].handler
        sig = inspect.signature(handler)

        for key, value in params.items():
            if not isinstance(key, str):
                raise ValueError("Parameter names must be strings.")
            if key not in sig.parameters:
                raise ValueError(f"Unexpected parameter '{key}' for tool '{name}'.")
            if isinstance(value, (dict, list)) or value is None or isinstance(value, bool):
                raise ValueError(
                    f"Unsupported value type for parameter '{key}' in tool '{name}'."
                )

        try:
            bound = sig.bind(**params)
        except TypeError as exc:
            raise ValueError(f"Invalid parameters for tool '{name}': {exc}") from exc

        bound.apply_defaults()
        return dict(bound.arguments)

    def execute(self, name: str, parameters: dict[str, Any] | None = None) -> Any:
        """Validate and execute a registered tool by name."""
        validated = self.validate_parameters(name, parameters)
        return self._tools[name].handler(**validated)

    def has_tool(self, name: str) -> bool:
        """Return True if a tool is registered."""
        return name in self._tools


def create_default_registry(root: str | Path | None = None) -> PluginRegistry:
    """Create the default read-only plugin registry."""
    registry = PluginRegistry()
    registry.register(
        LocalFileSystem(root=root),
        {
            "file_search": (
                "Search file names below the configured filesystem root. "
                "Parameters: keyword (str), path (optional relative str, default '.')."
            ),
            "open_file": (
                "Read a UTF-8 text file below the configured filesystem root. "
                "Parameters: filename (str), path (optional relative str, default '.')."
            ),
            "file_system_manipulation": (
                "Inspect a path using the 'exists', 'list', or 'info' action. "
                "Parameters: action ('exists'|'list'|'info'), path (optional relative str, default '.')."
            ),
        },
    )
    return registry
