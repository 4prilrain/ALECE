"""Bounded, declarative one-shot sounds. Labels never become code or filenames."""

import math
import re
from array import array as samples
from functools import lru_cache
from io import StringIO

from . import key_inputs
from .circuit import fields, require
from .synthesis import STRING, array, obj

RATE = 48000
LIMITS = {
    "start_hz": (30, 8000),
    "end_hz": (30, 8000),
    "sweep_ms": (1, 400),
    "noise_pct": (0, 100),
    "highpass_hz": (0, 12000),
    "duration_ms": (40, 1500),
}
SCHEMA = array(
    obj(key=STRING, name=STRING, **{key: {"type": "integer"} for key in LIMITS})
)
PROMPT = """
若本机按键逐次触发短音可实现原话，顶层另给 voices 数组。每个普通按键一个音色，允许同时发声，按下触发一次，自然衰减，非长按延音。按用户原意自行合成各音色，逐键区分，不能使用代码、录音或外部文件。复位和下载键禁止列入。
每项只有 key（按键实际位号）、name（音色名，1至20字）、以下六个整数：
start_hz 和 end_hz（起始与结束频率，30至8000），sweep_ms（滑至结束频率的时间常数，1至400，不能超过声音时长），
noise_pct（噪声比例，0至100），highpass_hz（只对噪声作高通，0至12000），duration_ms（声音衰减到静音的总毫秒，40至1500）。
全部音色时长之和不超过6000毫秒。仅在功能完整符合上述触发和输出形式时填写，不符合写 voices:[]，不得删减原需求。
"""


def validate(voices, keys):
    require(
        type(voices) is list and 0 < len(voices) == len(keys) <= 16,
        "短音表未覆盖全部按键",
    )
    seen = {}
    for row in voices:
        fields(row, "key", "name", *LIMITS)
        key = row["key"]
        require(
            type(key) is str and key in keys and key not in seen,
            "短音表含重复或非用户按键",
        )
        require(
            type(row["name"]) is str
            and row["name"].isprintable()
            and re.fullmatch(r"[\w \u3400-\u9fff·#()+\-（）]{1,20}", row["name"])
            and row["name"].strip() == row["name"]
            and re.search(r"\w", row["name"]),
            "音色名称无效",
        )
        require(
            all(
                type(row[k]) is int and lo <= row[k] <= hi
                for k, (lo, hi) in LIMITS.items()
            )
            and row["sweep_ms"] <= row["duration_ms"],
            "短音参数或时长超出范围",
        )
        seen[key] = row
    require(sum(v["duration_ms"] for v in voices) <= 6000, "短音总长度超过本地合成容量")
    return [seen[k] for k in keys]


def render(row):
    """Exponential pitch glide, damped sinusoid and high-pass noise. Integer PCM."""
    length = row["duration_ms"] * RATE // 1000
    wave = samples("h")
    noise = row["noise_pct"] / 100
    phase = low = 0.0
    delta = (row["start_hz"] - row["end_hz"]) * math.tau / RATE
    base = row["end_hz"] * math.tau / RATE
    glide = math.exp(-1000 / (RATE * row["sweep_ms"]))
    highpass = 1 - math.exp(-math.tau * row["highpass_hz"] / RATE)
    seed = 19
    for i in range(length):
        seed = (1664525 * seed + 1013904223) & 0xFFFFFFFF
        white = seed / 2147483648 - 1
        low += highpass * (white - low)
        # Fade both endpoints to exact digital zero, including the final sample.
        window = min(1.0, i / 48, (length - 1 - i) / 192) * math.exp(-5 * i / length)
        value = (1 - noise) * math.sin(phase) + noise * (white - low)
        wave.append(round(7000 * window * value))
        phase += base + delta
        delta *= glide
    return wave


def write_bank(root, voices):
    """Only integer literals from local synthesis enter the compiler."""
    with (root / "src/sounds.h").open("x", encoding="ascii") as output:
        output.write(bank_header(voices))


def bank_header(voices):
    """Rebuild exactly the samples in physical key order, independently of the archive."""
    return _bank_header(tuple(tuple(v[k] for k in LIMITS) for v in voices))


