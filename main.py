import gc
import time
import config
import network_manager
import sonos_client
import display_manager

GENA_PORT = 1401
GENA_TIMEOUT_SEC = 1800


def _get_action_class(platform):
    if platform == "presto":
        from touch_manager import Action
        return Action
    from button_manager import Action
    return Action


def ensure_wifi(display, show_status=True):
    """Ensures Wi-Fi is connected, retrying indefinitely with backoff and radio reset."""
    if network_manager.is_connected():
        return network_manager.get_ip()

    retry_count = 0
    while not network_manager.is_connected():
        retry_count += 1
        if show_status:
            display.turn_on()
            if retry_count == 1:
                display.show_text(f"Joining\n{config.SSID}...")
            else:
                display.show_text(f"WiFi Retry ({retry_count})\n{config.SSID}...")
        try:
            ip, rssi = network_manager.connect_wifi(
                timeout=30,
                reset_radio=(retry_count > 1),
            )
            if show_status:
                display.show_text(f"Connected!\n{ip}\nRSSI: {rssi}dBm")
                time.sleep(1.5)
            return ip
        except Exception as e:
            print(f"WiFi Connection Error (Attempt {retry_count}): {e}")
            wait_s = min(30, 3 * retry_count)
            if show_status:
                display.show_text(f"WiFi Fail ({retry_count})\nRetry in {wait_s}s...")
            time.sleep(wait_s)
    return network_manager.get_ip()


def discover_target_room(display):
    """Discovers Sonos speakers and returns (target_sonos, udn_map)."""
    discovery_attempts = 0

    while True:
        ensure_wifi(display, show_status=True)

        discovery_attempts += 1
        display.turn_on()
        display.show_text(f"Searching Sonos...\n(Attempt {discovery_attempts})")

        devices = sonos_client.discover_devices(timeout=3)
        print(f"Found {len(devices)} Sonos SSDP responders")

        udn_map = {}
        target_sonos = None

        # Fast path: query ZoneGroupTopology on the first responsive speaker
        for device in devices:
            topo = device.get_zone_group_topology()
            if topo:
                devices_by_udn, room_to_device, _ = topo
                udn_map.update(devices_by_udn)
                print(f"Topology rooms: {list(room_to_device.keys())}")
                if config.ROOM_NAME in room_to_device:
                    target_sonos = room_to_device[config.ROOM_NAME]
                    print(f"Matched '{config.ROOM_NAME}' via topology -> {target_sonos.ip}")
                break

        # Fallback: inspect individual devices if topology didn't find the target room
        if target_sonos is None:
            for device in devices:
                try:
                    name, udn = device.get_device_info()
                    print(f"Check: {device.ip} -> {name} ({udn}, inv={device.invisible})")
                    if udn:
                        udn_map[udn] = device
                    if name == config.ROOM_NAME:
                        if target_sonos is None or (target_sonos.invisible and not device.invisible):
                            target_sonos = device
                except Exception as e:
                    print(f"Error checking device {device.ip}: {e}")

        if target_sonos is not None:
            display.show_text(f"Linked:\n{config.ROOM_NAME}")
            time.sleep(1)
            return target_sonos, udn_map

        display.show_text(f"Room Not Found:\n{config.ROOM_NAME}\nRetrying...")
        time.sleep(2)


def resolve_coordinator(target_sonos, udn_map):
    """
    Checks if target_sonos is a group member (x-rincon:...) and returns
    (coordinator_device, position_info).
    """
    info = target_sonos.get_position_info()
    if not info:
        return target_sonos, info

    track_uri = info.get("track_uri", "")
    if track_uri.startswith("x-rincon:"):
        rincon_part = track_uri.split(":", 1)[1].split("#", 1)[0]
        rincon_id = "uuid:" + rincon_part
        if rincon_id not in udn_map:
            topo = target_sonos.get_zone_group_topology()
            if topo:
                udn_map.update(topo[0])
        if rincon_id in udn_map:
            coord = udn_map[rincon_id]
            if coord.ip != target_sonos.ip:
                print(f"Following Group Coordinator: {coord.ip}")
                coord_info = coord.get_position_info()
                return coord, coord_info

    return target_sonos, info


