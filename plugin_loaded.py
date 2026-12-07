"""Loaded plugin registry factory and compatibility helper."""

from __future__ import annotations

from pathlib import Path

from plugin_registry import PluginRegistry, create_default_registry


def get_plugin_registry(root: str | Path | None = None) -> PluginRegistry:
    """Create a fresh plugin registry using configured environment settings."""
    return create_default_registry(root=root)
