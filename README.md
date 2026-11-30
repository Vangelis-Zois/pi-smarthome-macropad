# Raspberry Pi Local Smart-Room Macro-Pad

An embedded Linux hardware controller built on a Raspberry Pi 4B featuring a custom 3D-printed enclosure, 10 mechanical switches, and a rotary encoder. It provides zero-cloud, low-latency LAN control across **WiZ smart bulbs**, **OpenRGB PC lighting**, and **Tuya/Smart Life smart plugs** via an asynchronous Python daemon managed by `systemd`.

![Macro-Pad Hero](assets/macropad_hero.jpg)

---

## Key Features

- **100% Local LAN Control:** No cloud polling or internet dependency—communicates directly over local UDP/TCP with WiZ bulbs, OpenRGB SDK Server, and Tuya protocol v3.3 plugs.
- **Multi-Protocol Orchestration:** Synchronizes room lighting scenes, PC case/RAM/GPU RGB profiles, and smart-plug power states from a single physical interface.
- **Fault-Tolerant Concurrency:** Combines `asyncio` for fast UDP bulb broadcasts with dedicated per-plug worker threads to handle slow or single-socket IoT devices without blocking physical inputs.
- **Debounced Rotary Dimmer:** Smooth hardware brightness control (10–255 in steps of 15) with a 200 ms debounce timer to prevent network flooding during rapid turns.
- **Hardware PC Sync Toggle:** Dedicated switch to bind or unbind OpenRGB synchronization on the fly without touching config files.
- **Custom Mechanical Design:** Parametric SolidWorks enclosure (`shell`) and rotary knob (`cap`) with print-ready and universal CAD exports.
- **Headless Linux Deployment:** Runs automatically on boot as a `systemd` service with crash recovery and structured `journalctl` logging.

---

## System Architecture

```text
[10 Mechanical Switches + Rotary Encoder]
                   │ (GPIO / Internal Pull-Up)
                   ▼
      [Raspberry Pi 4B - button_light.py]
       ├── asyncio (UDP, 1.0s timeout) ──────► WiZ Smart Bulbs
       ├── OpenRGB Client (TCP :6742) ───────► PC OpenRGB SDK Server
       └── Per-Plug Worker Threads (TCP :6668)► Tuya / Smart Life Plugs
```

### Engineering Notes: Solving Tuya Port `6668` Contention

Tuya Wi-Fi smart plugs accept **only one active local TCP connection on port `6668`** at a time. Rapid button presses, unclosed sockets, or simultaneous retry threads cause immediate `Err 901` (`Unable to Connect`) collisions or leave half-open sockets that wedge the plug.

To make local control reliable without freezing the rest of the macro-pad:
1. **Per-Plug Worker Threads:** Each configured plug gets a single persistent daemon thread driven by a `threading.Event` and a shared target state. The Pi can never open two concurrent connections to the same plug.
2. **State Coalescing:** If the master power knob is pressed again while a previous retry is in progress, the worker immediately abandons the stale attempt and switches to the latest target state.
3. **Strict Socket Teardown & Backoff:** Every attempt uses `set_socketPersistent(False)` and calls `device.close()` inside a `finally:` block, paired with up to 3 attempts spaced `1.2s` apart so sleeping plugs can wake cleanly.

---

## Hardware & Wiring

### Bill of Materials
- **Controller:** Raspberry Pi 4B (any 40-pin Raspberry Pi running Raspberry Pi OS works)
- **Inputs:** 10x mechanical keyboard switches, 1x EC11 rotary encoder with push button
- **Enclosure:** Custom 3D-printed shell and rotary cap (files in `cad/`)
- **Wiring:** Hookup wire / jumper leads connecting each switch between its assigned GPIO pin and common `GND`

### Default GPIO Pinout (BCM Numbering)

All inputs use `gpiozero`'s internal pull-up resistors (`bounce_time=0.05`). Wire one side of every switch (and the encoder's `GND` / switch common) to Raspberry Pi **Ground**.

| Input | Default BCM Pin | Function | WiZ Action | OpenRGB Profile |
| :--- | :---: | :--- | :--- | :--- |
| **Rotary Encoder A** | `GPIO 17` | Brightness dial (CLK) | Brightness +15 / -15 (debounced) | — |
| **Rotary Encoder B** | `GPIO 22` | Brightness dial (DT) | Brightness +15 / -15 (debounced) | — |
| **Encoder Push** | `GPIO 23` | Master Power Toggle | Toggle ON/OFF (+ Smart Plugs) | `Daylight` / `Off` |
| **Switch 1** | `GPIO 21` | Daylight White | Scene `12` (Brightness `255`) | `Daylight` |
| **Switch 2** | `GPIO 20` | Cosy Warm | RGB `(255, 140, 30)` (Brightness `180`) | `Warm` |
| **Switch 3** | `GPIO 16` | Jungle Mode | Scene `24` (Brightness `200`, Speed `40`) | `Green` |
| **Switch 4** | `GPIO 12` | Optimal Focus | Color Temp `6500K` (Brightness `255`) | `Focus` |
| **Switch 5** | `GPIO 26` | Ocean Mode | Scene `1` (Brightness `255`, Speed `45`) | `Blue` |
| **Switch 6** | `GPIO 19` | PC Sync Toggle | Toggles OpenRGB sync (`BOUND`/`UNBOUND`) | — |
| **Switch 7** | `GPIO 27` | Christmas Mode | Scene `27` (Brightness `200`) | `Christmas` |
| **Switch 8** | `GPIO 5` | Party Mode | Scene `4` (Brightness `255`, Speed `40`) | `Focus` |
| **Switch 9** | `GPIO 6` | Deepdive Mode | Scene `23` (Brightness `255`, Speed `40`) | `Blue` |
| **Switch 10** | `GPIO 13` | Fireplace Mode | Scene `5` (Brightness `180`, Speed `20`) | `Warm` |

