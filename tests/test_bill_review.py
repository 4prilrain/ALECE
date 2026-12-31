"""Local requirement and material checks. No model transport or example responses."""

import unittest

from alece import (
    bill_review,
    component_preferences,
    electrical,
    passive_review,
    som_catalog,
)


class PassiveRequirements(unittest.TestCase):
    def test_address_pull_review_is_single_purpose_and_preserves_locks(self):
        model, config = next(
            (model, p["static_address"])
            for model, p in electrical.CODECS.items()
            if p.get("static_address")
        )
        owner = {"mpn": model, "block": 3, "refs": ["U8"], "reason": "两线控制"}
        dedicated = {
            "mpn": next(iter(bill_review.RESISTORS)),
            "block": 3,
            "refs": ["R41"],
            "reason": f"U8 {config['selector']}选址脚上拉至{config['supply']}",
        }
        bus = {**dedicated, "refs": ["R42"], "reason": "控制总线数据线上拉"}
        items = [owner, bus, dedicated]
        issue = bill_review.selector_problem("", items)
        self.assertEqual(issue["kind"], "static_pull")
        self.assertEqual(issue["refs"], ["R41"])
        self.assertEqual(
            set(issue["terminals"].values()),
            {config["selector"], config["supply"], *config["bus"]},
        )
        self.assertIsNone(bill_review.selector_problem("", items, check_pulls=False))
        for request in (
            "保留指定上拉",
            "R41 不动",
            "SPI",
            "不要改变接线",
            "keep resistor",
        ):
            self.assertFalse(bill_review.selector_problem(request, items)["refs"])
        for bad in (
            {"reason": dedicated["reason"] + "兼用片选"},
            {"reason": dedicated["reason"].replace("上拉", "下拉")},
            {"reason": bus["reason"]},
            {"block": 2},
            {"refs": ["R41", "R43"]},
        ):
            self.assertIsNone(
                bill_review.selector_problem("", [owner, bus, {**dedicated, **bad}])
            )
        self.assertIsNone(
            bill_review.selector_problem("", [*items, {**dedicated, "refs": ["R44"]}])
        )
        self.assertFalse(
            bill_review.selector_problem(
                "", [{**owner, "reason": "SPI 片选"}, dedicated]
            )["refs"]
        )

    def test_direct_address_bit_is_not_a_second_physical_terminal(self):
        model = next(iter(electrical.CODECS))
        config = electrical.CODECS[model]["static_address"]

        def component(ref, role):
            return {
                "mpn": next(iter(bill_review.RESISTORS)),
                "refs": [ref],
                "reason": role,
                "block": 3,
            }

        direct = component(
            "R41", f"U8 {config['selector']}接{config['supply']}，固定两线地址"
        )
        bit = component(
            "R63", f"{model} {config['address_bit']}接{config['supply']}，固定地址位为1"
        )
        owner = {"mpn": model, "block": 3, "refs": ["U8"], "reason": "输出"}
        items = [owner, direct, bit, component("R42", "控制总线数据线上拉")]
        issue = bill_review.selector_problem("", items)
        self.assertEqual(issue["refs"], ["R41", "R63"])
        self.assertEqual(issue["device"], "U8")
        for original in ("保留指定上拉", "R63 不动", "只用 SPI", "keep this resistor"):
            self.assertFalse(bill_review.selector_problem(original, items)["refs"])
        for purpose in ("兼作检测", "时不可删除", "并有备用接口"):
            altered = {**direct, "reason": direct["reason"] + purpose}
            self.assertIsNone(bill_review.selector_problem("", [owner, altered, bit]))
        self.assertIsNone(bill_review.selector_problem("", [owner, direct, owner]))
        self.assertIsNone(bill_review.selector_problem("", [owner, bit]))
        self.assertIsNone(
            bill_review.selector_problem("", [{**owner, "block": 5}, direct])
        )

    def test_duplicates_need_unambiguous_single_output_and_both_sides(self):
        hw = {"audio": "有线耳机输出", "mpn": "unassigned"}

        def row(ref, mpn, role):
            return {"mpn": mpn, "refs": [ref], "reason": role, "block": 2}

        items = [
            row("U5", next(iter(electrical.CODECS)), "耳机驱动"),
            row("J4", next(iter(electrical.TRS)), "耳机插座"),
            row("C5", "CL31A476MPHNNNE", "右耳机隔直"),
            row("C7", "CL31A476MPHNNNE", "左耳机隔直"),
            row("R2", "0603WAF100JT5E", "左耳机串联"),
            row("R1", "0603WAF100JT5E", "右耳机串联"),
            row("R4", "0603WAF100JT5E", "右耳机输出串阻"),
            row("R3", "0603WAF100JT5E", "左耳机输出串阻"),
        ]

        def inspect(text="", parts=items, *, pairs=True):
            return [
                s
                for s in passive_review.inspect(
                    text, hw, parts, bill_review.fixed, check_pairs=pairs
                )
                if s["kind"] == "duplicate_output"
            ]

        (issue,) = inspect()
        self.assertEqual(
            issue["channels"]["tip"], {"capacitor": "C7", "series": ["R2", "R3"]}
        )
        self.assertEqual(
            issue["channels"]["ring"], {"capacitor": "C5", "series": ["R1", "R4"]}
        )
        self.assertEqual(inspect(pairs=False), [])
        for text in ("保留 R3", "两组输出", "外置耳放", "两级串阻", "并联", "固定接法"):
            self.assertFalse(inspect(text), text)
        for changes in (
            {"reason": "左右耳机串联"},
            {"reason": "右耳机串联"},
            {"reason": "左耳机串联兼分压"},
            {"reason": "左耳机串联可选"},
            {"block": 3},
            {"mpn": "0603WAF1002T5E"},
            {"refs": ["R3", "R8"]},
        ):
            self.assertFalse(inspect(parts=[*items[:-1], {**items[-1], **changes}]))
        self.assertFalse(inspect(parts=items[:-1]))
        self.assertFalse(inspect(parts=[*items, {**items[1], "refs": ["J7"]}]))

    def test_pull_and_download_operation_are_separate_claims(self):
        profile = next(
            m
            for m in som_catalog.CATALOG.values()
            if m.boot_high
            and set(m.boot_any) & set(m.default_low)
            and all(
                any(n in group and v == 0 for n, v in m.download_straps)
                for group in (m.boot_high, set(m.boot_any) & set(m.default_low))
            )
        )

        def label(group):
            return next(
                profile.pins[str(n)]
                for n, v in profile.download_straps
                if not v and n in group
            )

        main = label(profile.boot_high)
        auxiliary = label(set(profile.boot_any) & set(profile.default_low))
        switch = {
            "mpn": next(iter(electrical.SWITCHES)),
            "refs": ["SW3"],
            "reason": f"下载模式按键，瞬时拉低{main}进入下载",
        }
        note = f"{auxiliary}默认弱下拉保持，下载时由{main}键满足采样"
        self.assertEqual(bill_review.pull_targets(note, profile, [switch]), {auxiliary})
        for extra in ("并联", "，共用两脚", "固定下拉", "，接地"):
            self.assertEqual(
                bill_review.pull_targets(note + extra, profile, [switch]),
                {main, auxiliary},
            )
        for items in ([], [dict(switch, reason=switch["reason"] + "兼用用户按键")]):
            self.assertEqual(
                bill_review.pull_targets(note, profile, items), {main, auxiliary}
            )
        row = {
            "mpn": next(iter(bill_review.RESISTORS)),
            "refs": ["R4"],
            "reason": f"{auxiliary}启动采样脚上拉",
        }
        self.assertTrue(electrical.component_conflicts([row], profile))
        self.assertTrue(
            electrical.component_conflicts([row], profile, review_pulls={("R4", main)})
        )
        self.assertFalse(
            electrical.component_conflicts(
                [row], profile, review_pulls={("R4", auxiliary)}
            )
        )
        group = dict(row, refs=["R4", "R5"])
        self.assertTrue(
            electrical.component_conflicts(
                [group], profile, review_pulls={("R4", auxiliary)}
            )
        )

    def test_usb_pair_is_only_a_finding_and_obeys_constraints(self):
        from copy import deepcopy

        module = next(m for m, s in som_catalog.CATALOG.items() if s.usb_series_ohm)
        hw = {"mpn": module}
        parts = [
            {
                "mpn": "0603WAF1002T5E",
                "refs": ["R6", "R7"],
                "reason": "USB 数据串联电阻",
                "block": 1,
            }
        ]
        before = deepcopy(parts)

        def findings(text="", hardware=hw):
            return list(
                passive_review.inspect(text, hardware, parts, bill_review.fixed)
            )

        (issue,) = findings()
        self.assertEqual(issue["kind"], "usb_series")
        self.assertEqual(set(issue["refs"]), set(parts[0]["refs"]))
        self.assertEqual(
            {v["value"] for v in issue["choices"].values()},
            {f"{n}Ω" for n in som_catalog.CATALOG[module].usb_series_ohm},
        )
        self.assertEqual(parts, before)
        for text in (
            "保留R6",
            "必须采用0603WAF1002T5E",
            "串阻按图",
            "使用10kΩ电阻",
            "不能换料",
        ):
            self.assertEqual(findings(text), [])
        self.assertEqual(findings(hardware={**hw, "topology": "USB转串口"}), [])
        for reason in (
            "USB 数据线与 CC 串阻",
            "USB 数据上拉",
            "USB 供电串阻",
            "串口 TX/RX",
            "USB data series optional",
        ):
            parts[0]["reason"] = reason
            self.assertEqual(findings(), [])
        parts[0]["reason"] = "USB 数据串联电阻"
        parts[0]["mpn"] = next(iter(issue["choices"]))
        self.assertEqual(findings(), [])
        parts[0]["refs"].pop()
        parts[0]["mpn"] = "0603WAF1002T5E"
        self.assertEqual(findings(), [])

    def test_pullup_deficits_exclude_unresolved_and_existing_branches(self):
        model = next(iter(electrical.CODECS))
        hw = {"audio": "有线耳机输出", "mpn": "unassigned"}
        parts = [{"mpn": model, "block": 2, "refs": ["U4"], "reason": "耳机输出"}]

        def inspect(hardware=hw):
            return list(passive_review.inspect("", hardware, parts, bill_review.fixed))

        (finding,) = inspect()
        self.assertEqual(
            (finding["count"], finding["block"], finding["device"]), (2, 2, "U4")
        )
        self.assertEqual(inspect({**hw, "topology": "SPI"}), [])
        parts.append(
            {"mpn": "0603WAF1002T5E", "block": 2, "refs": ["R1"], "reason": "SCL 上拉"}
        )
        self.assertEqual(inspect()[0]["count"], 1)
        parts[-1]["refs"].append("R2")
        self.assertEqual(inspect(), [])
        for reason in ("I2C上拉和复位上拉", "I2C 上拉和 LED 限流", "SCL上拉和按键偏置"):
            parts[-1].update(reason=reason, refs=["R1"])
            self.assertEqual(inspect(), [])

    def test_wrong_value_and_disabled_part_are_distinct(self):
        hw = {"audio": "耳机输出", "mpn": "unassigned"}
        parts = [
            {
                "mpn": next(iter(electrical.CODECS)),
                "block": 1,
                "refs": ["U1"],
                "reason": "耳机驱动",
            },
            {
                "mpn": "0603WAF1002T5E",
                "block": 1,
                "refs": ["R3", "R4"],
                "reason": "耳机左右声道串联限流",
            },
            {
                "mpn": "0603WAF1002T5E",
                "block": 1,
                "refs": ["R5", "R6"],
                "reason": "I2C控制总线上拉",
            },
        ]
        (issue,) = list(passive_review.inspect("", hw, parts, bill_review.fixed))
        self.assertEqual(issue["kind"], "output_series")
        self.assertEqual({v["value"] for v in issue["choices"].values()}, {"10Ω"})
        self.assertEqual(passive_review.available(issue["choices"]), issue["choices"])
        # The 10 Ω catalog lock is separate from the configurable resistor list.
        # Exercise a genuinely switchable candidate for the control bus.
        parts = parts[:1]
        (issue,) = list(passive_review.inspect("", hw, parts, bill_review.fixed))
        self.assertEqual(issue["kind"], "control_pulls")
        self.assertTrue(passive_review.available(issue["choices"]))
        config = component_preferences.defaults()
        for row in config["resistors"]:
            if row["model"] in issue["choices"]:
                row["enabled"] = False
        with component_preferences.use(config):
            self.assertEqual(passive_review.available(issue["choices"]), {})
            self.assertEqual(
                list(passive_review.inspect("", hw, parts, bill_review.fixed)), [issue]
            )


