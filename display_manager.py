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


@micropython.viper
def box_downsample_rgb565(src_obj, dst_rgb_obj, w_src: int, h_src: int, w_dst: int, h_dst: int):
    """Area-averages an RGB565 (big-endian) source buffer into an RGB888 destination bytearray."""
    src = ptr8(src_obj)
    dst = ptr8(dst_rgb_obj)
    out_idx = 0
    for y in range(h_dst):
        sy0 = (y * h_src) // h_dst
        sy1 = ((y + 1) * h_src) // h_dst
        if sy1 <= sy0:
            sy1 = sy0 + 1
        for x in range(w_dst):
            sx0 = (x * w_src) // w_dst
            sx1 = ((x + 1) * w_src) // w_dst
            if sx1 <= sx0:
                sx1 = sx0 + 1
            r_sum = 0
            g_sum = 0
            b_sum = 0
            cnt = 0
            for sy in range(sy0, sy1):
                row_off = sy * w_src
                for sx in range(sx0, sx1):
                    idx = (row_off + sx) << 1
                    hi = src[idx]
                    lo = src[idx + 1]
                    r_sum += hi & 0xF8
                    g_sum += ((hi & 0x07) << 5) | ((lo & 0xE0) >> 3)
                    b_sum += (lo & 0x1F) << 3
                    cnt += 1
            dst[out_idx] = r_sum // cnt
            dst[out_idx + 1] = g_sum // cnt
            dst[out_idx + 2] = b_sum // cnt
            out_idx += 3


def inspect_jpeg_header(data):
    """
    Scans JPEG markers and returns (is_progressive, width, height).
    Avoids allocating a separate jpegdec.JPEG instance just to read dimensions.
    """
    n = len(data)
    if n < 2 or data[0] != 0xFF or data[1] != 0xD8:
        return False, 0, 0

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

        if marker == 0xDA or marker == 0xD9:
            break

        # Standalone markers without a length field
        if marker == 0x00 or marker == 0x01 or (0xD0 <= marker <= 0xD8):
            continue

        if i + 2 > n:
            break
        length = (data[i] << 8) | data[i + 1]
        if length < 2:
            break

        # SOF2 = Progressive (0xC2), SOF0/SOF1 = Baseline/Extended (0xC0/0xC1)
        if marker in (0xC0, 0xC1, 0xC2):
            w = 0
            h = 0
            if i + 7 <= n:
                h = (data[i + 3] << 8) | data[i + 4]
                w = (data[i + 5] << 8) | data[i + 6]
            return (marker == 0xC2), w, h

        i += length

    return False, 0, 0


def is_progressive_jpeg(data):
    """Checks if JPEG data uses progressive encoding (SOF2 = 0xFFC2)."""
    return inspect_jpeg_header(data)[0]


class _PrestoDisplayManager:
    def __init__(self):
        self.platform = "presto"
        self.art_max_bytes = 524288
        self.art_cache_size = 4
        self.stream_art_to_file = False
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
        self.art_max_bytes = 262144
        self.art_cache_size = 0
        self.stream_art_to_file = True
        self.brightness = 0.3
        self._is_on = True

        self.cu = CosmicUnicorn()
        self.display = PicoGraphics(DISPLAY_COSMIC_UNICORN)
        self.width, self.height = 32, 32

        self.cu.set_brightness(self.brightness)

        self.black = self.display.create_pen(0, 0, 0)
        self.white = self.display.create_pen(255, 255, 255)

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
            self.cu.update(self.display)

    def adjust_brightness(self, delta):
        new_val = max(0.05, min(1.0, self.brightness + delta))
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
        self.cu.update(self.display)

    def show_text(self, text, scale=None, y_offset=0):
        self.display.set_pen(self.black)
        self.display.clear()

        self.display.set_pen(self.white)
        self.display.set_font("bitmap6")
        self.display.text(text, 1, 1 + y_offset, self.width - 2, 1)
        self.cu.update(self.display)

    def _decode_and_blit_jpeg(self, open_fn, w, h):
        try:
            if w <= 0 or h <= 0:
                print(f"Invalid JPEG dimensions: {w}x{h}")
                return False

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

            sw = max(1, (w + div - 1) // div)
            sh = max(1, (h + div - 1) // div)

            gc.collect()
            buf = bytearray(sw * sh * 2)
            src_gfx = PicoGraphics(width=sw, height=sh, pen_type=PEN_RGB565, buffer=buf)
            j_src = jpegdec.JPEG(src_gfx)
            open_fn(j_src)
            j_src.decode(0, 0, scale_flag)

            dst_rgb = bytearray(self.width * self.height * 3)
            box_downsample_rgb565(buf, dst_rgb, sw, sh, self.width, self.height)

            out_idx = 0
            for y in range(self.height):
                for x in range(self.width):
                    self.display.set_pen(
                        self.display.create_pen(dst_rgb[out_idx], dst_rgb[out_idx + 1], dst_rgb[out_idx + 2])
                    )
                    self.display.pixel(x, y)
                    out_idx += 3

            self.cu.update(self.display)
            del dst_rgb
            del j_src
            del src_gfx
            del buf
            gc.collect()
            return True
        except Exception as e:
            print(f"Error displaying image: {e}")
            gc.collect()
            return False

    def show_album_art(self, jpg_data):
        if not jpg_data:
            self.clear()
            return False

        is_prog, w, h = inspect_jpeg_header(jpg_data)
        if is_prog:
            print("Skipping: Progressive JPEG unsupported.")
            return True

        return self._decode_and_blit_jpeg(lambda j: j.open_RAM(jpg_data), w, h)

    def show_album_art_file(self, path):
        try:
            with open(path, "rb") as f:
                header = f.read(4096)
            is_prog, w, h = inspect_jpeg_header(header)
            del header
            gc.collect()
            if is_prog:
                print("Skipping: Progressive JPEG unsupported.")
                return True
        except Exception as e:
            print(f"Art file check error: {e}")
            return False

        return self._decode_and_blit_jpeg(lambda j: j.open_file(path), w, h)


DisplayManager = _PrestoDisplayManager if PLATFORM == "presto" else _CosmicDisplayManager
