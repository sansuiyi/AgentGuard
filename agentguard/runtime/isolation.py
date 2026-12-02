"""Git worktree + Docker isolation for Base/Candidate regression runs.

A real companion-agent repository cannot run two versions in one process without
risking shared imports, files, caches and memory. This module materializes each
version as an independent ``git worktree`` and executes it in a separate,
network-disabled Docker container. The host only receives the JSON traces.

The offline demo does not need isolation, so ``IsolationConfig.enabled`` is
false by default. When enabled, failures are explicit: missing git refs, a
missing Docker binary or a missing trace raise ``RuntimeExecutionError`` instead
of silently falling back to an in-process run.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterator, Optional

from agentguard.config.schemas import IsolationConfig
from agentguard.core.enums import Version
from agentguard.core.errors import RuntimeExecutionError
from agentguard.core.models import AgentTrace, TestCase


class GitWorktreeManager:
    """Creates and removes per-version worktrees from a base repository."""

    def __init__(
        self,
        repository: str | Path,
        worktree_root: str | Path,
        git_bin: str = "git",
    ) -> None:
        self._repository = Path(repository).resolve()
        self._root = Path(worktree_root)
        self._git = git_bin

    def _git_run(self, *args: str) -> subprocess.CompletedProcess[str]:
        command = [self._git, "-C", str(self._repository), *args]
        try:
            return subprocess.run(
                command, capture_output=True, text=True, check=True, timeout=120
            )
        except FileNotFoundError as exc:
            raise RuntimeExecutionError(
                "git is not available for worktree isolation", context={"command": command}
            ) from exc
        except subprocess.CalledProcessError as exc:
            raise RuntimeExecutionError(
                "git worktree command failed",
                context={
                    "command": command,
                    "returncode": exc.returncode,
                    "stderr": (exc.stderr or "")[-2000:],
                },
            ) from exc

    def create(self, ref: str, name: str) -> Path:
        self._root.mkdir(parents=True, exist_ok=True)
        path = (self._root / name).resolve()
        self.remove(path)
        self._git_run("worktree", "add", "--detach", str(path), ref)
        return path

    def remove(self, path: Path) -> None:
        subprocess.run(
            [self._git, "-C", str(self._repository), "worktree", "remove", "--force", str(path)],
            capture_output=True,
            text=True,
        )
        shutil.rmtree(path, ignore_errors=True)

    @contextmanager
    def materialize(self, base_ref: str, head_ref: str) -> Iterator[tuple[Path, Path]]:
        base_path = self.create(base_ref, "base")
        candidate_path = self.create(head_ref, "candidate")
        try:
            yield base_path, candidate_path
        finally:
            self.remove(candidate_path)
            self.remove(base_path)


@dataclass
class IsolatedRun:
    """Trace collection returned by :class:`IsolatedSuiteRunner`."""

    base_traces: list[AgentTrace] = field(default_factory=list)
    candidate_traces: list[AgentTrace] = field(default_factory=list)
    base_ref: str = ""
    head_ref: str = ""

    def as_dict(self) -> dict[str, list[AgentTrace]]:
        return {
            Version.BASE.value: self.base_traces,
            Version.CANDIDATE.value: self.candidate_traces,
        }


class DockerSandbox:
    """Runs one case inside a network-disabled container."""

    def __init__(self, config: IsolationConfig) -> None:
        if not config.image:
            raise RuntimeExecutionError(
                "isolation.image is required when Docker isolation is enabled"
            )
        self._config = config

    def command(
        self,
        worktree: Path,
        case_dir: Path,
        output_dir: Path,
        version: Version,
        run_id: str,
        faults: set[str],
    ) -> list[str]:
        return [
            self._config.docker_bin,
            "run",
            "--rm",
            "--network",
            self._config.network,
            "-v",
            f"{worktree}:/app:ro",
            "-v",
            f"{case_dir}:/case:ro",
            "-v",
            f"{output_dir}:/out",
            "-w",
            "/app",
            "-e",
            "AGENTGUARD_CASE_FILE=/case/case.json",
            "-e",
            "AGENTGUARD_TRACE_FILE=/out/trace.json",
            "-e",
            f"AGENTGUARD_ADAPTER={self._config.adapter}",
            "-e",
            f"AGENTGUARD_VERSION={version.value}",
            "-e",
            f"AGENTGUARD_RUN_ID={run_id}",
            "-e",
            f"AGENTGUARD_FAULTS={','.join(sorted(faults))}",
            self._config.image,
            "python",
            "-m",
            "agentguard.runtime.sandbox_entry",
        ]

    def run_case(
        self,
        worktree: Path,
        case: TestCase,
        version: Version,
        run_id: str,
        faults: Optional[set[str]] = None,
    ) -> AgentTrace:
        with tempfile.TemporaryDirectory(prefix="agentguard-case-") as tmp:
            tmp_path = Path(tmp)
            case_dir = tmp_path / "case"
            output_dir = tmp_path / "out"
            case_dir.mkdir()
            output_dir.mkdir()
            (case_dir / "case.json").write_text(
                json.dumps(case.model_dump(mode="json"), ensure_ascii=False),
                encoding="utf-8",
            )
            command = self.command(
                worktree, case_dir, output_dir, version, run_id, faults or set()
            )
            try:
                completed = subprocess.run(
                    command,
                    capture_output=True,
                    text=True,
                    timeout=self._config.timeout_seconds,
                )
            except FileNotFoundError as exc:
                raise RuntimeExecutionError(
                    f"Docker binary {self._config.docker_bin!r} is not available",
                    context={"case_id": case.case_id, "version": version.value},
                ) from exc
            except subprocess.TimeoutExpired as exc:
                raise RuntimeExecutionError(
                    "isolated case execution timed out",
                    context={
                        "case_id": case.case_id,
                        "version": version.value,
                        "timeout": self._config.timeout_seconds,
                    },
                ) from exc

            trace_file = output_dir / "trace.json"
            if completed.returncode != 0 or not trace_file.exists():
                raise RuntimeExecutionError(
                    "isolated case execution produced no trace",
                    context={
                        "case_id": case.case_id,
                        "version": version.value,
                        "returncode": completed.returncode,
                        "stderr": (completed.stderr or "")[-2000:],
                    },
                )
            return AgentTrace.model_validate_json(
                trace_file.read_text(encoding="utf-8")
            )


class IsolatedSuiteRunner:
    """Materializes both versions and runs every case in Docker."""

    def __init__(self, config: IsolationConfig) -> None:
        self._config = config

    def run(
        self,
        cases: list[TestCase],
        base_ref: str,
        head_ref: str,
        run_id: str,
        base_faults: Optional[set[str]] = None,
        candidate_faults: Optional[set[str]] = None,
    ) -> IsolatedRun:
        manager = GitWorktreeManager(
            self._config.repository, self._config.worktree_root
        )
        sandbox = DockerSandbox(self._config)
        result = IsolatedRun(base_ref=base_ref, head_ref=head_ref)
        with manager.materialize(base_ref, head_ref) as (base_path, candidate_path):
            for case in cases:
                result.base_traces.append(
                    sandbox.run_case(
                        base_path,
                        case,
                        Version.BASE,
                        run_id,
                        base_faults,
                    )
                )
                result.candidate_traces.append(
                    sandbox.run_case(
                        candidate_path,
                        case,
                        Version.CANDIDATE,
                        run_id,
                        candidate_faults,
                    )
                )
        return result
