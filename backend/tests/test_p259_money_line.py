"""P259 · the guest's money words come from AgAPI, never re-built (Arizona Biltmore resort-fee case, AgAPI 1.146.5, 6 Dec 2026).

hold_stay used to write its own "Total <trip.hold total>, taxes included, plus <stays.check local_tax> local tax paid at the hotel". For a
rate whose hotel collects more than the local tax that says the pay-now figure as the "Total" and leaves out the hotel's own charges. Now
the read-back's money is AgAPI's read-back money line (stay_booking.money_line), as given; the rest of §4.5's sentence is unchanged.

    cd backend && PYTHONPATH=. python3 -m unittest tests.test_p259_money_line -v
"""
from __future__ import annotations

import unittest

from agapi import stay_door as SD
from tests import test_w5_stay_door as W5
from tests.test_w5_stay_door import CHECK, LINES, ok

E = lambda n: {"amount_minor": n, "currency": "EUR"}
# AgAPI's own words for the measured Biltmore figures (agapi_service/tests/test_p257.py LINE): 168471 now · 16348 at the hotel · 184819
BILTMORE = ("EUR 1,684.71 paid now, taxes included; EUR 163.48 paid at the hotel (EUR 18.90 local tax and EUR 144.58 the hotel's own "
            "charges); total EUR 1,848.19")
TAX_ONLY = "Total EUR 1,240.00, taxes included, plus EUR 12.00 local tax paid at the hotel"   # money_line with only local tax there
HEAD = "To confirm: Testhotel, “Suite Testmar” (as listed), breakfast, 3 nights from Sun 8 Nov 2037 to Wed 11 Nov 2037, 2 adults. "
TAIL = " Free cancellation until 1 Nov 2037. Reply YES to book it."


class MoneyLine(unittest.TestCase):
    setUp, turn = W5.StayDoor.setUp, W5.StayDoor.turn

    def hold(self, lines, total=E(168471), local_tax=None):
        self.fake.answers["trip.hold"] = ok({"hold_id": "hld_p259", "intent_id": "int_p259", "items": [], "total": total,
                                             "expires_at": "2037-01-01T01:00:00Z", "read_back": {"lines": lines}})
        if local_tax:
            self.fake.answers["stays.check"][1]["result"]["rates"] = [{**r, "local_tax": local_tax} for r in W5.RATES]
        self.turn(SD.check_stay, CHECK)
        return self.turn(SD.hold_stay, {"rate": 1})

    def kept(self):
        return (self.mem.get((W5.ACCOUNT, SD.KIND)) or {}).get("hold")

    def test_the_biltmore_rate_says_now_at_the_hotel_and_the_total_in_agapis_words(self):
        r = self.hold(LINES(BILTMORE), local_tax=E(1890))
        self.assertEqual((r["status"], r["say"]), ("read_back", HEAD + BILTMORE + "." + TAIL))
        self.assertNotIn("plus EUR 18.90", r["say"])   # the stays.check local tax is never added on a second time
        self.assertEqual(self.kept()["hold_id"], "hld_p259")

    def test_a_rate_with_only_local_tax_at_the_hotel_reads_as_today(self):
        r = self.hold(LINES(TAX_ONLY), total=E(124000), local_tax=E(1200))
        self.assertEqual(r["say"], HEAD + TAX_ONLY + "." + TAIL)
        self.assertEqual(r["say"].count("local tax"), 1)

    def refused(self, lines):
        r = self.hold(lines)
        self.assertEqual((r["status"], r["say"]), ("refused", SD.W["unreachable"]))
        self.assertIsNone(self.kept())   # nothing kept: a later YES has no hold to pay for words never said

    def test_no_read_back_lines_are_not_said(self):
        self.refused([])

    def test_a_read_back_of_another_shape_is_not_said(self):
        self.refused(["Testhotel", "Total EUR 1,684.71"])

    def test_an_empty_money_line_is_not_said(self):
        self.refused(LINES(" "))

    def test_the_money_is_never_composed_here(self):
        import inspect
        src = inspect.getsource(SD.hold_stay)
        self.assertNotIn("_local(", src)
        self.assertNotIn('res.get("total")', src)
        self.assertNotIn("commission", inspect.getsource(SD))


if __name__ == "__main__":
    unittest.main()
