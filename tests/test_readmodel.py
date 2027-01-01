"""Tests for the aggregating read model (overview / inspect).

The read model is the single, canonical-correct shaping of a workspace's
investigations and studies into plain dicts — the layer vivarium-workbench and
viva-chat each reimplemented. Authority comes from the LOCKED helpers in
``outcomes.py``: the study-level grades are ``canonical_outcomes`` of the
canonical run (an explicit ``canonical: true`` beats a newer completed run), and
the study gate is ``pipeline_gate.gate_status``.
"""
from __future__ import annotations

import pytest
import yaml

from viva_workspace import WorkspacePaths
from viva_workspace import paths as paths_mod
from viva_workspace import readmodel


@pytest.fixture(autouse=True)
def _clear_cache():
    paths_mod._clear_load_cache()
    yield
    paths_mod._clear_load_cache()


def _write(p, data):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(data if isinstance(data, str) else yaml.safe_dump(data), encoding="utf-8")


@pytest.fixture
def ws(tmp_path):
    """A workspace with one investigation, a flat study with two runs (an older
    ``canonical: true`` run and a newer completed run that disagree), and a
    nested study with no gate."""
    _write(tmp_path / "workspace.yaml", {"name": "demo-ws"})

    _write(
        tmp_path / "investigations" / "inv1" / "investigation.yaml",
        {
            "name": "inv1",
            "question": "Does alpha hold?",
            "studies": ["s-alpha", "s-beta"],
            "cycle_state": {"next_action": {"op": "run", "target": "s-alpha"}},
        },
    )

    _write(
        tmp_path / "studies" / "s-alpha" / "study.yaml",
        {
            "name": "s-alpha",
            "question": "Is alpha true?",
            "hypothesis": "alpha scales with beta",
            "objective": "compare alpha against analytic",
            "status": "complete",
            "tests": [{"name": "g1", "status": "passed"}],
            "findings": [{"statement": "alpha confirmed"}],
            "pipeline_gate": {"gate_status": "passed"},
            "embed_visualizations": [
                {"path": "figs/alpha.png", "description": "alpha figure"},
                {"path": "figs/missing.png", "description": "absent figure"},
            ],
            "runs": [
                {
                    "name": "run-old",
                    "status": "completed",
                    "canonical": True,
                    "timestamp": 1.0,
                    "model_commit": "abc123",
                    "outcomes": {"g1": {"result": "PASS", "detail": "older canonical"}},
                },
                {
                    "name": "run-new",
                    "status": "completed",
                    "timestamp": 100.0,
                    "model_commit": "def456",
                    "outcomes": {"g1": {"result": "FAIL", "detail": "newer, not canonical"}},
                },
            ],
        },
    )
    # The figure that exists (the other is deliberately absent).
    _write(tmp_path / "studies" / "s-alpha" / "figs" / "alpha.png", "x")

    _write(
        tmp_path / "investigations" / "inv1" / "studies" / "s-beta" / "study.yaml",
        {"name": "s-beta", "question": "Is beta true?", "status": "planned"},
    )

    return WorkspacePaths.load(tmp_path)


# --- overview --------------------------------------------------------------

def test_overview_project_name_from_workspace_yaml(ws):
    ov = overview = readmodel.overview(ws)
    assert ov["project"] == "demo-ws"
    assert ov["format"] == "viva-workspace/readmodel-1"


def test_overview_project_override(ws):
    assert readmodel.overview(ws, project="Custom")["project"] == "Custom"


def test_overview_investigations(ws):
    inv = readmodel.overview(ws)["investigations"]
    assert len(inv) == 1
    assert inv[0]["name"] == "inv1"
    assert inv[0]["question"] == "Does alpha hold?"
    assert inv[0]["members"] == ["s-alpha", "s-beta"]
    assert inv[0]["next_action"] == {"op": "run", "target": "s-alpha"}


def test_overview_studies_gate_and_runcount(ws):
    studies = readmodel.overview(ws)["studies"]
    by_name = {s["name"]: s for s in studies}
    # s-alpha gate from pipeline_gate.gate_status; two runs.
    assert by_name["s-alpha"]["computed_gate"] == "passed"
    assert by_name["s-alpha"]["runs"] == 2
    # s-beta has no gate -> unassessed; no runs.
    assert by_name["s-beta"]["computed_gate"] == "unassessed"
    assert by_name["s-beta"]["runs"] == 0


def test_overview_studies_sorted_by_path(ws):
    paths = [s["path"] for s in readmodel.overview(ws)["studies"]]
    assert paths == sorted(paths)


# --- inspect: the canonical-correct core -----------------------------------

def test_inspect_study_outcomes_use_canonical_run_not_newest(ws):
    """THE locked-semantics assertion: the older ``canonical: true`` run wins
    over the newer completed run, so study-level outcomes are the older run's."""
    det = readmodel.inspect(ws, "s-alpha")
    assert det["canonical_run"] == "run-old"
    assert det["outcomes"] == {"g1": {"result": "PASS", "detail": "older canonical"}}


def test_inspect_fields(ws):
    det = readmodel.inspect(ws, "s-alpha")
    assert det["question"] == "Is alpha true?"
    assert det["hypothesis"] == "alpha scales with beta"
    assert det["objective"] == "compare alpha against analytic"
    assert det["criteria"] == [{"name": "g1", "status": "passed"}]
    assert det["findings"] == [{"statement": "alpha confirmed"}]
    assert det["computed_gate"] == "passed"
    assert det["spec"].endswith("studies/s-alpha/study.yaml")


def test_inspect_runs_carry_own_grades_and_canonical_flag(ws):
    runs = {r["name"]: r for r in readmodel.inspect(ws, "s-alpha")["runs"]}
    assert runs["run-old"]["canonical"] is True
    assert runs["run-new"]["canonical"] is False
    assert runs["run-old"]["revision"] == "abc123"
    # Each run surfaces its OWN outcomes, not the canonical one's.
    assert runs["run-new"]["grades"] == {"g1": {"result": "FAIL", "detail": "newer, not canonical"}}


def test_inspect_artifacts_existence(ws):
    arts = {a["path"].rsplit("/", 1)[-1]: a for a in readmodel.inspect(ws, "s-alpha")["artifacts"]}
    assert arts["alpha.png"]["exists"] is True
    assert arts["alpha.png"]["description"] == "alpha figure"
    assert arts["missing.png"]["exists"] is False


def test_inspect_by_relative_path(ws):
    # s-beta resolvable by its name and by its relative path.
    by_name = readmodel.inspect(ws, "s-beta")
    by_path = readmodel.inspect(ws, by_name["spec"].rsplit("/study.yaml", 1)[0])
    assert by_path["question"] == by_name["question"] == "Is beta true?"


def test_inspect_unknown_raises(ws):
    with pytest.raises(ValueError):
        readmodel.inspect(ws, "nope")
