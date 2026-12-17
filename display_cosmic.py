import gc
import math
import time
import jpegdec
import micropython
from cosmic import CosmicUnicorn
from picographics import PicoGraphics, DISPLAY_COSMIC_UNICORN, PEN_RGB565


@micropython.viper
def box_downsample_rgb565(src_obj, dst_rgb_obj, w_src: int, h_src: int, w_dst: int, h_dst: int):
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


@micropython.viper
def nearest_downsample_rgb565(src_obj, dst_rgb_obj, w_src: int, h_src: int, w_dst: int, h_dst: int):
    src = ptr8(src_obj)
    dst = ptr8(dst_rgb_obj)
    out_idx = 0
    for y in range(h_dst):
        sy = (y * h_src) // h_dst
        row_off = sy * w_src
        for x in range(w_dst):
            sx = (x * w_src) // w_dst
            idx = (row_off + sx) << 1
            hi = src[idx]
            lo = src[idx + 1]
            dst[out_idx] = hi & 0xF8
            dst[out_idx + 1] = ((hi & 0x07) << 5) | ((lo & 0xE0) >> 3)
            dst[out_idx + 2] = (lo & 0x1F) << 3
            out_idx += 3


@micropython.viper
def dominant_downsample_rgb565(src_obj, dst_rgb_obj, w_src: int, h_src: int, w_dst: int, h_dst: int):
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
            best_score = -1
            best_r = 0
            best_g = 0
            best_b = 0
            for sy in range(sy0, sy1):
                row_off = sy * w_src
                for sx in range(sx0, sx1):
                    idx = (row_off + sx) << 1
                    hi = src[idx]
                    lo = src[idx + 1]
                    r = hi & 0xF8
                    g = ((hi & 0x07) << 5) | ((lo & 0xE0) >> 3)
                    b = (lo & 0x1F) << 3
                    key = ((r & 0xE0) << 1) | ((g & 0xE0) >> 2) | (b >> 5)
                    cnt = 0
                    r_sum = 0
                    g_sum = 0
                    b_sum = 0
                    for cy in range(sy0, sy1):
                        crow = cy * w_src
                        for cx in range(sx0, sx1):
                            cidx = (crow + cx) << 1
                            chi = src[cidx]
                            clo = src[cidx + 1]
                            cr = chi & 0xF8
                            cg = ((chi & 0x07) << 5) | ((clo & 0xE0) >> 3)
                            cb = (clo & 0x1F) << 3
                            if (((cr & 0xE0) << 1) | ((cg & 0xE0) >> 2) | (cb >> 5)) == key:
                                cnt += 1
                                r_sum += cr
                                g_sum += cg
                                b_sum += cb
                    cmax = r
                    if g > cmax:
                        cmax = g
                    if b > cmax:
                        cmax = b
                    cmin = r
                    if g < cmin:
                        cmin = g
                    if b < cmin:
                        cmin = b
                    score = (cnt << 8) + (cmax - cmin)
                    if score > best_score:
                        best_score = score
                        best_r = r_sum // cnt
                        best_g = g_sum // cnt
                        best_b = b_sum // cnt
            dst[out_idx] = best_r
            dst[out_idx + 1] = best_g
            dst[out_idx + 2] = best_b
            out_idx += 3