@lru_cache(maxsize=3)
def _bank_header(parameters):
    # Re-opening a study validates the same bank several times. Never cache
    # archive contents, key labels, directories or untrusted C code.
    voices = [dict(zip(LIMITS, values, strict=True)) for values in parameters]
    with StringIO() as output:
        print("#pragma once\n#include <stdint.h>", file=output)
        print(
            f"#define VOICE_COUNT {len(voices)}\n#define SAMPLE_RATE {RATE}",
            file=output,
        )
        rows = []
        for i, voice in enumerate(voices):
            wave = render(voice)
            print(f"static const int16_t pcm{i}[] = {{", file=output)
            for n in range(0, len(wave), 24):
                print(",".join(map(str, wave[n : n + 24])) + ",", file=output)
            print("};", file=output)
            rows.append(f"{{pcm{i}, {len(wave)}u}}")
        print(
            "static const struct { const int16_t *data; uint32_t length; } bank[] = {"
            + ",".join(rows)
            + "};",
            file=output,
        )
        return output.getvalue()


# Shared by the target firmware and the host checks. One block per millisecond.
PLAYER = """#pragma once
#include <stdint.h>
#include "sounds.h"
#define BLOCK_FRAMES (SAMPLE_RATE / 1000u)
typedef struct {
    uint8_t armed, down, up, playing;
    uint32_t cursor, tail;
    unsigned blend;
} voice_t;
typedef struct { voice_t voice[VOICE_COUNT]; } player_t;

static inline void player_block(player_t *p, uint32_t pressed, int32_t *stereo) {
    for (unsigned k=0; k<VOICE_COUNT; ++k) {
        voice_t *v=&p->voice[k];
        if (pressed & (1u<<k)) {
            v->up=0;
            if (v->armed && ++v->down>=4) {
                v->armed=0;
                v->tail=v->cursor;
                v->blend=v->playing ? BLOCK_FRAMES : 0;
                v->cursor=0;
                v->playing=1;
            }
        } else {
            v->down=0;
            if (v->up<8) ++v->up;
            if (v->up>=8) v->armed=1;
        }
    }
    for (unsigned i=0; i<BLOCK_FRAMES; ++i) {
        int32_t mix=0;
        for (unsigned k=0; k<VOICE_COUNT; ++k) {
            voice_t *v=&p->voice[k];
            if (!v->playing) continue;
            int32_t sample=bank[k].data[v->cursor++];
            if (v->blend) {
                int32_t tail=v->tail<bank[k].length ? bank[k].data[v->tail++] : 0;
                int32_t b=(int32_t)v->blend--;
                sample=(sample*((int32_t)BLOCK_FRAMES-b)+tail*b)/(int32_t)BLOCK_FRAMES;
            }
            mix+=sample;
            if (v->cursor>=bank[k].length) v->playing=0;
        }
        // Continuous soft limiting. Never scale volume up as other voices finish.
        int32_t magnitude=mix<0 ? -mix : mix;
        if (magnitude>8000) {
            magnitude=8000+(magnitude-8000)*4000/(magnitude-4000);
            mix=mix<0 ? -magnitude : magnitude;
        }
        stereo[2*i]=stereo[2*i+1]=mix*65536;
    }
}
"""


