"""Replay user decisions, library evidence, wire contracts and approval boundaries."""

import json
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from alece import (
    active_sheet,
    architecture,
    fragment,
    interconnect,
    measurement,
    parts,
    workflow,
)
from alece.sheet import preflight
from alece.workbench import Desk, Notice
from tests.check_acceptance import plan
from tests.model_fixtures import offline_responses
from tests.test_active_sheet import FRAME, IDENTITY, observe
from tests.test_fragment import MON, nets, observation, settings, slot
from tests.test_interconnect import host_row
from tests.test_parts import fixture, snapshot

TEMP = "TMP102AIDRLR"
LIGHT = "OPT3001DNPR"
BOTH = "想给书架加个配件，测室温和光照，读数以后再处理。"
QUESTION = {
    "topic": "测量项目",
    "ask": "想了解书架周围的什么变化？",
    "options": [
        {"answer": "只测室温，不要光照", "why": "只关心冷热"},
        {"answer": "同时看室温和光照", "why": "了解温度和明暗"},
    ],
}


def sample(questions=False):
    result = plan("周围的室温和环境光照", "温度与照度读数", "conversion")
    result["blocks"][0]["name"] = "感知周围变化"
    result["blocks"].append(
        {
            "name": "后续处理",
            "kind": "logic",
            "incoming": "一组读数",
            "outgoing": "按需要处理",
        }
    )
    if questions:
        result["questions"] = [deepcopy(QUESTION)]
    return result


def row(q):
    if q == "C8734":
        data = host_row()
    elif q == "C49851":
        data = observation(MON)
    else:
        data = fixture({"C99269": TEMP, "C90462": LIGHT}[q], q)
        data["sections"] = {
            "declared": ["A"],
            "units": [{"name": "A", "returned": None, "count": len(data["pins"])}],
        }
    return {**data, "query": q, "options": []}


def catalog(root, items):
    return {**snapshot(), "rows": [row(p["mpn"]) for p in items]}


def proposal(text, system=None):
    return architecture.outline(text, "deepseek", system or sample())


def report(*codes):
    return {"results": [parts.inspect(row(q), q, None) for q in codes]}


