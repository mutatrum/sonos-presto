# Sonos Presto & Cosmic Unicorn Controller

A lightweight, dependency-free Sonos album art display and controller for MicroPython, supporting both the **Pimoroni Presto** (RP2350, 480x480 touchscreen + ambient RGB LEDs) and the **Pimoroni Cosmic Unicorn** (RP2040 / Pico W, 32x32 RGB LED matrix + physical buttons) from a single unified codebase.

## Features

- **Unified Hardware Auto-Detection**: Automatically detects whether it is running on a Pimoroni Presto or Cosmic Unicorn and selects the appropriate display, input, and memory settings.
- **Instant Push Updates (UPnP GENA)**: Subscribes to Sonos `AVTransport/Event` notifications for near-instant start, pause, stop, and track changes, backed by a periodic fallback poll and automatic renewal.
- **Reliable Room & Group Tracking**: Uses Sonos `ZoneGroupTopology` to link the configured room (skipping invisible/bonded Subs and satellites) and automatically follows the active Group Coordinator when speakers are grouped.
- **Fast Album Art Rendering & Caching**:
  - **Presto**: Direct 480x480 decode when dimensions match, `JPEG_SCALE_HALF` / `JPEG_SCALE_QUARTER` downscaling for oversized artwork, Viper-accelerated RGB565 blitting, and a 4-entry PSRAM art cache for instant pause/resume.
  - **Cosmic Unicorn**: Automatic `jpegdec` downscaling (`1/2`, `1/4`, or `1/8`) so large album covers fit comfortably in RP2040 SRAM.
  - Gracefully skips unsupported progressive JPEGs and falls back to track/radio text metadata when no album art is available.
- **Auto-Sleep & Clean Ambient LED Off**: Automatically puts the display and Presto backside ambient LEDs to sleep when playback stops, waking immediately when music resumes or on user input.
- **Long-Running Stability**: Disables CYW43 Wi-Fi power-saving, recovers automatically from Wi-Fi drops and Sonos IP changes, uses wraparound-safe `ticks_ms()` timers, and closes all sockets cleanly.

## Controls

### Pimoroni Presto (Touchscreen)
- **Tap**: Play / Pause
- **Swipe Right**: Next Track
- **Swipe Left**: Previous Track
- **Vertical Drag (Right Side)**: Volume Up / Down
- **Vertical Drag (Left Side)**: Display Brightness Up / Down

### Pimoroni Cosmic Unicorn (Buttons)
- **A**: Play / Pause
- **B**: Previous Track
- **C**: Next Track
- **D**: Cycle render mode (`AUTO` / `AVG` / `MODE` / `POP` / `NEAR` / `AMB`)
- **Volume +/-**: Volume Up / Down
- **Brightness +/-**: Display Brightness Up / Down
- **Sleep**: Toggle manual display sleep

## Hardware Requirements

- [Pimoroni Presto](https://shop.pimoroni.com/products/presto) (tested with Pimoroni Presto MicroPython v2.0.0 / MicroPython 1.29.0) **or** [Pimoroni Cosmic Unicorn](https://shop.pimoroni.com/products/cosmic-unicorn)
- Sonos speaker(s) on the same local network

## Installation & Setup

1. **Flash Firmware**: Install the latest Pimoroni MicroPython firmware for your board.
2. **Configure**: Copy `config.py.example` to `config.py` and set your Wi-Fi and Sonos room name:
   ```python
   SSID = "Your_WiFi_Name"
   PASSWORD = "Your_WiFi_Password"
   ROOM_NAME = "Living Room"  # Exact Sonos room name
   ```
3. **Upload Files**: Copy the Python files to the root of the device using `mpremote` or Thonny:
   ```bash
   mpremote fs cp config.py main.py network_manager.py sonos_client.py display_manager.py display_presto.py display_cosmic.py tiny_font.py touch_manager.py button_manager.py :
   ```
4. **Run**: Reset the board; execution starts automatically from `main.py`.
