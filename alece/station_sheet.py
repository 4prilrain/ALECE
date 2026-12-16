"""Station sheet: visual groups are non-electrical LCEDA rectangles, in drawing units."""


def station_sheet(serial):
    sections = []
    texts = [
        [35, 775, 17, "ALECE    /    桌面环境监测站    ·    主控板"],
        [805, 777, 12, "STM32F103C8T6     /     HSI     /     3.3 V"],
    ]

    def group(title, box, refs):
        left, _, _, top = box
        sections.append({"box": box, "refs": refs.split(), "title": title})
        texts.append([left + 15, top - 30, 13, title])

    group("01    USB-C 输入   /   仅供电", [35, 385, 415, 755], "J1 R1 R2")
    group("02    稳压   /   5 V → 3.3 V", [430, 585, 775, 755], "U2 C1 C2")
    group("04    主控   /   内部时钟", [430, 210, 775, 570], "U1")
    group("03    启动配置与复位", [790, 585, 1135, 755], "R3 R4 C10 K1")
    group("05    电源去耦", [35, 35, 415, 370], "C3 C4 C5 C6 C7 C8 C9")
    group("06    I²C 扩展   /   板载上拉", [790, 385, 1135, 570], "R5 R6 J3")
    group("07    SWD 调试", [790, 210, 955 if serial else 1135, 370], "J2")
    if serial:
        group("08    UART 串口", [965, 210, 1135, 370], "J4")
    texts.extend(
        [
            [50, 410, 10, "CC1 / CC2   ·   5.1 kΩ 下拉，数据脚不连接"],
            [50, 185, 10, "VDDA   /   模拟电源"],
            [240, 185, 10, "VBAT   /   接 3.3 V"],
            [50, 310, 10, "VDD   /   数字电源"],
            [805, 405, 10, "J3    1  电源      2  地      3  SCL      4  SDA"],
        ]
    )
    return {"sections": sorted(sections, key=lambda s: s["title"]), "texts": texts}
