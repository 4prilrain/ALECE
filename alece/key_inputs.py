"""Generate switch scanning for independently biased, verified input GPIOs."""

from .circuit import require


def setup(keys, high, *, check="ESP_ERROR_CHECK"):
    require(
        high
        and set(high) <= keys.keys()
        and len(high) == len(set(high))
        and len(set(keys.values())) == len(keys)
        and all(type(v) is int and 0 <= v < 64 for v in keys.values()),
        "按键有效电平或物理引脚记录有误",
    )
    levels = ", ".join("1" if k in high else "0" for k in keys)
    lines = ["    static const int key_active[] = {" + levels + "};"]
    for active, enable in ((0, "GPIO_PULLUP_ENABLE"), (1, "GPIO_PULLUP_DISABLE")):
        mask = " | ".join(
            f"(1ULL << GPIO_NUM_{n})"
            for ref, n in keys.items()
            if (ref in high) == active
        )
        if not mask:
            continue
        # Active-high contacts have an external verified pull-down.
        lines.extend(
            [
                f"    gpio_config_t key_cfg_{active} = {{.mode=GPIO_MODE_INPUT, .pull_up_en={enable},",
                "        .pull_down_en=GPIO_PULLDOWN_DISABLE, .pin_bit_mask="
                + mask
                + "};",
                f"    {check}(gpio_config(&key_cfg_{active}));",
            ]
        )
    return "\n".join(lines) + "\n"


def pressed(high, index):
    read = f"gpio_get_level(keys[{index}])"
    return f"{read} == key_active[{index}]" if high else "!" + read