class Intent(TestCase):
    def test_analog_port_is_not_a_digital_sensor_connection(self):
        text = "测室温，交给已有的控制板读取。"
        for output in (
            "输出与室温对应的模拟信号",
            "将模拟信号送到已有控制板的 ADC 输入端",
            "通过排针引出模拟电压",
        ):
            info = measurement.options(
                proposal(text, plan("室温", output, "conversion"))
            )
            self.assertEqual(info["paths"], [])
            self.assertIn("模拟输出", info["problems"][0])
        for output in (
            "内部模拟信号转换为数字读数",
            "不输出模拟信号，向控制板提供数字读数",
        ):
            info = measurement.options(
                proposal(text, plan("室温", output, "conversion"))
            )
            self.assertEqual([p["id"] for p in info["paths"]], ["external"])

    def test_comparators_distinguish_boundary_direction_unit_and_number(self):
        for text, good in [
            ("室温超过３０度后提醒", "温度 > 30.0 ℃"),
            ("温度低于−1.5°C报警", "气温 < -1.5 摄氏度"),
            ("照度不超过100勒克斯", "照度 <= 100 lx"),
        ]:
            self.assertFalse(architecture.review(text, plan(good, "提醒"))["blocked"])
            for bad in [
                "室温超过20度",
                "室温达到30度",
                "温度<30°C",
                "温度>30 lx",
                "温度合适",
                "光照低于100 lx",
            ]:
                with self.subTest(text=text, bad=bad):
                    system = plan(bad, "提醒")
                    system["checks"] = [text]
                    system["blocks"][0]["name"] = good
                    self.assertTrue(architecture.review(text, system)["blocked"])
        self.assertFalse(
            architecture.review("把旋钮转到超过30度", plan("转动旋钮", "开关"))["rows"][
                1:
            ]
        )
        self.assertTrue(
            architecture.review("温度高于30°C", plan("温度高于30°C", "通电", "wiring"))[
                "blocked"
            ]
        )

    def test_condition_and_effect_must_be_paired(self):
        text = "天黑后关掉柜里的灯，天亮后开灯。"
        good = plan("天亮或天黑", "天亮开灯，天黑关灯")
        self.assertFalse(architecture.review(text, good)["blocked"])
        for bad in [
            "天亮关灯，天黑开灯",
            "天亮开灯，天黑也开灯",
            "关灯或开灯",
            "天黑关灯",
            "天亮就不开灯，天黑关灯",
        ]:
            result = architecture.review(text, plan("天黑或天亮", bad))
            self.assertTrue(result["blocked"], bad)
        self.assertTrue(
            architecture.review("天黑后关灯", plan("天黑", "开灯"))["blocked"]
        )
        self.assertTrue(
            architecture.review("天黑后关灯", plan("天亮", "关灯"))["blocked"]
        )

    def test_punctuation_and_repeated_trigger_keep_actions_local(self):
        output = "天黑后关灯、天亮后开灯，驱动柜内灯"
        swapped = "天黑后开灯、天亮后关灯，驱动柜内灯"
        for text in [
            "天黑后关灯、天亮后开灯",
            "天黑后，关掉窗边的灯，天亮后，开灯。",
            "天黑关灯，天亮开灯；补充：分界线：天黑时",
        ]:
            with self.subTest(text=text):
                aligned = architecture.review(text, plan("天亮或天黑", output))
                self.assertFalse(aligned["blocked"])
                self.assertEqual(
                    [r["label"] for r in aligned["rows"]],
                    ["天黑 → 关灯", "天亮 → 开灯"],
                )
                wrong = architecture.review(text, plan("天亮或天黑", swapped))
                self.assertEqual(
                    [r["state"] for r in wrong["issues"]], ["conflict"] * 2
                )
        text = "照度高于 12 lx 关灯、低于 3 lx 开灯"
        self.assertFalse(architecture.review(text, plan("照度", text))["blocked"])
        self.assertTrue(
            architecture.review(text, plan("照度", "高于12lx开灯、低于3lx关灯"))[
                "blocked"
            ]
        )
        for word in ["手机", "摄像头"]:
            self.assertTrue(
                architecture.review("不用手机、摄像头", plan(word, "读数"))["blocked"]
            )

    @offline_responses()
    def test_replay_recorded_plans_without_retry_or_treating_questions_as_answers(self):
        path = Path(__file__).parent / "fixtures/measurement.json"
        rounds = json.loads(path.read_text("utf8"))["rounds"]
        self.assertEqual(
            sum(len(r["calls"]) for rows in rounds.values() for r in rows), 13
        )
        for band, rows in rounds.items():
            for i, row in enumerate(rows):
                case = f"{band}{i}"
                with self.subTest(case=case):
                    self.assertEqual(len(row["calls"]), 1)
                    if case == "C0":
                        self.assertEqual(row["calls"][0]["status"], "schema")
                        self.assertNotIn("plan", row)
                        self.assertIsNone(row["replay"])
                        continue
                    plan = architecture.parse(row["plan"])
                    card = architecture.outline(row["text"], row["provider"], plan)
                    blocked = architecture.review(row["text"], plan)["blocked"]
                    self.assertEqual(blocked, case in ("A1", "B0"))
                    if case in ("C1", "D1"):
                        self.assertTrue(row["alignment"]["blocked"])
                    info = None if blocked else measurement.options(card)
                    if plan["questions"]:
                        self.assertIsNone(info)
                    self.assertEqual(
                        row["replay"],
                        {
                            "blocked": blocked,
                            "questions": len(plan["questions"]),
                            "paths": [p["id"] for p in info["paths"]] if info else [],
                        },
                    )

    def test_explicit_replacement_and_unresolved_alternatives(self):
        self.assertIsNone(measurement.options({**proposal(BOTH), "provider": "local"}))
        for text in ["测温度或光照", "室温和光照二选一"]:
            self.assertFalse(measurement.options(proposal(text))["paths"])
        info = measurement.options(
            proposal("1.8 V供电，测室温；补充：用途：改为只测光照")
        )
        self.assertEqual([i["mpn"] for i in info["items"]], [LIGHT])
        self.assertEqual([p["id"] for p in info["paths"]], ["external"])
        self.assertEqual(info["mv"], 1800)
        for text in ["测室温，光照不测了", "测室温和光照，光照不需要"]:
            self.assertEqual(
                [m["mpn"] for m in measurement.options(proposal(text))["items"]], [TEMP]
            )
        self.assertFalse(
            measurement.options(proposal("测室温，不要３.３Ｖ供电"))["paths"]
        )

    def test_only_answer_not_topic_question_or_plan_is_a_requirement(self):
        self.assertIsNone(measurement.options(proposal("做个记录器", sample(True))))
        self.assertIsNone(measurement.options(proposal("现在不测光照和温度")))
        self.assertIsNone(
            measurement.options(proposal("记录时间；补充：室温：我只关心时间"))
        )
        for text in [
            "只测室温，不要光照",
            "测室温和光照；补充：不测光照",
            "给书柜测室温，光照不用",
        ]:
            self.assertEqual(
                [m["name"] for m in measurement.options(proposal(text))["items"]],
                ["温度"],
            )
        self.assertEqual(
            measurement.options(proposal("测室温和光照", plan("室温", "温度")))[
                "paths"
            ],
            [],
        )
        self.assertIn("湿度测量", measurement.options(proposal("测温湿度"))["pending"])

    def test_power_existing_board_and_supported_limits_filter_routes(self):
        for more, expected in [
            ("", ["onboard", "external"]),
            ("板载主控", ["onboard"]),
            ("接到已有的控制板", ["external"]),
            ("不要主控", ["external"]),
            ("不外接主控", ["onboard"]),
            ("1.8 V 供电", ["external"]),
            ("只要模拟电压", []),
            ("两个温度传感器", []),
            ("水温", []),
            ("室温超过130摄氏度提醒", []),
            ("5V供电", []),
            ("不要3.3V供电", []),
            ("3.3伏和5伏供电", []),
            ("外接主控，板载主控", []),
        ]:
            with self.subTest(more=more):
                result = measurement.options(
                    proposal(BOTH + "；补充：" + more if more else BOTH)
                )
                self.assertEqual([p["id"] for p in result["paths"]], expected)
        self.assertTrue(
            measurement.options(proposal("测室温，用USB电源线供电"))["conversion"]
        )

    def test_readout_shunt_is_not_a_power_source(self):
        sys = plan("待测直流电流", "电流读数")
        for text in (
            "测交流电流",
            "测48V电源输出的电流",
            "测量市电电流",
            "测直流电流，不要分流电阻",
        ):
            self.assertFalse(measurement.options(proposal(text, sys))["paths"])
        current = measurement.options(proposal("测12V设备的电流，另用5V供电", sys))
        self.assertEqual(current["mv"], 5000)
        self.assertEqual([x["id"] for x in current["paths"]], ["external"])
        self.assertIn("分流", current["items"][0]["caveat"])
        rail = measurement.options(proposal("测12V电源输出的电流，另用3.3V供电", sys))
        self.assertEqual(rail["mv"], 3300)
        self.assertTrue(rail["paths"])
        for text in [
            "额定电流 500mA",
            "记录电流但不用测电流",
            "测室温，用恒流电流驱动灯泡",
        ]:
            info = measurement.options(proposal(text, sys)) or {}
            self.assertFalse(any(m["mpn"] == MON for m in info.get("items", [])))


