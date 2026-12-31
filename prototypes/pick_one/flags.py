"""Country flags drawn from shapes, so no image files or licences are needed.

Small emblems are simplified. Countries whose flag depends on a detailed coat of
arms (Mexico, Egypt, Kenya...) are left out on purpose: drawn badly they look wrong.
"""
from __future__ import annotations

import math
from functools import lru_cache

from PIL import Image, ImageDraw, ImageEnhance

from engine import S

FW, FH = 600, 400
NAMES_BY_CODE = {
    "USA": "USA", "IND": "India", "BRA": "Brazil", "NGA": "Nigeria", "JPN": "Japan", "GER": "Germany", "FRA": "France",
    "GBR": "UK", "INA": "Indonesia", "ARG": "Argentina", "JAM": "Jamaica", "TUR": "Turkey", "GHA": "Ghana",
    "RSA": "South Africa", "MAR": "Morocco", "CIV": "Ivory Coast", "SEN": "Senegal", "CMR": "Cameroon", "BOT": "Botswana",
    "TAN": "Tanzania", "COD": "DR Congo", "ZIM": "Zimbabwe", "SOM": "Somalia",
    "ITA": "Italy", "IRL": "Ireland", "BEL": "Belgium", "NED": "Netherlands", "POL": "Poland", "SWE": "Sweden", "DEN": "Denmark",
    "NOR": "Norway", "SUI": "Switzerland", "AUT": "Austria", "ENG": "England", "GRE": "Greece", "VIE": "Vietnam", "THA": "Thailand",
    "BAN": "Bangladesh", "PAK": "Pakistan", "UAE": "UAE", "KUW": "Kuwait", "CHN": "China", "QAT": "Qatar", "CAN": "Canada",
    "COL": "Colombia", "CHI": "Chile", "PER": "Peru", "PAN": "Panama", "CRC": "Costa Rica", "BAH": "Bahamas", "TRI": "Trinidad"}
WORLD = ["USA", "IND", "BRA", "NGA", "JPN", "GER", "FRA", "GBR", "INA", "ARG", "JAM", "TUR"]
AFRICA = ["NGA", "GHA", "RSA", "MAR", "CIV", "SEN", "CMR", "BOT", "TAN", "COD", "ZIM", "SOM"]
EUROPE = ["ITA", "IRL", "BEL", "NED", "POL", "SWE", "DEN", "NOR", "SUI", "AUT", "ENG", "GRE"]
ASIA = ["JPN", "IND", "INA", "TUR", "VIE", "THA", "BAN", "PAK", "UAE", "KUW", "CHN", "QAT"]
AMERICAS = ["USA", "BRA", "ARG", "JAM", "CAN", "COL", "CHI", "PER", "PAN", "CRC", "BAH", "TRI"]
SETS = {"world": WORLD, "africa": AFRICA, "europe": EUROPE, "asia": ASIA, "americas": AMERICAS}
STRIPES = {  # orientation, colours
    "NGA": ("v", "#008751 #ffffff #008751"), "GER": ("h", "#000000 #dd0000 #ffce00"), "FRA": ("v", "#0055a4 #ffffff #ef4135"),
    "INA": ("h", "#ce1126 #ffffff"), "ARG": ("h", "#74acdf #ffffff #74acdf"), "GHA": ("h", "#ce1126 #fcd116 #006b3f"),
    "CIV": ("v", "#f77f00 #ffffff #009e60"), "SEN": ("v", "#00853f #fdef42 #e31b23"), "CMR": ("v", "#007a5e #ce1126 #fcd116"),
    "IND": ("h", "#ff9933 #ffffff #138808"), "ZIM": ("h", "#006400 #ffd200 #d40000 #000000 #d40000 #ffd200 #006400"),
    "ITA": ("v", "#009246 #ffffff #ce2b37"), "IRL": ("v", "#169b62 #ffffff #ff883e"), "BEL": ("v", "#000000 #fae042 #ed2939"),
    "NED": ("h", "#ae1c28 #ffffff #21468b"), "POL": ("h", "#ffffff #dc143c"), "AUT": ("h", "#ed2939 #ffffff #ed2939"),
    "THA": ("h", "#a51931 #f4f5f8 #2d2a4a #2d2a4a #f4f5f8 #a51931"), "COL": ("h", "#fcd116 #fcd116 #003893 #ce1126"),
    "PER": ("v", "#d91023 #ffffff #d91023"), "CRC": ("h", "#002b7f #ffffff #ce1126 #ce1126 #ffffff #002b7f"),
    "CAN": ("v", "#d80621 #ffffff #ffffff #d80621"), "BAH": ("h", "#00778b #ffc72c #00778b"), "KUW": ("h", "#007a3d #ffffff #ce1126"),
    "UAE": ("h", "#00732f #ffffff #000000"), "GRE": ("h", "#0d5eaf #ffffff #0d5eaf #ffffff #0d5eaf #ffffff #0d5eaf #ffffff #0d5eaf"),
    "CHI": ("h", "#ffffff #d52b1e")}