@micropython.viper
def contrast_bucket_downsample_rgb565(src_obj, dst_rgb_obj, w_src: int, h_src: int, w_dst: int, h_dst: int):
    """
    If the 1-px expanded surrounding neighborhood mostly lands in one 9-bit color bucket,
    picks the most frequent other (2nd) bucket inside the cell (if it has enough pixels
    to rule out noise) so small features on a uniform background pop out.
    """
    src = ptr8(src_obj)
    dst = ptr8(dst_rgb_obj)
    out_idx = 0
    for y in range(h_dst):
        sy0 = (y * h_src) // h_dst
        sy1 = ((y + 1) * h_src) // h_dst
        if sy1 <= sy0:
            sy1 = sy0 + 1
        ny0 = sy0 - 1
        if ny0 < 0:
            ny0 = 0
        ny1 = sy1 + 1
        if ny1 > h_src:
            ny1 = h_src

        for x in range(w_dst):
            sx0 = (x * w_src) // w_dst
            sx1 = ((x + 1) * w_src) // w_dst
            if sx1 <= sx0:
                sx1 = sx0 + 1
            nx0 = sx0 - 1
            if nx0 < 0:
                nx0 = 0
            nx1 = sx1 + 1
            if nx1 > w_src:
                nx1 = w_src

            # 1. Find dominant bucket in the cell (and cell pixel count)
            cell_n = (sy1 - sy0) * (sx1 - sx0)
            b1_cnt = -1
            b1_key = -1
            b1_r = 0
            b1_g = 0
            b1_b = 0

            for sy in range(sy0, sy1):
                row_off = sy * w_src
                for sx in range(sx0, sx1):
                    idx = (row_off + sx) << 1
                    hi = src[idx]
                    lo = src[idx + 1]
                    key = ((hi >> 5) << 6) | ((hi & 0x07) << 3) | ((lo & 0x1F) >> 2)
                    cnt = 0
                    rs = 0
                    gs = 0
                    bs = 0
                    for cy in range(sy0, sy1):
                        crow = cy * w_src
                        for cx in range(sx0, sx1):
                            cidx = (crow + cx) << 1
                            chi = src[cidx]
                            clo = src[cidx + 1]
                            if (((chi >> 5) << 6) | ((chi & 0x07) << 3) | ((clo & 0x1F) >> 2)) == key:
                                cnt += 1
                                rs += chi & 0xF8
                                gs += ((chi & 0x07) << 5) | ((clo & 0xE0) >> 3)
                                bs += (clo & 0x1F) << 3
                    if cnt > b1_cnt:
                        b1_cnt = cnt
                        b1_key = key
                        b1_r = rs // cnt
                        b1_g = gs // cnt
                        b1_b = bs // cnt

            # 2. Check if the surrounding ring mostly lands in b1_key (>= 65%)
            sur_n = 0
            sur_match = 0
            for ny in range(ny0, ny1):
                nrow = ny * w_src
                for nx in range(nx0, nx1):
                    if ny >= sy0 and ny < sy1 and nx >= sx0 and nx < sx1:
                        continue
                    nidx = (nrow + nx) << 1
                    nhi = src[nidx]
                    nlo = src[nidx + 1]
                    nkey = ((nhi >> 5) << 6) | ((nhi & 0x07) << 3) | ((nlo & 0x1F) >> 2)
                    sur_n += 1
                    if nkey == b1_key:
                        sur_match += 1

            out_r = b1_r
            out_g = b1_g
            out_b = b1_b

            # 3. If surrounding is mostly one bucket, find the 2nd bucket in the cell
            if sur_n > 0 and sur_match * 100 >= sur_n * 65:
                b2_cnt = 0
                b2_r = 0
                b2_g = 0
                b2_b = 0
                for sy in range(sy0, sy1):
                    row_off = sy * w_src
                    for sx in range(sx0, sx1):
                        idx = (row_off + sx) << 1
                        hi = src[idx]
                        lo = src[idx + 1]
                        key = ((hi >> 5) << 6) | ((hi & 0x07) << 3) | ((lo & 0x1F) >> 2)
                        if key == b1_key:
                            continue
                        cnt = 0
                        rs = 0
                        gs = 0
                        bs = 0
                        for cy in range(sy0, sy1):
                            crow = cy * w_src
                            for cx in range(sx0, sx1):
                                cidx = (crow + cx) << 1
                                chi = src[cidx]
                                clo = src[cidx + 1]
                                if (((chi >> 5) << 6) | ((chi & 0x07) << 3) | ((clo & 0x1F) >> 2)) == key:
                                    cnt += 1
                                    rs += chi & 0xF8
                                    gs += ((chi & 0x07) << 5) | ((clo & 0xE0) >> 3)
                                    bs += (clo & 0x1F) << 3
                        if cnt > b2_cnt:
                            b2_cnt = cnt
                            b2_r = rs // cnt
                            b2_g = gs // cnt
                            b2_b = bs // cnt

                # Noise filter: 2nd bucket must cover at least ~25% of the cell (>= 2 px for 6-9 px cells)
                min_b2 = (cell_n + 3) >> 2
                if min_b2 < 1:
                    min_b2 = 1
                if b2_cnt >= min_b2:
                    out_r = b2_r
                    out_g = b2_g
                    out_b = b2_b

            dst[out_idx] = out_r
            dst[out_idx + 1] = out_g
            dst[out_idx + 2] = out_b
            out_idx += 3


