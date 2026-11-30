import asyncio
import json
import sys
import threading
from pathlib import Path
from signal import pause

import tinytuya
from gpiozero import Button, RotaryEncoder
from openrgb import OpenRGBClient
from pywizlight import PilotBuilder, wizlight

# ==============================================================================
# WIZ BUILT-IN SCENE ID REFERENCE (pywizlight)
# Use inside PilotBuilder(scene=ID, brightness=200, speed=100) [speed: 10-200]
# ------------------------------------------------------------------------------
#  1: Ocean           | 13: Cool white      | 25: Mojito
#  2: Romance         | 14: Night light     | 26: Club
#  3: Sunset          | 15: Focus           | 27: Christmas
#  4: Party           | 16: Relax           | 28: Halloween
#  5: Fireplace       | 17: True colors     | 29: Candlelight
#  6: Cozy            | 18: TV time         | 30: Golden white
#  7: Forest          | 19: Plantgrowth     | 31: Pulse
#  8: Pastel Colors   | 20: Spring          | 32: Steampunk
#  9: Wake up         | 21: Summer          | 33: Diwali
# 10: Bedtime         | 22: Fall            | 35: Alarm
# 11: Warm White      | 23: Deepdive        | 36: Snowy sky
# 12: Daylight        | 24: Jungle          | 1000: Rhythm
# ==============================================================================

CONFIG_PATH = Path(__file__).resolve().parent / "config.json"


def load_config(path: Path) -> dict:
    if not path.exists():
        print(
            f"Error: Configuration file not found at {path}.\n"
            "Copy 'config.example.json' to 'config.json' and fill in your local device details."
        )
        sys.exit(1)
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


CONFIG = load_config(CONFIG_PATH)

# --- Hardware Setup (10 Mechanical Switches + 1 Rotary Encoder, BCM Pinout) ---
PINS = CONFIG.get("gpio_pins", {})

encoder = RotaryEncoder(
    PINS.get("encoder_a", 17),
    PINS.get("encoder_b", 22),
    max_steps=0,
)
knob_btn = Button(PINS.get("encoder_btn", 23), bounce_time=0.05)

btn_daylight  = Button(PINS.get("daylight", 21), bounce_time=0.05)   # Switch 1: Daylight
btn_warm      = Button(PINS.get("warm", 20), bounce_time=0.05)       # Switch 2: Warm
btn_green     = Button(PINS.get("green", 16), bounce_time=0.05)      # Switch 3: Jungle (40% speed) + PC Green
btn_focus     = Button(PINS.get("focus", 12), bounce_time=0.05)      # Switch 4: Focus
btn_blue      = Button(PINS.get("blue", 26), bounce_time=0.05)       # Switch 5: Ocean (45% speed) + PC Blue
btn_pc_sync   = Button(PINS.get("pc_sync", 19), bounce_time=0.05)    # Switch 6: PC Sync Toggle
btn_christmas = Button(PINS.get("christmas", 27), bounce_time=0.05)  # Switch 7: Christmas + PC Christmas
btn_party     = Button(PINS.get("party", 5), bounce_time=0.05)       # Switch 8: Party (40% speed) + PC Focus
btn_deepdive  = Button(PINS.get("deepdive", 6), bounce_time=0.05)    # Switch 9: Deepdive (40% speed) + PC Blue
btn_fireplace = Button(PINS.get("fireplace", 13), bounce_time=0.05)  # Switch 10: Fireplace (20% speed) + PC Warm

# --- Network & Device Configuration ---
LIGHT_IPS = CONFIG.get("wiz_lights", [])
SMART_PLUGS = CONFIG.get("smart_plugs", [])

OPENRGB_CFG = CONFIG.get("openrgb", {})
OPENRGB_ENABLED = bool(OPENRGB_CFG.get("enabled", True))
PC_IP = OPENRGB_CFG.get("ip", "")
PC_PORT = int(OPENRGB_CFG.get("port", 6742))
PC_ON_PROFILE = OPENRGB_CFG.get("on_profile", "Daylight")
PC_OFF_PROFILE = OPENRGB_CFG.get("off_profile", "Off")

# --- Global Runtime States ---
is_processing = False
system_is_on = False
pc_sync_enabled = OPENRGB_ENABLED
current_brightness = 255
dial_timer = None
rgb_client = None

# --- Per-Plug Single Worker (Prevents Tuya TCP Port 6668 Collisions) ---
plug_events = {p["id"]: threading.Event() for p in SMART_PLUGS}
plug_targets = {p["id"]: None for p in SMART_PLUGS}