NORDIC = {"SWE": ("#006aa7", "#fecc00", None), "DEN": ("#c8102e", "#ffffff", None), "NOR": ("#ba0c2f", "#ffffff", "#00205b")}
# Where to centre the round crop, as a fraction of the flag's width.
FOCUS = {"USA": .34, "ZIM": .34, "RSA": .36, "COD": .36, "TUR": .43, "CHN": .34, "GRE": .34, "CHI": .36, "BAH": .36, "KUW": .36, "UAE": .36, "QAT": .36, "PAK": .6,
         "SWE": .42, "DEN": .42, "NOR": .42}


def star(d, x, y, r, fill, points=5, inner=.382):
    d.polygon([(x + (r if k % 2 == 0 else r * inner) * math.sin(k * math.pi / points),
                y - (r if k % 2 == 0 else r * inner) * math.cos(k * math.pi / points)) for k in range(points * 2)], fill)


def band(d, a, b, width, fill):
    """Straight stripe from a to b that overshoots, so diagonals reach the corners."""
    dx, dy = b[0] - a[0], b[1] - a[1]
    n = math.hypot(dx, dy)
    d.line([a[0] - dx / n * width, a[1] - dy / n * width, b[0] + dx / n * width, b[1] + dy / n * width], fill, width)


@lru_cache(None)
def flag(code):
    im = Image.new("RGB", (FW, FH), "#ffffff")
    d = ImageDraw.Draw(im)
    if code in STRIPES:
        way, cols = STRIPES[code]
        cols = cols.split()
        for k, col in enumerate(cols):
            if way == "h":
                d.rectangle([0, k * FH / len(cols), FW, (k + 1) * FH / len(cols)], col)
            else:
                d.rectangle([k * FW / len(cols), 0, (k + 1) * FW / len(cols), FH], col)
    if code in NORDIC:
        ground, cross, inner = NORDIC[code]
        d.rectangle([0, 0, FW, FH], ground)
        for col, half in ((cross, 40 if inner else 34), (inner, 20)):
            if col:
                d.rectangle([215 - half, 0, 215 + half, FH], col)
                d.rectangle([0, 200 - half, FW, 200 + half], col)
    elif code == "SUI":
        d.rectangle([0, 0, FW, FH], "#da291c")
        d.rectangle([262, 85, 338, 315], "#ffffff")
        d.rectangle([185, 162, 415, 238], "#ffffff")
    elif code == "ENG":
        d.rectangle([260, 0, 340, FH], "#ce1124")
        d.rectangle([0, 160, FW, 240], "#ce1124")
    elif code == "GRE":
        d.rectangle([0, 0, 222, 222], "#0d5eaf")
        d.rectangle([89, 0, 133, 222], "#ffffff")
        d.rectangle([0, 89, 222, 133], "#ffffff")
    elif code == "VIE":
        d.rectangle([0, 0, FW, FH], "#da251d")
        star(d, 300, 210, 122, "#ffff00")
    elif code == "BAN":
        d.rectangle([0, 0, FW, FH], "#006a4e")
        d.ellipse([155, 80, 395, 320], "#f42a41")
    elif code == "PAK":
        d.rectangle([0, 0, FW, FH], "#01411c")
        d.rectangle([0, 0, 150, FH], "#ffffff")
        d.ellipse([255, 80, 495, 320], "#ffffff")
        d.ellipse([292, 58, 507, 273], "#01411c")
        star(d, 432, 138, 44, "#ffffff")
    elif code == "UAE":
        d.rectangle([0, 0, 150, FH], "#ff0000")
    elif code == "KUW":
        d.polygon([(0, 0), (150, 133), (150, 267), (0, 400)], "#000000")
    elif code == "CHN":
        d.rectangle([0, 0, FW, FH], "#ee1c25")
        star(d, 100, 100, 62, "#ffff00")
        for x, y in ((200, 40), (240, 80), (240, 140), (200, 180)):
            star(d, x, y, 21, "#ffff00")
    elif code == "QAT":
        d.rectangle([0, 0, FW, FH], "#8a1538")
        d.polygon([(0, 0), (175, 0), *[p for k in range(9) for p in ((175, k * FH / 9), (235, (k + .5) * FH / 9))], (175, 400), (0, 400)], "#ffffff")
    elif code == "CAN":
        half = [(0, 78), (22, 122), (50, 106), (38, 182), (78, 142), (86, 162), (122, 156), (108, 198), (128, 210), (62, 262), (72, 290), (8, 280), (10, 338)]
        d.polygon([(300 + x, y) for x, y in half] + [(300 - x, y) for x, y in reversed(half)], "#d80621")
    elif code == "CHI":
        d.rectangle([0, 0, 200, 200], "#0039a6")
        star(d, 100, 104, 56, "#ffffff")
    elif code == "PAN":
        d.rectangle([300, 0, FW, 200], "#da121a")
        d.rectangle([0, 200, 300, FH], "#072357")
        star(d, 150, 104, 56, "#072357")
        star(d, 450, 304, 56, "#da121a")
    elif code == "BAH":
        d.polygon([(0, 0), (262, 200), (0, 400)], "#000000")
    elif code == "TRI":
        d.rectangle([0, 0, FW, FH], "#da1a35")
        band(d, (45, 0), (555, 400), 150, "#ffffff")
        band(d, (45, 0), (555, 400), 104, "#000000")
    elif code == "GHA":
        star(d, 300, 206, 70, "#000000")
    elif code == "SEN":
        star(d, 300, 206, 62, "#00853f")
    elif code == "CMR":
        star(d, 300, 206, 62, "#fcd116")
    elif code == "ARG":
        star(d, 300, 200, 48, "#f6b40e", 16, .6)
    elif code == "IND":
        d.ellipse([244, 144, 356, 256], outline="#000080", width=9)
        for k in range(12):
            a = k * math.pi / 12
            d.line([300 - 52 * math.cos(a), 200 - 52 * math.sin(a), 300 + 52 * math.cos(a), 200 + 52 * math.sin(a)], "#000080", 3)
    elif code == "ZIM":
        d.polygon([(0, 0), (262, 200), (0, 400)], "#000000")
        d.polygon([(0, 18), (238, 200), (0, 382)], "#ffffff")
        star(d, 88, 204, 74, "#d40000")
        d.polygon([(74, 150), (92, 142), (104, 156), (100, 172), (112, 200), (106, 226), (114, 246), (66, 246), (78, 226), (74, 196), (84, 166)],
                  "#ffd200")
    elif code == "JPN":
        d.ellipse([180, 80, 420, 320], "#bc002d")
    elif code == "SOM":
        d.rectangle([0, 0, FW, FH], "#4189dd")
        star(d, 300, 208, 100, "#ffffff")
    elif code == "MAR":
        d.rectangle([0, 0, FW, FH], "#c1272d")
        pts = [(300 + 88 * math.sin(k * 4 * math.pi / 5), 208 - 88 * math.cos(k * 4 * math.pi / 5)) for k in range(5)]
        d.line([*pts, pts[0], pts[1]], "#006233", 15, joint="curve")
    elif code == "TUR":
        d.rectangle([0, 0, FW, FH], "#e30a17")
        d.ellipse([100, 100, 300, 300], "#ffffff")
        d.ellipse([145, 120, 305, 280], "#e30a17")
        star(d, 335, 200, 52, "#ffffff")
    elif code == "BRA":
        d.rectangle([0, 0, FW, FH], "#009739")
        d.polygon([(300, 34), (550, 200), (300, 366), (50, 200)], "#fedd00")
        d.ellipse([205, 105, 395, 295], "#012169")
        d.arc([120, 180, 440, 500], 238, 318, "#ffffff", 15)
    elif code == "BOT":
        d.rectangle([0, 0, FW, FH], "#75aadb")
        d.rectangle([0, 150, FW, 250], "#ffffff")
        d.rectangle([0, 167, FW, 233], "#000000")
    elif code == "JAM":
        d.rectangle([0, 0, FW, FH], "#000000")
        for tri in ([(0, 0), (600, 0), (300, 200)], [(0, 400), (600, 400), (300, 200)]):
            d.polygon(tri, "#009b3a")
        band(d, (0, 0), (600, 400), 66, "#fed100")
        band(d, (0, 400), (600, 0), 66, "#fed100")
    elif code == "TAN":
        d.rectangle([0, 0, FW, FH], "#1eb53a")
        d.polygon([(0, 400), (600, 400), (600, 0)], "#00a3dd")
        band(d, (0, 400), (600, 0), 150, "#fcd116")
        band(d, (0, 400), (600, 0), 108, "#000000")
    elif code == "COD":
        d.rectangle([0, 0, FW, FH], "#007fff")
        band(d, (0, 400), (600, 0), 120, "#f7d618")
        band(d, (0, 400), (600, 0), 84, "#ce1021")
        star(d, 105, 100, 78, "#f7d618")
    elif code == "RSA":
        d.rectangle([0, 0, FW, 200], "#e03c31")
        d.rectangle([0, 200, FW, FH], "#001489")
        for width, col in ((134, "#ffffff"), (80, "#007749")):
            d.line([(-60, -40), (300, 200), (640, 200)], col, width, joint="curve")
            d.line([(-60, 440), (300, 200), (640, 200)], col, width, joint="curve")
        d.polygon([(0, 48), (228, 200), (0, 352)], "#ffb81c")
        d.polygon([(0, 80), (180, 200), (0, 320)], "#000000")
    elif code == "GBR":
        d.rectangle([0, 0, FW, FH], "#012169")
        for a, b in (((0, 0), (600, 400)), ((0, 400), (600, 0))):
            band(d, a, b, 80, "#ffffff")
        for a, b in (((0, 0), (600, 400)), ((0, 400), (600, 0))):
            band(d, a, b, 28, "#c8102e")
        d.rectangle([233, 0, 367, 400], "#ffffff")
        d.rectangle([0, 133, 600, 267], "#ffffff")
        d.rectangle([260, 0, 340, 400], "#c8102e")
        d.rectangle([0, 160, 600, 240], "#c8102e")
    elif code == "USA":
        for k in range(0, 13, 2):
            d.rectangle([0, k * FH / 13, FW, (k + 1) * FH / 13], "#b31942")
        d.rectangle([0, 0, 240, 7 * FH / 13], "#0a3161")
        for row in range(9):
            for col in range(6 - row % 2):
                star(d, 22 + col * 40 + (20 if row % 2 else 0), 22 + row * 21.5, 10, "#ffffff")
    return im