@micropython.viper
def histogram_rgb565(src_obj, hist_obj, num_pixels: int):
    src = ptr8(src_obj)
    hist = ptr16(hist_obj)
    for i in range(512):
        hist[i] = 0
    for p in range(num_pixels):
        idx = p << 1
        hi = src[idx]
        lo = src[idx + 1]
        bucket = ((hi >> 5) << 6) | ((hi & 0x07) << 3) | ((lo & 0x1F) >> 2)
        c = hist[bucket]
        if c < 65535:
            hist[bucket] = c + 1


@micropython.viper
def render_ambient_plasma(dst_rgb_obj, sin_lut_obj, phase: int, c1_rgb: int, c2_rgb: int, c3_rgb: int):
    dst = ptr8(dst_rgb_obj)
    sin_lut = ptr8(sin_lut_obj)
    r1 = (c1_rgb >> 16) & 0xFF
    g1 = (c1_rgb >> 8) & 0xFF
    b1 = c1_rgb & 0xFF
    r2 = (c2_rgb >> 16) & 0xFF
    g2 = (c2_rgb >> 8) & 0xFF
    b2 = c2_rgb & 0xFF
    r3 = (c3_rgb >> 16) & 0xFF
    g3 = (c3_rgb >> 8) & 0xFF
    b3 = c3_rgb & 0xFF
    out_idx = 0
    for y in range(32):
        wy = sin_lut[(y * 6 - phase) & 255]
        for x in range(32):
            wx = sin_lut[(x * 7 + phase) & 255]
            wd = sin_lut[((x + y) * 5 + (phase >> 1)) & 255]
            v = (wx + wy + wd) // 3
            if v < 128:
                t = v << 1
                inv = 255 - t
                r = (r1 * inv + r2 * t) >> 8
                g = (g1 * inv + g2 * t) >> 8
                b = (b1 * inv + b2 * t) >> 8
            else:
                t = (v - 128) << 1
                inv = 255 - t
                r = (r2 * inv + r3 * t) >> 8
                g = (g2 * inv + g3 * t) >> 8
                b = (b2 * inv + b3 * t) >> 8
            dst[out_idx] = r
            dst[out_idx + 1] = g
            dst[out_idx + 2] = b
            out_idx += 3


def inspect_jpeg_header(data):
    """Returns (is_progressive, width, height) from JPEG SOF marker."""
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
        if marker == 0x00 or marker == 0x01 or (0xD0 <= marker <= 0xD8):
            continue
        if i + 2 > n:
            break
        length = (data[i] << 8) | data[i + 1]
        if length < 2:
            break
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
    return inspect_jpeg_header(data)[0]


