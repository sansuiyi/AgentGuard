"""Tests for Git worktree + Docker isolation."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from agentguard.config.schemas import IsolationConfig
from agentguard.core.enums import Version
from agentguard.runtime.isolation import DockerSandbox, GitWorktreeManager


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(
        ["git", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
    )


def test_worktree_manager_materializes_and_cleans_up(tmp_path: Path) -> None:
    if shutil.which("git") is None:
        pytest.skip("git is not installed")

    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init")
    _git(repo, "config", "user.email", "agentguard@example.com")
    _git(repo, "config", "user.name", "AgentGuard")
    (repo / "agent.py").write_text("VERSION = 'candidate'\n", encoding="utf-8")
    _git(repo, "add", "agent.py")
    _git(repo, "commit", "-m", "init")

    manager = GitWorktreeManager(repo, tmp_path / "worktrees")
    with manager.materialize("HEAD", "HEAD") as (base_path, candidate_path):
        assert (base_path / "agent.py").exists()
        assert (candidate_path / "agent.py").exists()
        assert base_path != candidate_path

    assert not base_path.exists()
    assert not candidate_path.exists()


def test_docker_command_is_network_disabled_and_version_scoped(tmp_path: Path) -> None:
    sandbox = DockerSandbox(
        IsolationConfig(
            enabled=True,
            repository=str(tmp_path),
            image="agentguard-runner:test",
            network="none",
        )
    )
    command = sandbox.command(
        worktree=tmp_path / "worktree",
        case_dir=tmp_path / "case",
        output_dir=tmp_path / "out",
        version=Version.CANDIDATE,
        run_id="run-1",
        faults={"FI-MEM-001"},
    )

    assert command[:4] == [sandbox._config.docker_bin, "run", "--rm", "--network"]
    assert "none" in command
    assert "AGENTGUARD_VERSION=candidate" in command
    assert "AGENTGUARD_FAULTS=FI-MEM-001" in command
    assert command[-3:] == ["python", "-m", "agentguard.runtime.sandbox_entry"]
    assert "agentguard-runner:test" in command
