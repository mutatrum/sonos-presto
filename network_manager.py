import network
import time
import config


def _get_wlan():
    return network.WLAN(network.STA_IF)


def is_connected():
    """Returns True if Wi-Fi is active, associated, and has an IP address."""
    try:
        wlan = _get_wlan()
        return wlan.active() and wlan.isconnected() and wlan.status() == 3
    except Exception:
        return False


def get_ip():
    """Returns the current station IP address, or None if not connected."""
    try:
        wlan = _get_wlan()
        if wlan.active() and wlan.isconnected():
            return wlan.ifconfig()[0]
    except Exception:
        pass
    return None


def _disable_power_save(wlan):
    """Disables CYW43 power-saving mode to prevent dropped SSDP/TCP packets."""
    try:
        pm_none = getattr(network.WLAN, "PM_NONE", 0xA11140)
        wlan.config(pm=pm_none)
    except Exception:
        pass


def _get_rssi(wlan):
    try:
        return wlan.status("rssi")
    except Exception:
        return 0


def connect_wifi(timeout=30, reset_radio=False):
    """Connects to Wi-Fi using credentials from config.py."""
    wlan = _get_wlan()

    if not reset_radio and wlan.active() and wlan.isconnected() and wlan.status() == 3:
        _disable_power_save(wlan)
        return wlan.ifconfig()[0], _get_rssi(wlan)

    if reset_radio:
        try:
            wlan.disconnect()
        except Exception:
            pass
        try:
            wlan.active(False)
            time.sleep_ms(300)
        except Exception:
            pass

    wlan.active(True)
    _disable_power_save(wlan)

    # Clear any stale association attempt before connecting
    if wlan.status() != 0:
        try:
            wlan.disconnect()
            time.sleep_ms(200)
        except Exception:
            pass

    print(f"Connecting to '{config.SSID}'...")
    wlan.connect(config.SSID, config.PASSWORD)

    deadline = time.ticks_add(time.ticks_ms(), int(timeout * 1000))
    last_log_s = -1

    while time.ticks_diff(deadline, time.ticks_ms()) > 0:
        status = wlan.status()
        if status < 0 or status >= 3:
            break
        remaining_s = time.ticks_diff(deadline, time.ticks_ms()) // 1000
        if remaining_s != last_log_s:
            last_log_s = remaining_s
            print(f"Waiting for WiFi... ({remaining_s}s, status={status})")
        time.sleep_ms(250)

    status = wlan.status()
    if status != 3 or not wlan.isconnected():
        try:
            wlan.disconnect()
        except Exception:
            pass
        raise RuntimeError(f"WiFi failed (status={status})")

    ip = wlan.ifconfig()[0]
    rssi = _get_rssi(wlan)
    print(f"Connected! IP: {ip}, RSSI: {rssi}dBm")
    return ip, rssi
