"""Compile action bindings to a fixed CircuitPython runtime and original PCM assets."""

import ast
import hashlib
import math
import random
import struct
import wave

from .circuit import require
from .panel_controls import EDIT, HID, MAX_TEMPO, NOTES, POLL_MS, SOUNDS

# Start/end frequency, noise mix, decay (s). Synthesize at build time, never in the polling loop.
VOICES = {
    "kick": (168, 46, 0.025, 0.12),
    "snare": (265, 160, 0.63, 0.065),
    "hat": (6800, 4200, 0.92, 0.025),
    "open_hat": (7300, 3100, 0.94, 0.115),
    "clap": (1340, 700, 0.82, 0.052),
    "tom": (340, 156, 0.07, 0.11),
    "floor": (220, 86, 0.07, 0.16),
    "crash": (3900, 2300, 0.89, 0.23),
    "click": (1550, 1300, 0.08, 0.014),
    "bell": (1150, 1140, 0.02, 0.14),
}
RATE = 22050
# Standard keyboard HID reports reserve two bytes, then six key usages.
HID_KEY_SLOTS = 6


def sample(path, action):
    if action in NOTES:
        freq = 440 * 2 ** ((int(action[4:]) - 69) / 12)
        high, low, noise, decay = freq, freq, 0, 0.22
    else:
        high, low, noise, decay = VOICES[action]
    rng = random.Random(action)
    data = bytearray()
    phase = prev = 0
    for i in range(int(RATE * decay * 5)):
        t = i / RATE
        phase += 2 * math.pi * (low + (high - low) * math.exp(-35 * t)) / RATE
        white = rng.uniform(-1, 1)
        value = (1 - noise) * math.sin(phase) + noise * (white - prev) / 2
        prev = white
        data.extend(
            struct.pack(
                "<h", int(22000 * value * math.exp(-t / decay) * min(1, i / 10))
            )
        )
    with wave.open(str(path), "wb") as dest:
        dest.setparams((1, 2, RATE, 0, "NONE", "NONE"))
        dest.writeframes(data)


# Only validated enums, integers and GPIO names are interpolated. No user prose or model code.
RUNTIME = (
    """import board, keypad, time

def pin(i):
    return getattr(board, i)

keys = keypad.Keys(tuple(pin(i) for i in inputs), value_when_pressed=False, pull=True, interval=0.01)
count = last_key = 0
playing = False
volume = 20
last_display = None
if dial != 'none':
    import rotaryio
    wheel = rotaryio.IncrementalEncoder(pin(pins['ENC_A']), pin(pins['ENC_B']))
    old = wheel.position
if sounds:
    import audiocore, audiomixer, audiopwmio
    output = audiopwmio.PWMAudioOut(pin(pins['PWM']))
    mix = audiomixer.Mixer(voice_count=4, sample_rate=22050, channel_count=1, bits_per_sample=16, samples_signed=True, buffer_size=2048)
    output.play(mix)
    streams = [None]*4
    waves = [None]*4
    channel = 0

def play(action):
    global channel
    channel = (channel+1)%4
    voice = mix.voice[channel]
    voice.stop()
    if streams[channel] is not None:
        waves[channel].deinit()
        streams[channel].close()
    streams[channel] = open('/'+action+'.wav','rb')
    waves[channel] = audiocore.WaveFile(streams[channel])
    voice.level = volume/100
    voice.play(waves[channel])

if codes or dial == 'arrows':
    import usb_hid
    keyboard = next(dev for dev in usb_hid.devices if dev.usage_page==1 and dev.usage==6)
    held = set()

def report(extra=None, ctrl=False):
    data = bytearray(2+@KEY_SLOTS@)
    # Never apply Ctrl to another key the user happens to be holding.
    data[0] = int(ctrl)
    active = {extra} if ctrl else held | ({extra} if extra else set())
    if len(active)>@KEY_SLOTS@:
        data[2:]=bytes([1])*@KEY_SLOTS@  # USB HID ErrorRollOver, never silently drop held keys.
    else:
        for i, code in enumerate(sorted(active)):
            data[i+2]=code
    try:
        keyboard.send_report(data)
    except OSError:
        pass

if display:
    import busio
    bus = busio.I2C(pin(pins['SCL']),pin(pins['SDA']))
    while not bus.try_lock():
        time.sleep(.001)
    bus.writeto(60,bytes([0,174,213,128,168,63,211,0,64,141,20,32,0,161,200,218,18,129,100,217,241,219,64,164,166,175]))
    digits = (63,6,91,79,102,109,125,7,127,111,64)

def show(value):
    global last_display
    if value == last_display:
        return
    last_display=value
    # Keep the full counter. Fit the glyphs to the display, including the sign.
    columns=128
    line=str(value)
    # A seven-segment digit needs left, centre, right and a blank separator.
    if len(line)*4>columns:
        line='-----'  # display overflow, never a different numeric reading
    line=' '*max(0,5-len(line))+line
    cell=columns//len(line)
    stroke=max(1,cell*3//25)
    right=cell-max(1,cell*4//25)
    buf=bytearray(columns+1)
    buf[0]=64
    bus.writeto(60,bytes([0,33,0,columns-1,34,0,7]))
    for page in range(8):
        for i,ch in enumerate(line):
            flags=0 if ch==' ' else digits[10 if ch=='-' else int(ch)]
            for x in range(cell):
                bits=0
                if stroke<=x<right-stroke:
                    if page==0 and flags&1: bits|=252
                    if page==3 and flags&64: bits|=252
                    if page==7 and flags&8: bits|=63
                elif x<right:
                    if page in (1,2,4,5,6) and flags & ((32 if x<stroke else 2) if page<3 else (16 if x<stroke else 4)): bits=255
                buf[i*cell+x+1]=bits
        bus.writeto(60,buf)

def poll(now):
    global tempo, volume, count, playing, beat, old, last_key
    event=keys.events.get()
    if event:
        i=event.key_number
        action=actions[i] if i<len(actions) else 'push'
        if action in codes and action in edits:
            if event.pressed:
                report(codes[action], True)
            report()
        elif action in codes:
            if event.pressed: held.add(codes[action])
            else: held.discard(codes[action])
            report()
        if event.pressed:
            if action!='push': last_key=i+1
            if action in sounds: play(action)
            elif action=='increment': count+=1
            elif action=='decrement': count-=1
            elif action=='reset': count=0
            elif action=='push' and dial=='tempo':
                playing=not playing
                beat=now
    if dial!='none':
        position=wheel.position
        delta=position-old
        old=position
        if dial=='tempo': tempo=max(1,min(@MAX_TEMPO@,tempo+delta))
        if dial=='volume': volume=max(0,min(100,volume+delta))
        if dial=='counter': count+=delta
        if dial=='arrows' and delta:
            report(82 if delta>0 else 81)
            report()
    if playing and now>=beat:
        play('click')
        beat=max(now,beat)+60/tempo
    if display: show(count if counter else tempo if dial=='tempo' else volume if dial=='volume' else last_key)

while True:
    poll(time.monotonic())
    time.sleep(@POLL_SECONDS@)
""".replace("@POLL_SECONDS@", str(POLL_MS / 1000))
    .replace("@MAX_TEMPO@", str(MAX_TEMPO))
    .replace("@KEY_SLOTS@", str(HID_KEY_SLOTS))
)