def plug_worker(plug_cfg: dict) -> None:
    plug_id = plug_cfg["id"]
    event = plug_events[plug_id]
    while True:
        event.wait()
        while True:
            event.clear()
            turn_on = plug_targets[plug_id]
            if turn_on is None:
                break

            for attempt in range(1, 4):
                if event.is_set():
                    break
                device = None
                succeeded = False
                try:
                    device = tinytuya.OutletDevice(
                        plug_cfg["id"],
                        plug_cfg["ip"],
                        plug_cfg["key"],
                        connection_timeout=2.0,
                    )
                    device.set_version(float(plug_cfg.get("version", 3.3)))
                    device.set_socketTimeout(2.5)
                    device.set_socketRetryLimit(1)
                    device.set_socketPersistent(False)

                    dps = int(plug_cfg.get("dps", 1))
                    res = (
                        device.turn_on(switch=dps)
                        if turn_on
                        else device.turn_off(switch=dps)
                    )
                    if isinstance(res, dict) and "Error" in res:
                        err_code = res.get("Err", "?")
                        print(
                            f"Tuya Notice ({plug_cfg['name']}, try {attempt}/3, Err {err_code}): {res['Error']}"
                        )
                    else:
                        if attempt > 1:
                            print(f"Tuya Recovered ({plug_cfg['name']}) on try {attempt}/3")
                        succeeded = True
                except Exception as e:
                    print(f"Tuya Error ({plug_cfg['name']}, try {attempt}/3): {e}")
                finally:
                    if device is not None:
                        try:
                            device.close()
                        except Exception:
                            pass

                if succeeded:
                    break
                if attempt < 3 and event.wait(1.2):
                    break

            if not event.is_set():
                break


for _plug in SMART_PLUGS:
    threading.Thread(target=plug_worker, args=(_plug,), daemon=True).start()


def dispatch_plugs(turn_on: bool) -> None:
    for plug in SMART_PLUGS:
        plug_targets[plug["id"]] = turn_on
        plug_events[plug["id"]].set()


def set_pc_lighting(pc_profile_name: str) -> None:
    global rgb_client
    if not pc_sync_enabled or not PC_IP:
        return
    try:
        if rgb_client is None:
            rgb_client = OpenRGBClient(PC_IP, PC_PORT, name="Pi_MacroPad_Controller")
        rgb_client.load_profile(pc_profile_name)
    except Exception as e:
        if "timed out" in str(e).lower():
            print(f"OpenRGB: Profile '{pc_profile_name}' triggered, but PC was slow.")
        else:
            print(f"OpenRGB Network Error: {e}")
            rgb_client = None


async def set_wiz_power(turn_on: bool, builder: PilotBuilder | None = None) -> None:
    if not LIGHT_IPS:
        return
    lights = [wizlight(ip) for ip in LIGHT_IPS]
    try:
        if turn_on:
            await asyncio.wait_for(
                asyncio.gather(*(light.turn_on(builder) for light in lights), return_exceptions=True),
                timeout=1.0,
            )
        else:
            await asyncio.wait_for(
                asyncio.gather(*(light.turn_off() for light in lights), return_exceptions=True),
                timeout=1.0,
            )
    except TimeoutError:
        print("Notice: Offline bulb timed out, skipping.")


# --- Core Lighting Logic ---
async def toggle_lights() -> None:
    global is_processing, system_is_on
    if is_processing:
        return
    is_processing = True

    try:
        system_is_on = not system_is_on
        print("\n--- Knob Pressed: System Power Toggled ---")

        if not system_is_on:
            print("Turning OFF (Lights + PC + Smart Plugs)...")
            dispatch_plugs(False)
            await asyncio.gather(
                asyncio.to_thread(set_pc_lighting, PC_OFF_PROFILE),
                set_wiz_power(False),
                return_exceptions=True,
            )
        else:
            print("Turning ON (Lights + PC + Smart Plugs)...")
            dispatch_plugs(True)
            builder = PilotBuilder(brightness=current_brightness)
            await asyncio.gather(
                asyncio.to_thread(set_pc_lighting, PC_ON_PROFILE),
                set_wiz_power(True, builder),
                return_exceptions=True,
            )
    finally:
        is_processing = False