class OperationRequirements(unittest.TestCase):
    def test_button_count_is_bound_to_explicit_operations(self):
        hw = {"topology": "按键接 GPIO，由指示灯反馈"}
        for text, count in (
            ("按一下开始，完成后再按一下", 1),
            ("按键再大一点", 1),
            ("四个独立按钮", 4),
            ("两个按键，改成三个按钮", 3),
            ("两个按钮，一个按钮启动，另一个停止", 2),
            ("不要按键", 0),
            ("按下复位键", 0),
            ("我想要触摸按键", 0),
            ("外接按钮", 0),
            ("轻触编码器的按键", 0),
            ("press the button", 1),
            ("two physical buttons", 2),
            ("No buttons", 0),
            ("without a button", 0),
            ("three external buttons", 0),
            ("不要触摸按键，要两个实体按键", 2),
            ("两个触摸键，一个实体按键", 1),
            ("有手机遥控，还要三个实体按键", 3),
            ("复位按钮，另外两个独立按键", 2),
        ):
            with self.subTest(text=text):
                self.assertEqual(bill_review.requested_keys(text, hw), count)
        self.assertEqual(
            bill_review.requested_keys("按一下开始", {"topology": "手机触摸屏输入"}), 0
        )

    def test_service_controls_and_passives_do_not_count(self):
        switch = next(iter(electrical.SWITCHES))

        def part(model, ref, reason):
            return {"mpn": model, "refs": [ref], "reason": reason}

        items = [
            part(switch, "SW1", "复位按键"),
            part(switch, "SW2", "BOOT 下载键"),
            part("R", "R1", "输入按键上拉"),
            part(next(iter(electrical.INDICATORS)), "D1", "用户按键状态灯"),
        ]
        self.assertEqual(bill_review.operator_count(items), 0)
        items.append(part(switch, "SW3", "用户操作，独立于 BOOT 和复位按键"))
        self.assertEqual(bill_review.operator_count(items), 1)
        items.append(part(switch, "SW4", "用户开始键，不作为下载键"))
        self.assertEqual(bill_review.operator_count(items), 2)

    def test_incompatible_catalog_identities_cannot_count_as_contacts(self):
        hw = {"mpn": "unspecified", "topology": "单键接独立输入并保留复位"}
        self.assertEqual(bill_review.requested_keys("按一下开始", hw), 1)
        for model in (
            *component_preferences.GROUPS["resistors"].parts,
            *component_preferences.GROUPS["capacitors"].parts,
            *electrical.INDICATORS,
        ):
            with self.subTest(model=model):
                items = [
                    {"mpn": model, "refs": [ref], "reason": role}
                    for ref, role in (("SW1", "开始键瞬时开关"), ("SW2", "复位开关"))
                ]
                self.assertEqual(bill_review.operator_count(items), 0)
                (issue,) = bill_review.inspect("按一下开始", hw, items)
                self.assertEqual(issue["kind"], "contact")
                self.assertEqual(issue["refs"], ["SW1", "SW2"])
                for binding in (model, "SW1", "常闭开关", "不要换料"):
                    self.assertEqual(
                        bill_review.contact_problem(binding, items)["refs"], []
                    )
        self.assertNotEqual(
            bill_review.contact_function({"reason": "复位按键"}),
            bill_review.contact_function({"reason": "下载按键"}),
        )

    def test_only_unambiguous_reference_resistors_can_be_reconsidered(self):
        for model, rule in electrical.CODECS.items():
            if not rule["references"]:
                continue
            label = next(iter(rule["references"]))
            owner = {"mpn": model, "block": 4, "refs": ["U3"], "reason": "音频转换"}
            resistor = {
                "mpn": next(iter(bill_review.RESISTORS)),
                "block": 4,
                "refs": ["R2"],
                "reason": model + " 参考脚独立对地偏置",
            }
            hw = {"mpn": "unspecified"}
            for role in (resistor["reason"], label + " 参考分压", label + " pull-down"):
                items = [owner, {**resistor, "reason": role}]
                self.assertTrue(electrical.component_conflicts(items, None))
                (issue,) = bill_review.inspect("", hw, items)
                self.assertEqual(issue["kind"], "reference_bias")
                self.assertEqual(issue["refs"], ["R2"])
                self.assertEqual(issue["required_uF"], rule["references"])
                for text in (
                    "固定原电阻",
                    label,
                    "保留R2",
                    resistor["mpn"],
                    "不要改动",
                ):
                    self.assertFalse(bill_review.inspect(text, hw, items)[0]["refs"])
            for edit in (
                {"refs": ["R2", "R3"]},
                {"mpn": "unknown"},
                {"block": 2},
                {"reason": "参考脚对地偏置"},
                {"reason": label + " 偏置并兼作反馈"},
                {"reason": label + " 上拉同时用于总线"},
            ):
                (issue,) = bill_review.inspect("", hw, [owner, {**resistor, **edit}])
                self.assertFalse(issue["refs"])
            self.assertFalse(bill_review.inspect("", hw, [resistor]))
            self.assertFalse(
                bill_review.inspect(
                    "", hw, [owner, {**resistor, "reason": "控制总线上拉"}]
                )
            )

    def test_derive_directions_from_each_module(self):
        high = 0
        control = 0
        for model, module in som_catalog.CATALOG.items():
            hw = {"mpn": model, "topology": "独立操作接口"}
            for n, level in module.download_straps:
                label = module.pins[str(n)]
                with self.subTest(model=model, pin=label):
                    notes = bill_review.contradicted_samples(
                        module, f"下载键将 {label} 接地"
                    )
                    if level:
                        self.assertEqual(
                            bill_review.contradicted_samples(
                                module, f"{label}下载键瞬时接地开关"
                            ),
                            [label],
                        )
                        high += 1
                        self.assertEqual(notes, [label])
                    else:
                        self.assertFalse(notes)
                    self.assertFalse(
                        bill_review.contradicted_samples(
                            module, f"下载时禁止拉低 {label}"
                        )
                    )
                    self.assertFalse(
                        bill_review.contradicted_samples(
                            module, f"下载时 {label}0 接地"
                        )
                    )
                    if n not in module.boot_high:
                        continue
                    control += 1
                    pull = {
                        "mpn": "resistor",
                        "refs": ["R1"],
                        "reason": label + " 启动固定下拉",
                    }
                    problems = bill_review.inspect("", hw, [pull])
                    self.assertEqual(problems[0]["refs"], ["R1"])
                    self.assertEqual(
                        bill_review.inspect("保留 R1", hw, [pull])[0]["refs"], []
                    )
                    for role in ("启动上拉", "启动按下时临时下拉", "启动禁止下拉"):
                        self.assertFalse(
                            bill_review.inspect(
                                "", hw, [{**pull, "reason": label + role}]
                            )
                        )
        self.assertGreater(high, 0)
        self.assertGreater(control, 0)

    def test_operation_exclusion_does_not_grant_component_changes(self):
        row = {"mpn": "sample", "refs": ["R18"]}
        for instruction in ("禁止外放", "禁止联网", "禁止闪烁"):
            self.assertFalse(
                bill_review.fixed_scope("用按键操作，" + instruction + "。")
            )
            self.assertTrue(bill_review.fixed(instruction + "，保留 R18", row))
            self.assertTrue(bill_review.fixed(instruction + "，禁止修改物料", row))
        for instruction in (
            "禁止增加按键",
            "不要换",
            "禁止外放且保持原线路",
            "不允许更换",
            "禁止变更",
            "no extra parts",
            "Do not add anything",
        ):
            self.assertTrue(bill_review.fixed_scope(instruction))

    def test_indicator_preference_filters_new_choices_only(self):
        ratings = electrical.INDICATOR_RATINGS
        eligible = bill_review.indicator_choices(ratings, existing=True)
        self.assertTrue(eligible)
        config = component_preferences.defaults()
        for row in config["resistors"]:
            if row["model"] in eligible:
                row["enabled"] = False
        with component_preferences.use(config):
            self.assertEqual(bill_review.indicator_choices(ratings), {})
            self.assertEqual(
                bill_review.indicator_choices(ratings, existing=True), eligible
            )
            rules = bill_review.expectations(
                "红灯",
                {"mpn": next(iter(som_catalog.CATALOG)), "topology": "指示灯接 GPIO"},
            )
            self.assertEqual(rules["indicator"]["candidates"], {})

    def test_do_not_invent_maintenance_controls(self):
        hw = {"mpn": next(iter(som_catalog.CATALOG)), "topology": "独立接口"}
        row = {"mpn": "passive", "refs": ["R1"], "reason": "上电复位延时"}
        self.assertEqual(bill_review.inspect("", hw, [row]), [])
        row["reason"] = "复位键上拉"
        self.assertEqual(len(bill_review.inspect("", hw, [row])), 1)
        row["reason"] = "BOOT 按键上拉"
        self.assertEqual(len(bill_review.inspect("", hw, [row])), 1)
        self.assertEqual(
            bill_review.inspect("", {**hw, "mpn": "unverified"}, [row]), []
        )