@lru_cache(None)
def flag_ball(code, r):
    """Round badge of radius r, returned at the canvas's 2x scale."""
    size, big = 2 * r * S, 2 * r * S * 2
    cx = FOCUS.get(code, .5) * FW
    x0 = min(max(cx - FH / 2, 0), FW - FH)
    im = flag(code).crop((int(x0), 0, int(x0) + FH, FH)).resize((big, big), Image.LANCZOS).convert("RGBA")
    mask = Image.new("L", (big, big))
    ImageDraw.Draw(mask).ellipse([0, 0, big - 1, big - 1], fill=255)
    ImageDraw.Draw(im).ellipse([0, 0, big - 1, big - 1], outline="#ffffff", width=max(6, big // 26))
    im.putalpha(mask)
    return im.resize((size, size), Image.LANCZOS)


@lru_cache(None)
def flag_card(code, dead):
    """Small rectangular flag for the scoreboard, dimmed once the country is out."""
    im = flag(code).resize((66 * S, 44 * S), Image.LANCZOS)
    if dead:
        im = ImageEnhance.Brightness(ImageEnhance.Color(im).enhance(.15)).enhance(.35)
    mask = Image.new("L", im.size)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, im.width - 1, im.height - 1], 6 * S, fill=255)
    im = im.convert("RGBA")
    im.putalpha(mask)
    return im
