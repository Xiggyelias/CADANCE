"""Obstacles that interrupt a round every few seconds: a sweeper, bombs or portals.

Each works in any arena game. `make` sets one up, `step` applies it to the balls,
and `draw` shows it from what `step` recorded, so a race always replays the same way.
"""
import math

from engine import INK, WHITE, mix

KINDS = ("sweeper", "bombs", "portals")
FUSE, HOT, BLUE, ORANGE = 1.1, (255, 92, 60), (70, 176, 255), (255, 158, 56)


def bounce(p, v, qx, qy, reach, sx=0.0, sy=0.0, keep=.52):
    """Bounce a ball off the point (qx, qy) of a surface moving at (sx, sy). Returns the impact speed, or 0."""
    dx, dy = p[0] - qx, p[1] - qy
    d = math.hypot(dx, dy)
    if not 0 < d < reach:
        return 0
    ux, uy = dx / d, dy / d
    p[0], p[1] = qx + ux * reach, qy + uy * reach
    into = (v[0] - sx) * ux + (v[1] - sy) * uy
    if into < 0:
        v[0] -= (1 + keep) * into * ux
        v[1] -= (1 + keep) * into * uy
    return max(0, -into)


def bar(p, v, x0, y0, x1, y1, reach, w=0.0, cx=0.0, cy=0.0, keep=.52):
    """Bounce a ball off a bar turning at w radians a second about (cx, cy)."""
    ex, ey = x1 - x0, y1 - y0
    k = min(1, max(0, ((p[0] - x0) * ex + (p[1] - y0) * ey) / ((ex * ex + ey * ey) or 1)))
    qx, qy = x0 + k * ex, y0 + k * ey
    return bounce(p, v, qx, qy, reach, -w * (qy - cy), w * (qx - cx), keep)


def make(kind, rng, centre=(0, 0), half=210, blast=240, spots=((250, 0), (250, 0)), arms=2):
    """`spots` are the two portals as (distance from the centre, level gained by arriving there)."""
    tw = dict(kind=kind, centre=centre, events=[])
    if kind == "sweeper":
        tw.update(at=1.6, phase=rng.uniform(0, 6.283), w=rng.choice((-1, 1)) * rng.uniform(1.9, 2.5), half=half, arms=arms, last={})
    elif kind == "bombs":
        tw.update(next=rng.uniform(1.3, 1.9), blast=blast, bombs=[])
    else:
        a = rng.uniform(0, 6.283)
        tw.update(at=1.0, spots=spots, angles=(a, a + math.pi + rng.uniform(-.5, .5)), w=rng.choice((-1, 1)) * .45, cool={})
    return tw


def arm_ends(tw, t):
    """The sweeper swings out after it wakes and speeds up as the round goes on."""
    on = max(0, t - tw["at"])
    a = tw["phase"] + tw["w"] * (on + .035 * on * on)
    r, (cx, cy) = tw["half"] * min(1, on / .5), tw["centre"]
    x, y = r * math.cos(a), r * math.sin(a)
    return (cx - x, cy - y, cx + x, cy + y) if tw["arms"] == 2 else (cx, cy, cx + x, cy + y)


def portal_at(tw, k, t):
    a, (cx, cy) = tw["angles"][k] + tw["w"] * t, tw["centre"]
    return cx + tw["spots"][k][0] * math.cos(a), cy + tw["spots"][k][0] * math.sin(a)


def step(tw, t, pos, vel, live, radius, sounds, rng, kick=900.0, on_blast=None, on_warp=None):
    """Move the obstacle on to time t and apply it to every live ball."""
    if tw["kind"] == "sweeper":
        if t < tw["at"]:
            return
        ends, w = arm_ends(tw, t), tw["w"] * (1 + .07 * (t - tw["at"]))
        for i in live:
            speed = math.hypot(*vel[i])
            if bar(pos[i], vel[i], *ends, radius + 11, w, *tw["centre"], keep=1.0) and t - tw["last"].get(i, -1) > .4:
                tw["last"][i] = t
                sounds.append((t, "whack", i))
                tw["events"].append((t, *pos[i]))
            s = math.hypot(*vel[i]) or 1.0
            top = max(speed, 560)
            if s > top:
                vel[i][0], vel[i][1] = vel[i][0] * top / s, vel[i][1] * top / s
    elif tw["kind"] == "bombs":
        if t >= tw["next"]:                              # land beside a random ball, so somebody is always in danger
            x, y = pos[rng.choice(live)]
            tw["bombs"].append((t, x + rng.uniform(-60, 60), y + rng.uniform(-60, 60)))
            tw["next"] = t + rng.uniform(2.0, 2.7)
        for at, x, y in tw["bombs"]:
            if t >= at + FUSE and (at, x, y) not in tw["events"]:
                tw["events"].append((at, x, y))
                sounds.append((t, "boom", 0))
                for i in live:
                    dx, dy = pos[i][0] - x, pos[i][1] - y
                    d = math.hypot(dx, dy) or 1.0
                    if d < tw["blast"]:
                        force = kick * (1 - .45 * d / tw["blast"])
                        vel[i][0], vel[i][1] = dx / d * force, dy / d * force
                if on_blast:
                    on_blast(x, y)
    elif t >= tw["at"]:
        ends = portal_at(tw, 0, t), portal_at(tw, 1, t)
        for i in live:
            if tw["cool"].get(i, -9) > t:
                continue
            for k in (0, 1):
                if math.hypot(pos[i][0] - ends[k][0], pos[i][1] - ends[k][1]) < 40:
                    pos[i][0], pos[i][1] = ends[1 - k]
                    tw["cool"][i] = t + 1.0
                    sounds.append((t, "warp", 1 - k))
                    tw["events"] += [(t, *ends[0]), (t, *ends[1])]
                    if on_warp:
                        on_warp(i, tw["spots"][1 - k][1])
                    break


