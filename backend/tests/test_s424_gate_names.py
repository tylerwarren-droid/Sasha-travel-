"""Sasha 424 · THE GATE NAMES ONLY TESTS THAT EXIST. Four gate suites name tests by dotted name and load them on Railway:
one_truth_suite.T, whatsapp_suite.MODULES, demo_safety_suite.MODULES and postgres_suite.MODULES. A test deleted or renamed in a PR (Sasha 424 Q1: tests.test_s252_g3.Payment) loaded as a
_FailedTest there and failed the deploy (7296be7b, T17) after CI had passed. Here, in CI, every name is loaded the way the gate's
runner loads it: a name that does not resolve, or resolves to no test, is red before the merge."""
import unittest


class EveryGateNameLoads(unittest.TestCase):
    def test_every_name_is_a_test(self):
        bad = []
        for t, names in gate_names():
            for n in names:
                suite = unittest.defaultTestLoader.loadTestsFromName(n)
                failed = [x for x in _flat(suite) if type(x).__name__ == "_FailedTest"]
                if failed or suite.countTestCases() == 0:
                    bad.append(f"{t}: {n}")
        self.assertEqual(bad, [], "the gate names a test that does not exist — take it off one_truth_suite.T or restore it")

    def test_the_check_sees_a_missing_name(self):
        suite = unittest.defaultTestLoader.loadTestsFromName("tests.test_s424_gate_names.NoSuchClass")
        self.assertTrue(any(type(x).__name__ == "_FailedTest" for x in _flat(suite)))


def gate_names():
    """Every (suite, names) the deploy gate loads by name — read from the suites themselves, never copied here."""
    from scripts import one_truth_suite as OT, whatsapp_suite as WS, demo_safety_suite as DS, postgres_suite as PG
    yield from ((t, ns) for t, (_, ns) in OT.T.items())
    for mod in (WS, DS, PG):
        yield mod.__name__, mod.MODULES


def _flat(suite):
    for x in suite:
        if isinstance(x, unittest.TestSuite):
            yield from _flat(x)
        else:
            yield x