def main(keys, route, setup, high=()):
    gpio = route["gpio"]
    driver = route["driver"]
    table = ", ".join("{" + str(n) + "," + str(v) + "}" for n, v in driver["settings"])

    def pair(key):
        return ", ".join(map(str, driver[key]))

    return (
        """// Locally generated, playback only. Never sends audio to a radio or a speaker.
#include <stdint.h>
#include <stdio.h>
#include "driver/gpio.h"
#include "driver/i2c_master.h"
#include "driver/i2s_std.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "player.h"
static const gpio_num_t keys[VOICE_COUNT] = {"""
        + ", ".join("GPIO_NUM_" + str(n) for n in keys.values())
        + """};
static const uint8_t settings[][2] = {"""
        + table
        + """};
static i2c_master_dev_handle_t device;
static i2s_chan_handle_t channel;
static int32_t frames[2*BLOCK_FRAMES];
static player_t player;

static esp_err_t checked(uint8_t address, uint8_t value) {
    uint8_t tx[2]={address,value}, rx=0;
    esp_err_t e=i2c_master_transmit(device,tx,sizeof(tx),100);
    if (e!=ESP_OK) return e;
    e=i2c_master_transmit_receive(device,&address,1,&rx,1,100);
    if (e!=ESP_OK) return e;
    return rx==value ? ESP_OK : ESP_ERR_INVALID_RESPONSE;
}

static esp_err_t send_block(void) {
    size_t sent=0;
    esp_err_t e=i2s_channel_write(channel,frames,sizeof(frames),&sent,100);
    if (e!=ESP_OK) return e;
    return sent==sizeof(frames) ? ESP_OK : ESP_ERR_INVALID_SIZE;
}

#define TRY(call) do { esp_err_t rc=(call); if (rc!=ESP_OK) return rc; } while (0)
static esp_err_t playback(void) {
"""
        + (
            key_inputs.setup(keys, high, check="TRY")
            if high
            else """    gpio_config_t input={.mode=GPIO_MODE_INPUT, .pull_up_en=GPIO_PULLUP_ENABLE};
    for (unsigned k=0; k<VOICE_COUNT; ++k) input.pin_bit_mask|=1ULL<<keys[k];
    TRY(gpio_config(&input));
"""
        )
        + """    i2c_master_bus_config_t bus_cfg={
"""
        + f"""        .i2c_port=-1, .sda_io_num=GPIO_NUM_{gpio["sda"]}, .scl_io_num=GPIO_NUM_{gpio["scl"]},
"""
        + """        .clk_source=I2C_CLK_SRC_DEFAULT, .glitch_ignore_cnt=7
    };
    i2c_master_bus_handle_t bus;
    TRY(i2c_new_master_bus(&bus_cfg,&bus));
    i2c_device_config_t dev_cfg={
"""
        + f"""        .dev_addr_length=I2C_ADDR_BIT_LEN_7, .device_address={route["address"]}, .scl_speed_hz=100000
"""
        + """    };
    TRY(i2c_master_bus_add_device(bus,&dev_cfg,&device));
    TRY(checked("""
        + pair("mute")
        + """));
    TRY(checked("""
        + pair("standby")
        + """));
    i2s_chan_config_t cfg=I2S_CHANNEL_DEFAULT_CONFIG(I2S_NUM_AUTO,I2S_ROLE_MASTER);
    cfg.dma_desc_num=4;
    cfg.dma_frame_num=BLOCK_FRAMES;
    cfg.auto_clear_after_cb=true;
    TRY(i2s_new_channel(&cfg,&channel,NULL));
    i2s_std_config_t std_cfg={
        .clk_cfg=I2S_STD_CLK_DEFAULT_CONFIG(SAMPLE_RATE),
        .slot_cfg=I2S_STD_PHILIPS_SLOT_DEFAULT_CONFIG(I2S_DATA_BIT_WIDTH_32BIT,I2S_SLOT_MODE_STEREO),
        .gpio_cfg={
"""
        + f"""            .mclk=GPIO_NUM_{gpio["mclk"]}, .bclk=GPIO_NUM_{gpio["bclk"]}, .ws=GPIO_NUM_{gpio["ws"]},
            .dout=GPIO_NUM_{gpio["dout"]}, .din=I2S_GPIO_UNUSED
"""
        + """        }
    };
    std_cfg.clk_cfg.mclk_multiple=I2S_MCLK_MULTIPLE_256;
    TRY(i2s_channel_init_std_mode(channel,&std_cfg));
    size_t loaded=0;
    TRY(i2s_channel_preload_data(channel,frames,sizeof(frames),&loaded));
    if (loaded!=sizeof(frames)) return ESP_ERR_INVALID_SIZE;
    TRY(i2s_channel_enable(channel));
    for (unsigned i=0; i<sizeof(settings)/sizeof(settings[0]); ++i)
        TRY(checked(settings[i][0],settings[i][1]));
    // Remain muted through reference settling. This is not a measured pop guarantee.
    for (unsigned n=0; n<1000; ++n) TRY(send_block());
    TRY(checked("""
        + pair("enable")
        + """));
    for (unsigned n=0; n<300; ++n) TRY(send_block());
    TRY(checked("""
        + pair("unmute")
        + """));
    for (;;) {
        uint32_t pressed=0;
        for (unsigned k=0; k<VOICE_COUNT; ++k)
            if ("""
        + key_inputs.pressed(high, "k")
        + """) pressed|=1u<<k;
        player_block(&player,pressed,frames);
        TRY(send_block());
    }
}

void app_main(void) {
"""
        + setup
        + """    esp_err_t error=playback();
    if (device) {
        (void)checked("""
        + pair("mute")
        + """);
        (void)checked("""
        + pair("standby")
        + """);
    }
    if (channel) (void)i2s_channel_disable(channel);
    printf("Playback stopped. Verify hardware before use: %s\\n",esp_err_to_name(error));
}
"""
    )
