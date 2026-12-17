# Ultra-tiny proportional 3x4 pixel font (ASCII 32..126), column-major (bits 0..3 = rows 0..3)
# Font design by /u/Uristqwerty (shared with credit)
_W = b'\x02\x01\x03\x03\x03\x03\x03\x01\x02\x02\x03\x03\x02\x03\x01\x03\x03\x03\x03\x03\x03\x03\x03\x03\x03\x03\x01\x02\x03\x03\x03\x03\x03\x03\x03\x03\x03\x03\x03\x03\x03\x03\x03\x03\x03\x03\x03\x03\x03\x03\x03\x03\x03\x03\x03\x03\x03\x03\x03\x02\x03\x02\x03\x03\x02\x03\x03\x02\x03\x03\x03\x03\x03\x01\x03\x03\x02\x03\x03\x03\x03\x03\x03\x03\x03\x03\x03\x03\x03\x03\x03\x03\x01\x03\x03'
_D = b'\x00\x00\x0b\x03\x00\x03\x0f\n\x0f\n\x0f\x05\r\x06\x0b\x05\x0b\x0c\x03\x06\t\t\x06\x05\x02\x05\x04\x0e\x04\x08\x0c\x04\x04\x04\x08\x08\x06\x01\x06\t\x06\n\x0f\x08\r\t\n\t\r\x0f\x07\x04\x0f\x0b\t\x05\x06\t\x04\x01\r\x03\x0f\r\x0f\x02\t\x06\t\x08\r\x04\n\n\n\n\n\n\n\x04\x01\r\x02\x06\t\n\x0e\x05\x0e\x0f\x0b\x04\x06\t\t\x0f\t\x06\x0f\r\t\x0f\x05\x01\x06\t\r\x0f\x04\x0f\t\x0f\t\x04\x08\x07\x0f\x04\x0b\x0f\x08\x08\x0f\x07\x0f\x0f\x06\x0f\x0f\t\x0f\x0f\x05\x02\x06\r\x0e\x0f\x05\n\n\t\x05\x01\x0f\x01\x0f\x08\x0f\x07\x08\x07\x0f\x0e\x0f\t\x06\t\x03\x0c\x03\r\t\x0b\x0f\t\x01\x06\x08\t\x0f\x02\x01\x02\x08\x08\x08\x01\x02\x04\n\x0c\x07\n\x04\x04\n\x04\n\x07\x04\n\x08\x0e\x05\x01\n\t\x06\x0f\x04\x08\r\x08\x08\x05\x0f\x04\n\x01\x0f\x0e\x06\x0e\x0e\x02\x0c\x04\n\x04\x0e\x05\x02\x02\x05\x0e\x0c\x02\x02\x08\x0e\x02\x02\x0f\x02\x0e\x08\x0e\x06\x08\x06\x0e\x0c\x0e\n\x04\n\x02\x0c\x02\x02\x0e\x08\x04\x0f\t\x0f\t\x0f\x04\x02\x06\x04'

_O = bytearray(95)
_acc = 0
_O_HI = 0
for _i in range(95):
    if _acc >= 256 and _O_HI == 0:
        _O_HI = _i
    _O[_i] = _acc & 0xFF
    _acc += _W[_i]


def measure_word(word):
    w = 0
    for ch in word:
        c = ord(ch) - 32
        if 0 <= c < 95:
            w += _W[c] + 1
    return max(0, w - 1)


def draw_text(display, text, x0=0, y0=1, max_w=32, max_h=31, line_h=5):
    """Draws word-wrapped (with mid-word wrap for long words) ultra-tiny 3x4 text."""
    pixel = display.pixel
    y_limit = y0 + max_h
    y = y0
    for para in text.split("\n"):
        if y + 4 > y_limit:
            break
        words = para.split(" ") if para else [""]
        line = ""
        line_w = 0
        for word in words:
            ww = measure_word(word)
            if ww > max_w:
                if line:
                    _draw_line(pixel, line, x0, y, x0 + max_w, y_limit)
                    y += line_h
                    if y + 4 > y_limit:
                        return
                    line = ""
                    line_w = 0
                for ch in word:
                    c = ord(ch) - 32
                    cw = _W[c] if 0 <= c < 95 else 0
                    if line and line_w + 1 + cw > max_w:
                        _draw_line(pixel, line, x0, y, x0 + max_w, y_limit)
                        y += line_h
                        if y + 4 > y_limit:
                            return
                        line = ch
                        line_w = cw
                    else:
                        line += ch
                        line_w = cw if line_w == 0 else line_w + 1 + cw
            elif not line:
                line = word
                line_w = ww
            elif line_w + 2 + ww <= max_w:
                line += " " + word
                line_w += 2 + ww
            else:
                _draw_line(pixel, line, x0, y, x0 + max_w, y_limit)
                y += line_h
                if y + 4 > y_limit:
                    return
                line = word
                line_w = ww
        if line:
            _draw_line(pixel, line, x0, y, x0 + max_w, y_limit)
        y += line_h


def _draw_line(pixel, line, x0, y, x_max, y_max):
    x = x0
    for ch in line:
        if ch == " ":
            x += 2
            continue
        c = ord(ch) - 32
        if not (0 <= c < 95):
            continue
        w = _W[c]
        if x + w > x_max:
            break
        off = _O[c] + (256 if _O_HI > 0 and c >= _O_HI else 0)
        for col_i in range(w):
            bits = _D[off + col_i]
            if bits:
                px = x + col_i
                for row_i in range(4):
                    py = y + row_i
                    if py < y_max and (bits & (1 << row_i)):
                        pixel(px, py)
        x += w + 1
