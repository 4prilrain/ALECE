"""Physical inventory checks. No synthetic provider responses or EDA readings."""

import unittest

from alece import electrical, reference_budget


class ReferenceBudgetTests(unittest.TestCase):
    def test_separate_minimum_from_layout_capacity(self):
        for spec in electrical.CODECS.values():
            for label, values in spec["references"].items():
                slots = reference_budget.sites(spec, label)
                with self.subTest(label=label):
                    self.assertCountEqual(
                        values, slots[: len(spec["bypass_sites"][label])]
                    )
                    self.assertEqual(
                        bool(electrical.optional_reference_site(spec, label)),
                        len(values) < len(slots),
                    )

    def test_count_parts_by_value_not_total(self):
        row = {
            "required_uF": [1, 1, 0.1],
            "local_sites_uF": [1, 1, 0.1, 0.1],
            "loads_uF": {"C5.1": 2, "C3.2": 0.1, "C7.1": 0.1},
        }
        self.assertEqual(reference_budget.deficit(row), {1: 2})
        self.assertEqual(reference_budget.excess(row), {2: 1})

    def test_only_offer_matching_values_on_same_component(self):
        source = {
            "required_uF": [1],
            "loads_uF": {"C5.1": 1, "C3.2": 0.1, "C7.1": 0.1},
        }
        facts = {
            "U7.4": source,
            "U7.5": {"required_uF": [1], "loads_uF": {}},
            "U8.5": {"required_uF": [0.1], "loads_uF": {}},
        }
        record = {"description": ""}
        self.assertEqual(reference_budget.terminals(record, facts), {})
        facts["U7.5"]["required_uF"].append(0.1)
        self.assertEqual(
            reference_budget.terminals(record, facts),
            {"C3.2": "U7.4", "C7.1": "U7.4"},
        )
        record["description"] = "保持原接线"
        self.assertEqual(reference_budget.terminals(record, facts), {})

    def test_never_move_a_required_capacitor(self):
        facts = {
            "U3.7": {"required_uF": [0.1], "loads_uF": {"C17.2": 0.1}},
            "U3.8": {"required_uF": [0.1], "loads_uF": {}},
        }
        self.assertFalse(reference_budget.terminals({"description": ""}, facts))

    def test_extra_site_is_not_an_extra_requirement(self):
        row = {
            "required_uF": [1],
            "local_sites_uF": [1, 0.1],
            "loads_uF": {"C7.1": 1},
        }
        for loads in ({"C7.1": 1}, {"C7.1": 1, "C8.2": 0.1}):
            row["loads_uF"] = loads
            self.assertFalse(reference_budget.excess(row))
            self.assertFalse(reference_budget.deficit(row))
        row["loads_uF"]["C6.2"] = 0.1
        self.assertEqual(reference_budget.excess(row), {0.1: 1})
