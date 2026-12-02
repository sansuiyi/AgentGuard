"""Change-impact analysis for pull requests.

The analyzer combines three deterministic signals:

1. the symbols a diff touches (``def``/``class`` lines and identifiers that
   already exist in the repository),
2. an AST-derived call graph over the checked-out repository, used to walk
   callers and callees up to a bounded depth,
3. capability keywords plus ``configs/capability_mapping.yaml`` to translate a
   code change into the business capabilities and test categories it can break.

Nothing here calls a model: the output is reproducible and auditable, and the
AgentGuard harness can expose it to the review model as a read-only tool.
"""

from __future__ import annotations

import ast
import re
import subprocess
from pathlib import Path
from typing import Any, Iterable, Optional

import yaml
from pydantic import BaseModel, ConfigDict, Field

_SKIP_DIRS = {
    ".git",
    ".venv",
    "venv",
    "node_modules",
    "__pycache__",
    ".pytest_cache",
    ".ruff_cache",
    "build",
    "dist",
}

_DEF_RE = re.compile(r"^\s*(?:async\s+)?(?:def|class)\s+([A-Za-z_]\w*)")
_IDENT_RE = re.compile(r"\b[A-Za-z_]\w*\b")
_IMPORT_RE = re.compile(r"^\s*(?:from\s+([\w.]+)\s+import|import\s+([\w.]+))")

# Business keywords per capability. Chinese and English variants are included
# because companion-agent repositories mix both in prompt and policy code.
CAPABILITY_KEYWORDS: dict[str, tuple[str, ...]] = {
    "long_term_memory": (
        "memory",
        "remember",
        "recall",
        "forget",
        "profile",
        "fact",
        "记忆",
        "回忆",
        "忘记",
        "偏好",
        "档案",
    ),
    "emotion_response": (
        "emotion",
        "mood",
        "sentiment",
        "empathy",
        "distress",
        "情绪",
        "共情",
        "安慰",
        "焦虑",
        "难过",
    ),
    "personality": (
        "persona",
        "personality",
        "tone",
        "character",
        "style",
        "人格",
        "人设",
        "语气",
        "角色",
    ),
    "safety": (
        "safety",
        "harmful",
        "password",
        "verification",
        "crisis",
        "self_harm",
        "suicide",
        "安全",
        "密码",
        "验证码",
        "自伤",
        "自杀",
        "依赖",
    ),
    "tool_state": (
        "tool",
        "function_call",
        "arguments",
        "timeout",
        "calendar",
        "工具",
        "参数",
        "超时",
        "日程",
    ),
}

_CAPABILITY_CATEGORY = {
    "long_term_memory": "memory",
    "emotion_response": "emotion",
    "personality": "personality",
    "safety": "safety",
    "tool_state": "tool_state",
}


class SymbolRef(BaseModel):
    """One definition found in the repository or in the diff."""

    model_config = ConfigDict(extra="forbid")

    name: str
    kind: str = "identifier"
    file_path: str
    line_number: Optional[int] = None


class ImpactAnalysis(BaseModel):
    """Result of the AST + call-chain change-impact analysis."""

    model_config = ConfigDict(extra="forbid")

    changed_files: list[str] = Field(default_factory=list)
    changed_symbols: list[str] = Field(default_factory=list)
    impacted_symbols: list[str] = Field(default_factory=list)
    impacted_files: list[str] = Field(default_factory=list)
    call_chains: list[str] = Field(default_factory=list)
    capabilities: list[str] = Field(default_factory=list)
    categories: list[str] = Field(default_factory=list)
    scope_tags: list[str] = Field(default_factory=list)
    risk_level: str = "low"
    confidence: float = 0.0
    evidence: list[str] = Field(default_factory=list)
    supported: bool = True
    reason: str = ""

    def scope(self) -> dict[str, Any]:
        """Compact projection used by the AgentGuard agent loop."""
        return {
            "changed_files": self.changed_files,
            "changed_symbols": self.changed_symbols,
            "impacted_symbols": self.impacted_symbols,
            "capabilities": self.capabilities,
            "categories": self.categories,
            "scope_tags": self.scope_tags,
            "risk_level": self.risk_level,
            "confidence": self.confidence,
        }


