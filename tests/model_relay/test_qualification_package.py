"""Prepare the tested native workflow for review without granting Linux admission."""

import json

import pytest

qualification = pytest.importorskip("taskvalet.swarm_host.mixed_qualification")


def test_candidate_preserves_tested_run_and_exposes_real_gaps(
    coordination_trial, candidate_inputs, tmp_path
):
    """Compilation preserves bindings, limits and clocks with no model or job dispatch."""
    from .coordination_native import make_budget
    from .qualification_package import prepare_candidate

    trial = coordination_trial
    budget = make_budget(trial, prepare_only=True)
    before = budget.ledger.snapshot()
    ledger_path = budget.ledger._directory / "state.sqlite3"
    ledger_bytes = ledger_path.read_bytes()
    candidate, report = prepare_candidate(
        trial, budget, tmp_path / "candidate", candidate_inputs
    )
    assert candidate.spec == budget.spec
    assert budget.ledger.snapshot() == before
    assert ledger_path.read_bytes() == ledger_bytes
    assert before["calls"] == 0 and before["state"] == "prepared"
    assert trial.fixture.synthetic_jobs == 0
    assert report["missing_artifacts"] == [
        "coding_binary",
        "glitnir_core_wheel",
        "glitnir_worker_wheel",
        "member_policy",
        "model_adapter",
        "qualification_driver",
    ]
    assert not report["bundle_complete"] and not report["launch_allowed"]
    assert len(report["pending_cases"]) == 12
    saved = qualification.MixedHostCandidate.model_validate_json(
        (tmp_path / "candidate/candidate.json").read_bytes()
    )
    assert saved.digest == candidate.digest
    assert "credential" not in json.dumps(candidate.model_dump(mode="json"))


def test_resource_snapshots_include_references_and_preserve_installed_bytes(
    coordination_trial, candidate_inputs, tmp_path
):
    """The skill artifact contains every referenced resource and presets retain exact bytes."""
    import base64
    from importlib.resources import files

    from .coordination_native import make_budget
    from .qualification_package import prepare_candidate

    budget = make_budget(coordination_trial, prepare_only=True)
    root = tmp_path / "candidate"
    prepare_candidate(coordination_trial, budget, root, candidate_inputs)
    skill = json.loads((root / "coding_skill.artifact").read_bytes())["files"]
    for path in [
        "taskvalet-research/SKILL.md",
        "taskvalet-research/references/swarm-members.md",
        "taskvalet-research/references/participation.md",
        "taskvalet-grind/references/task-format.md",
    ]:
        assert (
            base64.b64decode(skill[path])
            == files("taskvalet").joinpath("skills", path).read_bytes()
        )
    presets = json.loads((root / "preset_bundle.artifact").read_bytes())[
        "files"
    ]
    for name in ["researcher.json", "collaborator.json", "reviewer.json"]:
        assert (
            base64.b64decode(presets[name])
            == files("taskvalet").joinpath("presets", name).read_bytes()
        )


@pytest.mark.parametrize("drift", ["spec", "bindings"])
def test_compiler_refuses_mismatched_original_inputs(
    coordination_trial, candidate_inputs, tmp_path, drift
):
    """Preparation cannot label another specification as the tested original."""
    from dataclasses import replace

    from .coordination_native import make_budget
    from .qualification_package import prepare_candidate

    trial = coordination_trial
    budget = make_budget(trial, prepare_only=True)
    if drift == "spec":
        budget.spec = budget.spec.model_copy(
            update={"budget_micro_usd": budget.spec.budget_micro_usd + 1}
        )
    else:
        trial.bindings["reviewer"] = replace(
            trial.bindings["reviewer"], actor="agent/foreign"
        )
    with pytest.raises(ValueError):
        prepare_candidate(
            trial, budget, tmp_path / "candidate", candidate_inputs
        )
    assert not (tmp_path / "candidate").exists()


@pytest.mark.parametrize("kind", ["symlink", "fifo"])
def test_compiler_never_blocks_on_replaced_wheel_inputs(
    coordination_trial, candidate_inputs, tmp_path, kind
):
    """Input copying uses the same opened, bounded regular file rather than stat/read races."""
    import os

    from .coordination_native import make_budget
    from .qualification_package import prepare_candidate

    source = tmp_path / "unsafe-input"
    if kind == "symlink":
        source.symlink_to(candidate_inputs["hugin_wheel"])
    else:
        os.mkfifo(source, mode=0o600)
    inputs = {**candidate_inputs, "hugin_wheel": source}
    budget = make_budget(coordination_trial, prepare_only=True)
    with pytest.raises((OSError, ValueError)):
        prepare_candidate(
            coordination_trial, budget, tmp_path / "candidate", inputs
        )


def test_candidate_preparation_never_overwrites_a_prior_package(
    coordination_trial, candidate_inputs, tmp_path
):
    """A changed artifact cannot silently rebaseline an existing candidate directory."""
    from .coordination_native import make_budget
    from .qualification_package import prepare_candidate

    trial = coordination_trial
    budget = make_budget(trial, prepare_only=True)
    root = tmp_path / "candidate"
    first, _ = prepare_candidate(trial, budget, root, candidate_inputs)
    with pytest.raises(FileExistsError):
        prepare_candidate(trial, budget, root, candidate_inputs)
    assert (
        qualification.MixedHostCandidate.model_validate_json(
            (root / "candidate.json").read_bytes()
        ).digest
        == first.digest
    )


def test_compiler_can_pin_both_explicit_split_wheel_inputs(
    coordination_trial, split_candidate_inputs, tmp_path
):
    """Both worker artifacts can be carried into later installed service preparation."""
    from .coordination_native import make_budget
    from .qualification_package import prepare_candidate

    budget = make_budget(coordination_trial, prepare_only=True)
    before = budget.ledger.snapshot()
    candidate, report = prepare_candidate(
        coordination_trial,
        budget,
        tmp_path / "split-candidate",
        split_candidate_inputs,
    )
    assert {"glitnir_core_wheel", "glitnir_worker_wheel"} <= {
        pin.role for pin in candidate.artifacts
    }
    assert "glitnir_core_wheel" not in report["missing_artifacts"]
    assert "glitnir_worker_wheel" not in report["missing_artifacts"]
    assert "coding_binary" in report["missing_artifacts"]
    assert not report["bundle_complete"] and not report["launch_allowed"]
    assert budget.ledger.snapshot() == before and before["calls"] == 0
    assert coordination_trial.fixture.synthetic_jobs == 0