def _extract_dominant_palette(src_buf, num_pixels):
    hist = bytearray(1024)
    histogram_rgb565(src_buf, hist, num_pixels)
    counts = []
    for b in range(512):
        c = hist[b * 2] | (hist[b * 2 + 1] << 8)
        if c > 0:
            counts.append((c, b))
    if not counts:
        return 0.0, (0, 0, 0), (0, 0, 0), (0, 0, 0)
    counts.sort(reverse=True)
    top6_ratio = sum(c for c, _ in counts[:6]) / max(1, num_pixels)

    scored = []
    for c, b in counts[:24]:
        rgb = (
            min(255, ((b >> 6) & 7) * 36 + 18),
            min(255, ((b >> 3) & 7) * 36 + 18),
            min(255, (b & 7) * 36 + 18),
        )
        sat = max(rgb) - min(rgb)
        luma = (rgb[0] * 77 + rgb[1] * 150 + rgb[2] * 29) >> 8
        scored.append((c * (1.0 + sat / 96.0) * (0.35 if luma < 28 else 1.0), rgb))
    scored.sort(reverse=True)

    picked = [scored[0][1]]
    for _, rgb in scored[1:]:
        if all(abs(rgb[0] - p[0]) + abs(rgb[1] - p[1]) + abs(rgb[2] - p[2]) >= 85 for p in picked):
            picked.append(rgb)
            if len(picked) == 3:
                break
    idx = 1
    while len(picked) < 3:
        picked.append(scored[idx][1] if idx < len(scored) else picked[0])
        idx += 1
    return top6_ratio, picked[0], picked[1], picked[2]


