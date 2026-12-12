import time
from cosmic import CosmicUnicorn


class Action:
    NONE = 0
    PLAY_PAUSE = 1
    NEXT = 2
    PREV = 3
    VOLUME_UP = 4
    VOLUME_DOWN = 5
    BRIGHT_UP = 6
    BRIGHT_DOWN = 7
    SLEEP = 8
    MODE = 9


class ButtonManager:
    def __init__(self, cu_inst):
        self.cu = cu_inst
        self.REPEAT_MS = 200
        self.DEBOUNCE_MS = 50

        # Wraparound-safe cooldown timers
        self.repeat_cooldown_until = None
        self.debounce_until = None

        self.last_states = {
            "A": False,
            "B": False,
            "C": False,
            "D": False,
            "SLEEP": False,
        }

    def poll(self):
        """Polls the Cosmic Unicorn buttons and returns an Action."""
        now = time.ticks_ms()

        if self.repeat_cooldown_until is not None:
            if time.ticks_diff(self.repeat_cooldown_until, now) <= 0:
                self.repeat_cooldown_until = None

        if self.debounce_until is not None:
            if time.ticks_diff(self.debounce_until, now) <= 0:
                self.debounce_until = None

        # 1. Continuous buttons (Volume / Brightness)
        if self.repeat_cooldown_until is None:
            if self.cu.is_pressed(CosmicUnicorn.SWITCH_VOLUME_UP):
                self.repeat_cooldown_until = time.ticks_add(now, self.REPEAT_MS)
                return Action.VOLUME_UP
            if self.cu.is_pressed(CosmicUnicorn.SWITCH_VOLUME_DOWN):
                self.repeat_cooldown_until = time.ticks_add(now, self.REPEAT_MS)
                return Action.VOLUME_DOWN
            if self.cu.is_pressed(CosmicUnicorn.SWITCH_BRIGHTNESS_UP):
                self.repeat_cooldown_until = time.ticks_add(now, self.REPEAT_MS)
                return Action.BRIGHT_UP
            if self.cu.is_pressed(CosmicUnicorn.SWITCH_BRIGHTNESS_DOWN):
                self.repeat_cooldown_until = time.ticks_add(now, self.REPEAT_MS)
                return Action.BRIGHT_DOWN

        # 2. Single-press buttons (A, B, C, Sleep)
        buttons = (
            ("A", CosmicUnicorn.SWITCH_A, Action.PLAY_PAUSE),
            ("B", CosmicUnicorn.SWITCH_B, Action.PREV),
            ("C", CosmicUnicorn.SWITCH_C, Action.NEXT),
            ("D", CosmicUnicorn.SWITCH_D, Action.MODE),
            ("SLEEP", CosmicUnicorn.SWITCH_SLEEP, Action.SLEEP),
        )
        for key, switch, action in buttons:
            pressed = self.cu.is_pressed(switch)
            if pressed and not self.last_states[key]:
                self.last_states[key] = True
                if self.debounce_until is None:
                    self.debounce_until = time.ticks_add(now, self.DEBOUNCE_MS)
                    return action
            elif not pressed:
                self.last_states[key] = False

        return Action.NONE