def draw_under(c, tw, t, ox, oy):
    """What lies on the floor: portals and bomb targets."""
    if tw["kind"] == "portals" and t > tw["at"] - .4:
        grow = min(1, (t - tw["at"] + .4) / .4)
        for k, col in ((0, BLUE), (1, ORANGE)):
            x, y = portal_at(tw, k, t)
            x, y = ox + x, oy + y
            c.halo(x, y, 62 * grow, col, .5)
            c.circle(x, y, 44 * grow, mix(c.bg, col, .3), col, 6)
            for arm in range(3):
                a = arm * 2.094 + t * (5 if k else -5)
                c.line(x + 12 * grow * math.cos(a), y + 12 * grow * math.sin(a), x + 30 * grow * math.cos(a + .9), y + 30 * grow * math.sin(a + .9), 6, WHITE)
    elif tw["kind"] == "bombs":
        for at, x, y in tw["bombs"]:
            k = (t - at) / FUSE
            if 0 <= k < 1:
                c.circle(ox + x, oy + y, tw["blast"] * .62, None, mix(c.bg, HOT, .45 + .3 * (int(k * 10) % 2)), 5)
                c.circle(ox + x, oy + y, tw["blast"] * .62 * k, mix(c.bg, HOT, .22))


def draw_over(c, tw, t, ox, oy):
    """What stands above the balls: the sweeper, lit bombs and blasts."""
    if tw["kind"] == "sweeper":
        if t > tw["at"]:
            x0, y0, x1, y1 = arm_ends(tw, t)
            c.line(ox + x0, oy + y0, ox + x1, oy + y1, 24, HOT)
            c.line(ox + x0, oy + y0, ox + x1, oy + y1, 8, (255, 214, 120))
            c.halo(ox + x1, oy + y1, 46, HOT, .6)
        cx, cy = tw["centre"]
        if t > tw["at"] - .6:
            c.circle(ox + cx, oy + cy, 26, HOT if int(t * 8) % 2 or t > tw["at"] else WHITE, WHITE, 5)
        for at, x, y in tw["events"]:
            if 0 <= t - at < .18:
                burst(c, ox + x, oy + y, 46 + 200 * (t - at), (255, 230, 150), 6)
    elif tw["kind"] == "bombs":
        for at, x, y in tw["bombs"]:
            k = (t - at) / FUSE
            x, y = ox + x, oy + y
            if 0 <= k < 1:
                r = 40 * min(1, k * 6) * (1 + .12 * math.sin(k * k * 60))
                c.halo(x, y, 60, HOT, .3 + .5 * k)
                c.line(x + r * .5, y - r * .7, x + r * .95, y - r * 1.35, 7, (190, 170, 140))
                c.circle(x + r * .95, y - r * 1.35, 6 + 5 * (int(k * 24) % 2), (255, 214, 90))
                c.circle(x, y, r, INK, HOT if int(k * k * 16) % 2 else WHITE, 6)
                c.text(x, y, str(3 - int(k * 3)), 46, WHITE)
            elif 1 <= k < 1.4:
                j = (k - 1) / .4
                c.halo(x, y, tw["blast"] * (.5 + .5 * j), HOT, .8 * (1 - j))
                c.circle(x, y, tw["blast"] * j, None, mix(HOT, c.bg, j), max(2, 26 * (1 - j)))
                burst(c, x, y, tw["blast"] * (.35 + .55 * j), mix((255, 226, 130), c.bg, j), 9)
    else:
        for at, x, y in tw["events"]:
            if 0 <= t - at < .3:
                c.circle(ox + x, oy + y, 44 + 220 * (t - at), None, mix(WHITE, c.bg, (t - at) / .3), 7)


def burst(c, x, y, r, col, width):
    for k in range(10):
        a = k * .628 + .2
        c.line(x + r * .62 * math.cos(a), y + r * .62 * math.sin(a), x + r * math.cos(a), y + r * math.sin(a), width, col)


def shake(tw, t):
    """How far the picture is knocked sideways just after a blast."""
    for at, *_ in tw["events"] if tw["kind"] == "bombs" else ():
        k = t - at - FUSE
        if 0 <= k < .3:
            return int(16 * (1 - k / .3) * math.sin(k * 90)), int(12 * (1 - k / .3) * math.cos(k * 70))
    return 0, 0