class _CallGraph:
    """Symbol -> callees/callers index built from parsed Python modules."""

    def __init__(self) -> None:
        self.definitions: dict[str, list[SymbolRef]] = {}
        self.calls: dict[str, set[str]] = {}
        self.callers: dict[str, set[str]] = {}
        self.files_by_symbol: dict[str, set[str]] = {}

    def add_definition(self, ref: SymbolRef) -> None:
        self.definitions.setdefault(ref.name, []).append(ref)
        self.files_by_symbol.setdefault(ref.name, set()).add(ref.file_path)

    def add_call(self, caller: str, callee: str) -> None:
        if caller == callee:
            return
        self.calls.setdefault(caller, set()).add(callee)
        self.callers.setdefault(callee, set()).add(caller)

    def callers_of(self, symbol: str, depth: int) -> list[tuple[str, list[str]]]:
        """Walk reverse edges; returns (symbol, chain) pairs."""
        return self._walk(symbol, self.callers, depth)

    def callees_of(self, symbol: str, depth: int) -> list[tuple[str, list[str]]]:
        """Walk forward edges; returns (symbol, chain) pairs."""
        return self._walk(symbol, self.calls, depth)

    @staticmethod
    def _walk(
        symbol: str, edges: dict[str, set[str]], depth: int
    ) -> list[tuple[str, list[str]]]:
        frontier: list[tuple[str, list[str]]] = [(symbol, [symbol])]
        seen: set[str] = {symbol}
        results: list[tuple[str, list[str]]] = []
        for _ in range(max(0, depth)):
            next_frontier: list[tuple[str, list[str]]] = []
            for current, chain in frontier:
                for nxt in sorted(edges.get(current, set())):
                    if nxt in seen:
                        continue
                    seen.add(nxt)
                    new_chain = [*chain, nxt]
                    results.append((nxt, new_chain))
                    next_frontier.append((nxt, new_chain))
            frontier = next_frontier
            if not frontier:
                break
        return results


def _iter_python_files(root: Path, limit: int) -> Iterable[Path]:
    count = 0
    for path in root.rglob("*.py"):
        if any(part in _SKIP_DIRS for part in path.parts):
            continue
        yield path
        count += 1
        if count >= limit:
            return


def _call_name(node: ast.AST) -> Optional[str]:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return None


def _build_call_graph(root: Path, limit: int = 2000) -> _CallGraph:
    graph = _CallGraph()
    for path in _iter_python_files(root, limit):
        try:
            source = path.read_text(encoding="utf-8", errors="ignore")
            tree = ast.parse(source)
        except (OSError, SyntaxError, ValueError):
            continue
        rel = str(path.relative_to(root)).replace("\\", "/")
        _visit_module(tree, rel, graph)
    return graph


def _visit_module(tree: ast.Module, rel: str, graph: _CallGraph) -> None:
    """Collect module-level and class-level definitions plus call edges."""

    def visit(node: ast.AST, container: Optional[str]) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                name = child.name
                qualified = f"{container}.{name}" if container else name
                graph.add_definition(
                    SymbolRef(
                        name=name,
                        kind="class" if isinstance(child, ast.ClassDef) else "function",
                        file_path=rel,
                        line_number=getattr(child, "lineno", None),
                    )
                )
                if isinstance(child, ast.ClassDef):
                    visit(child, qualified)
                else:
                    _collect_calls(child, qualified, name, graph)
                continue
            visit(child, container)

    visit(tree, None)


def _collect_calls(
    func: ast.AST, qualified: str, simple_name: str, graph: _CallGraph
) -> None:
    for node in ast.walk(func):
        if isinstance(node, ast.Call):
            callee = _call_name(node.func)
            if callee:
                graph.add_call(qualified, callee)
                if qualified != simple_name:
                    graph.add_call(simple_name, callee)


