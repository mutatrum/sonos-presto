import gc
import time
import jpegdec
import micropython
from picographics import PicoGraphics, PEN_RGB565

PLATFORM = None
try:
    from presto import Presto
    PLATFORM = "presto"
except ImportError:
    try:
        from cosmic import CosmicUnicorn
        from picographics import DISPLAY_COSMIC_UNICORN
        PLATFORM = "cosmic"
    except ImportError:
        raise ImportError("Neither Presto nor CosmicUnicorn hardware module found")


@micropython.viper
def scale_blit_viper(src_obj, dst_obj, w_src: int, h_src: int, w_dst: int, h_dst: int):
    src = ptr16(src_obj)
    dst = ptr16(dst_obj)

    x_ratio = int((w_src << 16) // w_dst)
    y_ratio = int((h_src << 16) // h_dst)

    y_acc = 0
    for y in range(h_dst):
        sy = y_acc >> 16
        row_src_idx = sy * w_src
        row_dst_idx = y * w_dst

        x_acc = 0
        for x in range(w_dst):
            sx = x_acc >> 16
            dst[row_dst_idx + x] = src[row_src_idx + sx]
            x_acc += x_ratio

        y_acc += y_ratio


def is_progressive_jpeg(data):
    """Checks if JPEG data uses progressive encoding (SOF2 = 0xFFC2)."""
    n = len(data)
    if n < 2 or data[0] != 0xFF or data[1] != 0xD8:
        return False

    i = 2
    while i < n - 1:
        while i < n and data[i] != 0xFF:
            i += 1
        while i < n and data[i] == 0xFF:
            i += 1
        if i >= n:
            break

        marker = data[i]
        i += 1

        if marker == 0xC2:
            return True
        if marker == 0xC0 or marker == 0xDA or marker == 0xD9:
            return False

        # Standalone markers without a length field
        if marker == 0x00 or marker == 0x01 or (0xD0 <= marker <= 0xD8):
            continue

        if i + 2 > n:
            break
        length = (data[i] << 8) | data[i + 1]
        if length < 2:
            # Guard against malformed zero-length segments causing infinite loops
            break
        i += length

    return False


class _PrestoDisplayManager:
    def __init__(self):
        self.platform = "presto"
        self.art_max_bytes = 524288
        self.art_cache_size = 4
        self.brightness = 1.0
        self._is_on = True

        self.presto = Presto(full_res=True, direct_to_fb=True)
        self.presto.set_backlight(0.0)
        self.presto.auto_ambient_leds(True)

        self.display = self.presto.display
        self.width, self.height = self.display.get_bounds()
        self.num_leds = getattr(self.presto, "NUM_LEDS", 7)

        self.jpeg = jpegdec.JPEG(self.display)

        self.black = self.display.create_pen(0, 0, 0)
        self.white = self.display.create_pen(255, 255, 255)
        self.accent = self.display.create_pen(255, 0, 128)

        self.clear()
        self.presto.set_backlight(self.brightness)

    def create_input_manager(self):
        from touch_manager import TouchManager
        return TouchManager(self.presto, self.width, self.height)

    def clear(self):
        self.display.set_pen(self.black)
        self.display.clear()
        self.presto.update()

    def _clear_leds(self):
        for i in range(self.num_leds):
            self.presto.set_led_rgb(i, 0, 0, 0)

    def set_brightness(self, value):
        value = max(0.0, min(1.0, value))
        self.brightness = value
        if self._is_on:
            self.presto.set_backlight(value)

    set_backlight = set_brightness

    def adjust_brightness(self, delta):
        new_val = max(0.1, min(1.0, self.brightness + delta))
        self.set_brightness(new_val)

    def turn_off(self):
        """Turns off backlight, screen, and ambient LEDs cleanly without flashing."""
        self._is_on = False
        self.presto.set_backlight(0.0)
        # Clear framebuffer to black first so Core 1 ambient sampling only sees 0
        self.clear()
        # Toggling auto_ambient_leds(True) triggers C++ memset(led_values, 0),
        # avoiding a 1-frame flash of unshifted accumulated values when disabling it.
        self.presto.auto_ambient_leds(True)
        self.presto.auto_ambient_leds(False)
        self._clear_leds()

    def turn_on(self, value=None):
        """Turns on backlight and ambient LEDs."""
        self._is_on = True
        if value is not None:
            self.brightness = max(0.0, min(1.0, value))
        self.presto.set_backlight(self.brightness)
        self.presto.auto_ambient_leds(True)

    def show_text(self, text, scale=None, y_offset=0):
        if scale is None:
            scale = 2
        self.display.set_pen(self.black)
        self.display.clear()

        self.display.set_pen(self.white)
        self.display.set_font("bitmap8")

        lines = text.split("\n")
        line_h = int(10 * scale)
        total_h = len(lines) * line_h
        start_y = max(4, (self.height - total_h) // 2 + y_offset)

        for idx, line in enumerate(lines):
            text_width = self.display.measure_text(line, scale)
            x = max(4, (self.width - text_width) // 2)
            self.display.text(line, x, start_y + idx * line_h, self.width - 8, scale)

        self.presto.update()

    def show_album_art(self, jpg_data):
        if not jpg_data:
            self.show_text("No Art Data")
            return False

        if is_progressive_jpeg(jpg_data):
            print("Skipping update: Progressive JPEG unsupported. Keeping previous image.")
            return True

        print(f"Displaying JPG, size: {len(jpg_data)} bytes")
        try:
            self.jpeg.open_RAM(jpg_data)
            w = self.jpeg.get_width()
            h = self.jpeg.get_height()
            if w <= 0 or h <= 0:
                print(f"Invalid JPEG dimensions: {w}x{h}")
                return False

            print(f"Screen: {self.width}x{self.height}, Image: {w}x{h}")

            # Fast path: exact match decodes directly into display with zero copy
            if w == self.width and h == self.height:
                self.jpeg.decode(0, 0)
                self.presto.update()
                return True

            # Downscale oversized artwork during JPEG decode for 4x+ speedup
            if w >= self.width * 4 and h >= self.height * 4:
                scale_flag = jpegdec.JPEG_SCALE_QUARTER
                sw, sh = max(1, w // 4), max(1, h // 4)
            elif w >= self.width * 2 and h >= self.height * 2:
                scale_flag = jpegdec.JPEG_SCALE_HALF
                sw, sh = max(1, w // 2), max(1, h // 2)
            else:
                scale_flag = jpegdec.JPEG_SCALE_FULL
                sw, sh = w, h

            gc.collect()

            buf = bytearray(sw * sh * 2)
            src_gfx = PicoGraphics(width=sw, height=sh, pen_type=PEN_RGB565, buffer=buf)
            j_src = jpegdec.JPEG(src_gfx)
            j_src.open_RAM(jpg_data)
            j_src.decode(0, 0, scale_flag)

            scale_blit_viper(buf, self.presto.buffer, sw, sh, self.width, self.height)
            self.presto.update()

            del j_src
            del src_gfx
            del buf
            gc.collect()
            return True
        except Exception as e:
            print(f"Error displaying image: {e}")
            self.show_text("Art Error")
            return False


class _CosmicDisplayManager:
    def __init__(self):
        self.platform = "cosmic"
        self.art_max_bytes = 98304
        self.art_cache_size = 0
        self.brightness = 0.5
        self._is_on = True

        self.cu = CosmicUnicorn()
        self.display = PicoGraphics(DISPLAY_COSMIC_UNICORN)
        self.width, self.height = 32, 32

        self.cu.set_brightness(self.brightness)
        self.jpeg = jpegdec.JPEG(self.display)

        self.black = self.display.create_pen(0, 0, 0)
        self.white = self.display.create_pen(255, 255, 255)
        self.accent = self.display.create_pen(255, 0, 128)

        self.clear()

    def create_input_manager(self):
        from button_manager import ButtonManager
        return ButtonManager(self.cu)

    def clear(self):
        self.display.set_pen(self.black)
        self.display.clear()
        self.cu.update(self.display)

    def set_brightness(self, value):
        self.brightness = max(0.0, min(1.0, value))
        if self._is_on:
            self.cu.set_brightness(self.brightness)

    set_backlight = set_brightness

    def adjust_brightness(self, delta):
        new_val = max(0.1, min(1.0, self.brightness + delta))
        self.set_brightness(new_val)

    def turn_off(self):
        self._is_on = False
        self.cu.set_brightness(0.0)
        self.clear()

    def turn_on(self, value=None):
        self._is_on = True
        if value is not None:
            self.brightness = max(0.0, min(1.0, value))
        self.cu.set_brightness(self.brightness)

    def show_text(self, text, scale=None, y_offset=0):
        self.display.set_pen(self.black)
        self.display.clear()

        self.display.set_pen(self.white)
        self.display.set_font("bitmap8")
        first_line = text.split("\n")[0]
        self.display.text(first_line, 0, 12 + y_offset, scale=1)
        self.cu.update(self.display)

    def show_album_art(self, jpg_data):
        if not jpg_data:
            self.clear()
            return False

        if is_progressive_jpeg(jpg_data):
            print("Skipping: Progressive JPEG unsupported.")
            return True

        try:
            self.jpeg.open_RAM(jpg_data)
            w = self.jpeg.get_width()
            h = self.jpeg.get_height()
            if w <= 0 or h <= 0:
                print(f"Invalid JPEG dimensions: {w}x{h}")
                return False

            # Pick a jpegdec downscale factor so the RGB565 buffer fits comfortably in RP2040 RAM
            max_dim = max(w, h)
            if max_dim >= 256:
                scale_flag = jpegdec.JPEG_SCALE_EIGHTH
                div = 8
            elif max_dim >= 128:
                scale_flag = jpegdec.JPEG_SCALE_QUARTER
                div = 4
            elif max_dim >= 64:
                scale_flag = jpegdec.JPEG_SCALE_HALF
                div = 2
            else:
                scale_flag = jpegdec.JPEG_SCALE_FULL
                div = 1

            sw = max(1, w // div)
            sh = max(1, h // div)

            gc.collect()
            buf = bytearray(sw * sh * 2)
            src_gfx = PicoGraphics(width=sw, height=sh, pen_type=PEN_RGB565, buffer=buf)
            j_src = jpegdec.JPEG(src_gfx)
            j_src.open_RAM(jpg_data)
            j_src.decode(0, 0, scale_flag)

            # Nearest-neighbor sample from RGB565 (big-endian in PicoGraphics) into Cosmic Unicorn
            for y in range(self.height):
                sy = (y * sh) // self.height
                row_off = sy * sw
                for x in range(self.width):
                    sx = (x * sw) // self.width
                    idx = (row_off + sx) * 2
                    hi = buf[idx]
                    lo = buf[idx + 1]
                    r = hi & 0xF8
                    g = ((hi & 0x07) << 5) | ((lo & 0xE0) >> 3)
                    b = (lo & 0x1F) << 3
                    self.display.set_pen(self.display.create_pen(r, g, b))
                    self.display.pixel(x, y)

            self.cu.update(self.display)
            del j_src
            del src_gfx
            del buf
            gc.collect()
            return True
        except Exception as e:
            print(f"Error displaying image: {e}")
            self.show_text("Err")
            return False


DisplayManager = _PrestoDisplayManager if PLATFORM == "presto" else _CosmicDisplayManager