*Pin mappings can be customized in `config.json` without editing `button_light.py`.*

---

## Gallery

| Finished Build | Wiring & Internals |
| :---: | :---: |
| ![Macro-Pad Angle](assets/macropad_angle.jpg) | ![Macro-Pad Wiring](assets/macropad_wiring.jpg) |

---

## CAD & 3D Printing

All mechanical files are located in the [`cad/`](cad/) directory:

- **Native CAD:** `shell.SLDPRT`, `cap.SLDPRT` (SolidWorks source parts)
- **Universal CAD:** `shell.STEP`, `cap.STEP` (STEP AP214 for Fusion, FreeCAD, Onshape)
- **Print Files:** `shell.3MF`, `cap.3MF` (and `.STL` meshes for direct slicing / browser preview)

**Recommended Print Settings:**
- **Material:** PLA, PETG, or ABS
- **Layer Height:** `0.20 mm` (`0.12–0.16 mm` for the rotary cap for smoother fitment)
- **Perimeters / Infill:** 3 walls, 15–20% gyroid or grid infill

---

## Repository Structure

```text
pi-smarthome-macropad/
├── assets/                       # Build photos and hardware media
├── cad/                          # Enclosure & rotary cap CAD (.SLDPRT, .STEP, .3MF, .STL)
├── button_light.py               # Main async GPIO & LAN device controller
├── config.example.json           # Sanitized configuration template (copy to config.json)
├── requirements.txt              # Python package dependencies
├── rgb_buttons.service.example   # systemd unit file template
├── .gitignore                    # Excludes local keys, Tuya scan artifacts, and venvs
└── LICENSE                       # MIT License
```

---

## Software Setup & Deployment

### 1. Clone and Create the Virtual Environment

Use `--system-site-packages` on Raspberry Pi OS so `gpiozero` can leverage the preinstalled system GPIO pin backend (`lgpio`) cleanly:

```bash
git clone [https://github.com/Vangelis-Zois/pi-smarthome-macropad.git](https://github.com/Vangelis-Zois/pi-smarthome-macropad.git)
cd pi-smarthome-macropad
python3 -m venv venv --system-site-packages
source venv/bin/activate
pip install -r requirements.txt
```

### 2. Configure Your Local Devices (`config.json`)

Copy the example config and fill in your local static IPs and Tuya credentials:

```bash
cp config.example.json config.json
nano config.json
```

- **Static IPs:** Assign DHCP Address Reservations in your router for your WiZ bulbs, PC, and Tuya plugs so their local IPs do not drift.
- **Tuya Device IDs & Local Keys:** Run the TinyTuya setup wizard once inside the virtual environment (`python3 -m tinytuya wizard`) or scan your LAN (`python3 -m tinytuya scan`) to retrieve each plug's `id`, `key`, and `version`. Keep `config.json`, `tinytuya.json`, `devices.json`, and `snapshot.json` out of Git (all are already ignored in `.gitignore`).
- **OpenRGB PC Setup:**
  1. In **OpenRGB** on your PC, save profiles matching the names in `button_light.py` (`Daylight`, `Off`, `Warm`, `Green`, `Focus`, `Blue`, `Christmas`).
  2. Enable the **SDK Server** (`Host: 0.0.0.0`, `Port: 6742`) and set it to start automatically.
  3. Allow inbound TCP traffic on port `6742` in Windows Firewall on your private LAN profile.

### 3. Test Manually

```bash
./venv/bin/python3 -u button_light.py
```

Press a switch or rotate the encoder and verify stdout logs and device responses.

### 4. Deploy as a `systemd` Service

Copy the service template, replace `YOUR_PI_USERNAME` (and directory path if different), and enable it on boot:

```bash
sudo cp rgb_buttons.service.example /etc/systemd/system/rgb_buttons.service
sudo nano /etc/systemd/system/rgb_buttons.service
sudo systemctl daemon-reload
sudo systemctl enable --now rgb_buttons.service
```

Check service status and live logs:

```bash
sudo systemctl status rgb_buttons.service
journalctl -u rgb_buttons.service -f
```

---

## Reliability Tips (Raspberry Pi & Local IoT)

- **Disable Raspberry Pi Wi-Fi Power Saving:** Prevents idle latency spikes and first-packet timeouts on `wlan0`:
  ```bash
  sudo iw wlan0 set power_save off
  printf "[connection]\nwifi.powersave = 2\n" | sudo tee /etc/NetworkManager/conf.d/wifi-powersave-off.conf > /dev/null
  ```
- **Avoid Smart Life App Lockouts:** Because Tuya plugs only allow one local TCP connection on port `6668`, force-close the Smart Life mobile app when not actively configuring devices (or restrict its background network activity on Wi-Fi).
- **Pin 2.4 GHz IoT Devices on Mesh Routers:** On mesh Wi-Fi systems (such as TP-Link Deco), disable **Mesh Technology / Fast Roaming** for the smart plugs so they stay locked to the nearest access point instead of dropping packets during roaming.

---

## License

This project is licensed under the **MIT License** — see the [LICENSE](LICENSE) file for details.
