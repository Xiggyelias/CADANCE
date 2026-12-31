"""The four Pick One games. Each has simulate(seed), which returns None when the
round is not watchable, and draw(race, frame)."""
from __future__ import annotations

import math
import random

import twists
from engine import COLOURS, FPS, HOLD, INK, MUTED, NAMES, WHITE, Canvas, H, W, clock, hop, mix, movement
from flags import NAMES_BY_CODE, flag_ball, flag_card
from PIL import ImageChops

N = len(NAMES)


def bump(pos, vel, i, j, reach, speed=None):
    """Equal-mass bounce between two balls, with overlap pushed apart."""
    dx, dy = pos[j][0] - pos[i][0], pos[j][1] - pos[i][1]
    d = math.hypot(dx, dy)
    if not 0 < d < reach:
        return False
    ux, uy = dx / d, dy / d
    rel = (vel[i][0] - vel[j][0]) * ux + (vel[i][1] - vel[j][1]) * uy
    push = (reach - d) / 2
    for b, sign in ((i, -1), (j, 1)):
        pos[b][0] += sign * push * ux
        pos[b][1] += sign * push * uy
        if rel > 0:
            vel[b][0] += sign * rel * ux
            vel[b][1] += sign * rel * uy
            if speed:
                s = math.hypot(*vel[b]) or 1.0
                vel[b][0] *= speed / s
                vel[b][1] *= speed / s
    return rel > 0


def wrap(a):
    return (a + math.pi) % (2 * math.pi) - math.pi


def snap(pos, *rest):
    return (tuple((p[0], p[1]) for p in pos), *rest)


WARN = {"sweeper": "Dodge the arm.", "bombs": "Dodge the bombs.", "portals": "Watch the portals."}
SLOW_S, SLOW_X = .5, 3                                   # the last half second before the win plays three times slower


def slow_motion(race, moment):
    """Stretch the lead-up to the deciding moment. race["time"] then gives the game time of every frame."""
    frames, times, start = [], [], moment - SLOW_S
    old = race["frames"]
    for k, frame in enumerate(old):
        t = k / FPS
        frames.append(frame)
        times.append(t)
        if start <= t < moment and k + 1 < len(old):
            for j in range(1, SLOW_X):
                u = j / SLOW_X
                frames.append((tuple((a[0] + (b[0] - a[0]) * u, a[1] + (b[1] - a[1]) * u) for a, b in zip(frame[0], old[k + 1][0])), *frame[1:]))
                times.append(t + u / FPS)
    stretch = lambda t: t + (SLOW_X - 1) * min(max(t - start, 0), SLOW_S)   # noqa: E731
    race.update(frames=frames, time=times, sounds=[(stretch(t), *rest) for t, *rest in race["sounds"]], slow=(stretch(start), stretch(moment)))
    return race


def shaken(im, race, t):
    x, y = twists.shake(race["twist"], t)
    return ImageChops.offset(im, x, y) if x or y else im


# ---------------------------------------------------------------- Ring Escape
R_CY, RINGS, GAPS, SPINS = 930, (150, 245, 340, 435), (.86, .62, .47, .38), (.9, -.7, .6, -.5)
R_BALL, R_SPEED = 28, 520.0


