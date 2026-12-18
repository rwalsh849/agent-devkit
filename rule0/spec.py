"""Fail-closed Spec-Driven Iterative Development (SDID) validator and deterministic index compiler.

Pure Python standard library (`>= 3.12`) enforcing the 5-layer clean-room `spec/` architecture:
  1. `spec/architecture/system_graph.json` (acyclic DAG, tier allowlist, forbidden dependencies)
  2. `spec/schemas/*.schema.json` (finite JSON Schema objects with title, type, properties)
  3. `spec/capabilities/CAP-*.md` (YAML-subset frontmatter, required H2 sections, path-safe refs)
  4. `spec/decisions/DEC-*.md` (evidence_refs, reopen_triggers, anti_specs, ledger verification)
  5. `spec/contracts/` + deterministic compiled `spec/spec_graph.json` and `spec/SPEC_INDEX.md`
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import json
import math
from pathlib import Path
import re
import sys
from typing import Any, Dict, List, Mapping, Optional, Sequence, Set, Tuple

sys.dont_write_bytecode = True

if __package__ in (None, ""):
    _THIS_ROOT = str(Path(__file__).resolve().parent.parent)
    if _THIS_ROOT not in sys.path:
        sys.path.insert(0, _THIS_ROOT)

from rule0.ledger import load_ledger_entries

VALID_TIERS: frozenset[str] = frozenset(
    {
        "core",
        "domain",
        "service",
        "adapter",
        "interface",
        "runtime",
        "infra",
        "data",
        "eval",
        "tooling",
    }
)

VALID_DECISION_STATUSES: frozenset[str] = frozenset(
    {
        "accepted",
        "provisional_pending_field_test",
        "superseded",
        "rejected",
    }
)

CAP_REQUIRED_FRONTMATTER_KEYS: Tuple[str, ...] = (
    "id",
    "title",
    "status",
    "owner_node",
    "tier",
    "schemas",
    "decisions",
    "contracts",
    "source_issues",
    "source_prs",
)

CAP_REQUIRED_HEADINGS: Tuple[str, ...] = (
    "## Purpose & Physics",
    "## Fail-Closed Invariants",
    "## Abstract Operator Affordances",
)

DEC_REQUIRED_FRONTMATTER_KEYS: Tuple[str, ...] = (
    "id",
    "title",
    "status",
    "evidence_refs",
    "reopen_triggers",
    "anti_specs",
    "capabilities",
    "source_issues",
    "source_prs",
)

DEC_REQUIRED_HEADINGS: Tuple[str, ...] = (
    "## Context & Evidence",
    "## Decision",
    "## Anti-Specs (Do Not Rebuild)",
)

NODE_REQUIRED_KEYS: Tuple[str, ...] = (
    "id",
    "name",
    "tier",
    "purpose",
    "depends_on",
    "forbidden_deps",
    "capabilities",
)

_YAML_KEY_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_-]*)\s*:\s*(.*)$")
_INT_RE = re.compile(r"^-?[0-9]+$")
_FLOAT_RE = re.compile(r"^-?(?:[0-9]+\.[0-9]*|\.[0-9]+|[0-9]+)(?:[eE][+-]?[0-9]+)?$")
_HASH_DIGITS_RE = re.compile(r"^#[0-9]+$")
_FORBIDDEN_UNQUOTED_PREFIXES = ("{", "[", "*", "&", "!", "|", ">", "@", "`")


class SpecGuardError(ValueError):
    """Raised fail-closed when spec parsing, validation, or path safety fails."""


@dataclass(frozen=True)
class ParsedMarkdownSpec:
    """Parsed YAML-subset frontmatter and Markdown body."""

    frontmatter: Dict[str, Any]
    body: str
    headings: Tuple[str, ...]


def _reject_bad_json_constant(const_str: str) -> Any:
    raise SpecGuardError(f"Non-finite JSON constant is forbidden: {const_str!r}")


def _parse_finite_json_float(raw: str) -> float:
    val = float(raw)
    if not math.isfinite(val):
        raise SpecGuardError(f"Non-finite JSON float overflow is forbidden: {raw!r}")
    return val


def _strip_inline_comment(raw: str) -> str:
    """Strip unquoted `# ...` comment when preceded by whitespace or at index 0."""
    in_single = False
    in_double = False
    escaped = False
    for idx, ch in enumerate(raw):
        if escaped:
            escaped = False
            continue
        if in_double:
            if ch == "\\":
                escaped = True
            elif ch == '"':
                in_double = False
            continue
        if in_single:
            if ch == "'":
                in_single = False
            continue
        if ch == '"':
            in_double = True
        elif ch == "'":
            in_single = True
        elif ch == "#" and (idx == 0 or raw[idx - 1].isspace()):
            return raw[:idx].rstrip()
    return raw.rstrip()


def _parse_quoted_string(raw: str, *, source: str, line_no: int) -> str:
    quote = raw[0]
    if len(raw) < 2 or raw[-1] != quote:
        raise SpecGuardError(f"{source}:{line_no}: Unterminated quoted string {raw!r}")
    inner = raw[1:-1]
    if quote == "'":
        if "'" in inner.replace("''", ""):
            raise SpecGuardError(f"{source}:{line_no}: Invalid single-quoted string {raw!r}")
        return inner.replace("''", "'")

    out: List[str] = []
    idx = 0
    while idx < len(inner):
        ch = inner[idx]
        if ch == "\\":
            idx += 1
            if idx >= len(inner):
                raise SpecGuardError(f"{source}:{line_no}: Trailing backslash in double-quoted string")
            esc = inner[idx]
            escape_map = {'"': '"', "\\": "\\", "n": "\n", "r": "\r", "t": "\t", "/": "/"}
            if esc not in escape_map:
                raise SpecGuardError(f"{source}:{line_no}: Unsupported escape \\{esc} in double-quoted string")
            out.append(escape_map[esc])
        elif ch == '"':
            raise SpecGuardError(f"{source}:{line_no}: Unescaped quote inside double-quoted string")
        else:
            out.append(ch)
        idx += 1
    return "".join(out)


def _parse_yaml_scalar(raw: str, *, source: str, line_no: int) -> Any:
    cleaned = _strip_inline_comment(raw).strip()
    if not cleaned:
        raise SpecGuardError(f"{source}:{line_no}: Expected scalar value, got empty expression")
    if cleaned[0] in ('"', "'"):
        return _parse_quoted_string(cleaned, source=source, line_no=line_no)
    if cleaned[0] in _FORBIDDEN_UNQUOTED_PREFIXES:
        raise SpecGuardError(f"{source}:{line_no}: Unsupported YAML construct starting with {cleaned[0]!r}")

    lower = cleaned.lower()
    if lower == "true":
        return True
    if lower == "false":
        return False
    if lower in ("null", "~"):
        return None
    if lower in ("nan", ".nan", "inf", "+inf", "-inf", ".inf", "+.inf", "-.inf"):
        raise SpecGuardError(f"{source}:{line_no}: Non-finite numeric literal {cleaned!r} is forbidden")
    if _INT_RE.match(cleaned):
        return int(cleaned)
    if _FLOAT_RE.match(cleaned):
        val = float(cleaned)
        if not math.isfinite(val):
            raise SpecGuardError(f"{source}:{line_no}: Non-finite float {cleaned!r} is forbidden")
        return val
    return cleaned


def _parse_inline_list(raw: str, *, source: str, line_no: int) -> List[Any]:
    cleaned = _strip_inline_comment(raw).strip()
    if not cleaned.startswith("[") or not cleaned.endswith("]"):
        raise SpecGuardError(f"{source}:{line_no}: Malformed inline list {raw!r}")
    inner = cleaned[1:-1].strip()
    if not inner:
        return []

    tokens: List[str] = []
    cur: List[str] = []
    in_single = False
    in_double = False
    escaped = False
    for ch in inner:
        if escaped:
            cur.append(ch)
            escaped = False
            continue
        if in_double:
            cur.append(ch)
            if ch == "\\":
                escaped = True
            elif ch == '"':
                in_double = False
            continue
        if in_single:
            cur.append(ch)
            if ch == "'":
                in_single = False
            continue
        if ch == '"':
            in_double = True
            cur.append(ch)
        elif ch == "'":
            in_single = True
            cur.append(ch)
        elif ch == ",":
            tok = "".join(cur).strip()
            if not tok:
                raise SpecGuardError(f"{source}:{line_no}: Empty element in inline list {raw!r}")
            tokens.append(tok)
            cur = []
        elif ch in ("[", "]", "{", "}"):
            raise SpecGuardError(f"{source}:{line_no}: Nested collections are unsupported in inline list {raw!r}")
        else:
            cur.append(ch)

    if in_single or in_double or escaped:
        raise SpecGuardError(f"{source}:{line_no}: Unterminated quote in inline list {raw!r}")
    last_tok = "".join(cur).strip()
    if not last_tok:
        raise SpecGuardError(f"{source}:{line_no}: Trailing comma in inline list {raw!r}")
    tokens.append(last_tok)
    return [_parse_yaml_scalar(tok, source=source, line_no=line_no) for tok in tokens]


def _extract_h2_headings(body: str) -> Tuple[str, ...]:
    headings: List[str] = []
    fence: Optional[str] = None
    for line in body.splitlines():
        stripped = line.strip()
        if fence is None:
            if stripped.startswith("```") or stripped.startswith("~~~"):
                fence = stripped[:3]
                continue
            if stripped.startswith("## "):
                headings.append(stripped)
        else:
            if stripped.startswith(fence):
                fence = None
    return tuple(headings)


def parse_yaml_subset_frontmatter(text: str, *, source: str = "<markdown>") -> ParsedMarkdownSpec:
    """Parse strict YAML-subset frontmatter (`key: scalar` or flat list) from a Markdown document."""
    cleaned = text[1:] if text.startswith("\ufeff") else text
    lines = cleaned.splitlines()
    if not lines or lines[0].rstrip() != "---":
        raise SpecGuardError(f"{source}:1: Missing opening '---' YAML frontmatter delimiter on line 1")

    close_idx: Optional[int] = None
    for idx in range(1, len(lines)):
        if lines[idx].rstrip() == "---":
            close_idx = idx
            break
    if close_idx is None:
        raise SpecGuardError(f"{source}:1: Unclosed YAML frontmatter (missing closing '---')")

    fm_lines = lines[1:close_idx]
    body = "\n".join(lines[close_idx + 1 :])
    data: Dict[str, Any] = {}

    idx = 0
    while idx < len(fm_lines):
        raw_line = fm_lines[idx]
        line_no = idx + 2
        if "\t" in raw_line[: len(raw_line) - len(raw_line.lstrip(" \t"))]:
            raise SpecGuardError(f"{source}:{line_no}: Tab indentation is forbidden in YAML frontmatter")
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#"):
            idx += 1
            continue
        if raw_line.startswith(" "):
            raise SpecGuardError(f"{source}:{line_no}: Unexpected indented line outside a list block: {raw_line!r}")

        match = _YAML_KEY_RE.match(raw_line)
        if not match:
            raise SpecGuardError(f"{source}:{line_no}: Malformed YAML frontmatter line {raw_line!r}")
        key = match.group(1)
        val_raw = match.group(2)
        if key in data:
            raise SpecGuardError(f"{source}:{line_no}: Duplicate frontmatter key {key!r}")

        val_no_comment = _strip_inline_comment(val_raw).strip()
        if val_no_comment == "":
            items: List[Any] = []
            idx += 1
            while idx < len(fm_lines):
                sub_line = fm_lines[idx]
                sub_no = idx + 2
                if "\t" in sub_line[: len(sub_line) - len(sub_line.lstrip(" \t"))]:
                    raise SpecGuardError(f"{source}:{sub_no}: Tab indentation is forbidden in YAML frontmatter")
                sub_stripped = sub_line.strip()
                if not sub_stripped or sub_stripped.startswith("#"):
                    idx += 1
                    continue
                if sub_stripped.startswith("- "):
                    item_raw = sub_stripped[2:].strip()
                    if not item_raw:
                        raise SpecGuardError(f"{source}:{sub_no}: Empty block list item for key {key!r}")
                    items.append(_parse_yaml_scalar(item_raw, source=source, line_no=sub_no))
                    idx += 1
                    continue
                if sub_stripped == "-":
                    raise SpecGuardError(f"{source}:{sub_no}: Empty block list item '-' for key {key!r}")
                if sub_line.startswith(" "):
                    raise SpecGuardError(
                        f"{source}:{sub_no}: Nested mappings/blocks are unsupported under {key!r}: {sub_line!r}"
                    )
                break
            if not items:
                raise SpecGuardError(f"{source}:{line_no}: Key {key!r} has empty value and no '- item' list")
            data[key] = items
            continue

        if val_no_comment.startswith("["):
            data[key] = _parse_inline_list(val_raw, source=source, line_no=line_no)
        else:
            data[key] = _parse_yaml_scalar(val_raw, source=source, line_no=line_no)
        idx += 1

    return ParsedMarkdownSpec(frontmatter=data, body=body, headings=_extract_h2_headings(body))


def _ensure_path_inside_root(candidate: Path, repo_root: Path, *, source: str) -> Tuple[Path, str]:
    """Verify ``candidate`` (including symlinks) resolves strictly inside ``repo_root``."""
    root_res = repo_root.resolve()
    resolved = candidate.resolve()
    try:
        rel = resolved.relative_to(root_res).as_posix()
    except ValueError as exc:
        raise SpecGuardError(f"{source}: Path {candidate} escapes repo_root") from exc
    return resolved, rel


def resolve_inside_root(raw_path: str, repo_root: Path, *, field: str, source: str) -> Path:
    """Resolve a repo-relative path strictly inside ``repo_root`` (fail-closed path-traversal guard)."""
    if not isinstance(raw_path, str) or not raw_path.strip() or "\x00" in raw_path:
        raise SpecGuardError(f"{source}: Field {field!r} contains invalid path {raw_path!r}")
    candidate_str = raw_path.strip()
    cand = Path(candidate_str)
    if cand.is_absolute() or (len(candidate_str) >= 2 and candidate_str[1] == ":"):
        raise SpecGuardError(f"{source}: Field {field!r} must be repo-relative, got {raw_path!r}")
    resolved, _ = _ensure_path_inside_root(repo_root.resolve() / cand, repo_root, source=f"{source} ({field})")
    return resolved


def _require_nonempty_str(val: Any, *, field: str, source: str) -> str:
    if not isinstance(val, str) or not val.strip():
        raise SpecGuardError(f"{source}: Field {field!r} must be a non-empty string")
    return val.strip()


def _require_str_list(val: Any, *, field: str, source: str, allow_empty: bool = True) -> List[str]:
    if not isinstance(val, list):
        raise SpecGuardError(f"{source}: Field {field!r} must be a list of strings")
    out: List[str] = []
    for item in val:
        if not isinstance(item, str) or not item.strip():
            raise SpecGuardError(f"{source}: Field {field!r} must contain only non-empty strings, got {item!r}")
        out.append(item.strip())
    if not allow_empty and not out:
        raise SpecGuardError(f"{source}: Field {field!r} must be a non-empty list")
    return out


def _normalize_ref_list(val: Any, *, field: str, source: str) -> List[str]:
    if not isinstance(val, list):
        raise SpecGuardError(f"{source}: Field {field!r} must be a list of issue/PR IDs")
    out: List[str] = []
    for item in val:
        if isinstance(item, bool):
            raise SpecGuardError(f"{source}: Field {field!r} cannot contain boolean {item!r}")
        if isinstance(item, int):
            if item <= 0:
                raise SpecGuardError(f"{source}: Field {field!r} integer ID must be > 0, got {item}")
            out.append(str(item))
        elif isinstance(item, str) and item.strip():
            s = item.strip()
            if _HASH_DIGITS_RE.match(s):
                s = s[1:]
            out.append(s)
        else:
            raise SpecGuardError(f"{source}: Field {field!r} contains invalid ref {item!r}")
    return out


def _collect_field(
    fn: Any,
    *args: Any,
    errors: List[str],
    prefix: str,
    default: Any = None,
    **kwargs: Any,
) -> Tuple[bool, Any]:
    try:
        return True, fn(*args, **kwargs)
    except SpecGuardError as exc:
        errors.append(f"{prefix} {exc}")
        return False, default


def _load_json_object(path: Path, *, source: str) -> Dict[str, Any]:
    try:
        raw = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise SpecGuardError(f"{source}: Unreadable JSON file: {exc}") from exc
    try:
        parsed = json.loads(
            raw,
            parse_constant=_reject_bad_json_constant,
            parse_float=_parse_finite_json_float,
        )
    except json.JSONDecodeError as exc:
        raise SpecGuardError(f"{source}: Malformed JSON: {exc}") from exc
    if not isinstance(parsed, dict):
        raise SpecGuardError(f"{source}: Top-level JSON value must be an object")
    return parsed


def _validate_system_graph(
    spec_path: Path,
    repo_root: Path,
    spec_rel: str,
    errors: List[str],
) -> Dict[str, Dict[str, Any]]:
    graph_file = spec_path / "architecture" / "system_graph.json"
    source = f"{spec_rel}/architecture/system_graph.json"
    try:
        resolved_graph, source = _ensure_path_inside_root(graph_file, repo_root, source=source)
    except SpecGuardError as exc:
        errors.append(f"[Architecture] {exc}")
        return {}
    if not resolved_graph.is_file():
        errors.append(f"[Architecture] Missing required file {source}")
        return {}

    try:
        payload = _load_json_object(resolved_graph, source=source)
    except SpecGuardError as exc:
        errors.append(f"[Architecture] {exc}")
        return {}

    nodes_raw = payload.get("nodes")
    if not isinstance(nodes_raw, list) or not nodes_raw:
        errors.append(f"[Architecture] {source}: 'nodes' must be a non-empty list")
        return {}

    nodes_by_id: Dict[str, Dict[str, Any]] = {}
    for idx, raw_node in enumerate(nodes_raw):
        node_src = f"{source}:nodes[{idx}]"
        if not isinstance(raw_node, dict):
            errors.append(f"[Architecture] {node_src}: node entry must be an object")
            continue
        missing = [k for k in NODE_REQUIRED_KEYS if k not in raw_node]
        if missing:
            errors.append(f"[Architecture] {node_src}: missing required keys {missing}")
            continue
        try:
            nid = _require_nonempty_str(raw_node["id"], field="id", source=node_src)
            name = _require_nonempty_str(raw_node["name"], field="name", source=node_src)
            tier = _require_nonempty_str(raw_node["tier"], field="tier", source=node_src)
            purpose = _require_nonempty_str(raw_node["purpose"], field="purpose", source=node_src)
            depends_on = _require_str_list(raw_node["depends_on"], field="depends_on", source=node_src)
            forbidden_deps = _require_str_list(raw_node["forbidden_deps"], field="forbidden_deps", source=node_src)
            capabilities = _require_str_list(raw_node["capabilities"], field="capabilities", source=node_src)
        except SpecGuardError as exc:
            errors.append(f"[Architecture] {exc}")
            continue

        if tier not in VALID_TIERS:
            errors.append(f"[Architecture] {node_src}: invalid tier {tier!r}; allowed={sorted(VALID_TIERS)}")
        if nid in nodes_by_id:
            errors.append(f"[Architecture] {source}: duplicate node id {nid!r}")
            continue

        nodes_by_id[nid] = {
            "id": nid,
            "name": name,
            "tier": tier,
            "purpose": purpose,
            "depends_on": depends_on,
            "forbidden_deps": forbidden_deps,
            "capabilities": capabilities,
        }

    for nid, node in sorted(nodes_by_id.items()):
        for dep in node["depends_on"]:
            if dep == nid:
                errors.append(f"[Architecture] Node {nid!r} has self-dependency in depends_on")
            elif dep not in nodes_by_id:
                errors.append(f"[Architecture] Node {nid!r} depends_on unknown node {dep!r}")
        for fdep in node["forbidden_deps"]:
            if fdep == nid:
                errors.append(f"[Architecture] Node {nid!r} lists itself in forbidden_deps")
            elif fdep not in nodes_by_id:
                errors.append(f"[Architecture] Node {nid!r} forbidden_deps references unknown node {fdep!r}")
        overlap = sorted(set(node["depends_on"]) & set(node["forbidden_deps"]))
        if overlap:
            errors.append(f"[Architecture] Node {nid!r} both depends_on and forbids {overlap}")

    # Cycle detection (3-color DFS)
    state: Dict[str, int] = {}  # 0=unvisited, 1=visiting, 2=done
    reported_cycles: Set[Tuple[str, ...]] = set()

    def _dfs_cycle(curr: str, stack: List[str]) -> None:
        state[curr] = 1
        stack.append(curr)
        for nxt in nodes_by_id[curr]["depends_on"]:
            if nxt not in nodes_by_id or nxt == curr:
                continue
            nxt_state = state.get(nxt, 0)
            if nxt_state == 1:
                cyc_start = stack.index(nxt)
                cyc = tuple(stack[cyc_start:] + [nxt])
                if cyc not in reported_cycles:
                    reported_cycles.add(cyc)
                    errors.append(f"[Architecture] Dependency cycle detected: {' -> '.join(cyc)}")
            elif nxt_state == 0:
                _dfs_cycle(nxt, stack)
        stack.pop()
        state[curr] = 2

    for nid in sorted(nodes_by_id):
        if state.get(nid, 0) == 0:
            _dfs_cycle(nid, [])

    # Transitive forbidden_deps check (only on reachable nodes; safe even if cycles exist)
    for nid, node in sorted(nodes_by_id.items()):
        forbidden_set = set(node["forbidden_deps"])
        if not forbidden_set:
            continue
        visited: Set[str] = set()
        queue: List[str] = [d for d in node["depends_on"] if d in nodes_by_id and d != nid]
        while queue:
            cur = queue.pop(0)
            if cur in visited:
                continue
            visited.add(cur)
            if cur in forbidden_set and cur not in node["depends_on"]:
                errors.append(f"[Architecture] Node {nid!r} transitively depends on forbidden node {cur!r}")
            for nxt in nodes_by_id[cur]["depends_on"]:
                if nxt in nodes_by_id and nxt not in visited and nxt != nid:
                    queue.append(nxt)

    return nodes_by_id


def _validate_schemas(
    spec_path: Path,
    repo_root: Path,
    spec_rel: str,
    errors: List[str],
) -> Dict[str, Dict[str, Any]]:
    schemas_dir = spec_path / "schemas"
    try:
        resolved_dir, _ = _ensure_path_inside_root(schemas_dir, repo_root, source=f"{spec_rel}/schemas")
    except SpecGuardError as exc:
        errors.append(f"[Schemas] {exc}")
        return {}
    if not resolved_dir.is_dir():
        errors.append(f"[Schemas] Missing directory {spec_rel}/schemas")
        return {}

    out: Dict[str, Dict[str, Any]] = {}
    for schema_file in sorted(resolved_dir.glob("*.schema.json")):
        try:
            resolved_schema, rel = _ensure_path_inside_root(
                schema_file, repo_root, source=f"{spec_rel}/schemas/{schema_file.name}"
            )
            obj = _load_json_object(resolved_schema, source=rel)
            title = _require_nonempty_str(obj.get("title"), field="title", source=rel)
            schema_type = _require_nonempty_str(obj.get("type"), field="type", source=rel)
            props = obj.get("properties")
            if not isinstance(props, dict):
                raise SpecGuardError(f"{rel}: Field 'properties' must be a JSON object")
        except SpecGuardError as exc:
            errors.append(f"[Schemas] {exc}")
            continue
        out[rel] = {
            "path": rel,
            "title": title,
            "type": schema_type,
            "properties": sorted(str(k) for k in props.keys()),
        }
    return out


def _validate_capabilities(
    spec_path: Path,
    repo_root: Path,
    spec_rel: str,
    nodes_by_id: Mapping[str, Mapping[str, Any]],
    schemas_by_path: Mapping[str, Mapping[str, Any]],
    errors: List[str],
) -> Tuple[Dict[str, Dict[str, Any]], Set[str]]:
    cap_dir = spec_path / "capabilities"
    try:
        resolved_dir, _ = _ensure_path_inside_root(cap_dir, repo_root, source=f"{spec_rel}/capabilities")
    except SpecGuardError as exc:
        errors.append(f"[Capabilities] {exc}")
        return {}, set()
    if not resolved_dir.is_dir():
        errors.append(f"[Capabilities] Missing directory {spec_rel}/capabilities")
        return {}, set()

    root_res = repo_root.resolve()
    caps: Dict[str, Dict[str, Any]] = {}
    contracts: Set[str] = set()

    for cap_file in sorted(resolved_dir.glob("CAP-*.md")):
        try:
            resolved_cap, rel = _ensure_path_inside_root(
                cap_file, repo_root, source=f"{spec_rel}/capabilities/{cap_file.name}"
            )
            raw = resolved_cap.read_text(encoding="utf-8")
            parsed = parse_yaml_subset_frontmatter(raw, source=rel)
        except (OSError, UnicodeDecodeError, SpecGuardError) as exc:
            errors.append(f"[Capabilities] {exc}")
            continue

        fm = parsed.frontmatter
        missing_keys = [k for k in CAP_REQUIRED_FRONTMATTER_KEYS if k not in fm]
        if missing_keys:
            errors.append(f"[Capabilities] {rel}: missing required frontmatter keys {missing_keys}")
            continue

        ok_id, cid = _collect_field(_require_nonempty_str, fm["id"], field="id", source=rel, errors=errors, prefix="[Capabilities]", default="")
        ok_title, title = _collect_field(_require_nonempty_str, fm["title"], field="title", source=rel, errors=errors, prefix="[Capabilities]", default="")
        ok_status, status = _collect_field(_require_nonempty_str, fm["status"], field="status", source=rel, errors=errors, prefix="[Capabilities]", default="")
        ok_owner, owner_node = _collect_field(_require_nonempty_str, fm["owner_node"], field="owner_node", source=rel, errors=errors, prefix="[Capabilities]", default="")
        ok_tier, tier = _collect_field(_require_nonempty_str, fm["tier"], field="tier", source=rel, errors=errors, prefix="[Capabilities]", default="")
        ok_schemas, schema_refs = _collect_field(_require_str_list, fm["schemas"], field="schemas", source=rel, errors=errors, prefix="[Capabilities]", default=[])
        ok_decs, decision_refs = _collect_field(_require_str_list, fm["decisions"], field="decisions", source=rel, errors=errors, prefix="[Capabilities]", default=[])
        ok_contracts, contract_refs = _collect_field(_require_str_list, fm["contracts"], field="contracts", source=rel, errors=errors, prefix="[Capabilities]", default=[])
        ok_issues, source_issues = _collect_field(_normalize_ref_list, fm["source_issues"], field="source_issues", source=rel, errors=errors, prefix="[Capabilities]", default=[])
        ok_prs, source_prs = _collect_field(_normalize_ref_list, fm["source_prs"], field="source_prs", source=rel, errors=errors, prefix="[Capabilities]", default=[])
        if not all([ok_id, ok_title, ok_status, ok_owner, ok_tier, ok_schemas, ok_decs, ok_contracts, ok_issues, ok_prs]):
            for req_h in CAP_REQUIRED_HEADINGS:
                if req_h not in parsed.headings:
                    errors.append(f"[Capabilities] {rel}: missing required body heading {req_h!r}")
            continue

        if cid != cap_file.stem:
            errors.append(f"[Capabilities] {rel}: id {cid!r} must match filename stem {cap_file.stem!r}")
        if cid in caps:
            errors.append(f"[Capabilities] {rel}: duplicate capability id {cid!r}")
            continue
        if tier not in VALID_TIERS:
            errors.append(f"[Capabilities] {rel}: invalid tier {tier!r}; allowed={sorted(VALID_TIERS)}")
        if owner_node not in nodes_by_id:
            errors.append(f"[Capabilities] {rel}: unknown owner_node {owner_node!r}")

        norm_schemas: List[str] = []
        for s_ref in schema_refs:
            try:
                resolved = resolve_inside_root(s_ref, repo_root, field="schemas", source=rel)
            except SpecGuardError as exc:
                errors.append(f"[Capabilities] {exc}")
                continue
            s_rel = resolved.relative_to(root_res).as_posix()
            if not resolved.is_file():
                errors.append(f"[Capabilities] {rel}: referenced schema does not exist: {s_ref!r}")
            elif s_rel not in schemas_by_path:
                errors.append(f"[Capabilities] {rel}: schema {s_ref!r} is not a validated spec schema")
            norm_schemas.append(s_rel)

        norm_contracts: List[str] = []
        for c_ref in contract_refs:
            try:
                resolved = resolve_inside_root(c_ref, repo_root, field="contracts", source=rel)
            except SpecGuardError as exc:
                errors.append(f"[Capabilities] {exc}")
                continue
            c_rel = resolved.relative_to(root_res).as_posix()
            if not resolved.is_file():
                errors.append(f"[Capabilities] {rel}: referenced contract does not exist: {c_ref!r}")
            else:
                contracts.add(c_rel)
            norm_contracts.append(c_rel)

        for req_h in CAP_REQUIRED_HEADINGS:
            if req_h not in parsed.headings:
                errors.append(f"[Capabilities] {rel}: missing required body heading {req_h!r}")

        caps[cid] = {
            "id": cid,
            "path": rel,
            "title": title,
            "status": status,
            "owner_node": owner_node,
            "tier": tier,
            "schemas": sorted(set(norm_schemas)),
            "decisions": sorted(set(decision_refs)),
            "contracts": sorted(set(norm_contracts)),
            "source_issues": sorted(set(source_issues)),
            "source_prs": sorted(set(source_prs)),
        }

    return caps, contracts


def _validate_decisions(
    spec_path: Path,
    repo_root: Path,
    spec_rel: str,
    ledger_run_ids: Optional[Set[str]],
    errors: List[str],
) -> Dict[str, Dict[str, Any]]:
    dec_dir = spec_path / "decisions"
    try:
        resolved_dir, _ = _ensure_path_inside_root(dec_dir, repo_root, source=f"{spec_rel}/decisions")
    except SpecGuardError as exc:
        errors.append(f"[Decisions] {exc}")
        return {}
    if not resolved_dir.is_dir():
        errors.append(f"[Decisions] Missing directory {spec_rel}/decisions")
        return {}

    decs: Dict[str, Dict[str, Any]] = {}
    for dec_file in sorted(resolved_dir.glob("DEC-*.md")):
        try:
            resolved_dec, rel = _ensure_path_inside_root(
                dec_file, repo_root, source=f"{spec_rel}/decisions/{dec_file.name}"
            )
            raw = resolved_dec.read_text(encoding="utf-8")
            parsed = parse_yaml_subset_frontmatter(raw, source=rel)
        except (OSError, UnicodeDecodeError, SpecGuardError) as exc:
            errors.append(f"[Decisions] {exc}")
            continue

        fm = parsed.frontmatter
        missing_keys = [k for k in DEC_REQUIRED_FRONTMATTER_KEYS if k not in fm]
        if missing_keys:
            errors.append(f"[Decisions] {rel}: missing required frontmatter keys {missing_keys}")
            continue

        ok_id, did = _collect_field(_require_nonempty_str, fm["id"], field="id", source=rel, errors=errors, prefix="[Decisions]", default="")
        ok_title, title = _collect_field(_require_nonempty_str, fm["title"], field="title", source=rel, errors=errors, prefix="[Decisions]", default="")
        ok_status, status = _collect_field(_require_nonempty_str, fm["status"], field="status", source=rel, errors=errors, prefix="[Decisions]", default="")
        ok_ev, evidence_refs = _collect_field(_require_str_list, fm["evidence_refs"], field="evidence_refs", source=rel, allow_empty=False, errors=errors, prefix="[Decisions]", default=[])
        ok_rt, reopen_triggers = _collect_field(_require_str_list, fm["reopen_triggers"], field="reopen_triggers", source=rel, allow_empty=False, errors=errors, prefix="[Decisions]", default=[])
        ok_anti, anti_specs = _collect_field(_require_str_list, fm["anti_specs"], field="anti_specs", source=rel, errors=errors, prefix="[Decisions]", default=[])
        ok_caps, cap_refs = _collect_field(_require_str_list, fm["capabilities"], field="capabilities", source=rel, errors=errors, prefix="[Decisions]", default=[])
        ok_issues, source_issues = _collect_field(_normalize_ref_list, fm["source_issues"], field="source_issues", source=rel, errors=errors, prefix="[Decisions]", default=[])
        ok_prs, source_prs = _collect_field(_normalize_ref_list, fm["source_prs"], field="source_prs", source=rel, errors=errors, prefix="[Decisions]", default=[])
        if not all([ok_id, ok_title, ok_status, ok_ev, ok_rt, ok_anti, ok_caps, ok_issues, ok_prs]):
            for req_h in DEC_REQUIRED_HEADINGS:
                if req_h not in parsed.headings:
                    errors.append(f"[Decisions] {rel}: missing required body heading {req_h!r}")
            continue

        if did != dec_file.stem:
            errors.append(f"[Decisions] {rel}: id {did!r} must match filename stem {dec_file.stem!r}")
        if did in decs:
            errors.append(f"[Decisions] {rel}: duplicate decision id {did!r}")
            continue
        if status not in VALID_DECISION_STATUSES:
            errors.append(
                f"[Decisions] {rel}: invalid status {status!r}; allowed={sorted(VALID_DECISION_STATUSES)}"
            )

        if ledger_run_ids is not None:
            for ref in evidence_refs:
                if ref not in ledger_run_ids:
                    errors.append(f"[Decisions] {rel}: evidence_ref {ref!r} not found in ledger run_ids")

        for req_h in DEC_REQUIRED_HEADINGS:
            if req_h not in parsed.headings:
                errors.append(f"[Decisions] {rel}: missing required body heading {req_h!r}")

        decs[did] = {
            "id": did,
            "path": rel,
            "title": title,
            "status": status,
            "evidence_refs": sorted(set(evidence_refs)),
            "reopen_triggers": list(reopen_triggers),
            "anti_specs": list(anti_specs),
            "capabilities": sorted(set(cap_refs)),
            "source_issues": sorted(set(source_issues)),
            "source_prs": sorted(set(source_prs)),
        }

    return decs


def _validate_cross_links(
    nodes_by_id: Mapping[str, Mapping[str, Any]],
    caps: Mapping[str, Mapping[str, Any]],
    decs: Mapping[str, Mapping[str, Any]],
    errors: List[str],
) -> None:
    # Node <-> Capability symmetry
    for nid, node in sorted(nodes_by_id.items()):
        for cid in node["capabilities"]:
            if cid not in caps:
                errors.append(f"[CrossLink] Node {nid!r} references unknown capability {cid!r}")
            elif caps[cid]["owner_node"] != nid:
                errors.append(
                    f"[CrossLink] Node {nid!r} lists capability {cid!r}, "
                    f"but {cid!r} has owner_node={caps[cid]['owner_node']!r}"
                )

    for cid, cap in sorted(caps.items()):
        owner = cap["owner_node"]
        if owner in nodes_by_id and cid not in nodes_by_id[owner]["capabilities"]:
            errors.append(
                f"[CrossLink] Capability {cid!r} declares owner_node={owner!r}, "
                f"but node {owner!r} omits {cid!r} from capabilities"
            )
        for did in cap["decisions"]:
            if did not in decs:
                errors.append(f"[CrossLink] Capability {cid!r} references unknown decision {did!r}")
            elif cid not in decs[did]["capabilities"]:
                errors.append(
                    f"[CrossLink] Capability {cid!r} references decision {did!r}, "
                    f"but {did!r} omits {cid!r} from capabilities"
                )

    for did, dec in sorted(decs.items()):
        for cid in dec["capabilities"]:
            if cid not in caps:
                errors.append(f"[CrossLink] Decision {did!r} references unknown capability {cid!r}")
            elif did not in caps[cid]["decisions"]:
                errors.append(
                    f"[CrossLink] Decision {did!r} references capability {cid!r}, "
                    f"but {cid!r} omits {did!r} from decisions"
                )


def _load_ledger_run_ids(ledger_path: Path, errors: List[str]) -> Optional[Set[str]]:
    if not ledger_path.is_file():
        errors.append(f"[Ledger] Ledger file does not exist: {ledger_path}")
        return None
    try:
        rows = load_ledger_entries(ledger_path)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
        errors.append(f"[Ledger] Failed reading ledger {ledger_path}: {exc}")
        return None
    return {str(row["run_id"]).strip() for row in rows}


def _build_coverage(
    caps: Mapping[str, Mapping[str, Any]],
    decs: Mapping[str, Mapping[str, Any]],
) -> Dict[str, Any]:
    issue_map: Dict[str, Dict[str, List[str]]] = {}
    pr_map: Dict[str, Dict[str, List[str]]] = {}

    def _record(target: Dict[str, Dict[str, List[str]]], ref: str, kind: str, item_id: str) -> None:
        bucket = target.setdefault(ref, {"capabilities": [], "decisions": []})
        if item_id not in bucket[kind]:
            bucket[kind].append(item_id)

    for cid, cap in sorted(caps.items()):
        for issue_ref in cap["source_issues"]:
            _record(issue_map, issue_ref, "capabilities", cid)
        for pr_ref in cap["source_prs"]:
            _record(pr_map, pr_ref, "capabilities", cid)

    for did, dec in sorted(decs.items()):
        for issue_ref in dec["source_issues"]:
            _record(issue_map, issue_ref, "decisions", did)
        for pr_ref in dec["source_prs"]:
            _record(pr_map, pr_ref, "decisions", did)

    for mapping in (issue_map, pr_map):
        for bucket in mapping.values():
            bucket["capabilities"].sort()
            bucket["decisions"].sort()

    sorted_issues = sorted(issue_map.keys())
    sorted_prs = sorted(pr_map.keys())
    return {
        "source_issues": sorted_issues,
        "source_prs": sorted_prs,
        "issue_count": len(sorted_issues),
        "pr_count": len(sorted_prs),
        "issues": {k: issue_map[k] for k in sorted_issues},
        "prs": {k: pr_map[k] for k in sorted_prs},
    }


def validate_spec(
    repo_root: Path,
    *,
    spec_dir: str = "spec",
    ledger_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """Validate all 5 layers of `spec/` fail-closed and return structured spec state."""
    root = Path(repo_root).resolve()
    errors: List[str] = []

    try:
        spec_path = resolve_inside_root(spec_dir, root, field="spec_dir", source="CLI")
    except SpecGuardError as exc:
        return {
            "ok": False,
            "errors": [f"[SpecDir] {exc}"],
            "repo_root": root.as_posix(),
            "spec_dir": spec_dir,
        }

    if not spec_path.is_dir():
        return {
            "ok": False,
            "errors": [f"[SpecDir] Spec directory does not exist: {spec_path.relative_to(root).as_posix()}"],
            "repo_root": root.as_posix(),
            "spec_dir": spec_path.relative_to(root).as_posix(),
        }

    spec_rel = spec_path.relative_to(root).as_posix()
    ledger_run_ids: Optional[Set[str]] = None
    if ledger_path is not None:
        ledger_run_ids = _load_ledger_run_ids(Path(ledger_path).resolve(), errors)

    nodes_by_id = _validate_system_graph(spec_path, root, spec_rel, errors)
    schemas_by_path = _validate_schemas(spec_path, root, spec_rel, errors)
    caps, contracts = _validate_capabilities(spec_path, root, spec_rel, nodes_by_id, schemas_by_path, errors)
    decs = _validate_decisions(spec_path, root, spec_rel, ledger_run_ids, errors)

    contracts_dir = spec_path / "contracts"
    if contracts_dir.exists() or contracts_dir.is_symlink():
        try:
            resolved_contracts_dir, _ = _ensure_path_inside_root(
                contracts_dir, root, source=f"{spec_rel}/contracts"
            )
            if resolved_contracts_dir.is_dir():
                for cf in sorted(resolved_contracts_dir.iterdir()):
                    if cf.name.startswith("."):
                        continue
                    try:
                        resolved_cf, rel_cf = _ensure_path_inside_root(
                            cf, root, source=f"{spec_rel}/contracts/{cf.name}"
                        )
                    except SpecGuardError as exc:
                        errors.append(f"[Contracts] {exc}")
                        continue
                    if resolved_cf.is_file():
                        contracts.add(rel_cf)
        except SpecGuardError as exc:
            errors.append(f"[Contracts] {exc}")

    _validate_cross_links(nodes_by_id, caps, decs, errors)
    coverage = _build_coverage(caps, decs)

    return {
        "ok": not errors,
        "errors": errors,
        "repo_root": root.as_posix(),
        "spec_dir": spec_rel,
        "nodes": {k: nodes_by_id[k] for k in sorted(nodes_by_id)},
        "schemas": {k: schemas_by_path[k] for k in sorted(schemas_by_path)},
        "capabilities": {k: caps[k] for k in sorted(caps)},
        "decisions": {k: decs[k] for k in sorted(decs)},
        "contracts": sorted(contracts),
        "coverage": coverage,
    }


def _md_cell(val: str) -> str:
    return val.replace("|", "\\|").replace("\n", " ").strip()


def render_compiled_index(validated: Mapping[str, Any]) -> Tuple[str, str]:
    """Deterministically render `(spec_graph.json, SPEC_INDEX.md)` strings from validated spec state."""
    if not validated.get("ok"):
        raise SpecGuardError("Cannot compile index from invalid spec state")

    nodes = [validated["nodes"][k] for k in sorted(validated["nodes"])]
    schemas = [validated["schemas"][k] for k in sorted(validated["schemas"])]
    capabilities = [validated["capabilities"][k] for k in sorted(validated["capabilities"])]
    decisions = [validated["decisions"][k] for k in sorted(validated["decisions"])]
    contracts = list(validated["contracts"])
    coverage = validated["coverage"]

    anti_specs: List[Dict[str, str]] = []
    for dec in decisions:
        for anti in dec["anti_specs"]:
            anti_specs.append({"decision_id": dec["id"], "status": dec["status"], "anti_spec": anti})
    anti_specs.sort(key=lambda item: (item["decision_id"], item["anti_spec"]))

    graph_payload = {
        "schema_version": "1.0",
        "spec_dir": validated["spec_dir"],
        "nodes": nodes,
        "schemas": schemas,
        "capabilities": capabilities,
        "decisions": decisions,
        "contracts": contracts,
        "anti_specs": anti_specs,
        "coverage": coverage,
    }
    graph_json = json.dumps(graph_payload, indent=2, sort_keys=True, ensure_ascii=True, allow_nan=False) + "\n"

    lines: List[str] = [
        "# Clean-Room Specification Index",
        "",
        "> Deterministic compiled index generated by `rule0/spec.py --compile-index`. Do not edit by hand.",
        "",
        "## System Nodes",
        "",
        "| ID | Name | Tier | Depends On | Forbidden Deps | Capabilities | Purpose |",
        "| :--- | :--- | :--- | :--- | :--- | :--- | :--- |",
    ]
    for node in nodes:
        lines.append(
            f"| `{_md_cell(node['id'])}` | {_md_cell(node['name'])} | `{_md_cell(node['tier'])}` | "
            f"{_md_cell(', '.join(node['depends_on']) or '-')} | "
            f"{_md_cell(', '.join(node['forbidden_deps']) or '-')} | "
            f"{_md_cell(', '.join(node['capabilities']) or '-')} | {_md_cell(node['purpose'])} |"
        )

    lines.extend(
        [
            "",
            "## Schemas",
            "",
            "| Path | Title | Type | Properties |",
            "| :--- | :--- | :--- | :--- |",
        ]
    )
    for sch in schemas:
        lines.append(
            f"| `{_md_cell(sch['path'])}` | {_md_cell(sch['title'])} | `{_md_cell(sch['type'])}` | "
            f"{_md_cell(', '.join(sch['properties']) or '-')} |"
        )

    lines.extend(
        [
            "",
            "## Capabilities",
            "",
            "| ID | Title | Status | Owner Node | Tier | Schemas | Decisions | Contracts |",
            "| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |",
        ]
    )
    for cap in capabilities:
        lines.append(
            f"| `{_md_cell(cap['id'])}` | {_md_cell(cap['title'])} | `{_md_cell(cap['status'])}` | "
            f"`{_md_cell(cap['owner_node'])}` | `{_md_cell(cap['tier'])}` | "
            f"{_md_cell(', '.join(cap['schemas']) or '-')} | "
            f"{_md_cell(', '.join(cap['decisions']) or '-')} | "
            f"{_md_cell(', '.join(cap['contracts']) or '-')} |"
        )

    lines.extend(
        [
            "",
            "## Decisions & Reopen Triggers",
            "",
            "| ID | Title | Status | Capabilities | Evidence Refs | Reopen Triggers |",
            "| :--- | :--- | :--- | :--- | :--- | :--- |",
        ]
    )
    for dec in decisions:
        lines.append(
            f"| `{_md_cell(dec['id'])}` | {_md_cell(dec['title'])} | `{_md_cell(dec['status'])}` | "
            f"{_md_cell(', '.join(dec['capabilities']) or '-')} | "
            f"{_md_cell(', '.join(dec['evidence_refs']))} | "
            f"{_md_cell('; '.join(dec['reopen_triggers']))} |"
        )

    lines.extend(
        [
            "",
            "## Anti-Spec Registry",
            "",
            "| Decision ID | Status | Anti-Spec (Do Not Rebuild) |",
            "| :--- | :--- | :--- |",
        ]
    )
    for anti in anti_specs:
        lines.append(
            f"| `{_md_cell(anti['decision_id'])}` | `{_md_cell(anti['status'])}` | "
            f"{_md_cell(anti['anti_spec'])} |"
        )

    lines.extend(
        [
            "",
            "## Historical PR / Issue Reconstruction Traceability",
            "",
            "| Source Type | Ref | Capabilities | Decisions |",
            "| :--- | :--- | :--- | :--- |",
        ]
    )
    for issue_ref in coverage["source_issues"]:
        bucket = coverage["issues"][issue_ref]
        lines.append(
            f"| `issue` | `{_md_cell(issue_ref)}` | "
            f"{_md_cell(', '.join(bucket['capabilities']) or '-')} | "
            f"{_md_cell(', '.join(bucket['decisions']) or '-')} |"
        )
    for pr_ref in coverage["source_prs"]:
        bucket = coverage["prs"][pr_ref]
        lines.append(
            f"| `pr` | `{_md_cell(pr_ref)}` | "
            f"{_md_cell(', '.join(bucket['capabilities']) or '-')} | "
            f"{_md_cell(', '.join(bucket['decisions']) or '-')} |"
        )

    lines.append("")
    return graph_json, "\n".join(lines)


def compile_index(
    repo_root: Path,
    *,
    spec_dir: str = "spec",
    ledger_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """Validate `spec/` and deterministically write `spec/spec_graph.json` and `spec/SPEC_INDEX.md`."""
    validated = validate_spec(repo_root, spec_dir=spec_dir, ledger_path=ledger_path)
    if not validated["ok"]:
        return {"ok": False, "errors": validated["errors"], "written": []}

    root = Path(repo_root).resolve()
    spec_path = root / validated["spec_dir"]
    graph_json, index_md = render_compiled_index(validated)
    try:
        graph_out, graph_rel = _ensure_path_inside_root(
            spec_path / "spec_graph.json", root, source=f"{validated['spec_dir']}/spec_graph.json"
        )
        index_out, index_rel = _ensure_path_inside_root(
            spec_path / "SPEC_INDEX.md", root, source=f"{validated['spec_dir']}/SPEC_INDEX.md"
        )
    except SpecGuardError as exc:
        return {"ok": False, "errors": [f"[CompileIndex] {exc}"], "written": []}

    graph_out.write_text(graph_json, encoding="utf-8")
    index_out.write_text(index_md, encoding="utf-8")
    return {
        "ok": True,
        "errors": [],
        "written": [graph_rel, index_rel],
    }


def check_index_fresh(
    repo_root: Path,
    *,
    spec_dir: str = "spec",
    ledger_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """Fail closed if `spec/spec_graph.json` or `spec/SPEC_INDEX.md` is missing or stale."""
    validated = validate_spec(repo_root, spec_dir=spec_dir, ledger_path=ledger_path)
    if not validated["ok"]:
        return {"ok": False, "errors": validated["errors"], "stale_files": []}

    root = Path(repo_root).resolve()
    spec_path = root / validated["spec_dir"]
    expected_json, expected_md = render_compiled_index(validated)

    errors: List[str] = []
    stale: List[str] = []
    for fname, expected in (("spec_graph.json", expected_json), ("SPEC_INDEX.md", expected_md)):
        candidate = spec_path / fname
        fallback_rel = f"{validated['spec_dir']}/{fname}"
        try:
            fpath, rel = _ensure_path_inside_root(candidate, root, source=fallback_rel)
        except SpecGuardError as exc:
            stale.append(fallback_rel)
            errors.append(f"[IndexFreshness] {exc}")
            continue
        if not fpath.is_file():
            stale.append(rel)
            errors.append(f"[IndexFreshness] Missing compiled index file: {rel}")
            continue
        try:
            actual = fpath.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            stale.append(rel)
            errors.append(f"[IndexFreshness] Unreadable compiled index file {rel}: {exc}")
            continue
        if actual != expected:
            stale.append(rel)
            errors.append(f"[IndexFreshness] Stale compiled index file (re-run --compile-index): {rel}")

    return {"ok": not errors, "errors": errors, "stale_files": stale}


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="rule0 Spec-Driven Iterative Development (SDID) Guard & Index Compiler")
    parser.add_argument("--repo-root", type=str, default=".", help="Target repository root")
    parser.add_argument("--spec-dir", type=str, default="spec", help="Spec directory relative to --repo-root")
    parser.add_argument("--check", action="store_true", help="Validate all 5 clean-room spec layers fail-closed")
    parser.add_argument("--compile-index", action="store_true", help="Write spec_graph.json and SPEC_INDEX.md")
    parser.add_argument("--check-index-fresh", action="store_true", help="Verify compiled index files match spec/")
    parser.add_argument("--ledger-path", type=str, default=None, help="Optional JSONL experiment ledger path")
    parser.add_argument("--coverage-report", action="store_true", help="Report reconstructed source_issues/source_prs")
    parser.add_argument("--json", action="store_true", help="Emit structured JSON output")
    args = parser.parse_args(argv)

    if not any([args.check, args.compile_index, args.check_index_fresh, args.coverage_report]):
        parser.error("Specify at least one action: --check, --compile-index, --check-index-fresh, or --coverage-report")

    root = Path(args.repo_root).resolve()
    ledger = Path(args.ledger_path).resolve() if args.ledger_path else None
    exit_code = 0
    json_payload: Dict[str, Any] = {"ok": True}

    if args.check or args.coverage_report:
        res = validate_spec(root, spec_dir=args.spec_dir, ledger_path=ledger)
        if not res["ok"]:
            exit_code = 1
        if args.check:
            if args.json:
                json_payload["check"] = {
                    "ok": res["ok"],
                    "errors": res["errors"],
                    "counts": {
                        "nodes": len(res.get("nodes", {})),
                        "schemas": len(res.get("schemas", {})),
                        "capabilities": len(res.get("capabilities", {})),
                        "decisions": len(res.get("decisions", {})),
                        "contracts": len(res.get("contracts", [])),
                    },
                }
            else:
                if res["ok"]:
                    print(
                        f"OK: {len(res['nodes'])} nodes, {len(res['schemas'])} schemas, "
                        f"{len(res['capabilities'])} capabilities, {len(res['decisions'])} decisions validated in {res['spec_dir']}"
                    )
                else:
                    for err in res["errors"]:
                        print(f"SPEC VIOLATION: {err}")

        if args.coverage_report:
            cov = res.get("coverage", {"source_issues": [], "source_prs": [], "issue_count": 0, "pr_count": 0})
            if args.json:
                json_payload["coverage_report"] = {"ok": res["ok"], "errors": res["errors"], **cov}
            else:
                if not res["ok"] and not args.check:
                    for err in res["errors"]:
                        print(f"SPEC VIOLATION: {err}")
                print(
                    f"Coverage: {cov['issue_count']} source_issues {cov['source_issues']}, "
                    f"{cov['pr_count']} source_prs {cov['source_prs']}"
                )

    if args.compile_index:
        comp = compile_index(root, spec_dir=args.spec_dir, ledger_path=ledger)
        if not comp["ok"]:
            exit_code = 1
        if args.json:
            json_payload["compile_index"] = comp
        else:
            if comp["ok"]:
                print(f"Compiled index files: {', '.join(comp['written'])}")
            else:
                for err in comp["errors"]:
                    print(f"SPEC VIOLATION: {err}")

    if args.check_index_fresh:
        fresh = check_index_fresh(root, spec_dir=args.spec_dir, ledger_path=ledger)
        if not fresh["ok"]:
            exit_code = 1
        if args.json:
            json_payload["check_index_fresh"] = fresh
        else:
            if fresh["ok"]:
                print("OK: spec_graph.json and SPEC_INDEX.md are fresh.")
            else:
                for err in fresh["errors"]:
                    print(f"INDEX STALE: {err}")

    if args.json:
        json_payload["ok"] = exit_code == 0
        print(json.dumps(json_payload, indent=2, ensure_ascii=True, allow_nan=False))

    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
