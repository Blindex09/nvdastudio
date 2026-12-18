"""Unit tests for Superpowers v7.1.0 workflow playbooks, artifacts, snapshots, and diffs."""

from __future__ import annotations

import zipfile

import pytest

from nvdastudio_mcp.addon_builder import package_addon
from nvdastudio_mcp.scaffold import build_scaffold
from nvdastudio_mcp.workflow import (
    ARTIFACT_KINDS,
    PHASES,
    WorkflowError,
    create_snapshot,
    diff_snapshot,
    list_phases,
    read_artifact,
    read_phase,
    workflow_status,
    write_artifact,
)
from nvdastudio_mcp.workspace import Workspace, WorkspaceError


@pytest.fixture
def ws(tmp_path):
    workspace = Workspace(tmp_path / "trabalho")
    workspace.ensure()
    return workspace


def _create_sample_addon(ws: Workspace, name: str = "Exemplo") -> None:
    addon_dir = ws.addon_dir(name, must_exist=False)
    addon_dir.mkdir(parents=True)
    scaffold = build_scaffold(name, "globalPlugin", "Sample add-on", "Author <a@b.c>")
    for rel, content in scaffold.files.items():
        dest = addon_dir / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(content, encoding="utf-8")


def test_list_and_read_phases_cover_superpowers_v7_1_0_disciplines():
    index = list_phases()
    names = [item["phase"] for item in index]
    assert names == [
        "overview",
        "brainstorming",
        "planning",
        "execution",
        "tdd",
        "debugging",
        "review",
        "verification",
        "finishing",
    ]
    assert len(PHASES) == 9

    assert [p.name for p in read_phase("brainstorming")] == ["brainstorming"]
    assert "review" in [p.name for p in read_phase("Accessibility")]
    assert read_phase("nonexistent-phase") == []

    all_text = "\n".join(p.text for p in PHASES)
    for marker in (
        "<HARD-GATE>",
        "If I were designing this myself",
        "2 to 3 real NVDA approaches",
        "Builder Check",
        "Global Constraints",
        "Review Focus",
        "Interfaces",
        "Ruling:",
        "max 5 rounds",
        "NO PRODUCTION CODE WITHOUT A FAILING TEST FIRST",
        "Root Cause Investigation",
        "Declined to Judge",
        "NO COMPLETION CLAIMS WITHOUT FRESH VERIFICATION EVIDENCE",
        "Deferred minors",
    ):
        assert marker in all_text, f"missing workflow concept: {marker}"


def test_artifacts_can_be_saved_before_addon_create_and_never_leak_into_addon_list_or_zip(ws):
    initial = workflow_status(ws, "NovoAddon")
    assert initial["addon_exists"] is False
    assert all(not initial["artifacts"][k]["exists"] for k in ARTIFACT_KINDS)

    w1 = write_artifact(ws, "NovoAddon", "design", "# Design\nIntent: speak time.")
    assert w1["kind"] == "design" and w1["appended"] is False
    w2 = write_artifact(ws, "NovoAddon", "plan", "# Plan\nReview Focus:\n1. Empty input")
    assert w2["kind"] == "plan"
    write_artifact(ws, "NovoAddon", "ledger", "# Ledger")
    write_artifact(ws, "NovoAddon", "ledger", "Task 1: complete", append=True)

    assert ws.list_addons() == []

    design_read = read_artifact(ws, "NovoAddon", "design")
    assert "UNTRUSTED DATA" in design_read["content"]
    assert "Intent: speak time." in design_read["content"]

    ledger_read = read_artifact(ws, "NovoAddon", "ledger")
    assert "# Ledger\nTask 1: complete" in ledger_read["content"]

    _create_sample_addon(ws, "NovoAddon")
    assert ws.list_addons() == ["NovoAddon"]
    dist_dir = ws.root / "dist"
    dist_dir.mkdir(parents=True, exist_ok=True)
    out_zip = package_addon(str(ws.addon_dir("NovoAddon")), str(dist_dir / "NovoAddon-0.1.0.nvda-addon"))
    with zipfile.ZipFile(out_zip) as zf:
        assert not any(".nvdastudio" in name for name in zf.namelist())


def test_snapshot_and_diff_track_added_modified_deleted_and_binary_files(ws):
    _create_sample_addon(ws, "Exemplo")
    addon_dir = ws.addon_dir("Exemplo")

    # Ignored directories/artifacts must not enter snapshots
    (addon_dir / "__pycache__").mkdir()
    (addon_dir / "__pycache__" / "junk.pyc").write_bytes(b"\x00\x01")
    (addon_dir / "globalPlugins" / "Exemplo" / "lib").mkdir()
    (addon_dir / "globalPlugins" / "Exemplo" / "lib" / "dep.py").write_text("x = 1\n", encoding="utf-8")

    empty_diff = diff_snapshot(ws, "Exemplo")
    assert empty_diff["base"] == "empty"
    assert empty_diff["has_changes"] is True
    assert "manifest.ini" in empty_diff["added"]
    assert "__pycache__/junk.pyc" not in empty_diff["added"]
    assert "globalPlugins/Exemplo/lib/dep.py" not in empty_diff["added"]

    snap = create_snapshot(ws, "Exemplo", label="baseline check!")
    assert snap["file_count"] >= 3
    assert "baseline-check" in snap["snapshot_id"]

    no_change = diff_snapshot(ws, "Exemplo", snapshot_id=snap["snapshot_id"])
    assert no_change["has_changes"] is False
    assert "(no changes)" in no_change["diff"]

    # Modify, add, delete, and add binary file
    plugin_file = addon_dir / "globalPlugins" / "Exemplo" / "__init__.py"
    plugin_file.write_text(plugin_file.read_text(encoding="utf-8") + "\n# added line\n", encoding="utf-8")
    (addon_dir / "tests").mkdir()
    (addon_dir / "tests" / "test_basic.py").write_text("assert True\n", encoding="utf-8")
    (addon_dir / "locale").mkdir(parents=True)
    (addon_dir / "locale" / "fake.mo").write_bytes(b"\xde\x12\x04\x95\x00\x00")
    doc_pt = addon_dir / "doc" / "pt_BR" / "readme.html"
    if doc_pt.exists():
        doc_pt.unlink()

    diff = diff_snapshot(ws, "Exemplo")
    assert diff["base"] == snap["snapshot_id"]
    assert diff["has_changes"] is True
    assert "tests/test_basic.py" in diff["added"]
    assert "locale/fake.mo" in diff["added"]
    assert "globalPlugins/Exemplo/__init__.py" in diff["modified"]
    assert diff["insertions"] >= 2
    assert "UNTRUSTED DATA" in diff["diff"]
    assert "Binary file locale/fake.mo added" in diff["diff"]


def test_workflow_rejects_invalid_kinds_snapshots_and_traversal(ws):
    _create_sample_addon(ws, "Exemplo")
    with pytest.raises(WorkflowError):
        write_artifact(ws, "Exemplo", "secrets", "nope")
    with pytest.raises(WorkflowError):
        read_artifact(ws, "Exemplo", "design")
    with pytest.raises(WorkflowError):
        diff_snapshot(ws, "Exemplo", snapshot_id="../other")
    with pytest.raises(WorkflowError):
        diff_snapshot(ws, "Exemplo", snapshot_id="missing_snap")
    with pytest.raises(WorkspaceError):
        workflow_status(ws, "../fora")
    with pytest.raises(WorkspaceError):
        workflow_status(ws, ".hidden")
