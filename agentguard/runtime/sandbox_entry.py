"""Container entrypoint for isolated Base/Candidate case execution.

The orchestrator mounts the version's git worktree at ``/app`` and a case/output
directory, then runs this module inside the container:

    python -m agentguard.runtime.sandbox_entry

It loads the case and adapter declared through environment variables, executes
one case, and writes a full :class:`AgentTrace` JSON file for the host to read.
"""

from __future__ import annotations

import importlib
import json
import os
import sys
from pathlib import Path

from agentguard.core.enums import Version
from agentguard.core.models import TestCase
from agentguard.runtime.version_runner import VersionRunner


def _load_adapter(spec: str):
    module_name, _, class_name = spec.partition(":")
    if not module_name or not class_name:
        raise ValueError(f"adapter must be 'module:Class', got {spec!r}")
    module = importlib.import_module(module_name)
    return getattr(module, class_name)


def main() -> int:
    case_path = Path(os.environ["AGENTGUARD_CASE_FILE"])
    trace_path = Path(os.environ["AGENTGUARD_TRACE_FILE"])
    adapter_spec = os.environ.get(
        "AGENTGUARD_ADAPTER", "agentguard.runtime.demo_agent:DemoAgent"
    )
    version = Version(os.environ.get("AGENTGUARD_VERSION", "candidate"))
    run_id = os.environ.get("AGENTGUARD_RUN_ID", "sandbox")
    faults = {
        fault.strip()
        for fault in os.environ.get("AGENTGUARD_FAULTS", "").split(",")
        if fault.strip()
    }

    case = TestCase.model_validate(json.loads(case_path.read_text(encoding="utf-8")))
    adapter = _load_adapter(adapter_spec)(config={}, faults=faults)
    runner = VersionRunner(adapter, version, run_id)
    try:
        trace = runner.run_case(case)
    finally:
        runner.teardown()

    trace_path.parent.mkdir(parents=True, exist_ok=True)
    trace_path.write_text(trace.model_dump_json(indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":  # pragma: no cover - container entrypoint
    sys.exit(main())
