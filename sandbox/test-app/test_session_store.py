import tempfile
import unittest
from session_store import Store

SCOPE = dict(sandbox_id="lab", application_id="test-app", source_id="synthetic", run_id="run-1", scenario_id="session-demo", revision="1")

class Sessions(unittest.TestCase):
    def test_revocation_and_binding(self):
        with tempfile.TemporaryDirectory() as d:
            s = Store(d+"/test.sqlite", SCOPE, "local-test-only-password")
            target = s.login("demo-user", "local-test-only-password", SCOPE)
            unrelated = s.login("demo-user", "local-test-only-password", SCOPE)
            self.assertEqual(s.control(target["session_ref"], SCOPE)["state"], "active")
            wrong = dict(SCOPE, run_id="other")
            with self.assertRaises(LookupError):
                s.control(target["session_ref"], wrong, True)
            first = s.control(target["session_ref"], SCOPE, True)
            self.assertEqual(first, s.control(target["session_ref"], SCOPE, True))
            with self.assertRaises(PermissionError):
                s.resource(target["token"])
            self.assertEqual(s.resource(unrelated["token"])["subject"], "demo-user")
            fresh = s.login("demo-user", "local-test-only-password", SCOPE)
            self.assertEqual(s.resource(fresh["token"])["subject"], "demo-user")
            stored = s.db.execute("SELECT digest FROM sessions").fetchall()
            self.assertNotIn(target["token"], str(stored))
            s.db.close()

    def test_expiry_and_rate_limit(self):
        with tempfile.TemporaryDirectory() as d:
            s = Store(d+"/test.sqlite", SCOPE, "local-test-only-password", ttl=-1)
            session = s.login("demo-user", "local-test-only-password", SCOPE)
            with self.assertRaises(PermissionError):
                s.resource(session["token"])
            for _ in range(4):
                with self.assertRaises(PermissionError):
                    s.login("demo-user", "incorrect", SCOPE)
            with self.assertRaises(PermissionError):
                s.login("demo-user", "local-test-only-password", SCOPE)
            s.db.close()

if __name__ == "__main__":
    unittest.main()
