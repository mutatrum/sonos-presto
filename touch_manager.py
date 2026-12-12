import time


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


class TouchManager:
    def __init__(self, presto_inst, width=480, height=480):
        self.presto = presto_inst
        self.width = width
        self.height = height

        # State tracking
        self.start_x = 0
        self.start_y = 0
        self.last_x = 0
        self.last_y = 0
        self.start_time = 0
        self.touch_active = False
        self.did_drag = False

        # Wraparound-safe rate limiting
        self.drag_cooldown_until = None

        # Configuration
        self.TAP_TIME_MS = 400
        self.SWIPE_DIST = 60
        self.TAP_MOVE_DIST = 20
        self.DRAG_THRESHOLD = 30
        self.DRAG_REPEAT_MS = 100

    def poll(self):
        """Polls the touch input and returns an Action based on gestures."""
        self.presto.touch_poll()
        t = self.presto.touch_a
        now = time.ticks_ms()

        if self.drag_cooldown_until is not None:
            if time.ticks_diff(self.drag_cooldown_until, now) <= 0:
                self.drag_cooldown_until = None

        if t.touched:
            self.last_x = t.x
            self.last_y = t.y

            if not self.touch_active:
                self.touch_active = True
                self.did_drag = False
                self.start_x = t.x
                self.start_y = t.y
                self.start_time = now
            else:
                dy = t.y - self.start_y
                dx = t.x - self.start_x

                if abs(dy) > self.DRAG_THRESHOLD and abs(dy) > abs(dx):
                    if self.drag_cooldown_until is None:
                        self.drag_cooldown_until = time.ticks_add(now, self.DRAG_REPEAT_MS)
                        self.did_drag = True
                        is_right = self.start_x > (self.width // 2)
                        self.start_y = t.y

                        if is_right:
                            return Action.VOLUME_DOWN if dy > 0 else Action.VOLUME_UP
                        else:
                            return Action.BRIGHT_DOWN if dy > 0 else Action.BRIGHT_UP

        elif self.touch_active:
            self.touch_active = False
            if self.did_drag:
                self.did_drag = False
                return Action.NONE

            duration = time.ticks_diff(now, self.start_time)
            dx = self.last_x - self.start_x
            dy = self.last_y - self.start_y

            if duration < self.TAP_TIME_MS:
                if abs(dx) > self.SWIPE_DIST and abs(dx) > abs(dy):
                    return Action.NEXT if dx > 0 else Action.PREV
                elif abs(dx) < self.TAP_MOVE_DIST and abs(dy) < self.TAP_MOVE_DIST:
                    return Action.PLAY_PAUSE

        return Action.NONE
