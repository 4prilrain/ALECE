"""Exhaust finite ordered inputs offline; do not mistake this for a model benchmark."""

from itertools import permutations

from alece.intent import Decision, guard, local_reply
from alece.panel import ACTIONS, Panel, propose
from alece.verify import contract


def check():
    total = 0
    for count in (2, 3, 4):
        for keys in permutations(ACTIONS, count):
            correct = Decision("ready", keys)
            wrong = Decision("ready", keys[::-1])
            for direction, order in (("从左到右", keys), ("从右到左", keys[::-1])):
                text = f"{count}个按键，{direction}依次是" + "、".join(order) + "。"
                turns = [{"user": text}]
                if guard(turns, correct) != correct or guard(turns, wrong) != Decision(
                    "conflict"
                ):
                    raise AssertionError(text)
            followup = [
                {"user": f"做{count}个按钮，功能未定。"},
                {"question": "actions", "user": "、".join(keys)},
            ]
            if local_reply(followup) != correct:
                raise AssertionError(followup)
            design = propose(Panel("", keys))
            expected, parts = contract(keys)
            actual = {
                f"{p['ref']}.{pin}": net
                for p in design["parts"]
                for pin, net in p["pins"].items()
            }
            bom = {
                p["ref"]: (p["code"], p["mpn"], p["package"]) for p in design["parts"]
            }
            if (actual, bom) != (expected, parts):
                raise AssertionError(keys)
            total += 1
    return total


if __name__ == "__main__":
    print(
        f"{check()} 种排列通过：左起和右起、拒绝反序、明确补答、逐脚与物料比对。未调用模型或 EDA。"
    )
