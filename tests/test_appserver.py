"""Protocol compatibility checks that do not run inference or access a real Codex session."""
from pathlib import Path
from types import SimpleNamespace
import sys
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugin/skills/is-gpt-nerfed/scripts"))
import codex_appserver as cas


class HistoryCompatibilityTests(unittest.TestCase):
    def test_transport_error_never_switches_history_protocol(self):
        error = cas.AppServerError("codex thread/turns/list: thread-store projection behind durable rollout", code=-32000)
        app = SimpleNamespace(request=mock.Mock(side_effect=error))
        with self.assertRaises(cas.AppServerError) as raised:
            cas.list_turns(app, "target")
        self.assertIs(raised.exception, error)
        self.assertEqual(app.request.call_count, 1)

    def test_legacy_history_is_reversed_and_endpoint_choice_is_reused(self):
        history = {"thread": {"id": "target", "turns": [
            {"id": "old", "status": "completed"}, {"id": "new", "status": "inProgress"}]}}
        app = SimpleNamespace(request=mock.Mock(side_effect=[
            cas.AppServerError("method not found", code=-32601), history, history]))
        self.assertEqual([t["id"] for t in cas.list_turns(app, "target")], ["new", "old"])
        self.assertEqual(cas.finished_turns(app, "target"), [{"id": "old", "status": "completed"}])
        self.assertEqual([c.args[0] for c in app.request.call_args_list],
                         ["thread/turns/list", "thread/read", "thread/read"])

    def test_legacy_fallback_validates_the_returned_thread(self):
        app = SimpleNamespace(request=mock.Mock(side_effect=[
            cas.AppServerError("method not found", code=-32601), {"thread": {"id": "someone-else", "turns": []}}]))
        with self.assertRaisesRegex(cas.AppServerError, "different thread"):
            cas.list_turns(app, "target")

    def test_unsupported_metadata_has_the_same_actionable_diagnosis(self):
        app = SimpleNamespace(request=mock.Mock(side_effect=cas.AppServerError(
            "codex thread/read: paginated_threads is not supported yet", code=-32000, method="thread/read")))
        with self.assertRaises(cas.ProtocolCompatibilityError) as raised:
            cas.read_thread(app, "target")
        self.assertIn("nerfed doctor", str(raised.exception))
        self.assertEqual(raised.exception.method, "thread/read")


if __name__ == "__main__":
    unittest.main()
