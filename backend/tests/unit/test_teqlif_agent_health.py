"""Unit tests for teqlif-agent declarative watched_services health monitoring."""
from __future__ import annotations

import asyncio
import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
AGENT_DIR = REPO_ROOT / "deploy" / "scale" / "V2.1" / "teqlif-agent"
CONFIGS_DIR = AGENT_DIR / "configs"


def _load_agent_modules():
    """Load teqlif-agent config and health modules without polluting backend imports."""
    agent_str = str(AGENT_DIR)
    if agent_str not in sys.path:
        sys.path.insert(0, agent_str)

    cfg_spec = importlib.util.spec_from_file_location("teqlif_agent_config", AGENT_DIR / "config.py")
    cfg_mod = importlib.util.module_from_spec(cfg_spec)
    sys.modules["teqlif_agent_config"] = cfg_mod
    cfg_spec.loader.exec_module(cfg_mod)

    health_spec = importlib.util.spec_from_file_location(
        "teqlif_agent_health", AGENT_DIR / "modules" / "health.py"
    )
    health_mod = importlib.util.module_from_spec(health_spec)
    sys.modules["teqlif_agent_health"] = health_mod
    health_spec.loader.exec_module(health_mod)
    return cfg_mod, health_mod


@pytest.fixture(scope="module")
def agent_mods():
    return _load_agent_modules()


def test_all_node_configs_declare_valid_watched_services(agent_mods):
    cfg_mod, health_mod = agent_mods
    yaml_files = sorted(CONFIGS_DIR.glob("*.yaml"))
    assert len(yaml_files) == 9, f"Expected 9 node configs, found {len(yaml_files)}"

    known_services = set(health_mod._ALL_SERVICES)
    by_node = {}

    for yf in yaml_files:
        cfg = cfg_mod.load_config(str(yf))
        assert cfg.watched_services, f"{yf.name} must define non-empty watched_services"
        assert len(cfg.watched_services) == len(set(cfg.watched_services)), (
            f"{yf.name} has duplicate entries in watched_services"
        )
        unknown = set(cfg.watched_services) - known_services
        assert not unknown, f"{yf.name} references unknown services: {unknown}"
        by_node[cfg.node_id] = set(cfg.watched_services)

    # Regression guards
    assert "clickhouse-server" not in by_node["node2"]
    assert "clickhouse-server" in by_node["nodeData"]
    assert "teqlif-tracking" in by_node["nodeData"]
    assert "teqlif-worker" in by_node["nodeData"]


def test_is_unit_installed_and_unmasked_skips_dev_null_symlink(agent_mods, tmp_path):
    _, health_mod = agent_mods
    etc_dir = tmp_path / "etc_systemd"
    lib_dir = tmp_path / "lib_systemd"
    etc_dir.mkdir()
    lib_dir.mkdir()

    # Masked unit (symlink to /dev/null) -> must return False
    (etc_dir / "clickhouse-server.service").symlink_to("/dev/null")
    assert health_mod._is_unit_installed_and_unmasked("clickhouse-server", etc_dir, lib_dir) is False

    # Masked in /etc even if unit exists in /lib -> must still return False
    (lib_dir / "clickhouse-server.service").write_text("[Unit]\nDescription=CH\n")
    assert health_mod._is_unit_installed_and_unmasked("clickhouse-server", etc_dir, lib_dir) is False

    # Normal installed unit in /etc -> True
    (etc_dir / "teqlif-agent.service").write_text("[Unit]\nDescription=Agent\n")
    assert health_mod._is_unit_installed_and_unmasked("teqlif-agent", etc_dir, lib_dir) is True

    # Normal installed unit in /lib -> True
    (lib_dir / "haproxy.service").write_text("[Unit]\nDescription=HAProxy\n")
    assert health_mod._is_unit_installed_and_unmasked("haproxy", etc_dir, lib_dir) is True

    # Missing unit -> False
    assert health_mod._is_unit_installed_and_unmasked("nonexistent-svc", etc_dir, lib_dir) is False


def test_collect_services_declarative_mode_checks_only_declared(agent_mods):
    _, health_mod = agent_mods
    checked_svcs: list[str] = []

    async def fake_exec(*args, **kwargs):
        # args: ("systemctl", "is-active", "--quiet", svc)
        svc = args[3]
        checked_svcs.append(svc)
        rc = 0 if svc == "teqlif-agent" else 3
        return SimpleNamespace(wait=AsyncMock(return_value=rc), returncode=rc)

    with (
        patch.object(health_mod.asyncio, "create_subprocess_exec", side_effect=fake_exec),
        patch.object(health_mod, "_systemctl_error", new=AsyncMock(return_value="inactive (dead)")),
        patch.object(health_mod, "_backup_ages", new=AsyncMock(return_value={})),
    ):
        res = asyncio.run(health_mod._collect_services(["teqlif-agent", "teqlif-tracking", "teqlif-agent"]))

    assert checked_svcs == ["teqlif-agent", "teqlif-tracking"]
    assert res == {
        "teqlif-agent": {"healthy": True, "error": ""},
        "teqlif-tracking": {"healthy": False, "error": "inactive (dead)"},
    }


def test_collect_services_fallback_mode_uses_unmasked_filter(agent_mods):
    _, health_mod = agent_mods
    checked_svcs: list[str] = []

    async def fake_exec(*args, **kwargs):
        checked_svcs.append(args[3])
        return SimpleNamespace(wait=AsyncMock(return_value=0), returncode=0)

    def fake_unmasked(svc: str) -> bool:
        return svc in {"teqlif-agent", "haproxy"}

    with (
        patch.object(health_mod, "_is_unit_installed_and_unmasked", side_effect=fake_unmasked),
        patch.object(health_mod.asyncio, "create_subprocess_exec", side_effect=fake_exec),
        patch.object(health_mod, "_backup_ages", new=AsyncMock(return_value={})),
    ):
        res = asyncio.run(health_mod._collect_services([]))

    assert checked_svcs == ["teqlif-agent", "haproxy"]
    assert set(res.keys()) == {"teqlif-agent", "haproxy"}