def ring_simulate(seed, twist="portals"):
    rng = random.Random(seed)
    phase = [rng.uniform(0, 6.283) for _ in RINGS]
    a0 = rng.uniform(0, 6.283)
    pos = [[78 * math.cos(a0 + i * 6.283 / N), 78 * math.sin(a0 + i * 6.283 / N)] for i in range(N)]
    vel = [[R_SPEED * math.cos(b), R_SPEED * math.sin(b)] for b in (rng.uniform(0, 6.283) for _ in range(N))]
    level, frames, sounds = [0] * N, [], []
    tw = twists.make(twist, rng, half=RINGS[-1] - 14, arms=1, blast=250, spots=((197, 1), (388, 3)))

    def warp(i, to):
        level[i] = to
    best, leader, changes, sub = 0, None, 0, 8
    dt = 1 / (FPS * sub)
    for step in range(16 * FPS * sub):
        t = step * dt
        twists.step(tw, t, pos, vel, range(N), R_BALL, sounds, rng, on_warp=warp)
        for i in range(N):
            p, v, k = pos[i], vel[i], level[i]
            s = math.hypot(*v) or 1.0                    # a kick wears off, and nobody is ever left standing
            k_ = 1 + (R_SPEED / s - 1) * min(1, 2.2 * dt)
            v[0], v[1] = v[0] * k_, v[1] * k_
            p[0] += v[0] * dt
            p[1] += v[1] * dt
            r = math.hypot(*p) or 1e-6
            nx, ny = p[0] / r, p[1] / r
            out = v[0] * nx + v[1] * ny
            if out > 0 and r + R_BALL + 5 > RINGS[k]:
                off = abs(wrap(math.atan2(p[1], p[0]) - phase[k] - SPINS[k] * (t + HOLD)))
                if off < GAPS[k] / 2 - .45 * R_BALL / RINGS[k]:
                    if r > RINGS[k]:
                        level[i] = k + 1
                        sounds.append((t, "up", k))
                        if k + 1 > best:
                            changes += leader not in (None, i)
                            best, leader = k + 1, i
                        if k + 1 == len(RINGS):
                            frames.append(snap(pos, tuple(level)))
                            if not 8.5 <= t <= 14:
                                return None
                            rest = sorted(level, reverse=True)
                            return slow_motion(dict(game="ring", seed=seed, phase=phase, frames=frames, sounds=sounds, winner=i, outro=1.9, twist=tw,
                                                    score=2 * (rest[1] + rest[2]) + 1.5 * changes - .6 * abs(t - 11) + min(len(tw["events"]), 8) * .3), t)
                else:
                    v[0] -= 2 * out * nx
                    v[1] -= 2 * out * ny
                    sounds.append((t, "hit", k))
            elif k and out < 0 and r - R_BALL - 5 < RINGS[k - 1]:   # a cleared ring stays cleared
                v[0] -= 2 * out * nx
                v[1] -= 2 * out * ny
                sounds.append((t, "hit", k - 1))
        for i in range(N):
            for j in range(i + 1, N):
                if level[i] == level[j]:
                    bump(pos, vel, i, j, 2 * R_BALL, R_SPEED)
        if step % sub == 0:
            frames.append(snap(pos, tuple(level)))
    return None


def ring_draw(race, f):
    idx, hold, ended = clock(race, f)
    c, frames = Canvas(race.get("bg", (13, 14, 22))), race["frames"]
    levels, win = frames[idx][1], race["winner"]
    now = -1 if hold else race["time"][idx]
    t = HOLD + now if not hold else f / FPS
    lead = max(range(N), key=lambda i: levels[i])
    lit = COLOURS[win] if ended >= 0 else COLOURS[lead]
    for k, r in enumerate(RINGS):
        a = race["phase"][k] + SPINS[k] * t + GAPS[k] / 2
        c.ring(W / 2, R_CY, r, a, a + 6.283 - GAPS[k], 11, lit if max(levels) > k else race.get("accent", (92, 100, 138)))
    twists.draw_under(c, race["twist"], now, W / 2, R_CY)
    for i in range(N):
        if not hold and ended < 0:
            c.trail([(W / 2 + q[0][i][0], R_CY + q[0][i][1]) for q in frames[max(0, idx - 11):idx]], R_BALL, COLOURS[i])
    for i in range(N):
        x, y, vx, vy = movement(frames, idx, i)
        y -= hop(f, i) if hold else 0
        r = R_BALL + (20 * min(1, ended / 8) if ended >= 0 and i == win else 0)
        c.ball(W / 2 + x, R_CY + y, r, COLOURS[i], vx, vy, blink=hold and 14 < f < 19)
    if ended < 0:
        twists.draw_over(c, race["twist"], now, W / 2, R_CY)
    if ended >= 0:
        c.title(f"{NAMES[win]} ESCAPED", "Did you call it?", COLOURS[win])
    else:
        c.title(race.get("title", "PICK ONE"), f"{WARN[race['twist']['kind']]} Which ball escapes?")
    c.chips([i for i in range(N) if levels[i] and levels[i] == max(levels)], [f"{v}/4" for v in levels])
    return shaken(c.finish(), race, now)


# ----------------------------------------------------------- Country Knockout
K_CY, K_R, K_BALL = 900, 430, 42