class Devices(TestCase):
    def test_per_part_addresses_straps_pullups_and_alert(self):
        r = report("C99269", "C90462", "C49851")
        for offset, line in enumerate(["GND", "VIO", "SDA", "SCL"]):
            cfg = settings(
                slot(0, address=0x48 + offset), slot(1, address=0x44 + offset), slot(2)
            )
            w = fragment.plan(r, cfg)
            self.assertEqual(w["errors"], [])
            self.assertEqual(
                nets(w), {1: "SCL", 2: "GND", 3: "U1_AL", 4: line, 5: "VIO", 6: "SDA"}
            )
            self.assertEqual(
                nets(w, 1),
                {1: "VIO", 2: line, 3: "GND", 4: "SCL", 5: "U2_AL", 6: "SDA", 7: "GND"},
            )
            self.assertEqual(
                [c["nf"] for c in w["graph"]["capacitors"]], [100, 10, 100]
            )
            self.assertEqual(
                [p["a"] for p in w["graph"]["pullups"]],
                ["SDA", "SCL", "U1_AL", "U2_AL"],
            )
        for idx, addr in [(0, 0x44), (1, 0x48), (1, 0x40)]:
            with self.assertRaises(ValueError):
                fragment.plan(r, settings(slot(idx, address=addr)))
        self.assertEqual(
            fragment.plan(r, settings(slot(0), slot(1), slot(2, address=0x48)))[
                "graph"
            ]["chips"][0]["address"],
            0x49,
        )
        self.assertEqual(
            fragment.plan(r, settings(slot(0, address=0x48), slot(2, address=0x48)))[
                "state"
            ],
            "blocked",
        )

    def test_fault_injection_readback_and_exported_pin_order(self):
        r = report("C99269", "C90462")
        cfg = {**settings(slot(), slot(1)), "external_host": True}
        w = fragment.plan(r, cfg)
        instances = fragment.resolve(r, cfg)
        for n, key in [(0, 4), (1, 7), (1, 2)]:
            g = deepcopy(w["graph"])
            g["chips"][n]["pins"][key - 1]["net"] = "VIO"
            self.assertTrue(fragment.audit(g, instances, cfg)[0])
        g = deepcopy(w["graph"])
        g["pullups"].pop()
        self.assertTrue(fragment.audit(g, instances, cfg)[0])
        d = active_sheet.compile_sheet(r, cfg)
        preflight(FRAME, d)
        self.assertEqual(
            active_sheet.summary(d)["headers"][0]["pins"], ["VIO", "GND", "SDA", "SCL"]
        )
        obs = observe(d)
        self.assertFalse(active_sheet.inspect(w, d, IDENTITY, obs)["errors"])
        pins = obs["schematic"]["components"]["J1"]["pinInfoMap"]
        pins["3"]["net"], pins["4"]["net"] = "SCL", "SDA"
        self.assertIn(
            "interface",
            [e["source"] for e in active_sheet.inspect(w, d, IDENTITY, obs)["errors"]],
        )

    def test_trial_requires_exact_codes_count_and_order(self):
        card = proposal(BOTH)
        wrong_code = report("C99269", "C90462")
        wrong_code["results"][1]["part"]["code"] = "C10000"
        for observed in [
            wrong_code,
            report("C99269"),
            report("C90462", "C99269"),
            report("C99269", "C90462", "C8734"),
        ]:
            wiring, gaps = measurement.trial(card, observed, "external")
            self.assertIsNone(wiring)
            self.assertTrue(gaps)

    def test_all_subsets_match_estimate_and_fit_single_page(self):
        for text in [
            "测室温",
            "测光照",
            "测电流",
            "测室温和光照",
            "测电流和光照",
            "测室温和电流",
            "测室温和光照和电流",
        ]:
            card = proposal(text, plan("温度、光照、电流", "读数"))
            methods = measurement.options(card)["paths"]
            self.assertTrue(methods)
            for method in methods:
                path = method["id"]
                queries = measurement.selected(card, path)
                r = report(*(q["mpn"] for q in queries))
                w, gaps = measurement.trial(card, r, path)
                self.assertFalse(gaps, (text, path, gaps))
                d = active_sheet.compile_sheet(r, w["settings"])
                preflight(FRAME, d)
                self.assertEqual(len(d["parts"]), method["count"])
                self.assertFalse(
                    active_sheet.inspect(w, d, IDENTITY, observe(d))["errors"]
                )
                if path == "onboard":
                    g = deepcopy(w["graph"])
                    g["chips"][0]["pins"][5]["net"] = "GND"
                    if g["chips"][0]["mpn"] != MON:
                        self.assertTrue(interconnect.audit(g, w["settings"]))


