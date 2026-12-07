"""Tests for PluginRegistry tool registration and parameter validation."""

from __future__ import annotations

import pytest

from plugin_registry import PluginRegistry, create_default_registry


class DummyPlugin:
    def greet(self, name: str, greeting: str = "Hello") -> str:
        return f"{greeting}, {name}!"

    not_callable = "value"


def test_register_and_execute_valid_tool() -> None:
    registry = PluginRegistry()
    registry.register(DummyPlugin(), {"greet": "Greet a user."})

    assert registry.has_tool("greet")
    assert not registry.has_tool("unknown")
    assert "- greet: Greet a user." in registry.describe()
    assert registry.execute("greet", {"name": "DevOps"}) == "Hello, DevOps!"


def test_register_rejects_missing_or_non_callable_method() -> None:
    registry = PluginRegistry()
    with pytest.raises(ValueError, match="no callable method"):
        registry.register(DummyPlugin(), {"missing": "Does not exist"})
    with pytest.raises(ValueError, match="no callable method"):
        registry.register(DummyPlugin(), {"not_callable": "Not callable"})


def test_execute_blocks_unknown_tool() -> None:
    registry = PluginRegistry()
    registry.register(DummyPlugin(), {"greet": "Greet a user."})

    with pytest.raises(ValueError, match="Unknown tool"):
        registry.execute("rm_rf", {"path": "/"})


@pytest.mark.parametrize(
    "params",
    [
        {},  # missing required 'name'
        {"name": "ok", "extra": "unexpected"},  # unexpected parameter
        {"name": ["list-not-allowed"]},  # unsupported container type
        {"name": {"nested": "dict"}},  # unsupported dict type
        {"name": True},  # unsupported bool
        {"name": None},  # unsupported None
        "not-a-dict",  # invalid parameters container
    ],
)
def test_validate_parameters_rejects_unsafe_arguments(params: object) -> None:
    registry = PluginRegistry()
    registry.register(DummyPlugin(), {"greet": "Greet a user."})

    with pytest.raises(ValueError):
        registry.execute("greet", params)  # type: ignore[arg-type]


def test_default_registry_registers_read_only_tools(tmp_path) -> None:
    registry = create_default_registry(root=tmp_path)
    assert registry.has_tool("file_search")
    assert registry.has_tool("open_file")
    assert registry.has_tool("file_system_manipulation")
    assert not registry.has_tool("delete_file")