def flags_simulate(seed, codes, twist="sweeper"):
    rng = random.Random(seed)
    n = len(codes)
    phase, spin = rng.uniform(0, 6.283), rng.choice((-1, 1)) * 1.15
    pos, vel = [], []
    for i in range(n):                                   # nine around, the rest inside
        outer = i < 8
        a = i * 6.283 / 8 if outer else (i - 8) * 6.283 / max(1, n - 8) + .4
        q = 285 if outer else 130
        pos.append([q * math.cos(a), q * math.sin(a)])
        b = rng.uniform(0, 6.283)
        vel.append([430 * math.cos(b), 430 * math.sin(b)])
    order, frames, sounds, sub = [], [], [], 6
    tw = twists.make(twist, rng, half=235, blast=270, spots=((255, 0), (255, 0)))
    dt = 1 / (FPS * sub)
    for step in range(20 * FPS * sub):
        t = step * dt
        gap = min(1.25, .55 + t * .05)
        twists.step(tw, t, pos, vel, [i for i in range(n) if i not in order], K_BALL, sounds, rng, kick=1150)
        for i in range(n):
            p, v = pos[i], vel[i]
            v[1] += 520 * dt * (3 if i in order else 1)
            p[0] += v[0] * dt
            p[1] += v[1] * dt
            if i in order:
                continue
            r = math.hypot(*p) or 1e-6
            nx, ny = p[0] / r, p[1] / r
            out = v[0] * nx + v[1] * ny
            if r + K_BALL + 7 <= K_R:
                continue
            if abs(wrap(math.atan2(p[1], p[0]) - phase - spin * (t + HOLD))) < gap / 2 - .4 * K_BALL / K_R:
                if r > K_R:
                    order.append(i)
                    sounds.append((t, "out", 0))
            elif out > 0:
                v[0] -= 2 * out * nx
                v[1] -= 2 * out * ny
                s = math.hypot(*v)
                k = min(max(s, 560), 820) / s
                v[0], v[1] = v[0] * k, v[1] * k
                p[0], p[1] = nx * (K_R - K_BALL - 7), ny * (K_R - K_BALL - 7)
                sounds.append((t, "hit", i))
        for i in range(n):
            for j in range(i + 1, n):
                if i not in order and j not in order:
                    bump(pos, vel, i, j, 2 * K_BALL)
        if step % sub == 0:
            frames.append(snap(pos, tuple(order)))
        if len(order) >= n - 1:
            if len(order) == n or not 11 <= t <= 17:
                return None
            frames.append(snap(pos, tuple(order)))
            outs = [s[0] for s in sounds if s[1] == "out"]
            duel = outs[-1] - outs[-2]
            longest = max(b - a for a, b in zip([0, *outs], outs))
            return slow_motion(dict(game="flags", seed=seed, codes=codes, phase=phase, spin=spin, frames=frames, sounds=sounds, outro=2.0, twist=tw,
                                    winner=next(i for i in range(n) if i not in order),
                                    score=min(duel, 3) - max(0, longest - 2.5) * 2 - abs(t - 14) * .3 + min(len(tw["events"]), 10) * .1), t)
    return None


