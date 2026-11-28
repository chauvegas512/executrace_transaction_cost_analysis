import os
import tempfile
import unittest


class TestCLI(unittest.TestCase):
    def test_all_runs_end_to_end(self):
        d = tempfile.mkdtemp()
        os.environ["EXECUTRACE_DB"] = os.path.join(d, "e.db")
        os.environ["EXECUTRACE_REPORTS"] = os.path.join(d, "r")
        from executrace.cli import main
        with self.assertRaises(SystemExit) as cm:
            main(["all", "--n", "12", "--no-tests"])
        self.assertEqual(cm.exception.code, 0)
        self.assertTrue(os.path.exists(os.path.join(d, "r", "validation_report.md")))
        with self.assertRaises(SystemExit) as cm:
            main(["status"])
        self.assertEqual(cm.exception.code, 0)
        with self.assertRaises(SystemExit) as cm:
            main(["validate", "--trace", "SIM-001"])
        self.assertEqual(cm.exception.code, 0)


if __name__ == "__main__":
    unittest.main()
