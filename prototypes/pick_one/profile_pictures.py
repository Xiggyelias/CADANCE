"""Draw the two Instagram profile pictures: python prototypes/pick_one/profile_pictures.py"""
import math

import brain
from engine import COLOURS, Canvas, NAMES, S, W, WHITE
from flags import flag_ball

CY = 960                                     # the canvas is a full Reel; the square is cut from its middle


def pick_one():
    c = Canvas((13, 15, 27))
    c.ring(W / 2, CY, 468, math.radians(-38), math.radians(292), 34, WHITE)
    for name, x, y, r in (("YELLOW", -192, -168, 188), ("BLUE", 196, -150, 188), ("RED", 0, 138, 262)):
        c.ball(W / 2 + x, CY + y, r, COLOURS[NAMES.index(name)], 0, -1)
    return c


def flag_fight():
    c = Canvas((28, 21, 10))
    gold = (255, 196, 64)
    c.ring(W / 2, CY, 468, math.radians(-38), math.radians(292), 34, gold)
    for code, x, y, r in (("JAM", -192, -168, 188), ("JPN", 196, -150, 188), ("RSA", 0, 138, 262)):
        c.sprite(W / 2 + x, CY + y, flag_ball(code, r))
    return c


if __name__ == "__main__":
    for name, draw in (("pick_one", pick_one), ("flag_fight", flag_fight)):
        out = brain.OUT / name / "profile_picture.jpg"
        out.parent.mkdir(parents=True, exist_ok=True)
        draw().im.reduce(S).crop((0, CY - W // 2, W, CY + W // 2)).save(out, quality=94)
        print(out)
