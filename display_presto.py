import gc
import time
import jpegdec
import pngdec
import micropython
from presto import Presto
from picographics import PicoGraphics, PEN_RGB565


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
        if marker in (0xC0, 0xC1, 0xDA, 0xD9):
            return False
        if marker == 0x00 or marker == 0x01 or (0xD0 <= marker <= 0xD8):
            continue
        if i + 2 > n:
            break
        length = (data[i] << 8) | data[i + 1]
        if length < 2:
            break
        i += length
    return False


class DisplayManager:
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

    def cycle_render_mode(self):
        pass

    def tick(self):
        pass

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
        self.clear()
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

    def _show_png(self, png_data):
        try:
            p = pngdec.PNG(self.display)
            p.open_RAM(png_data)
            w = p.get_width()
            h = p.get_height()
            if w <= 0 or h <= 0:
                return False
            if w == self.width and h == self.height:
                p.decode(0, 0)
                self.presto.update()
                return True
            gc.collect()
            buf = bytearray(w * h * 2)
            src_gfx = PicoGraphics(width=w, height=h, pen_type=PEN_RGB565, buffer=buf)
            p_src = pngdec.PNG(src_gfx)
            p_src.open_RAM(png_data)
            p_src.decode(0, 0)
            scale_blit_viper(buf, self.presto.buffer, w, h, self.width, self.height)
            self.presto.update()
            del p_src
            del src_gfx
            del buf
            gc.collect()
            return True
        except Exception as e:
            print(f"Error displaying PNG: {e}")
            return False

    def show_album_art(self, jpg_data):
        if not jpg_data:
            return False

        if len(jpg_data) >= 8 and jpg_data[:8] == b"\x89PNG\r\n\x1a\n":
            print(f"Displaying PNG, size: {len(jpg_data)} bytes")
            return self._show_png(jpg_data)

        if is_progressive_jpeg(jpg_data):
            print("Progressive JPEG unsupported; falling back to metadata text.")
            return False

        print(f"Displaying JPG, size: {len(jpg_data)} bytes")
        try:
            self.jpeg.open_RAM(jpg_data)
            w = self.jpeg.get_width()
            h = self.jpeg.get_height()
            if w <= 0 or h <= 0:
                print(f"Invalid JPEG dimensions: {w}x{h}")
                return False

            print(f"Screen: {self.width}x{self.height}, Image: {w}x{h}")

            if w == self.width and h == self.height:
                self.jpeg.decode(0, 0)
                self.presto.update()
                return True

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
            return False