def _find_border_crop_rgb565(buf, w, h):
    """Detects uniform borders and returns (x0, y0, side, side) or (0, 0, w, h)."""
    if w < 16 or h < 16:
        return 0, 0, w, h

    def _px(x, y):
        idx = (y * w + x) << 1
        hi = buf[idx]
        lo = buf[idx + 1]
        return hi & 0xF8, ((hi & 0x07) << 5) | ((lo & 0xE0) >> 3), (lo & 0x1F) << 3

    r_s = g_s = b_s = bn = 0
    for x in range(w):
        for y in (0, h - 1):
            r, g, b = _px(x, y)
            r_s += r; g_s += g; b_s += b; bn += 1
    for y in range(1, h - 1):
        for x in (0, w - 1):
            r, g, b = _px(x, y)
            r_s += r; g_s += g; b_s += b; bn += 1
    bg_r, bg_g, bg_b = r_s // bn, g_s // bn, b_s // bn

    uni = 0
    for x in range(w):
        for y in (0, h - 1):
            r, g, b = _px(x, y)
            if abs(r - bg_r) + abs(g - bg_g) + abs(b - bg_b) <= 54:
                uni += 1
    for y in range(1, h - 1):
        for x in (0, w - 1):
            r, g, b = _px(x, y)
            if abs(r - bg_r) + abs(g - bg_g) + abs(b - bg_b) <= 54:
                uni += 1
    if uni * 100 < bn * 72:
        return 0, 0, w, h

    min_rh = max(3, w // 12)
    min_ch = max(3, h // 12)
    th = 42

    def _row_has(y):
        hits = 0
        for x in range(w):
            r, g, b = _px(x, y)
            if abs(r - bg_r) + abs(g - bg_g) + abs(b - bg_b) > th:
                hits += 1
                if hits >= min_rh:
                    return True
        return False

    def _col_has(x, ya, yb):
        hits = 0
        for y in range(ya, yb + 1):
            r, g, b = _px(x, y)
            if abs(r - bg_r) + abs(g - bg_g) + abs(b - bg_b) > th:
                hits += 1
                if hits >= min_ch:
                    return True
        return False

    y0 = 0
    while y0 < h and not _row_has(y0):
        y0 += 1
    if y0 >= h:
        return 0, 0, w, h
    y1 = h - 1
    while y1 > y0 and not _row_has(y1):
        y1 -= 1
    x0 = 0
    while x0 < w and not _col_has(x0, y0, y1):
        x0 += 1
    x1 = w - 1
    while x1 > x0 and not _col_has(x1, y0, y1):
        x1 -= 1

    min_dim = min(w, h)
    side = int(max(x1 - x0 + 1, y1 - y0 + 1) * 1.12)
    side = max(max(16, int(min_dim * 0.45)), min(min_dim, side))
    if side >= int(min_dim * 0.90):
        return 0, 0, w, h

    cx = (x0 + x1) // 2
    cy = (y0 + y1) // 2
    return max(0, min(w - side, cx - side // 2)), max(0, min(h - side, cy - side // 2)), side, side


def _spatial_variation_mad(dst_rgb, num_pixels):
    r_s = g_s = b_s = 0
    for idx in range(0, num_pixels * 3, 3):
        r_s += dst_rgb[idx]
        g_s += dst_rgb[idx + 1]
        b_s += dst_rgb[idx + 2]
    mr, mg, mb = r_s // num_pixels, g_s // num_pixels, b_s // num_pixels
    dev = 0
    for idx in range(0, num_pixels * 3, 3):
        dev += abs(dst_rgb[idx] - mr) + abs(dst_rgb[idx + 1] - mg) + abs(dst_rgb[idx + 2] - mb)
    return dev // num_pixels


class DisplayManager:
    def __init__(self):
        self.platform = "cosmic"
        self.art_max_bytes = 262144
        self.art_cache_size = 0
        self.stream_art_to_file = True
        self.brightness = 0.3
        self._is_on = True

        self.render_modes = ("auto", "avg", "mode", "pop", "near", "amb")
        self.mode_idx = 0
        self._last_art_path = None
        self._pending_render_at = None

        self._sin_lut = bytes(
            int((math.sin(i * 2.0 * math.pi / 256.0) * 0.5 + 0.5) * 255 + 0.5)
            for i in range(256)
        )
        # Keep only two 3 KB framebuffers (prev + curr) to save RP2040 RAM
        self._prev_rgb = bytearray(32 * 32 * 3)
        self._curr_rgb = bytearray(32 * 32 * 3)
        self._has_prev = False
        self._fade_steps = 20
        self._fade_step = 20
        self._ambient_active = False
        self._ambient_colors = (0, 0, 0)
        self._ambient_phase = 0
        self._next_anim_ms = time.ticks_ms()

        self.cu = CosmicUnicorn()
        self.display = PicoGraphics(DISPLAY_COSMIC_UNICORN)
        self.width, self.height = 32, 32
        self.cu.set_brightness(self.brightness)

        self._lut = bytes(int(((i / 255.0) ** 1.25) * 255 + 0.5) for i in range(256))
        self.black = self.display.create_pen(0, 0, 0)
        self.white = self.display.create_pen(255, 255, 255)
        self.clear()

    def create_input_manager(self):
        from button_manager import ButtonManager
        return ButtonManager(self.cu)

    def cycle_render_mode(self):
        self.mode_idx = (self.mode_idx + 1) % len(self.render_modes)
        mode = self.render_modes[self.mode_idx]
        print(f"Cosmic render mode -> {mode.upper()}")
        self.show_text(mode.upper())
        # Defer decode/render so rapid Button D taps stay instant and never get dropped
        if self._last_art_path:
            self._pending_render_at = time.ticks_add(time.ticks_ms(), 450)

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
        self.set_brightness(max(0.05, min(1.0, self.brightness + delta)))

    def turn_off(self):
        self._is_on = False
        self._ambient_active = False
        self._fade_step = self._fade_steps
        self._has_prev = False
        self._pending_render_at = None
        self.cu.set_brightness(0.0)
        self.clear()

    def turn_on(self, value=None):
        self._is_on = True
        if value is not None:
            self.brightness = max(0.0, min(1.0, value))
        self.cu.set_brightness(self.brightness)
        self.cu.update(self.display)

    def show_text(self, text, scale=None, y_offset=0):
        self._ambient_active = False
        self._fade_step = self._fade_steps
        self.display.set_pen(self.black)
        self.display.clear()
        self.display.set_pen(self.white)
        try:
            import tiny_font
            tiny_font.draw_text(self.display, text, 0, 1 + y_offset, self.width, self.height - 1)
        except Exception:
            self.display.set_font("bitmap6")
            self.display.text(text, 1, 1 + y_offset, self.width - 2, 1)
        self.cu.update(self.display)

    def _pack_rgb(self, rgb):
        return (rgb[0] << 16) | (rgb[1] << 8) | rgb[2]

    def _apply_lut_and_sat(self, rgb_buf):
        lut = self._lut
        for idx in range(0, 32 * 32 * 3, 3):
            r = rgb_buf[idx]
            g = rgb_buf[idx + 1]
            b = rgb_buf[idx + 2]
            luma = (r * 77 + g * 150 + b * 29) >> 8
            r = luma + (((r - luma) * 5) >> 2)
            g = luma + (((g - luma) * 5) >> 2)
            b = luma + (((b - luma) * 5) >> 2)
            rgb_buf[idx] = lut[0 if r < 0 else (255 if r > 255 else r)]
            rgb_buf[idx + 1] = lut[0 if g < 0 else (255 if g > 255 else g)]
            rgb_buf[idx + 2] = lut[0 if b < 0 else (255 if b > 255 else b)]

    def _blit_rgb(self, rgb_buf):
        out_idx = 0
        disp = self.display
        create_pen = disp.create_pen
        set_pen = disp.set_pen
        pixel = disp.pixel
        for y in range(32):
            for x in range(32):
                set_pen(create_pen(rgb_buf[out_idx], rgb_buf[out_idx + 1], rgb_buf[out_idx + 2]))
                pixel(x, y)
                out_idx += 3
        self.cu.update(disp)

    def _blit_blend(self, prev_buf, curr_buf, alpha):
        inv = 256 - alpha
        out_idx = 0
        disp = self.display
        create_pen = disp.create_pen
        set_pen = disp.set_pen
        pixel = disp.pixel
        for y in range(32):
            for x in range(32):
                r = (prev_buf[out_idx] * inv + curr_buf[out_idx] * alpha) >> 8
                g = (prev_buf[out_idx + 1] * inv + curr_buf[out_idx + 1] * alpha) >> 8
                b = (prev_buf[out_idx + 2] * inv + curr_buf[out_idx + 2] * alpha) >> 8
                set_pen(create_pen(r, g, b))
                pixel(x, y)
                out_idx += 3
        self.cu.update(disp)

    def tick(self):
        if not self._is_on:
            return False

        now = time.ticks_ms()

        # Execute deferred render after Button D mode cycling settles
        if self._pending_render_at is not None:
            if time.ticks_diff(now, self._pending_render_at) >= 0:
                self._pending_render_at = None
                if self._last_art_path:
                    self.show_album_art_file(self._last_art_path)
                    return True
            return False

        if self._fade_step >= self._fade_steps and not self._ambient_active:
            return False

        if time.ticks_diff(now, self._next_anim_ms) < 0:
            return False
        self._next_anim_ms = time.ticks_add(now, 45)

        if self._fade_step < self._fade_steps:
            self._fade_step += 1
            if self._fade_step >= self._fade_steps:
                alpha = 256
            else:
                # Cosine ease-in-out using existing 256-byte sine LUT (192=-pi/2 -> 0, 64=+pi/2 -> 255)
                lut_idx = (((self._fade_step * 128) // self._fade_steps) - 64) & 255
                alpha = self._sin_lut[lut_idx]
            self._next_anim_ms = time.ticks_add(now, 30)
            self._blit_blend(self._prev_rgb, self._curr_rgb, alpha)
            return True
        elif self._ambient_active:
            self._ambient_phase = (self._ambient_phase + 2) & 255
            c1, c2, c3 = self._ambient_colors
            render_ambient_plasma(self._curr_rgb, self._sin_lut, self._ambient_phase, c1, c2, c3)
            self._blit_rgb(self._curr_rgb)
            return True
        return False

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

            del j_src
            del src_gfx
            gc.collect()

            # jpegdec may leave the final partial-MCU row undecoded (all 0x0000) when h % div != 0
            if h % div != 0 and sh > 1:
                row_off = (sh - 1) * sw * 2
                if not any(buf[row_off : row_off + sw * 2]):
                    sh -= 1

            # Compact auto-cropped square IN PLACE inside buf (0 extra RAM!)
            cx0, cy0, cw, ch = _find_border_crop_rgb565(buf, sw, sh)
            if cw < sw or ch < sh:
                print(f"Auto-crop: ({cx0},{cy0}) {cw}x{ch} from {sw}x{sh}")
                row_bytes = cw * 2
                for ry in range(ch):
                    s_off = ((cy0 + ry) * sw + cx0) * 2
                    d_off = ry * row_bytes
                    if s_off != d_off:
                        buf[d_off : d_off + row_bytes] = buf[s_off : s_off + row_bytes]
                sw, sh = cw, ch

            if self._has_prev:
                self._prev_rgb[:] = self._curr_rgb

            dst_rgb = self._curr_rgb
            mode = self.render_modes[self.mode_idx]
            chosen = mode
            self._ambient_active = False

            if mode == "auto":
                top6_ratio, c1, c2, c3 = _extract_dominant_palette(buf, sw * sh)
                if top6_ratio >= 0.65:
                    chosen = "mode"
                    dominant_downsample_rgb565(buf, dst_rgb, sw, sh, 32, 32)
                else:
                    box_downsample_rgb565(buf, dst_rgb, sw, sh, 32, 32)
                    if _spatial_variation_mad(dst_rgb, 1024) < 45:
                        chosen = "amb"
                        self._ambient_colors = (self._pack_rgb(c1), self._pack_rgb(c2), self._pack_rgb(c3))
                        self._ambient_active = True
                        render_ambient_plasma(
                            dst_rgb,
                            self._sin_lut,
                            self._ambient_phase,
                            self._ambient_colors[0],
                            self._ambient_colors[1],
                            self._ambient_colors[2],
                        )
                    else:
                        chosen = "avg"
                print(f"Auto mode -> {chosen.upper()} (top6={top6_ratio:.2f})")
            elif mode == "avg":
                box_downsample_rgb565(buf, dst_rgb, sw, sh, 32, 32)
            elif mode == "mode":
                dominant_downsample_rgb565(buf, dst_rgb, sw, sh, 32, 32)
            elif mode == "pop":
                contrast_bucket_downsample_rgb565(buf, dst_rgb, sw, sh, 32, 32)
            elif mode == "near":
                nearest_downsample_rgb565(buf, dst_rgb, sw, sh, 32, 32)
            elif mode == "amb":
                _, c1, c2, c3 = _extract_dominant_palette(buf, sw * sh)
                self._ambient_colors = (self._pack_rgb(c1), self._pack_rgb(c2), self._pack_rgb(c3))
                self._ambient_active = True
                render_ambient_plasma(
                    dst_rgb,
                    self._sin_lut,
                    self._ambient_phase,
                    self._ambient_colors[0],
                    self._ambient_colors[1],
                    self._ambient_colors[2],
                )

            del buf
            gc.collect()

            if not self._ambient_active:
                self._apply_lut_and_sat(dst_rgb)

            if self._has_prev:
                self._fade_step = 0
                self._next_anim_ms = time.ticks_ms()
            else:
                self._fade_step = self._fade_steps
                self._blit_rgb(dst_rgb)
                self._has_prev = True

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
        self._last_art_path = path
        self._pending_render_at = None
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
