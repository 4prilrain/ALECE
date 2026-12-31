"""Check graph alternatives independently of any generated review."""

from unittest import TestCase

from alece import indicator_levels, indicator_review


def branch(ref, resistor, output, active, isolated, swap):
    drive = "GPIO_" + ref
    junction = "N_" + ref
    fixed = "GND" if active else "3V3"
    far = junction if isolated else fixed
    return {
        "node": junction,
        "control": drive,
        "fixed": fixed,
        "output": output,
        "series": resistor,
        **({"floating": far} if isolated else {}),
        "terminals": {
            ref + ".1": drive if active else far,
            ref + ".2": far if active else drive,
            resistor + ".1": far if swap else drive,
            resistor + ".2": drive if swap else far,
        },
    }


class IndicatorReview(TestCase):
    def test_both_orders_preserve_current_direction_and_cut_the_bypass(self):
        for isolated in (True, False):
            for active in (0, 1):
                for swap in (True, False):
                    row = branch("D3", "R7", "U2.3", active, isolated, swap)
                    (group,) = indicator_review.routes({"D3": row})
                    self.assertEqual(len(group["routes"]), 2)
                    self.assertEqual(len(set(group["review_pins"])), 5)
                    ends = set()
                    for route in group["routes"]:
                        self.assertEqual(route["before"], row["terminals"])
                        result = route["after"]
                        moves = {p for p in result if result[p] != row["terminals"][p]}
                        self.assertEqual(moves, set(route["route"].split("+")))
                        self.assertEqual(len(moves), 2)
                        ends.update(moves)
                        trial = indicator_levels.open_circuit(
                            {
                                "drive_net": row["control"],
                                "anode": result["D3.1"],
                                "cathode": result["D3.2"],
                                "ends": {
                                    p: v
                                    for p, v in result.items()
                                    if p.startswith("R7.")
                                },
                            }
                        )
                        self.assertEqual(trial["fixed_net"], row["fixed"])
                        for state, key in enumerate(("low", "high")):
                            level = trial[key]
                            self.assertEqual(
                                level["A"] - level["K"], int(active == state)
                            )
                    self.assertEqual(ends, set(row["terminals"]))

    def test_mixed_branches_have_disjoint_contacts(self):
        rows = {
            "D3": branch("D3", "R7", "U2.3", 0, True, False),
            "D4": branch("D4", "R8", "U2.7", 1, False, True),
        }
        groups = indicator_review.routes(rows)
        self.assertFalse(set(groups[0]["review_pins"]) & set(groups[1]["review_pins"]))
        self.assertEqual(len(indicator_review.terminals(rows)), 8)
        for ref, group in zip(rows, groups, strict=True):
            self.assertEqual(indicator_review.routes({ref: rows[ref]}), [group])
        rows["D4"]["terminals"]["D4.1"] = "UNKNOWN"
        with self.assertRaises(ValueError):
            indicator_review.routes(rows)
