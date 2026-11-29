"""
WCAG 2.1 Contrast Ratio Audit for MSU-SND Design System Tokens.
Computes relative luminance and contrast ratios for all text/background pairs.
Run with: python tools/contrast_audit.py
"""


def _hex_to_rgb(hex_color):
    h = hex_color.lstrip('#')
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def _blend_rgba(fg_rgb, alpha, bg_rgb):
    return tuple(round(fg_rgb[i] * alpha + bg_rgb[i] * (1 - alpha)) for i in range(3))


def _rel_luminance(rgb):
    def chan(c):
        s = c / 255.0
        return s / 12.92 if s <= 0.03928 else ((s + 0.055) / 1.055) ** 2.4
    r, g, b = chan(rgb[0]), chan(rgb[1]), chan(rgb[2])
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast_ratio(fg, bg):
    l1, l2 = _rel_luminance(fg), _rel_luminance(bg)
    lighter, darker = max(l1, l2), min(l1, l2)
    return (lighter + 0.05) / (darker + 0.05)


WHITE = _hex_to_rgb('#FFFFFF')
WARM_GRAY = _hex_to_rgb('#F5F3F0')
MAROON = _hex_to_rgb('#641E2B')
INK = _hex_to_rgb('#1F2023')
CHARCOAL = _hex_to_rgb('#5F6368')
CHAMPAGNE = _hex_to_rgb('#E9DDC8')
GLASS_ON_WARM = _blend_rgba(WHITE, 0.70, WARM_GRAY)

PAIRS = [
    ('Ink on White', INK, WHITE, 4.5),
    ('Ink on Warm Gray', INK, WARM_GRAY, 4.5),
    ('Ink on Glass (over Warm Gray)', INK, GLASS_ON_WARM, 4.5),
    ('Charcoal on White', CHARCOAL, WHITE, 4.5),
    ('Charcoal on Warm Gray', CHARCOAL, WARM_GRAY, 4.5),
    ('White on Maroon', WHITE, MAROON, 4.5),
    ('Champagne on Maroon (large/captions)', CHAMPAGNE, MAROON, 3.0),
    ('Available/Approved pill', _hex_to_rgb('#2F6B4A'), _hex_to_rgb('#E6F1EA'), 4.5),
    ('Occupied/Declined pill', _hex_to_rgb('#641E2B'), _hex_to_rgb('#F4E6E8'), 4.5),
    ('Pending pill', _hex_to_rgb('#7A5A1E'), _hex_to_rgb('#E9DDC8'), 4.5),
    ('Cancelled pill', _hex_to_rgb('#5F6368'), _hex_to_rgb('#ECEAE6'), 4.5),
    ('Conflict pill', _hex_to_rgb('#8A5A00'), _hex_to_rgb('#FFF3D6'), 4.5),
]

if __name__ == '__main__':
    failures = 0
    for name, fg, bg, min_ratio in PAIRS:
        ratio = contrast_ratio(fg, bg)
        status = 'PASS' if ratio >= min_ratio else 'FAIL'
        if status == 'FAIL':
            failures += 1
        print(f"[{status}] {name:38s} -> {ratio:.2f}:1 (min {min_ratio}:1)")
    raise SystemExit(1 if failures else 0)