def subscribe_push(coordinator, local_ip, event_listener):
    """Subscribes to AVTransport UPnP GENA push events on coordinator."""
    if not local_ip:
        return None, None
    try:
        if event_listener.sock is None:
            event_listener.start()
        callback_url = f"http://{local_ip}:{event_listener.port}/notify"
        sid, timeout_sec = coordinator.subscribe_av_transport(callback_url, timeout_sec=GENA_TIMEOUT_SEC)
        if sid:
            renew_ms = max(60, timeout_sec - 300) * 1000
            renew_at = time.ticks_add(time.ticks_ms(), renew_ms)
            print(f"GENA Subscribed ({coordinator.ip}): {sid} (timeout={timeout_sec}s)")
            return sid, renew_at
    except Exception as e:
        print(f"GENA setup error: {e}")
    return None, None


def recover_wifi_and_push(display, active_coordinator, event_listener, display_is_on):
    """Reconnects Wi-Fi and re-establishes UPnP GENA subscription."""
    print("WiFi disconnected mid-loop. Reconnecting...")
    event_listener.close()
    if display_is_on:
        display.turn_off()
    local_ip = ensure_wifi(display, show_status=True)
    sub_sid, sub_renew_at = subscribe_push(active_coordinator, local_ip, event_listener)
    sub_retry_at = None if sub_sid else time.ticks_add(time.ticks_ms(), 60000)
    return local_ip, sub_sid, sub_renew_at, sub_retry_at