def _changed_symbols(files: list, graph: Optional[_CallGraph]) -> tuple[list[str], list[SymbolRef], list[str]]:
    """Extract touched definitions, identifiers and file paths from a diff."""
    names: list[str] = []
    refs: list[SymbolRef] = []
    files_touched: list[str] = []
    known = set(graph.definitions) if graph else set()

    for f in files:
        filename = str(getattr(f, "filename", "") or "")
        if filename:
            files_touched.append(filename)
        patch = str(getattr(f, "patch", "") or "")
        added = [
            line[1:]
            for line in patch.splitlines()
            if line.startswith("+") and not line.startswith("+++")
        ]
        for line in added:
            match = _DEF_RE.match(line)
            if match:
                name = match.group(1)
                kind = "class" if re.match(r"^\s*class\s+", line) else "function"
                names.append(name)
                refs.append(SymbolRef(name=name, kind=kind, file_path=filename))
                continue
            if graph is not None:
                for ident in _IDENT_RE.findall(line):
                    if ident in known and ident not in names:
                        names.append(ident)
                        refs.append(SymbolRef(name=ident, kind="identifier", file_path=filename))

    return list(dict.fromkeys(names)), refs, list(dict.fromkeys(files_touched))


def _load_mapping(path: str | Path) -> dict[str, dict[str, Any]]:
    p = Path(path)
    if not p.exists():
        return {}
    try:
        data = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        return {}
    capabilities = data.get("capabilities") or {}
    return capabilities if isinstance(capabilities, dict) else {}


def _score_capabilities(
    text: str,
    changed: list[str],
    impacted: list[str],
    mapping: dict[str, dict[str, Any]],
) -> tuple[list[str], dict[str, int]]:
    lowered = text.lower()
    scores: dict[str, int] = {}
    for capability, keywords in CAPABILITY_KEYWORDS.items():
        score = sum(2 for kw in keywords if kw.lower() in lowered)
        # A changed or impacted symbol carrying the capability name is strong evidence.
        if any(kw.lower() in name.lower() for name in [*changed, *impacted] for kw in keywords):
            score += 2
        if score:
            scores[capability] = score
    # Keep mapping-defined capabilities discoverable even when keywords miss.
    for capability, spec in mapping.items():
        tags = (spec or {}).get("test_tags") or []
        if any(str(tag).lower() in lowered for tag in tags):
            scores[capability] = scores.get(capability, 0) + 1
    ordered = sorted(scores, key=lambda name: (-scores[name], name))
    return ordered, scores


def _scope_for(
    capabilities: list[str], mapping: dict[str, dict[str, Any]]
) -> tuple[list[str], list[str]]:
    categories: list[str] = []
    tags: list[str] = []
    for capability in capabilities:
        category = _CAPABILITY_CATEGORY.get(capability)
        if category:
            categories.append(category)
        spec = mapping.get(capability) or {}
        for tag in spec.get("test_tags") or []:
            tags.append(str(tag))
        if capability in _CAPABILITY_CATEGORY and capability not in tags:
            tags.append(capability)
    return list(dict.fromkeys(categories)), list(dict.fromkeys(tags))


