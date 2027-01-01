"""Aggregating read model — the single, canonical-correct shaping of a workspace
into plain dicts for viewers, reports and MCP readers.

Two pure functions over a :class:`~viva_workspace.WorkspacePaths`:

* :func:`overview` — project name, investigations (question, members, saved next
  action) and a one-line-per-study roll-up (status, run count, gate).
* :func:`inspect` — one study in full: question/hypothesis/objective, acceptance
  criteria, findings, per-run grades, declared artifact paths, and the
  authoritative study-level outcomes.

Authority is the LOCKED logic in :mod:`viva_workspace.outcomes`: the study-level
grades are :func:`canonical_outcomes` of the canonical run (an explicit
``canonical: true`` beats a newer completed run), and the study gate is
``pipeline_gate.gate_status``. vivarium-workbench and viva-chat had each grown
their own reader over the same ``study.yaml``; two readers of one schema drift,
so this is the one they share.

Deliberately stdlib + pyyaml only — no AI / process_bigraph / web deps — so the
AI-free workbench can depend on it (see the package docstring).
"""
from __future__ import annotations

from pathlib import Path
from typing import Optional

import yaml

from .outcomes import canonical_outcomes, canonical_run
from .paths import WorkspacePaths

FORMAT = "viva-workspace/readmodel-1"

_MAX_YAML_BYTES = 8_000_000


def _read_mapping(path: Path) -> dict:
    """Load a YAML mapping, guarding against oversized or non-mapping files."""
    if path.stat().st_size > _MAX_YAML_BYTES:
        raise ValueError(f"Oversized YAML: {path.name}")
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if not isinstance(data, dict):
        raise ValueError(f"Expected a mapping in {path.name}")
    return data


def _rel(paths: WorkspacePaths, p: Path) -> str:
    """Workspace-root-relative POSIX path string."""
    return p.resolve().relative_to(paths.root.resolve()).as_posix()


def _gate(study: dict) -> str:
    """The study's computed gate: ``pipeline_gate.gate_status`` is authoritative,
    with the canonical 6-axis ``gate_status`` as fallback, else ``unassessed``."""
    pg = study.get("pipeline_gate")
    if isinstance(pg, dict) and pg.get("gate_status"):
        return pg["gate_status"]
    return study.get("gate_status") or "unassessed"


def _workspace_name(paths: WorkspacePaths) -> str:
    wy = paths.root / "workspace.yaml"
    try:
        return _read_mapping(wy).get("name") or paths.root.name
    except (FileNotFoundError, ValueError):
        return paths.root.name


def _iter_studies(paths: WorkspacePaths):
    """Yield ``(folder, study_dict)`` for every study dir, skipping any whose
    ``study.yaml`` is absent or unreadable."""
    for folder in paths.iter_study_dirs():
        spec = folder / "study.yaml"
        if not spec.is_file():
            continue
        yield folder, _read_mapping(spec)


def overview(paths: WorkspacePaths, *, project: Optional[str] = None) -> dict:
    """Roll the workspace up to a single dict: ``{format, project,
    investigations, studies}``. ``project`` overrides the workspace.yaml name."""
    investigations = []
    for inv_yaml in sorted(paths.investigations.glob("*/investigation.yaml")):
        spec = _read_mapping(inv_yaml)
        cycle = spec.get("cycle_state") or {}
        investigations.append(
            {
                "name": spec.get("name", inv_yaml.parent.name),
                "question": spec.get("question"),
                "members": spec.get("studies", []),
                "next_action": cycle.get("next_action") or spec.get("saved_next"),
            }
        )

    studies = []
    for folder, study in _iter_studies(paths):
        studies.append(
            {
                "name": study.get("name", folder.name),
                "path": _rel(paths, folder),
                "question": study.get("question"),
                "status": study.get("status"),
                "runs": len(study.get("runs") or []),
                "computed_gate": _gate(study),
            }
        )

    return {
        "format": FORMAT,
        "project": project or _workspace_name(paths),
        "investigations": investigations,
        "studies": sorted(studies, key=lambda s: s["path"]),
    }


def _match_study(paths: WorkspacePaths, name: str):
    """Resolve ``name`` (a study's ``name``, folder-relative path, or study.yaml
    relative path) to exactly one ``(folder, study_dict)``; raise otherwise."""
    matches = []
    for folder, study in _iter_studies(paths):
        ident = {
            study.get("name", folder.name),
            _rel(paths, folder),
            _rel(paths, folder / "study.yaml"),
        }
        if name in ident:
            matches.append((folder, study))
    if len(matches) != 1:
        raise ValueError(
            f"Unknown or ambiguous study: {name!r} (matched {len(matches)}). "
            "Supply a study name or its folder path from overview()."
        )
    return matches[0]


def inspect(paths: WorkspacePaths, name: str) -> dict:
    """One study in full. ``outcomes`` is the authoritative study-level grade set
    (``canonical_outcomes`` of the canonical run); each entry in ``runs`` carries
    its OWN ``outcomes`` under ``grades``."""
    folder, study = _match_study(paths, name)

    artifacts = []
    for item in study.get("embed_visualizations") or []:
        if isinstance(item, dict) and item.get("path"):
            ap = folder / item["path"]
            artifacts.append(
                {
                    "path": _rel(paths, ap),
                    "exists": ap.is_file(),
                    "description": item.get("description"),
                }
            )

    canon = canonical_run(study)
    canon_name = (canon or {}).get("name")
    runs = []
    for r in study.get("runs") or []:
        runs.append(
            {
                "name": r.get("name"),
                "revision": r.get("model_commit") or r.get("revision") or r.get("composite"),
                "status": r.get("status"),
                "canonical": r is canon,
                "grades": r.get("outcomes") or {},
            }
        )

    return {
        "spec": _rel(paths, folder / "study.yaml"),
        "name": study.get("name", folder.name),
        "question": study.get("question"),
        "hypothesis": study.get("hypothesis"),
        "objective": study.get("objective"),
        "criteria": study.get("tests") or study.get("behavior_tests") or [],
        "findings": study.get("findings") or [],
        "computed_gate": _gate(study),
        "outcomes": canonical_outcomes(study),
        "canonical_run": canon_name,
        "runs": runs,
        "artifacts": artifacts,
    }
