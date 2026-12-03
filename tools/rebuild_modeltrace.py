#!/usr/bin/env python3
"""Rebuild the historical ModelTrace bank from pinned ModelTrace main and PR #28 (requires NumPy).

Usage: python3 tools/rebuild_modeltrace.py /path/to/ModelTrace --output /tmp/nerfed-legacy-bank
The checkout must contain both refs (git fetch origin pull/28/head). No inference is run.
"""
import argparse
from collections import defaultdict
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile

MAIN = "6cd4a8ff0f3f4e49d6d6969dd2fbadfa1569fde2"
PR = "1369ca7afca83db354eac5752d1e23f51bafd1b5"
RESEARCH = "data/research/gpt-6.1-sol-2026-10-02/"
MODEL = "gpt-6.1-sol"


def digest(data):
    return hashlib.sha256(data).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("upstream", type=Path)
    parser.add_argument("--output", type=Path, required=True, help="new output directory for historical artifacts")
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    inputs = []

    def source(commit, path):
        data = subprocess.check_output(["git", "-C", str(args.upstream), "show", f"{commit}:{path}"])
        inputs.append({"commit": commit, "file": path, "sha256": digest(data)})
        return data

    with tempfile.TemporaryDirectory(prefix="nerfed-bank-build-") as directory:
        stage = Path(directory)
        for name in ["fingerprint.py", "bank_builder.py", "challenge_suite.py"]:
            (stage / name).write_bytes(source(MAIN, name))
        sys.path.insert(0, str(stage))
        from bank_builder import build_bank, calibration_records, read_rows
        from challenge_suite import fingerprint_suite
        from fingerprint import analyze_global_outputs, count_numbers, parse_numbers

        rows = []
        for family, label in [("gpt", "GPT"), ("claude", "Claude")]:
            path = stage / f"{family}_reference.jsonl"
            path.write_bytes(source(MAIN, f"data/{path.name}"))
            rows.extend({**row, "family_id": family, "family_name": label} for row in read_rows(path))
        metadata = json.loads(source(PR, RESEARCH + "collection.json"))
        captured = {}
        for name in ["enrollment", "holdout"]:
            data = source(PR, RESEARCH + name + ".jsonl")
            assert digest(data) == metadata[name + "_sha256"], f"{name} data changed"
            captured[name] = [json.loads(line) for line in data.splitlines()]
        enrollment, holdout = captured["enrollment"], captured["holdout"]
        assert len(enrollment) == 36 and len(holdout) == 9
        assert {row["challenge_id"] for row in enrollment} == {f"query-{i:02d}" for i in range(1, 37)}
        tasks = {task["challenge_id"]: task for task in fingerprint_suite()}
        for row in enrollment + holdout:
            task = tasks[row["challenge_id"]]
            assert row["model_id"] == MODEL and row["source"] == MODEL
            assert row["strict_valid"] and row["requested_count"] == task["expected_count"]
            assert row["base_prompt"] == task["prompt"] and row["system_prompt"] == task["system"]
            assert row["user_prefix"] == task["user_prefix"] and row["condition_id"] == task["condition"]
            assert digest(row["text"].encode()) == row["response_sha256"]
            numbers = parse_numbers(row["text"])
            assert len(numbers) >= row["strict_threshold"] and len(numbers) == row["parsed_count"]
        assert len({r["context_id_sha256"] for r in enrollment + holdout}) == 45
        extra = [{**row, "numbers": parse_numbers(row["text"]),
                  "counts": count_numbers(parse_numbers(row["text"])),
                  "family_id": "gpt", "family_name": "GPT"} for row in enrollment]
        # Holdout is only used for evaluation, never fitted into the bank.
        rows.extend(extra)
        bank = build_bank(rows)
        bank["built_at"] = subprocess.check_output(
            ["git", "-C", str(args.upstream), "show", "-s", "--format=%cI", MAIN], text=True).strip()
        bank["support"] = {
            "experimental_models": [MODEL],
            "ambiguity_groups": [[MODEL, "gpt-6-astra"]],
            "note": "GPT-6.1 Sol uses experimental PR #28 samples (Codex low effort). "
                    "They overlap with GPT-6 Astra; closed-set probabilities do not establish model identity.",
        }
        ids = [m["id"] for m in bank["models"]]
        cv = defaultdict(lambda: {"correct": 0, "n": 0})
        for scores, truth in calibration_records(rows, ids, 3):
            cv[ids[truth]]["n"] += 1
            cv[ids[truth]]["correct"] += max(range(len(scores)), key=scores.__getitem__) == truth
        groups = defaultdict(list)
        for row in holdout:
            groups[row["condition_id"]].append(row)

        def predict(samples):
            result = analyze_global_outputs(
                [{"text": r["text"], "expected_count": r["requested_count"]} for r in samples], bank)
            return {key: result[key] for key in ["prediction", "probability", "used_outputs"]}

        validation = {"main_commit": MAIN, "research_commit": PR, "fitted_responses": len(rows),
                      "holdout_responses": len(holdout), "three_answer_cv": dict(cv),
                      "holdout_singles": [predict([r]) for r in holdout],
                      "holdout_groups": [{"condition": key, **predict(value)} for key, value in groups.items()]}
        output = args.output
        bank_bytes = (json.dumps(bank, ensure_ascii=False, indent=2) + "\n").encode()
        output.joinpath("unified_bank.json").write_bytes(bank_bytes)
        provenance = {"source": "https://github.com/xqy2006/ModelTrace", "commit": MAIN,
                      "file": "data/unified_bank.json", "derived": True, "sha256": digest(bank_bytes),
                      "license": "MIT (see LICENSE-ModelTrace.txt)", "bank_built_at": bank["built_at"],
                      "models": ids, "inputs": inputs, "research_pr": "https://github.com/xqy2006/ModelTrace/pull/28",
                      "experimental_models": [MODEL],
                      "rebuild": "OPENBLAS_NUM_THREADS=1 python3 tools/rebuild_modeltrace.py /path/to/ModelTrace --output /tmp/nerfed-legacy-bank",
                      "scorer": "pure-Python port of ModelTrace fingerprint-core.mjs; numeric scoring unchanged",
                      "prompts": "zh/en probe prompts adapted from ModelTrace prompts.mjs"}
        output.joinpath("provenance.json").write_text(json.dumps(provenance, indent=2) + "\n")
        output.joinpath("validation.json").write_text(json.dumps(validation, indent=2) + "\n")
        # A small held-out fixture exercises runtime scoring/parity without shipping all training texts.
        fixture = output / "gpt_6_1_sol_holdout.jsonl"
        fixture.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in holdout))
        print(json.dumps({"models": len(ids), "gpt_6_1_sol_cv": cv[MODEL], "validation": str(output / "validation.json")}))


if __name__ == "__main__":
    main()