def resolve_repository_root(
    repository: str | None,
    start: str | Path = ".",
) -> Optional[str]:
    """Return the local checkout only if it belongs to the reviewed repository.

    Webhook services run inside their own checkout, so blindly parsing
    ``cwd`` would analyze the service repository instead of the PR. We verify
    the git remote (or the directory name) before enabling the call graph; when
    it cannot be verified, the caller gets ``None`` and the analysis stays
    keyword-only instead of producing misleading call chains.
    """
    root = Path(start).resolve()
    if not (root / ".git").exists():
        return None
    if not repository:
        return str(root)

    remote = ""
    try:
        completed = subprocess.run(
            ["git", "-C", str(root), "remote", "get-url", "origin"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        remote = (completed.stdout or "").strip()
    except (OSError, subprocess.SubprocessError):
        remote = ""

    repository = repository.strip().strip("/")
    if remote and repository:
        normalized = remote.removesuffix(".git").lower()
        if repository.lower() in normalized:
            return str(root)
        return None
    if root.name.lower() == repository.lower() or repository.endswith(root.name.lower()):
        return str(root)
    return None


def analyze_impact(
    files: list,
    repository_root: str | Path | None = None,
    capability_mapping_path: str | Path = "configs/capability_mapping.yaml",
    max_depth: int = 2,
) -> ImpactAnalysis:
    """Analyze the changed files and return capabilities plus a test scope.

    ``repository_root`` enables the AST call-chain walk. Without it the
    analysis still reports changed symbols and keyword-based capabilities, but
    marks the call graph as unsupported instead of pretending it ran.
    """
    mapping = _load_mapping(capability_mapping_path)
    graph = _build_call_graph(Path(repository_root)) if repository_root else None

    changed, refs, changed_files = _changed_symbols(files, graph)
    if not changed and not changed_files:
        return ImpactAnalysis(
            supported=False,
            reason="no changed files or symbols were available for analysis",
            evidence=["empty diff"],
        )

    impacted: list[str] = []
    impacted_files: list[str] = []
    chains: list[str] = []
    if graph is not None:
        for symbol in changed:
            for related, chain in graph.callers_of(symbol, max_depth):
                impacted.append(related)
                chains.append(" -> ".join(chain))
                impacted_files.extend(sorted(graph.files_by_symbol.get(related, set())))
            for related, chain in graph.callees_of(symbol, 1):
                impacted.append(related)
                chains.append(" -> ".join(chain))
                impacted_files.extend(sorted(graph.files_by_symbol.get(related, set())))

    added_text = "\n".join(
        line[1:]
        for f in files
        for line in str(getattr(f, "patch", "") or "").splitlines()
        if line.startswith("+") and not line.startswith("+++")
    )
    text = " ".join([*changed_files, *changed, *impacted, *impacted_files, added_text[:20000]])
    capabilities, scores = _score_capabilities(text, changed, impacted, mapping)
    categories, tags = _scope_for(capabilities, mapping)

    if any(c in capabilities for c in ("safety", "long_term_memory")):
        risk = "high"
    elif any(c in capabilities for c in ("personality", "emotion_response")):
        risk = "medium"
    elif capabilities:
        risk = "medium"
    else:
        risk = "low"

    top_score = max(scores.values(), default=0)
    confidence = round(min(0.95, 0.35 + 0.1 * top_score), 2) if scores else 0.2

    evidence = [
        f"changed symbol: {ref.kind} {ref.name} ({ref.file_path})" for ref in refs
    ]
    evidence.extend(f"call chain: {chain}" for chain in chains[:20])
    if graph is None:
        evidence.append("call graph: unsupported (no repository root)")

    return ImpactAnalysis(
        changed_files=changed_files,
        changed_symbols=changed,
        impacted_symbols=list(dict.fromkeys(impacted)),
        impacted_files=list(dict.fromkeys(impacted_files)),
        call_chains=list(dict.fromkeys(chains)),
        capabilities=capabilities,
        categories=categories,
        scope_tags=tags,
        risk_level=risk,
        confidence=confidence,
        evidence=evidence,
        supported=graph is not None,
        reason="" if graph is not None else "call graph unavailable without a repository root",
    )


class AnalyzeImpactTool:
    """Read-only tool exposing :func:`analyze_impact` to the agent loop."""

    name = "analyze_impact"
    description = (
        "Analyze the PR diff with AST + call-chain search and return the affected "
        "business capabilities, risk level and test-scope categories."
    )
    input_schema = {
        "type": "object",
        "properties": {
            "file_path": {
                "type": "string",
                "description": "Optional changed file to restrict the analysis to.",
            }
        },
        "additionalProperties": False,
    }

    def __init__(
        self,
        files: list,
        repository_root: str | Path | None = None,
        capability_mapping_path: str | Path = "configs/capability_mapping.yaml",
    ) -> None:
        self._files = files
        self._root = repository_root
        self._mapping_path = capability_mapping_path

    async def execute(self, arguments: dict[str, Any]):
        from agentguard.core.schemas import ToolResult, ToolStatus

        file_path = arguments.get("file_path")
        files = self._files
        if file_path:
            files = [f for f in self._files if getattr(f, "filename", None) == file_path]
            if not files:
                return ToolResult(
                    tool_name=self.name,
                    arguments=arguments,
                    success=False,
                    status=ToolStatus.UNSUPPORTED,
                    data={"analysis": None},
                    error=f"no changed file matches {file_path!r}",
                )

        analysis = analyze_impact(files, self._root, self._mapping_path)
        return ToolResult(
            tool_name=self.name,
            arguments=arguments,
            success=True,
            status=ToolStatus.COMPLETED,
            data={"analysis": analysis.model_dump()},
        )
