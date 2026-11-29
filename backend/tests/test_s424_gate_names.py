"""Sasha 424 · THE GATE'S LIST NAMES ONLY TESTS THAT EXIST. scripts/one_truth_suite.T names test modules and classes by dotted name; the
deploy gate loads them on Railway. A test deleted or renamed in a PR (Sasha 424 Q1: tests.test_s252_g3.Payment) loaded as a
_FailedTest there and failed the deploy (7296be7b, T17) after CI had passed. Here, in CI, every name is loaded the way the gate's
runner loads it: a name that does not resolve, or resolves to no test, is red before the merge."""
import unittest


class EveryGateNameLoads(unittest.TestCase):
    def test_every_name_is_a_test(self):
        from scripts import one_truth_suite as OT
        bad = []
        for t, (_, names) in OT.T.items():
            for n in names:
                suite = unittest.defaultTestLoader.loadTestsFromName(n)
                failed = [x for x in _flat(suite) if type(x).__name__ == "_FailedTest"]
                if failed or suite.countTestCases() == 0:
                    bad.append(f"{t}: {n}")
        self.assertEqual(bad, [], "the gate names a test that does not exist — take it off one_truth_suite.T or restore it")

    def test_the_check_sees_a_missing_name(self):
        suite = unittest.defaultTestLoader.loadTestsFromName("tests.test_s424_gate_names.NoSuchClass")
        self.assertTrue(any(type(x).__name__ == "_FailedTest" for x in _flat(suite)))


def _flat(suite):
    for x in suite:
        if isinstance(x, unittest.TestSuite):
            yield from _flat(x)
        else:
            yield x
