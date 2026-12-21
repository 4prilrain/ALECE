"""Input diagnostics for a measured WROOM-32E module, not a Pico substitute."""

from collections import Counter

from . import input_roles, layout_rules, module_support
from .circuit import require
from .eda.client import write
from .workflow import read

MAIN = """#include <stdio.h>
#include "driver/gpio.h"
#include "esp_err.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"

static const gpio_num_t pins[] = { PINS };
#define N (sizeof(pins) / sizeof(pins[0]))

void app_main(void) {
    gpio_config_t cfg = {
        .mode = GPIO_MODE_INPUT,
        .pull_up_en = GPIO_PULLUP_ENABLE,
        .pull_down_en = GPIO_PULLDOWN_DISABLE,
        .intr_type = GPIO_INTR_DISABLE,
    };
    for (size_t i=0; i<N; i++) cfg.pin_bit_mask |= 1ULL << pins[i];
    ESP_ERROR_CHECK(gpio_config(&cfg));
    int stable[N], streak[N] = {0};
    for (size_t i=0; i<N; i++) stable[i] = -1;
    while (1) {
        for (size_t i=0; i<N; i++) {
            int level = gpio_get_level(pins[i]);
            if (level == stable[i]) streak[i] = 0;
            else if (++streak[i] >= 3) {
                stable[i] = level;
                streak[i] = 0;
                printf("GPIO%d=%d\\n", (int)pins[i], level);
            }
        }
        vTaskDelay(pdMS_TO_TICKS(10) + 1);
    }
}
"""


def inputs(spec, obs):
    parts = spec["items"]
    chip = layout_rules.radio(parts)
    require(
        chip and module_support.check_support(spec),
        "需要已核实供电和下载接口的 ESP32-WROOM-32E-N4",
    )
    rows = {p["ref"]: p for p in obs["placed"]}
    module = rows[chip["ref"]]
    require(
        module["code"] == layout_rules.WROOM[1]
        and len(rows) == len(obs["placed"]) == len(parts),
        "模组回读不符",
    )
    controls = Counter(input_roles.control_kind(p) for p in parts)
    if controls["button"] or controls["encoder"]:
        issue = input_roles.gap(
            {"keys": controls["button"], "knobs": controls["encoder"]}, [], spec
        )
        require(not issue, issue)
    result = []
    for pad, label in input_roles.INPUTS.items():
        net = chip["pins"].get(pad)
        if not net:
            continue
        require(
            chip["labels"].get(pad) == label
            and [v for n, v in module["pads"] if n == pad] == [net],
            "GPIO 脚号或网络与模组不符",
        )
        ends = [
            (p, n)
            for p in parts
            for n, value in p["pins"].items()
            if value == net and (p is not chip or n != pad)
        ]
        require(len(ends) == 1, "仅支持独立输入线")
        dest, n = ends[0]
        role = input_roles.control_kind(dest)
        require(
            (role or dest["package"] == "插件,P=2.54mm")
            and [v for pin, v in rows[dest["ref"]]["pads"] if pin == n] == [net],
            "输入端不是独立触点或排针",
        )
        result.append(
            {
                "gpio": int(label[2:]),
                "pad": pad,
                "net": net,
                "contact": dest["ref"] + "." + n,
                "role": role or "header",
            }
        )
    require(result, "未找到可核实的输入")
    return result


def generate(project, out):
    from . import board_study, product

    require(
        not out.exists() and project not in out.resolve().parents,
        "请使用原工程之外的新目录",
    )
    data = board_study.result(project)
    report = board_study.review(project)
    require(
        report["type"] == "graph"
        and all(
            report.get("layout_checks", {}).get(stage, {}).get("passed") is True
            for stage in ("before_route", "reopened")
        ),
        "未确认原生模组布局和天线悬空",
    )
    pins = inputs(
        read(project / "decision.json")["spec"], read(project / "core/observe.json")
    )
    blockers = product.issues(report)
    code = MAIN.replace("PINS", ", ".join(f"GPIO_NUM_{p['gpio']}" for p in pins))
    out.mkdir(parents=True)
    main = out / "main"
    main.mkdir()
    (out / "CMakeLists.txt").write_text(
        "cmake_minimum_required(VERSION 3.16)\ninclude($ENV{IDF_PATH}/tools/cmake/project.cmake)\nproject(alece_inputs)\n",
        "ascii",
    )
    (main / "CMakeLists.txt").write_text(
        'idf_component_register(SRCS "inputs.c" INCLUDE_DIRS "." REQUIRES esp_driver_gpio)\n',
        "ascii",
    )
    (main / "inputs.c").write_text(code, "ascii")
    audit = {
        "target": "esp32",
        "version": data["version"],
        "pins": pins,
        "blockers": blockers,
        "compiled": False,
        "device_verified": False,
    }
    write(out / "bindings.json", audit)
    (out / "README.md").write_text(
        "# ESP32-WROOM-32E-N4 输入诊断 · 源码草稿\n\n"
        + (
            "原板未通过：" + "、".join(blockers) + "。禁止烧录或上电。"
            if blockers
            else "未上电验证。"
        )
        + "\n\n在已配置 esp_driver_gpio 的 ESP-IDF 环境中运行 `idf.py set-target esp32` 和 `idf.py build`。只读取 bindings.json 所列 GPIO，启用内部上拉，串口报告稳定电平；不解析旋钮方向、不实现无线或音频。排针外接电路需要单独检查。\n",
        "utf8",
    )
    return audit