def main():
    gc.collect()
    display = display_manager.DisplayManager()
    gc.collect()
    Action = _get_action_class(display.platform)
    input_mgr = display.create_input_manager()
    event_listener = sonos_client.SonosEventListener(port=GENA_PORT)
    gc.collect()

    display.show_text("Booting...")
    local_ip = ensure_wifi(display, show_status=True)

    current_brightness = display.brightness
    art_cache = {}
    art_cache_order = []

    while True:
        target_sonos, udn_map = discover_target_room(display)
        local_ip = network_manager.get_ip()
        active_coordinator = target_sonos

        last_art_uri = None
        failed_art_uri = None
        failed_art_retry_at = None
        text_fallback_since = None
        sonos_fail_count = 0
        manual_sleep = False

        # Initial playback check (following group coordinator if grouped)
        try:
            active_coordinator, _ = resolve_coordinator(target_sonos, udn_map)
            initial_state = active_coordinator.get_transport_info()
        except Exception as e:
            print(f"Initial State Error: {e}")
            initial_state = "STOPPED"

        print(f"Startup Music Status: {initial_state}")
        display_is_on = initial_state in ("PLAYING", "TRANSITIONING")
        if not display_is_on:
            print("Music is not active. Sleeping display.")
            display.turn_off()
        else:
            print("Music is active. Keeping display on.")
            display.turn_on(current_brightness)

        # Subscribe to UPnP GENA push events on the active coordinator
        sub_coord = active_coordinator
        sub_sid, sub_renew_at = subscribe_push(active_coordinator, local_ip, event_listener)
        sub_retry_at = None if sub_sid else time.ticks_add(time.ticks_ms(), 60000)

        sonos_poll_interval = 15000 if sub_sid else (2000 if display_is_on else 2500)
        next_sonos_poll = time.ticks_ms()
        force_poll = True
        grace_until = None

        print(f"Entering Main Loop for {config.ROOM_NAME} ({display.platform}, push={'ON' if sub_sid else 'OFF'})...")
        loop_count = 0

        while True:
            try:
                now = time.ticks_ms()
                loop_count += 1
                if loop_count % 500 == 0:
                    gc.collect()

                # Expire wraparound-safe timers
                if grace_until is not None and time.ticks_diff(grace_until, now) <= 0:
                    grace_until = None
                if failed_art_retry_at is not None and time.ticks_diff(failed_art_retry_at, now) <= 0:
                    failed_art_retry_at = None
                    failed_art_uri = None
                    if display_is_on:
                        force_poll = True

                # --- 0. UPnP GENA Push Check (Non-blocking) ---
                event = event_listener.poll()
                if event is not None:
                    ev_state = event.get("transport_state")
                    print(f"GENA push received (state={ev_state})")
                    if ev_state in ("STOPPED", "PAUSED_PLAYBACK", "NO_MEDIA_PRESENT"):
                        manual_sleep = False
                        if grace_until is None and display_is_on:
                            print(f"Instant sleep on GENA: {ev_state}")
                            display.turn_off()
                            display_is_on = False
                    elif ev_state in ("PLAYING", "TRANSITIONING"):
                        if not manual_sleep and not display_is_on:
                            print(f"Instant wake on GENA: {ev_state}")
                            display.turn_on(current_brightness)
                            display_is_on = True
                            last_art_uri = None
                        force_poll = True
                    else:
                        force_poll = True

                # Renew or retry GENA subscription as needed
                if sub_sid is not None and sub_renew_at is not None:
                    if time.ticks_diff(sub_renew_at, now) <= 0:
                        new_sid, timeout_sec = sub_coord.renew_av_transport(sub_sid, timeout_sec=GENA_TIMEOUT_SEC)
                        if new_sid:
                            sub_renew_at = time.ticks_add(now, max(60, timeout_sec - 300) * 1000)
                            print(f"GENA Renewed ({sub_coord.ip})")
                        else:
                            sub_sid, sub_renew_at = subscribe_push(active_coordinator, local_ip, event_listener)
                            sub_coord = active_coordinator
                            sub_retry_at = None if sub_sid else time.ticks_add(now, 60000)
                elif sub_retry_at is not None and time.ticks_diff(sub_retry_at, now) <= 0:
                    sub_sid, sub_renew_at = subscribe_push(active_coordinator, local_ip, event_listener)
                    sub_coord = active_coordinator
                    sub_retry_at = None if sub_sid else time.ticks_add(now, 60000)

                # --- 1. Input Handling (Fast Poll) ---
                action = input_mgr.poll()

                if action != Action.NONE:
                    print(f"\nInput Action: {action}")

                    if action == Action.SLEEP:
                        if display_is_on:
                            display.turn_off()
                            display_is_on = False
                            manual_sleep = True
                            grace_until = None
                    else:
                        manual_sleep = False
                        grace_until = time.ticks_add(now, 5000)

                        if not display_is_on:
                            print("Input Wake Up")
                            display.turn_on(current_brightness)
                            display_is_on = True
                            last_art_uri = None
                            force_poll = True

                        if action == Action.PLAY_PAUSE:
                            state = active_coordinator.get_transport_info()
                            if state == "PLAYING":
                                active_coordinator.pause()
                                grace_until = None
                            elif state is not None:
                                active_coordinator.play()
                            next_sonos_poll = time.ticks_add(now, 350)
                        elif action == Action.NEXT:
                            active_coordinator.next()
                            next_sonos_poll = time.ticks_add(now, 350)
                        elif action == Action.PREV:
                            active_coordinator.previous()
                            next_sonos_poll = time.ticks_add(now, 350)
                        elif action == Action.VOLUME_UP:
                            target_sonos.set_relative_volume(2)
                        elif action == Action.VOLUME_DOWN:
                            target_sonos.set_relative_volume(-2)
                        elif action == Action.BRIGHT_UP:
                            step = 0.05 if display.platform == "cosmic" else 0.1
                            display.adjust_brightness(step)
                            current_brightness = display.brightness
                        elif action == Action.BRIGHT_DOWN:
                            step = 0.05 if display.platform == "cosmic" else 0.1
                            display.adjust_brightness(-step)
                            current_brightness = display.brightness
                        elif action == Action.MODE:
                            display.cycle_render_mode()

                # --- 2. Sonos Polling (Push-triggered or Fallback Interval) ---
                if force_poll or time.ticks_diff(now, next_sonos_poll) >= 0:
                    force_poll = False
                    sonos_poll_interval = 10000 if sub_sid else (2000 if display_is_on else 2500)
                    next_sonos_poll = time.ticks_add(now, sonos_poll_interval)

                    if not network_manager.is_connected():
                        local_ip, sub_sid, sub_renew_at, sub_retry_at = recover_wifi_and_push(
                            display, active_coordinator, event_listener, display_is_on
                        )
                        display_is_on = False
                        sub_coord = active_coordinator
                        last_art_uri = None
                        force_poll = True
                        continue

                    try:
                        # Follow group coordinator so transport state and metadata are accurate
                        active_coordinator, pos_info = resolve_coordinator(target_sonos, udn_map)

                        # If coordinator changed (grouped/ungrouped), move GENA subscription
                        if active_coordinator.ip != sub_coord.ip:
                            if sub_sid:
                                sub_coord.unsubscribe_av_transport(sub_sid)
                            sub_coord = active_coordinator
                            sub_sid, sub_renew_at = subscribe_push(active_coordinator, local_ip, event_listener)
                            sub_retry_at = None if sub_sid else time.ticks_add(time.ticks_ms(), 60000)

                        transport_state = active_coordinator.get_transport_info()
                        print(f"Transport State ({active_coordinator.ip}): {transport_state}")

                        if transport_state is None:
                            sonos_fail_count += 1
                            print(f"Sonos Polling Failed ({sonos_fail_count})")
                            if sonos_fail_count >= 5:
                                print("Persistent Sonos failure. Triggering re-discovery...")
                                if sub_sid:
                                    sub_coord.unsubscribe_av_transport(sub_sid)
                                    sub_sid = None
                                if display_is_on:
                                    display.turn_off()
                                    display_is_on = False
                                break
                            continue

                        sonos_fail_count = 0
                        is_playing = transport_state in ("PLAYING", "TRANSITIONING")
                        in_grace = grace_until is not None

                        if not is_playing:
                            manual_sleep = False

                        should_be_active = (is_playing and not manual_sleep) or in_grace

                        if not should_be_active:
                            if display_is_on:
                                print(f"Music status: {transport_state}. Sleeping display.")
                                display.turn_off()
                                display_is_on = False
                        else:
                            if not display_is_on:
                                print(f"Music status: {transport_state}. Waking display.")
                                display.turn_on(current_brightness)
                                display_is_on = True
                                last_art_uri = None

                        if display_is_on and pos_info:
                            raw_uri = pos_info.get("album_art_uri")
                            art_displayed = False

                            if not raw_uri and not pos_info.get("title") and not pos_info.get("stream_content"):
                                if last_art_uri and not last_art_uri.startswith("txt:"):
                                    # Keep previous album art on screen during brief radio interludes/gaps
                                    art_displayed = True
                                else:
                                    media_info = active_coordinator.get_media_info()
                                    if media_info:
                                        raw_uri = media_info.get("album_art_uri")
                                        if media_info.get("title") and not pos_info.get("title"):
                                            pos_info["title"] = media_info.get("title")

                            image_uri = (
                                sonos_client.normalize_art_uri(raw_uri, allow_png=(display.platform == "presto"))
                                if raw_uri
                                else None
                            )

                            if image_uri and "x-rincon:" not in image_uri:
                                if image_uri == last_art_uri:
                                    art_displayed = True
                                elif image_uri != failed_art_uri:
                                    if display.stream_art_to_file:
                                        print(f"New Art Detected (file stream): {image_uri}")
                                        art_path = "/art.jpg"
                                        if active_coordinator.download_album_art_to_file(
                                            image_uri,
                                            art_path,
                                            max_bytes=display.art_max_bytes,
                                        ):
                                            ok = display.show_album_art_file(art_path)
                                            if ok:
                                                last_art_uri = image_uri
                                                failed_art_uri = None
                                                art_displayed = True
                                            else:
                                                failed_art_uri = image_uri
                                                failed_art_retry_at = time.ticks_add(time.ticks_ms(), 3000)
                                        else:
                                            failed_art_uri = image_uri
                                            failed_art_retry_at = time.ticks_add(time.ticks_ms(), 3000)
                                    else:
                                        jpeg_data = art_cache.get(image_uri)
                                        if jpeg_data is not None:
                                            print(f"Art Cache Hit: {image_uri}")
                                            from_cache = True
                                        else:
                                            print(f"New Art Detected: {image_uri}")
                                            jpeg_data = active_coordinator.get_album_art_jpeg(
                                                image_uri,
                                                max_bytes=display.art_max_bytes,
                                            )
                                            from_cache = False

                                        if jpeg_data:
                                            ok = display.show_album_art(jpeg_data)
                                            if ok:
                                                last_art_uri = image_uri
                                                failed_art_uri = None
                                                art_displayed = True
                                                if not from_cache and display.art_cache_size > 0:
                                                    art_cache[image_uri] = jpeg_data
                                                    art_cache_order.append(image_uri)
                                                    while len(art_cache_order) > display.art_cache_size:
                                                        oldest = art_cache_order.pop(0)
                                                        art_cache.pop(oldest, None)
                                            else:
                                                if from_cache:
                                                    art_cache.pop(image_uri, None)
                                                failed_art_uri = image_uri
                                                failed_art_retry_at = time.ticks_add(time.ticks_ms(), 30000)
                                            if not from_cache and display.art_cache_size == 0:
                                                del jpeg_data
                                            gc.collect()
                                        else:
                                            failed_art_uri = image_uri
                                            failed_art_retry_at = time.ticks_add(time.ticks_ms(), 5000)

                            if art_displayed:
                                text_fallback_since = None
                            else:
                                # Keep previous album art briefly while Sonos populates the next track's cover
                                has_cover = bool(last_art_uri and not last_art_uri.startswith("txt:"))
                                now_fb = time.ticks_ms()
                                if has_cover:
                                    if transport_state == "TRANSITIONING":
                                        text_fallback_since = now_fb
                                        continue
                                    if text_fallback_since is None:
                                        text_fallback_since = now_fb
                                        continue
                                    if time.ticks_diff(now_fb, text_fallback_since) < 10000:
                                        continue

                                stream_text = pos_info.get("stream_content")
                                title_text = pos_info.get("title")
                                artist_text = pos_info.get("artist")

                                if stream_text:
                                    display_text = stream_text
                                elif title_text:
                                    display_text = title_text
                                    if artist_text:
                                        display_text += f"\n{artist_text}"
                                else:
                                    display_text = "Radio Playing"

                                text_state_id = "txt:" + display_text
                                if last_art_uri != text_state_id:
                                    print(f"Displaying Text Fallback: {display_text}")
                                    display.show_text(display_text)
                                    last_art_uri = text_state_id

                    except Exception as e:
                        print(f"\nSonos Update Error: {e}")
                        sonos_fail_count += 1
                        if sonos_fail_count >= 5:
                            print("Repeated Sonos errors. Triggering re-discovery...")
                            if sub_sid:
                                sub_coord.unsubscribe_av_transport(sub_sid)
                                sub_sid = None
                            if display_is_on:
                                display.turn_off()
                                display_is_on = False
                            break

            except Exception as e:
                print(f"Loop Error: {e}")
                gc.collect()
                if not network_manager.is_connected():
                    local_ip, sub_sid, sub_renew_at, sub_retry_at = recover_wifi_and_push(
                        display, active_coordinator, event_listener, display_is_on
                    )
                    display_is_on = False
                    sub_coord = active_coordinator
                    last_art_uri = None
                    force_poll = True

            did_anim = display.tick() if display_is_on else False
            if not did_anim:
                time.sleep_ms(15)


if __name__ == "__main__":
    main()