class GuidedTrial(TestCase):
    def setUp(self):
        self.desk = Desk(Path(self.enterContext(TemporaryDirectory())))
        self.enterContext(patch("alece.workbench.has_eda", return_value=True))
        self.enterContext(
            patch.dict("os.environ", {"ALECE_DEEPSEEK_API_KEY": "fixture-dummy-only"})
        )
        self.llm = self.enterContext(
            patch("alece.providers.request", side_effect=AssertionError)
        )
        self.lookup = self.enterContext(
            patch("alece.parts.lookup", side_effect=catalog)
        )
        self.key = self.desk._remember(proposal(BOTH))

    def test_disabled_measurement_host_does_not_break_prior_records(self):
        trial = self.desk.find_parts(self.key, path="onboard")
        saved = self.desk.save_brief(trial["save_key"])["id"]
        options = self.desk.settings.public()["options"]
        for entry in options["controllers"]:
            if entry["model"] == measurement.MCU[0]:
                entry["enabled"] = False
        self.desk.configure("standard", None, False, options=options)
        with self.assertRaisesRegex(Notice, "已停用"):
            self.desk.find_parts(self.key, path="onboard")
        self.lookup.assert_called_once()
        self.assertEqual(self.desk.result(saved)["parts"], trial["parts"])
        self.desk.find_parts(self.key, path="external")

    def test_first_answer_drives_lookup_not_unselected_option(self):
        self.llm.side_effect = lambda *a, **kw: (
            kw["parse"](sample(self.llm.call_count == 1)),
            {},
        )
        text = "我想在书架旁记录周围的变化。"
        first = self.desk.preview(text, provider="deepseek")
        self.assertFalse(first.get("measurement"))
        with self.assertRaises(Notice):
            self.desk.find_parts(first["save_key"], path="external")
        self.lookup.assert_not_called()
        second = self.desk.preview(
            text,
            provider="deepseek",
            continuation=first["save_key"],
            replies=[QUESTION["options"][0]["answer"]],
        )
        trial = self.desk.find_parts(second["save_key"], path="external")
        self.assertEqual([c["mpn"] for c in trial["wiring"]["graph"]["chips"]], [TEMP])
        self.assertEqual(self.llm.call_count, 2)
        self.assertFalse(self.desk.drafts)

    def test_choice_replayed_with_no_extra_model_or_drawing(self):
        trial = self.desk.find_parts(self.key, path="onboard")
        self.assertNotIn("ticket", trial)
        self.assertFalse(self.desk.drafts)
        self.assertEqual(
            [p["mpn"] for p in self.lookup.call_args.args[1]],
            ["C99269", "C90462", "C8734"],
        )
        saved = self.desk.save_brief(trial["save_key"])["id"]
        reread = self.desk.result(saved)
        for k in ["parts", "wiring"]:
            self.assertEqual(reread[k], trial[k])
        self.assertEqual(reread["wiring"]["interfaces"]["connected"], 2)
        self.assertEqual(self.desk.prepare_sheet(saved)["parts"], 20)
        self.llm.assert_not_called()
        self.lookup.assert_called_once()
        self.assertFalse(self.desk.job)
        ext = self.desk.find_parts(saved, path="external")
        self.assertTrue(ext["wiring"]["settings"]["external_host"])
        self.assertEqual(self.desk.result(saved), reread)

    def test_stale_changed_or_forged_scope_cannot_be_used(self):
        for params in [
            {"path": "unknown"},
            {"path": "onboard", "query": "C99269"},
            {"path": "external", "provider": "deepseek"},
            {"path": "onboard", "focus": 1},
            {"path": {}},
        ]:
            with self.assertRaises(Notice):
                self.desk.find_parts(self.key, **params)
        mismatch = self.desk._remember(
            proposal("室温超过30度", plan("室温超过20度", "振动"))
        )
        with self.assertRaises(Notice):
            self.desk.find_parts(mismatch, path="external")
        self.lookup.assert_not_called()
        self.llm.assert_not_called()
        result = self.desk.find_parts(self.key, path="onboard")
        src = result["save_key"]
        cfg = deepcopy(result["wiring"]["settings"])
        cfg["slots"].pop()
        with self.assertRaises(Notice):
            self.desk.plan_wiring(src, cfg)
        raw = deepcopy(self.desk.concepts[src])
        raw["part_record"]["path"] = "external"
        raw["wiring_recipe"]["owner"] = workflow.fingerprint(raw["part_record"])
        with self.assertRaises(Notice):
            self.desk._verified_outline(raw)

    def test_no_partial_advice_on_missing_or_changed_evidence(self):
        for failure in ["pin", "absent", "package", "mpn", "duplicate"]:

            def broken(root, items, fail=failure):
                batch = catalog(root, items)
                item = batch["rows"][1]
                if fail == "pin":
                    item["pins"][2][1] = "SDA"
                if fail == "absent":
                    item["status"] = "not_found"
                if fail in ("package", "mpn"):
                    item["part"][fail] = "changed"
                if fail == "duplicate":
                    item["pads"][1] = item["pads"][0]
                return batch

            self.lookup.side_effect = broken
            result = self.desk.find_parts(self.key, path="onboard")
            self.assertNotIn("wiring", result)
            self.assertTrue(result["parts"]["gaps"])
            with self.assertRaises(Notice):
                self.desk.prepare_sheet(result["save_key"])
            with self.assertRaises(Notice):
                self.desk.plan_wiring(result["save_key"], settings(slot()))
            saved = self.desk.save_brief(result["save_key"])["id"]
            self.assertEqual(self.desk.result(saved)["parts"], result["parts"])
        self.assertFalse(self.desk.drafts)