async def apply_profile(
    builder: PilotBuilder,
    print_name: str,
    pc_profile_name: str,
    new_brightness: int | None = None,
) -> None:
    global is_processing, system_is_on, current_brightness
    if is_processing:
        return
    is_processing = True

    try:
        system_is_on = True
        print(f"\n--- {print_name} Pressed ---")

        if new_brightness is not None:
            current_brightness = new_brightness

        await asyncio.gather(
            asyncio.to_thread(set_pc_lighting, pc_profile_name),
            set_wiz_power(True, builder),
            return_exceptions=True,
        )
    finally:
        is_processing = False


async def update_brightness() -> None:
    if not system_is_on or not LIGHT_IPS:
        return

    builder = PilotBuilder(brightness=current_brightness)
    lights = [wizlight(ip) for ip in LIGHT_IPS]

    try:
        await asyncio.wait_for(
            asyncio.gather(*(light.turn_on(builder) for light in lights), return_exceptions=True),
            timeout=0.5,
        )
    except TimeoutError:
        pass


# --- Dial Debounce Logic ---
def execute_dial_sync() -> None:
    try:
        asyncio.run(update_brightness())
    except RuntimeError:
        pass


# --- Trigger Wrappers ---
def trigger_toggle() -> None:
    asyncio.run(toggle_lights())


def trigger_bright_up() -> None:
    global current_brightness, dial_timer
    current_brightness = min(255, current_brightness + 15)
    print(f"Brightness UP: {current_brightness}")

    if dial_timer is not None:
        dial_timer.cancel()

    dial_timer = threading.Timer(0.2, execute_dial_sync)
    dial_timer.start()


def trigger_bright_down() -> None:
    global current_brightness, dial_timer
    current_brightness = max(10, current_brightness - 15)
    print(f"Brightness DOWN: {current_brightness}")

    if dial_timer is not None:
        dial_timer.cancel()

    dial_timer = threading.Timer(0.2, execute_dial_sync)
    dial_timer.start()


def trigger_daylight() -> None:
    asyncio.run(apply_profile(PilotBuilder(scene=12, brightness=255), "Daylight White", "Daylight", 255))


def trigger_warm() -> None:
    asyncio.run(apply_profile(PilotBuilder(rgb=(255, 140, 30), brightness=180), "Cosy Warm", "Warm", 180))


def trigger_green() -> None:
    asyncio.run(apply_profile(PilotBuilder(scene=24, brightness=200, speed=40), "Jungle Mode", "Green", 200))


def trigger_focus() -> None:
    asyncio.run(apply_profile(PilotBuilder(colortemp=6500, brightness=255), "Optimal Focus", "Focus", 255))


def trigger_blue() -> None:
    asyncio.run(apply_profile(PilotBuilder(scene=1, brightness=255, speed=45), "Ocean Mode", "Blue", 255))


def trigger_christmas() -> None:
    asyncio.run(apply_profile(PilotBuilder(scene=27, brightness=200), "Christmas Mode", "Christmas", 200))


def trigger_party() -> None:
    asyncio.run(apply_profile(PilotBuilder(scene=4, brightness=255, speed=40), "Party Mode", "Focus", 255))


def trigger_deepdive() -> None:
    asyncio.run(apply_profile(PilotBuilder(scene=23, brightness=255, speed=40), "Deepdive Mode", "Blue", 255))


def trigger_fireplace() -> None:
    asyncio.run(apply_profile(PilotBuilder(scene=5, brightness=180, speed=20), "Fireplace Mode", "Warm", 180))


def trigger_pc_sync() -> None:
    global pc_sync_enabled
    pc_sync_enabled = not pc_sync_enabled
    state = "BOUND" if pc_sync_enabled else "UNBOUND"
    print(f"\n--- PC Sync Toggled: {state} ---")


# --- Hardware Bindings ---
knob_btn.when_pressed = trigger_toggle
encoder.when_rotated_clockwise = trigger_bright_up
encoder.when_rotated_counter_clockwise = trigger_bright_down

btn_daylight.when_pressed  = trigger_daylight
btn_warm.when_pressed      = trigger_warm
btn_green.when_pressed     = trigger_green
btn_focus.when_pressed     = trigger_focus
btn_blue.when_pressed      = trigger_blue
btn_pc_sync.when_pressed   = trigger_pc_sync
btn_christmas.when_pressed = trigger_christmas
btn_party.when_pressed     = trigger_party
btn_deepdive.when_pressed  = trigger_deepdive
btn_fireplace.when_pressed = trigger_fireplace

print(
    f"Macro-Pad Active: Listening for 10 switches, rotary encoder, "
    f"{len(LIGHT_IPS)} WiZ bulb(s), and {len(SMART_PLUGS)} Tuya plug(s)..."
)
pause()