def generate(root, spec, panel):
    # Require explicit CircuitPython board attributes, never assume a GPIO prefix.
    names = [k["gpio"] for k in panel["keys"]] + list(panel["pins"].values())
    require(
        all(
            isinstance(n, str) and n.isidentifier() and not n.startswith("_")
            for n in names
        ),
        "缺少固件引脚名称",
    )
    root.mkdir()
    actions = spec["actions"]
    pins = panel["pins"]
    sounds = sorted(
        set(actions).intersection(SOUNDS + NOTES)
        | ({"click"} if spec["dial"] == "tempo" else set())
    )
    bindings = dict(
        actions=actions,
        inputs=[k["gpio"] for k in panel["keys"]]
        + ([pins["PUSH"]] if "PUSH" in pins else []),
        pins=pins,
        sounds=sounds,
        codes={x: HID[x] for x in actions if x in HID},
        edits=[x for x in actions if x in EDIT.values()],
        **{k: spec[k] for k in ("dial", "tempo", "counter", "display")},
    )
    source = "".join(f"{k} = {v!r}\n" for k, v in bindings.items()) + RUNTIME
    compile(source, "code.py", "exec")
    (root / "code.py").write_text(source, "ascii")
    for action in sounds:
        sample(root / (action + ".wav"), action)
    return bindings


MODULES = {
    "board",
    "time",
    "keypad",
    "rotaryio",
    "usb_hid",
    "busio",
    "audiocore",
    "audiomixer",
    "audiopwmio",
}


def inspect(root, bindings):
    folder = root / "firmware"
    tree = ast.parse((folder / "code.py").read_text("ascii"))
    imports = {
        n.name
        for row in ast.walk(tree)
        if isinstance(row, ast.Import)
        for n in row.names
    }
    require(
        imports <= MODULES
        and not any(isinstance(r, ast.ImportFrom) for r in ast.walk(tree)),
        "未核实的固件依赖",
    )
    for action in bindings["sounds"]:
        try:
            with wave.open(str(folder / (action + ".wav")), "rb") as f:
                count = f.getnframes()
                require(
                    f.getparams()[:3] == (1, 2, RATE) and count > 0,
                    "音频资源参数或长度不符",
                )
                # Check the actual PCM stream, without allocating a buffer
                # based on a duration or an untrusted frame count.
                while count:
                    frames = min(count, RATE)  # one second per read
                    require(len(f.readframes(frames)) == 2 * frames, "音频数据缺失")
                    count -= frames
        except (wave.Error, EOFError) as exc:
            raise ValueError("音频资源损坏") from exc
    assets = {}
    for asset in folder.iterdir():
        with asset.open("rb") as stream:
            assets[asset.name] = {
                "bytes": asset.stat().st_size,
                "sha256": hashlib.file_digest(stream, "sha256").hexdigest(),
            }
    require(
        set(assets) == {"code.py", *(a + ".wav" for a in bindings["sounds"])},
        "程序文件不符",
    )
    return {
        "status": "source_only",
        "imports": sorted(imports),
        "assets": assets,
        "device_verified": False,
    }
