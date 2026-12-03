"""Offline checks for the bundled ModelTrace v6 bank and scorer."""
import importlib.machinery
import importlib.util
import json
import hashlib
import os
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CORE = os.path.join(ROOT, "plugin", "skills", "is-gpt-nerfed", "scripts", "modeltrace_core.py")
BANK = os.path.join(ROOT, "plugin", "assets", "modeltrace", "unified_bank.json")
FIXTURE = os.path.join(ROOT, "tests", "fixtures", "reference_subset.jsonl")
loader = importlib.machinery.SourceFileLoader("modeltrace_core", CORE)
spec = importlib.util.spec_from_loader("modeltrace_core", loader)
core = importlib.util.module_from_spec(spec)
loader.exec_module(core)

def rows():
    with open(FIXTURE, "r", encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


class ParityTests(unittest.TestCase):
    def test_v6_bank_and_scorer_provenance(self):
        with open(os.path.join(os.path.dirname(BANK), "provenance.json")) as f:
            provenance = json.load(f)
        scorer = os.path.join(os.path.dirname(CORE), "vendor", "modeltrace-v6.mjs")
        for path, digest in ((BANK, provenance["sha256"]), (scorer, provenance["scorer"]["sha256"])):
            with open(path, "rb") as f:
                self.assertEqual(hashlib.sha256(f.read()).hexdigest(), digest)
        bank = core.load_bank(BANK)
        self.assertEqual(core.bank_model_ids(bank), provenance["models"])
        self.assertTrue({"gpt-6.1-sol", "gpt-6.2-sol", "gpt-6.2-astra"} <= set(provenance["models"]))

    def test_v6_recognizes_both_new_models_and_can_abstain(self):
        bank = core.load_bank(BANK)
        with open(os.path.join(os.path.dirname(FIXTURE), "modeltrace_v6_packets.json")) as f:
            packets = json.load(f)
        self.assertEqual({packet["model"] for packet in packets}, {"gpt-6.2-sol", "gpt-6.2-astra"})
        for packet in packets:
            with self.subTest(model=packet["model"]):
                result = core.analyze_global_outputs(packet["outputs"], bank)
                self.assertEqual((result["decision"], result["accepted_model"]), ("accept", packet["model"]))
                self.assertEqual(result["used_outputs"], 3)
        result = core.analyze_global_outputs([{"text": "17 " * 310, "expected_count": 310}], bank)
        self.assertEqual(result["decision"], "reject")
        self.assertIsNone(result["accepted_model"])

    def test_reference_rows_attribute_to_their_model(self):
        bank = core.load_bank(BANK)
        data = rows()
        self.assertTrue(data, "fixture is empty")
        hits = 0
        for r in data:
            a = core.analyze_global_outputs([{"text": r["text"], "expected_count": r["requested_count"]}], bank)
            hits += a["prediction"] == r["model_id"]
        self.assertGreaterEqual(hits, int(0.8 * len(data)), f"{hits}/{len(data)} single-answer attributions correct")
        by_model = {}
        for r in data:
            by_model.setdefault(r["model_id"], []).append({"text": r["text"], "expected_count": r["requested_count"]})
        for model, outputs in by_model.items():
            a = core.analyze_global_outputs(outputs[:3], bank)
            self.assertEqual(a["prediction"], model, f"3-answer attribution for {model}")
            self.assertEqual(a["calibration"]["queries"], str(min(3, len(outputs))))