def flags_draw(race, f):
    idx, hold, ended = clock(race, f)
    c, frames, codes = Canvas(race.get("bg", (10, 26, 30))), race["frames"], race["codes"]
    order, win, crown = frames[idx][1], race["winner"], None
    now = -1 if hold else race["time"][idx]
    t = f / FPS if hold else HOLD + now
    gap = min(1.25, .55 + max(0, t - HOLD) * .05)
    a = race["phase"] + race["spin"] * t + gap / 2
    cy = K_CY
    c.ring(W / 2, cy, K_R, a, a + 6.283 - gap, 15, (255, 196, 70) if ended >= 0 else race.get("accent", (90, 214, 200)))
    if ended < 0:
        twists.draw_under(c, race["twist"], now, W / 2, cy)
    for i, code in enumerate(codes):
        x, y = frames[idx][0][i]
        y -= hop(f, i) * .6 if hold else 0
        if ended >= 0 and i == win:
            k = min(1, ended / 10)
            x, y = x * (1 - k), y * (1 - k)
            c.halo(W / 2 + x, cy + y, K_BALL + 90 * k, (255, 196, 70), .5)
            crown = flag_ball(code, int(K_BALL + 78 * k)).reduce(2), W / 2 + x, cy + y
        elif cy + y < 1390:                              # fallen flags pass behind the scoreboard
            c.sprite(W / 2 + x, cy + y, flag_ball(code, K_BALL))
    if ended < 0:
        twists.draw_over(c, race["twist"], now, W / 2, cy)
    left = len(codes) - len(order)
    if ended >= 0:
        c.title(f"{NAMES_BY_CODE[codes[win]].upper()} WINS", "Who did you pick?", (255, 196, 70))
    else:
        c.title(race.get("title", "PICK A COUNTRY"), race.get("sub", "Last flag inside wins") if hold or left == len(codes) else f"{left} left")
    c.rect(60, 1396, 1020, 1592, 26, (16, 38, 43))
    for i, code in enumerate(codes):
        x, y = 140 + (i % 6) * 160, 1438 + (i // 6) * 92
        dead = i in order
        c.sprite(x, y, flag_card(code, dead))
        c.text(x, y + 36, code, 22, (70, 100, 104) if dead else WHITE)
    im = c.finish()
    if crown:                                            # above the glow, so the flag keeps its true colours
        badge, x, y = crown
        im.paste(badge, (int(x - badge.width / 2), int(y - badge.height / 2)), badge)
    return shaken(im, race, now)


# ----------------------------------------------------------- Last One Standing
T_N, T_SIZE, T_X, T_Y, T_BALL, T_SPEED = 9, 100, 90, 485, 32, 330.0
T_COLS = {3: (92, 82, 190), 2: (150, 92, 214), 1: (238, 112, 150), 0: (255, 84, 84)}


def tiles_simulate(seed, twist="bombs"):
    rng = random.Random(seed)
    span, sub = T_N * T_SIZE, 4
    dt = 1 / (FPS * sub)
    health = [[3] * T_N for _ in range(T_N)]
    drop = {}                                            # tile -> time it disappears
    spots = [(1.5, 1.5), (7.5, 1.5), (4.5, 4.5), (1.5, 7.5), (7.5, 7.5)]
    rng.shuffle(spots)
    pos = [[x * T_SIZE, y * T_SIZE] for x, y in spots]
    head = [rng.uniform(0, 6.283) for _ in range(N)]
    vel = [[T_SPEED * math.cos(a), T_SPEED * math.sin(a)] for a in head]
    on, dead, order, frames, sounds = [None] * N, {}, [], [], []
    tw = twists.make(twist, rng, centre=(span / 2, span / 2), half=300, blast=230, spots=((300, 0), (300, 0)))

    def crater(x, y):
        """A blast takes the floor with it."""
        for ty in range(T_N):
            for tx in range(T_N):
                if math.hypot((tx + .5) * T_SIZE - x, (ty + .5) * T_SIZE - y) < 118 and (tx, ty) not in drop:
                    health[ty][tx], drop[tx, ty] = 0, t + .12

    def solid(x, y, t):
        cx, cy = int(x // T_SIZE), int(y // T_SIZE)
        return 0 <= cx < T_N and 0 <= cy < T_N and drop.get((cx, cy), 1e9) > t

    for step in range(20 * FPS * sub):
        t = step * dt
        twists.step(tw, t, pos, vel, [i for i in range(N) if i not in dead], T_BALL, sounds, rng, on_blast=crater)
        for i in range(N):
            if i in dead:
                continue
            p, v = pos[i], vel[i]
            a = math.atan2(v[1], v[0])
            # Look ahead and steer for solid ground; the turn rate is limited, so they can still be trapped.
            free = {turn: sum(solid(p[0] + d * math.cos(a + turn), p[1] + d * math.sin(a + turn), t + .2) for d in (55, 105, 155))
                    for turn in (0, .6, -.6, 1.3, -1.3, 2.2, -2.2)}
            turn = max(free, key=lambda q: free[q] - abs(q) * .25)
            a += max(-4.2 * dt, min(4.2 * dt, turn)) + rng.gauss(0, .035)
            v[0], v[1] = T_SPEED * math.cos(a), T_SPEED * math.sin(a)
            for ax in (0, 1):
                p[ax] += v[ax] * dt
                if not T_BALL < p[ax] < span - T_BALL:
                    p[ax] = min(max(p[ax], T_BALL), span - T_BALL)
                    v[ax] = -v[ax]
            tile = (int(p[0] // T_SIZE), int(p[1] // T_SIZE))
            if drop.get(tile, 1e9) <= t:
                dead[i] = t
                order.append(i)
                sounds.append((t, "out", 0))
            elif tile != on[i]:
                on[i] = tile
                if health[tile[1]][tile[0]]:
                    health[tile[1]][tile[0]] -= 1
                    sounds.append((t, "hit", 3 - health[tile[1]][tile[0]]))
                    if health[tile[1]][tile[0]] == 0:
                        drop[tile] = t + .45
        for i in range(N):
            for j in range(i + 1, N):
                if i not in dead and j not in dead:
                    bump(pos, vel, i, j, 2 * T_BALL, T_SPEED)
        if step % sub == 0:
            frames.append(snap(pos, tuple(order), tuple(tuple(r) for r in health)))
        if len(order) >= N - 1:
            if len(order) == N or not 9 <= t <= 17:
                return None
            frames.append(snap(pos, tuple(order), tuple(tuple(r) for r in health)))
            times = [dead[i] for i in order]
            return slow_motion(dict(game="tiles", seed=seed, frames=frames, sounds=sounds, drop=drop, dead=dead, outro=1.9, twist=tw,
                                    winner=next(i for i in range(N) if i not in dead),
                                    score=min(times[-1] - times[0], 6) - abs(times[-1] - times[-2] - 1.5) - .3 * abs(t - 13) + min(len(tw["events"]), 8) * .2), t)
    return None


def tiles_draw(race, f):
    idx, hold, ended = clock(race, f)
    c, frames = Canvas(race.get("bg", (20, 13, 34))), race["frames"]
    _, order, health = frames[idx]
    t, win = race["time"][idx], race["winner"]
    now = -1 if hold else t
    for ty in range(T_N):
        for tx in range(T_N):
            gone = t - race["drop"].get((tx, ty), 1e9)
            if gone > .25:
                continue
            pad = 5 + max(0, gone) * 4 * 45
            x, y = T_X + tx * T_SIZE, T_Y + ty * T_SIZE
            col = T_COLS[health[ty][tx]]
            if gone > 0:
                col = mix(col, c.bg, gone * 4)
            c.rect(x + pad, y + pad, x + T_SIZE - pad, y + T_SIZE - pad, 14, col)
    if ended < 0:
        twists.draw_under(c, race["twist"], now, T_X, T_Y)
    for i in range(N):
        if i not in order and not hold and ended < 0:
            c.trail([(T_X + q[0][i][0], T_Y + q[0][i][1]) for q in frames[max(0, idx - 7):idx]], T_BALL * .8, COLOURS[i])
    for i in range(N):
        x, y, vx, vy = movement(frames, idx, i)
        y -= hop(f, i) if hold else 0
        r = T_BALL
        if i in order:
            r *= max(0, 1 - (t - race["dead"][i]) * 3)
        elif ended >= 0 and i == win:
            r += 26 * min(1, ended / 8)
        if r > 3:
            c.ball(T_X + x, T_Y + y, r, COLOURS[i], vx, vy, blink=hold and 14 < f < 19)
    if ended < 0:
        twists.draw_over(c, race["twist"], now, T_X, T_Y)
    if ended >= 0:
        c.title(f"{NAMES[win]} SURVIVED", "Did you call it?", COLOURS[win])
    else:
        c.title(race.get("title", "PICK ONE"), f"{WARN[race['twist']['kind']]} Who survives?")
    c.chips([i for i in range(N) if i not in order], out=order,
            tags=["OUT" if i in order else ("WINNER" if ended >= 0 else "IN") for i in range(N)])
    return shaken(c.finish(), race, now)


# --------------------------------------------------------------- League Drop
D_LEFT, D_RIGHT, D_BALL, D_VIEW = 60, 1020, 32, 1090


def drop_course(rng):
    """A random downhill course: three classic sections and three with a surprise, then the finish."""
    pegs, bars, spinners, y = [], [], [], 380
    extra = dict(bumpers=[], boosts=[], gates=[], warps=[])
    kinds = rng.sample(["pegs", "ramps", "spin", "funnel"], 2) + rng.sample(["bumpers", "boost", "gate", "warp"], 3)
    rng.shuffle(kinds)
    for kind in kinds:
        if kind == "pegs":
            for row in range(4):
                for k in range(6):
                    x = 130 + k * 164 + (82 if row % 2 else 0)
                    if x < D_RIGHT - 40:
                        pegs.append((x + rng.uniform(-14, 14), y + row * 140, 17))
            y += 640
        elif kind == "ramps":
            side = rng.random() < .5
            for k in range(3):
                if side ^ (k % 2 == 1):
                    bars.append((D_LEFT, y, 660, y + 230))
                else:
                    bars.append((D_RIGHT, y, 420, y + 230))
                y += 300
            y += 120
        elif kind == "spin":
            for k in range(2):
                w = rng.choice((-1, 1)) * rng.uniform(1.8, 2.6)
                spinners.append((310 if k == 0 else 770, y + 130 + k * 60, 165, rng.uniform(0, 3.1), w))
            pegs += [(540, y - 10, 20), (110, y + 330, 20), (970, y + 330, 20), (540, y + 360, 20)]
            y += 560
        elif kind == "bumpers":                          # pinball: they throw a ball away harder than it arrived
            extra["bumpers"] += [(300, y + 60, 58), (780, y + 60, 58), (540, y + 260, 66), (250, y + 460, 54), (830, y + 460, 54)]
            y += 640
        elif kind == "boost":                            # a fast lane on one side, pegs on the other
            left = rng.random() < .5
            extra["boosts"].append((110, y, 390, y + 420) if left else (690, y, 970, y + 420))
            pegs += [((640 if left else 140) + k * 130 + (60 if row % 2 else 0), y + row * 150, 17) for row in range(3) for k in range(3)]
            y += 560
        elif kind == "gate":                             # the floor has one gap, and it slides
            extra["gates"].append((y + 150, rng.choice((-1, 1)) * rng.uniform(1.5, 2.0), rng.uniform(0, 6.283)))
            pegs += [(330, y + 380, 19), (540, y + 440, 19), (750, y + 380, 19)]
            y += 560
        elif kind == "warp":                             # one portal throws you ahead, its twin throws you back
            good = rng.random() < .5
            extra["warps"] += [(300 if good else 780, y + 170, 540, y + 640, 1), (780 if good else 300, y + 170, 540, y - 200, 0)]
            pegs += [(540, y + 100, 22), (120, y + 330, 18), (960, y + 330, 18), (540, y + 360, 22)]
            y += 720
        else:
            bars += [(D_LEFT, y, 400, y + 190), (D_RIGHT, y, 680, y + 190)]
            pegs += [(540, y + 330, 22), (380, y + 430, 18), (700, y + 430, 18)]
            y += 610
    return pegs, bars, spinners, y + 80, extra


def gate_bars(g, t):
    """The two halves of a sliding gate at time t, as (x0, x1)."""
    x = 540 + 330 * math.sin(g[2] + g[1] * t)
    return (D_LEFT, x - 95), (x + 95, D_RIGHT)


def spin_ends(s, t):
    x, y, half, a, w = s
    a += w * t
    return x - half * math.cos(a), y - half * math.sin(a), x + half * math.cos(a), y + half * math.sin(a)


def drop_simulate(seed):
    rng = random.Random(seed)
    pegs, bars, spinners, end, extra = drop_course(rng)
    pops, cool = [], {}                                  # when a bumper or portal fired, for drawing
    lanes = [220, 380, 540, 700, 860]
    rng.shuffle(lanes)
    pos = [[x + rng.uniform(-10, 10), 210.0] for x in lanes]
    vel = [[rng.uniform(-60, 60), 0.0] for _ in range(N)]
    frames, sounds, order, times, sub = [], [], [], [], 8
    dt, leader, changes, floor = 1 / (FPS * sub), None, 0, end + 330

    def hit(i, qx, qy, reach, sx=0.0, sy=0.0):
        """Bounce ball i off the point (qx, qy) of a surface moving at (sx, sy)."""
        p, v = pos[i], vel[i]
        dx, dy = p[0] - qx, p[1] - qy
        d = math.hypot(dx, dy)
        if not 0 < d < reach:
            return
        ux, uy = dx / d, dy / d
        p[0], p[1] = qx + ux * reach, qy + uy * reach
        into = (v[0] - sx) * ux + (v[1] - sy) * uy
        if into < 0:
            v[0] -= 1.52 * into * ux
            v[1] -= 1.52 * into * uy
            if into < -130:
                sounds.append((t, "hit", i + int(p[1] // 700)))

    for step in range(22 * FPS * sub):
        t = step * dt
        for i in range(N):
            p, v = pos[i], vel[i]
            behind = max(q[1] for q in pos) - p[1]
            v[1] += 1300 * dt * (1 + min(.7, behind / 1500))     # small catch-up pull keeps races close
            s = math.hypot(*v)
            if s > 1050:
                v[0], v[1] = v[0] * 1050 / s, v[1] * 1050 / s
            p[0] += v[0] * dt
            p[1] += v[1] * dt
            if p[0] < D_LEFT + D_BALL:
                p[0], v[0] = D_LEFT + D_BALL, abs(v[0]) * .6
            elif p[0] > D_RIGHT - D_BALL:
                p[0], v[0] = D_RIGHT - D_BALL, -abs(v[0]) * .6
            if p[1] > floor - D_BALL:
                p[1], v[1], v[0] = floor - D_BALL, -abs(v[1]) * .35, v[0] * .98
            for x, y, r in pegs:
                if abs(y - p[1]) < 70:
                    hit(i, x, y, r + D_BALL)
            for x0, y0, x1, y1, w, cx, cy in [(*b, 0, 0, 0) for b in bars] + [(*spin_ends(s, t), s[4], s[0], s[1]) for s in spinners]:
                if min(y0, y1) - 60 < p[1] < max(y0, y1) + 60:
                    ex, ey = x1 - x0, y1 - y0
                    k = min(1, max(0, ((p[0] - x0) * ex + (p[1] - y0) * ey) / (ex * ex + ey * ey)))
                    qx, qy = x0 + k * ex, y0 + k * ey
                    hit(i, qx, qy, D_BALL + 9, -w * (qy - cy), w * (qx - cx))
            for n, (x, y, r) in enumerate(extra["bumpers"]):
                if abs(y - p[1]) < 110 and twists.bounce(p, v, x, y, r + D_BALL):
                    d = math.hypot(p[0] - x, p[1] - y)
                    v[0], v[1] = (p[0] - x) / d * 820, (p[1] - y) / d * 820
                    sounds.append((t, "whack", n))
                    pops.append((t, "bumper", n))
            for x0, y0, x1, y1 in extra["boosts"]:
                if x0 < p[0] < x1 and y0 < p[1] < y1:
                    v[1] += 2600 * dt
                    if cool.get(("boost", i), -9) < t:
                        cool["boost", i] = t + 1
                        sounds.append((t, "warp", 1))
            for g in extra["gates"]:
                if abs(g[0] - p[1]) < 80:
                    for x0, x1 in gate_bars(g, t):
                        if x1 > x0:
                            twists.bar(p, v, x0, g[0], x1, g[0], D_BALL + 11, keep=.3)
            for n, (x, y, tx, ty, good) in enumerate(extra["warps"]):
                if math.hypot(p[0] - x, p[1] - y) < 52 and cool.get(i, -9) < t:
                    p[0], p[1], cool[i] = tx + rng.uniform(-40, 40), ty, t + 1.5
                    v[0], v[1] = rng.uniform(-120, 120), 200.0
                    sounds.append((t, "warp" if good else "out", good))
                    pops.append((t, "warp", n))
            if p[1] > end and i not in order:
                order.append(i)
                times.append(t)
                sounds.append((t, "up", 4 - len(order) + 1))
        for i in range(N):
            for j in range(i + 1, N):
                bump(pos, vel, i, j, 2 * D_BALL)
        if step % sub == 0:
            frames.append(snap(pos, tuple(order)))
            now = max(range(N), key=lambda i: pos[i][1])
            if not order and step % (sub * 6) == 0:
                changes += leader not in (None, now)
                leader = now
        if len(order) == N:
            if not 7 <= times[0] <= 14 or times[-1] - times[0] > 4.5 or times[-1] > 17:
                return None
            return slow_motion(dict(game="drop", seed=seed, course=(pegs, bars, spinners, end), extra=extra, pops=pops, frames=frames, sounds=sounds,
                                    order=order, winner=order[0], outro=2.8,
                                    score=changes * .8 - 3 * (times[1] - times[0]) - .5 * (times[-1] - times[0])), times[0])
    return None


def drop_camera(race):
    """Smoothly follow the leader, never scrolling back up."""
    cam, out = -330.0, []
    limit = race["course"][3] + 330 - 1400
    for frame in race["frames"]:
        want = min(max(p[1] for p in frame[0]) - D_VIEW, limit)
        cam = max(cam, cam + (want - cam) * .16)
        out.append(cam)
    return out


def drop_draw(race, f):
    idx, hold, ended = clock(race, f)
    c, frames = Canvas(race.get("bg", (14, 22, 44))), race["frames"]
    pegs, bars, spinners, end = race["course"]
    pos, order = frames[idx]
    cam, t = race["camera"][idx], race["time"][idx]
    extra, spin_t = race["extra"], t + (f / FPS - HOLD if hold else 0)
    popped = lambda kind, n: max((1 - (t - at) / .25 for at, k, m in race["pops"] if k == kind and m == n and 0 <= t - at < .25), default=0)   # noqa: E731
    seen = lambda y: 380 < y - cam < 2000                # noqa: E731
    for x in (D_LEFT - 8, D_RIGHT + 8):
        c.line(x, 400, x, 1920, 14, (58, 78, 132))
    y = end - cam
    if y < 1950:
        for k in range(24):
            for row in range(2):
                c.d.rectangle([(60 + k * 40) * 2, (y + row * 26) * 2, (100 + k * 40) * 2, (y + 26 + row * 26) * 2],
                              WHITE if (k + row) % 2 else INK)
        c.rect(52, y + 330, 1028, y + 1200, 10, (40, 56, 98))
    for x0, y0, x1, y1 in extra["boosts"]:
        if seen(y0) or seen(y1):
            c.rect(x0, y0 - cam, x1, y1 - cam, 24, mix(c.bg, (80, 255, 170), .16))
            for k in range(6):
                y = y0 + 20 + (k * 63.3 + spin_t * 260) % 380
                shade = mix(c.bg, (80, 255, 170), .85)
                c.line(x0 + 70, y - cam, (x0 + x1) / 2, y + 34 - cam, 13, shade)
                c.line((x0 + x1) / 2, y + 34 - cam, x1 - 70, y - cam, 13, shade)
    for n, (x, y, tx, ty, good) in enumerate(extra["warps"]):
        if seen(y):
            col, r = (twists.BLUE if good else twists.HOT), 50 + 26 * popped("warp", n)
            c.halo(x, y - cam, r * 1.4, col, .6)
            c.circle(x, y - cam, r, mix(c.bg, col, .35), col, 7)
            for side in (-1, 1):                         # the arrow says which way it throws
                tip = 20 if good else -20
                c.line(x + side * 20, y - cam - tip * .5, x, y - cam + tip, 9, WHITE)
    for n, (x, y, r) in enumerate(extra["bumpers"]):
        if seen(y):
            k = popped("bumper", n)
            c.halo(x, y - cam, r * (1.2 + .5 * k), (255, 90, 190), .35 + .6 * k)
            c.circle(x, y - cam, r + 12 * k, mix((255, 90, 190), WHITE, k), WHITE, 7)
            c.circle(x, y - cam, r * .45, WHITE)
    for g in extra["gates"]:
        if seen(g[0]):
            for x0, x1 in gate_bars(g, spin_t):
                if x1 > x0:
                    c.line(x0, g[0] - cam, x1, g[0] - cam, 22, (255, 206, 84))
    for x, py, r in pegs:
        if seen(py):
            c.circle(x, py - cam, r, (120, 150, 230))
    for x0, y0, x1, y1 in bars:
        if seen(y0) or seen(y1):
            c.line(x0, y0 - cam, x1, y1 - cam, 18, (98, 124, 204))
    for s in spinners:
        if seen(s[1]):
            x0, y0, x1, y1 = spin_ends(s, spin_t)
            c.line(x0, y0 - cam, x1, y1 - cam, 18, (255, 150, 70))
            c.circle(s[0], s[1] - cam, 14, WHITE)
    for i in range(N):
        if not hold and ended < 0:
            c.trail([(q[0][i][0], q[0][i][1] - cam) for q in frames[max(0, idx - 9):idx]], D_BALL, COLOURS[i])
    for i in range(N):
        x, y, vx, vy = movement(frames, idx, i)
        y -= hop(f, i) if hold else 0
        c.ball(x, y - cam, D_BALL, COLOURS[i], vx, vy, blink=hold and 14 < f < 19)
    # Header and scoreboard sit on solid panels so the course can run full height behind them.
    c.d.rectangle([0, 0, W * 2, 440 * 2], c.bg)
    c.g.rectangle([0, 0, W, 116], (0, 0, 0))
    before, after, final = race["before"], race["after"], race["final"]
    if ended < 0:
        head = "SUNDAY FINAL" if final else "PICK ONE"
        c.title(head, "Double points. Who takes the league?" if final else f"League round {race['round']}: who drops first?")
    elif final:
        champ = race["champion"]
        c.title(f"{NAMES[champ]} IS CHAMPION", "Did you back the right one?", COLOURS[champ])
    else:
        c.title(f"{NAMES[race['winner']]} WINS", "Who is taking the league?", COLOURS[race["winner"]])
    if ended >= 0:
        c.rect(110, 500, 970, 1340, 40, mix(c.bg, (120, 150, 255), .12), (72, 94, 158), 4)
        c.g.rectangle([0, 0, W, H // 4], (0, 0, 0))
        c.text(W / 2, 570, "FINAL TABLE" if final else "LEAGUE TABLE", 52, MUTED)
        for row, i in enumerate(race["table"]):
            y = 690 + row * 135
            if row == 0:
                c.rect(140, y - 60, 940, y + 60, 26, (44, 58, 104))
            c.ball(215, y, 40, COLOURS[i])
            c.text(290, y, NAMES[i], 52, COLOURS[i], "lm")
            c.text(715, y, f"+{after[i] - before[i]}", 40, MUTED, "rm")
            c.text(900, y, str(after[i]), 60, WHITE, "rm")
    c.rect(66, 1408, 1014, 1568, 30, mix(c.bg, (120, 150, 255), .05))
    live = [*order, *sorted((i for i in range(N) if i not in order), key=lambda i: -pos[i][1])]
    place = {i: k for k, i in enumerate(live)}
    if hold:
        tags = [f"{before[i]} pts" if any(before) else "0 pts" for i in range(N)]
    else:
        tags = [("1st", "2nd", "3rd", "4th", "5th")[place[i]] for i in range(N)]
    c.chips([] if hold else [live[0]], tags)
    return c.finish()


GAMES = {"ring": (ring_simulate, ring_draw), "flags": (flags_simulate, flags_draw),
         "tiles": (tiles_simulate, tiles_draw), "drop": (drop_simulate, drop_draw)}


def draw(race, f):
    return GAMES[race["game"]][1](race, f)
