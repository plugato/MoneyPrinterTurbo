"""Cenas 3D do explicativo "Japão comprou vidro quebrado da URSS".

Uso: blender -b --factory-startup -P vidro_japao.py -- <cena> <segundos> <saida> [preview] [still=<t>]
"""

import math
import os
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lib3d as L  # noqa: E402

GLASS_COLORS = [(0.55, 0.85, 0.6), (0.85, 0.95, 0.92), (0.55, 0.35, 0.15), (0.4, 0.65, 0.95)]


def face(obj, cam):
    c = obj.constraints.new("TRACK_TO")
    c.target = cam
    c.track_axis = "TRACK_Z"
    c.up_axis = "UP_Y"


def pop_in(obj, t, s=1.0, dur=0.35):
    L.key(obj, max(0, t - 0.01), scale=(0.001, 0.001, 0.001))
    L.key(obj, t + dur * 0.7, scale=(s * 1.12,) * 3)
    L.key(obj, t + dur, scale=(s,) * 3)


def fall(obj, t0, t1, p0, v0=(0, 0, 0), g=-9.0, spin=(0, 0, 0), rot0=(0, 0, 0), stop_z=None):
    """Queda balística por keyframes lineares (sem simulação)."""
    t = t0
    while t <= t1 + 1e-6:
        dt = t - t0
        z = p0[2] + v0[2] * dt + 0.5 * g * dt * dt
        if stop_z is not None:
            z = max(stop_z, z)
        loc = (p0[0] + v0[0] * dt, p0[1] + v0[1] * dt, z)
        rot = tuple(r + w * dt for r, w in zip(rot0, spin))
        L.key(obj, t, loc=loc, rot=rot)
        t += 2 / L.FPS
    L.linear(obj)


def glass_mats():
    return [L.mat_glass(f"vidro{i}", c, rough=0.04) for i, c in enumerate(GLASS_COLORS)]


def text_mat(color, strength=0.0):
    return L.mat_basic("txt", color, 0.35, emission=color if strength else None, strength=strength)


# --------------------------------------------------------------- 1 cacos
def cena_cacos(dur):
    L.reset(dur, PREVIEW, bg=(0.01, 0.015, 0.03))
    cam, tgt = L.camera((0, -12, 0.5), (0, 0, 0), lens=50, dof=2.8)
    L.key(cam, 0, loc=(0, -12, 0.8))
    L.key(cam, dur, loc=(0, -8.5, 0.2))
    L.light("AREA", (4, -4, 6), 1500, (0.8, 0.9, 1.0), size=4, target=tgt)
    L.light("AREA", (-5, 3, 2), 1200, (0.3, 0.6, 1.0), size=3, target=tgt)
    L.light("AREA", (0, 6, -3), 900, (1.0, 0.55, 0.25), size=4, target=tgt)
    mats = glass_mats()
    rnd = random.Random(3)
    for i in range(70):
        o = L.shard(f"caco{i}", mats[i % 2 if i % 7 else 2], radius=rnd.uniform(0.25, 0.7), seed=i)
        x, y = rnd.uniform(-2.6, 2.6), rnd.uniform(-2.5, 6)
        z0 = rnd.uniform(3, 12)
        fall(o, 0, dur, (x, y, z0), v0=(0, 0, -rnd.uniform(0.8, 1.6)), g=-0.25,
             spin=(rnd.uniform(-1, 1), rnd.uniform(-1.5, 1.5), rnd.uniform(-1, 1)),
             rot0=(rnd.uniform(0, 6), rnd.uniform(0, 6), rnd.uniform(0, 6)))
    floor = L.box("chao", (40, 40, 0.1), (0, 0, -3.2), L.mat_basic("chao", (0.02, 0.02, 0.03), 0.15), 0)
    _ = floor
    t = L.text3d("VIDRO\nQUEBRADO", 0.95, (0, 1.5, -0.3), mat=text_mat((1, 0.85, 0.2), 3.0), extrude=0.12)
    face(t, cam)
    pop_in(t, 0.6)


# --------------------------------------------------------------- 2 navio
def cena_navio(dur):
    L.reset(dur, PREVIEW, bg=(0.45, 0.62, 0.85), bg_strength=0.9)
    cam, tgt = L.camera((0, -16, 13), (0, 3, 0), lens=30)
    L.key(cam, 0, loc=(-2, -17, 14))
    L.key(cam, dur, loc=(2, -13, 10))
    L.key(tgt, 0, loc=(0, 5, 0))
    L.key(tgt, dur, loc=(0, 0, 0))
    L.light("SUN", (0, 0, 10), 4.0, (1, 0.95, 0.85), rot=(math.radians(50), 0, math.radians(30)))
    L.ocean(size=80, scale=0.6, mat=L.mat_water("agua"), seconds=dur, choppy=0.8)
    L.island("urss", (0, 17, -0.2), radius=8, height=1.4, color=(0.75, 0.8, 0.82))
    L.island("japao", (2, -6, -0.3), radius=4.5, height=1.1, color=(0.3, 0.55, 0.25))
    red = text_mat((0.95, 0.1, 0.08), 1.0)
    white = text_mat((1, 1, 1), 1.0)
    tu = L.text3d("URSS", 2.2, (0, 16, 3.2), mat=red, extrude=0.25)
    tj = L.text3d("JAPÃO", 1.6, (2, -5.5, 2.4), mat=white, extrude=0.2)
    for t, at in ((tu, 0.4), (tj, dur * 0.45)):
        face(t, cam)
        pop_in(t, at)
    wood = L.mat_wood("cedro")
    ship = L.ship((0, 12, 0.0), wood)
    ship.scale = (0.9, 0.9, 0.9)
    L.key(ship, 0, loc=(0, 12, 0.05), rot=(0, 0, 0))
    L.key(ship, dur, loc=(1.2, -1.5, 0.05), rot=(0, 0, math.radians(-6)))
    L.linear(ship)
    # balanço leve do navio
    for k in range(int(dur * 2) + 1):
        t = k / 2
        ship.rotation_euler[1] = math.radians(3 * math.sin(t * 2.2))
        ship.keyframe_insert("rotation_euler", index=1, frame=L.frame(t))
    # rastro tracejado da rota
    line = L.mat_basic("rota", (1, 1, 1), 0.4, emission=(1, 1, 1), strength=1.5)
    for k in range(14):
        y = 11 - k * 1.0
        d = L.box(f"rota{k}", (0.12, 0.45, 0.04), (0.09 * (11 - y), y, 0.6), line, 0.02)
        pop_in(d, 0.3 + k * (dur * 0.8 / 14), dur=0.2)


# --------------------------------------------------------------- 3 caixa
def build_crate(wood, center=(0, 0, 0.5)):
    planks = L.crate_planks(center, (1.6, 1.1, 1.0), wood)
    lid = L.box("tampa", (1.7, 1.2, 0.08), (center[0], center[1], center[2] + 0.54), wood, 0.02)
    base = L.box("fundo", (1.6, 1.1, 0.06), (center[0], center[1], center[2] - 0.5), wood, 0.02)
    return planks, lid, base


def cena_caixa(dur):
    L.reset(dur, PREVIEW, bg=(0.03, 0.025, 0.02))
    cam, tgt = L.camera((2.5, -5.5, 3.2), (0, 0, 0.6), lens=45, dof=4)
    L.key(cam, 0, loc=(3.2, -6.5, 3.6))
    L.key(cam, dur, loc=(1.2, -3.8, 3.0))
    L.light("AREA", (3, -3, 5), 900, (1, 0.9, 0.8), size=3, target=tgt)
    L.light("AREA", (-3, 2, 3), 500, (0.5, 0.7, 1.0), size=2, target=tgt)
    L.box("chao", (30, 30, 0.1), (0, 0, -0.05), L.mat_basic("chao", (0.08, 0.06, 0.05), 0.7), 0)
    wood = L.mat_wood("cedro")
    _, lid, _ = build_crate(wood)
    L.key(lid, 0, loc=lid.location[:], rot=(0, 0, 0))
    L.key(lid, 1.0, loc=lid.location[:], rot=(0, 0, 0))
    L.key(lid, 1.7, loc=(-1.6, 1.0, 0.35), rot=(0, math.radians(-75), math.radians(20)))
    glow = L.light("POINT", (0, 0, 0.7), 0, (0.7, 1.0, 0.85), size=0.3)
    glow.data.energy = 0
    glow.data.keyframe_insert("energy", frame=L.frame(1.0))
    glow.data.energy = 120
    glow.data.keyframe_insert("energy", frame=L.frame(1.8))
    mats = glass_mats()
    rnd = random.Random(7)
    for i in range(45):
        o = L.shard(f"caco{i}", mats[i % 3], radius=rnd.uniform(0.12, 0.26), seed=100 + i)
        o.location = (rnd.uniform(-0.65, 0.65), rnd.uniform(-0.4, 0.4), rnd.uniform(0.35, 0.95))
        o.rotation_euler = (rnd.uniform(0, 6), rnd.uniform(0, 6), rnd.uniform(0, 6))
    t = L.text3d("CEDRO\nSIBERIANO", 0.32, (0, 0.4, 1.75), mat=text_mat((1, 0.78, 0.35), 2.0), extrude=0.06)
    face(t, cam)
    pop_in(t, min(2.2, dur - 0.8))


# -------------------------------------------------------------- 4 móveis
def cena_moveis(dur):
    L.reset(dur, PREVIEW, bg=(0.06, 0.04, 0.03))
    cam, tgt = L.camera((4, -6, 3.5), (0, 0, 0.8), lens=40)
    L.key(cam, 0, loc=(4.5, -6.5, 3.8))
    L.key(cam, dur, loc=(-3.5, -6.0, 3.2))
    L.light("AREA", (3, -3, 6), 1200, (1, 0.88, 0.7), size=4, target=tgt)
    L.light("AREA", (-4, 1, 3), 500, (0.6, 0.75, 1), size=3, target=tgt)
    L.box("chao", (30, 30, 0.1), (0, 0, -0.05), L.mat_basic("chao", (0.18, 0.12, 0.08), 0.5), 0)
    L.box("parede", (30, 0.1, 12), (0, 4, 5), L.mat_basic("parede", (0.32, 0.22, 0.16), 0.8), 0)
    wood = L.mat_wood("cedro", light=(0.7, 0.42, 0.22))
    planks, lid, base = build_crate(wood)
    pieces = planks + [lid, base]
    # destino: mesa (tampo com 6 tábuas, 4 pernas, 2 travessas, 2 prateleira)
    targets = []
    for k in range(6):
        targets.append(((0, -0.55 + k * 0.22, 1.25), (0, 0, 0), (2.4, 0.2, 0.07)))
    for sx in (-1, 1):
        for sy in (-1, 1):
            targets.append(((sx * 1.05, sy * 0.5, 0.62), (0, 0, 0), (0.12, 0.12, 1.2)))
    targets.append(((0, -0.5, 1.1), (0, 0, 0), (2.0, 0.07, 0.18)))
    targets.append(((0, 0.5, 1.1), (0, 0, 0), (2.0, 0.07, 0.18)))
    targets.append(((0, 0, 0.35), (0, 0, 0), (2.0, 1.0, 0.05)))
    targets.append(((0, 0, 0.35), (0, 0, 0), (0.01, 0.01, 0.01)))
    rnd = random.Random(5)
    t_split, t_build = 0.6, min(4.2, dur * 0.55)
    for i, p in enumerate(pieces):
        loc0, rot0, sc0 = tuple(p.location), tuple(p.rotation_euler), tuple(p.scale)
        L.key(p, 0, loc=loc0, rot=rot0, scale=sc0)
        L.key(p, t_split, loc=loc0, rot=rot0, scale=sc0)
        mid = (loc0[0] * 2.2 + rnd.uniform(-0.6, 0.6), loc0[1] * 2.2 + rnd.uniform(-0.6, 0.6), 1.8 + rnd.uniform(0, 1.2))
        L.key(p, (t_split + t_build) / 2, loc=mid,
              rot=(rnd.uniform(-1.5, 1.5), rnd.uniform(-1.5, 1.5), rnd.uniform(-1.5, 1.5)))
        loc1, rot1, sc1 = targets[i % len(targets)]
        L.key(p, t_build + i * 0.04, loc=loc1, rot=rot1, scale=sc1)
    gold = text_mat((1, 0.8, 0.15), 2.5)
    t = L.text3d("O LUCRO\nERA A CAIXA", 0.42, (0, 0.2, 2.3), mat=gold, extrude=0.07)
    face(t, cam)
    pop_in(t, min(t_build + 0.6, dur - 0.8))


# ----------------------------------------------------------------- 5 mar
def cena_mar(dur):
    L.reset(dur, PREVIEW, bg=(0.5, 0.65, 0.85), bg_strength=0.8)
    cam, tgt = L.camera((3.5, -6.5, 3), (-0.4, 0, 2.0), lens=28)
    L.key(cam, 0, loc=(3.8, -7.0, 3.3))
    L.key(cam, dur, loc=(2.8, -5.5, 2.4))
    L.light("SUN", (0, 0, 10), 4.5, (1, 0.9, 0.75), rot=(math.radians(55), 0, math.radians(-40)))
    L.ocean(size=60, scale=0.5, mat=L.mat_water("agua", (0.02, 0.22, 0.32)), seconds=dur, choppy=0.7)
    wood = L.mat_wood("cedro")
    crate = L.box("caixa", (1.6, 1.1, 1.0), (0, 0, 0), wood, 0.03)
    root = L.bpy.data.objects.new("pivo", None)
    L.bpy.context.collection.objects.link(root)
    crate.parent = root
    crate.location = (-0.8, 0, 0.5)
    L.key(root, 0, loc=(-1.5, 0, 3.2), rot=(0, 0, 0))
    L.key(root, 0.8, loc=(-1.5, 0, 3.2), rot=(0, math.radians(-40), 0))
    mats = glass_mats()
    rnd = random.Random(11)
    for i in range(90):
        o = L.shard(f"caco{i}", mats[i % 4], radius=rnd.uniform(0.1, 0.22), seed=300 + i)
        t0 = 0.7 + rnd.uniform(0, dur * 0.55)
        p0 = (-0.9 + rnd.uniform(-0.2, 0.2), rnd.uniform(-0.45, 0.45), 3.4)
        L.key(o, 0, loc=(p0[0] - 0.6, p0[1], 3.3), scale=(0.001,) * 3)
        L.key(o, t0, loc=p0, scale=(0.001,) * 3)
        L.key(o, t0 + 0.05, scale=(1, 1, 1))
        fall(o, t0, min(dur, t0 + 1.6), p0, v0=(rnd.uniform(0.8, 1.6), rnd.uniform(-0.4, 0.4), 0.5),
             g=-9.0, spin=(rnd.uniform(-6, 6), rnd.uniform(-6, 6), 0), stop_z=-1.0)
    t = L.text3d("DIRETO\nPRO MAR", 0.45, (0.2, 1.0, 4.4), mat=text_mat((1, 1, 1), 1.5), extrude=0.08)
    face(t, cam)
    pop_in(t, 1.2)


# --------------------------------------------------------------- 6 lenda
def cena_lenda(dur):
    L.reset(dur, PREVIEW, bg=(0.05, 0.01, 0.01))
    cam, tgt = L.camera((0, -10, 0.5), (0, 0, 0.3), lens=50)
    L.key(cam, 0, loc=(0, -11, 0.6))
    L.key(cam, dur, loc=(0, -9, 0.3))
    L.light("AREA", (3, -5, 5), 1500, (1, 0.95, 0.9), size=4, target=tgt)
    L.light("AREA", (-4, 2, 1), 800, (1, 0.3, 0.2), size=3, target=tgt)
    q = L.text3d("?", 4.0, (0, 1, 1.0), rot=(math.radians(90), 0, 0),
                 mat=L.mat_basic("q", (0.95, 0.95, 0.95), 0.2, metal=0.6), extrude=0.35, bevel=0.05)
    L.key(q, 0, rot=(math.radians(90), 0, 0))
    L.key(q, dur, rot=(math.radians(90), 0, math.radians(400)))
    L.linear(q)
    pop_in(q, 0.1, dur=0.5)
    # documentos (registros) vazios caindo
    paper = L.mat_basic("papel", (0.92, 0.9, 0.82), 0.8)
    rnd = random.Random(2)
    for i in range(14):
        p = L.box(f"doc{i}", (0.8, 0.02, 1.1), (0, 0, 0), paper, 0.01)
        fall(p, 0, dur, (rnd.uniform(-3, 3), rnd.uniform(1, 4), rnd.uniform(4, 9)), v0=(0, 0, -1.2), g=-0.3,
             spin=(rnd.uniform(-1, 1), rnd.uniform(-1, 1), rnd.uniform(-1, 1)),
             rot0=(rnd.uniform(0, 6), 0, rnd.uniform(0, 6)))
    stamp_t = min(dur * 0.62, dur - 1.2)
    red = text_mat((0.95, 0.08, 0.05), 2.5)
    s = L.text3d("LENDA", 0.95, (0, -1.5, -1.3), rot=(math.radians(90), math.radians(-12), 0), mat=red, extrude=0.18)
    L.key(s, 0, scale=(0.001,) * 3)
    L.key(s, stamp_t - 0.01, scale=(0.001,) * 3)
    L.key(s, stamp_t, scale=(3.5,) * 3)
    L.key(s, stamp_t + 0.18, scale=(0.92,) * 3)
    L.key(s, stamp_t + 0.3, scale=(1.0,) * 3)
    frame_ = L.box("moldura", (3.3, 0.05, 1.25), (0, -1.45, -1.3), red, 0.02, rot=(0, math.radians(-12), 0))
    L.key(frame_, 0, scale=(0.001,) * 3)
    L.key(frame_, stamp_t - 0.01, scale=(0.001,) * 3)
    L.key(frame_, stamp_t, scale=(11.5, 0.17, 4.4))
    L.key(frame_, stamp_t + 0.3, scale=(3.3, 0.05, 1.25))
    hole = L.box("miolo", (3.05, 0.08, 1.0), (0, -1.47, -1.3), L.mat_basic("fundo", (0.05, 0.01, 0.01), 0.5), 0.02,
                 rot=(0, math.radians(-12), 0))
    L.key(hole, 0, scale=(0.001,) * 3)
    L.key(hole, stamp_t - 0.01, scale=(0.001,) * 3)
    L.key(hole, stamp_t, scale=(10.7, 0.28, 3.5))
    L.key(hole, stamp_t + 0.3, scale=(3.05, 0.08, 1.0))


# --------------------------------------------------------------- 7 praia
def cena_praia(dur):
    L.reset(dur, PREVIEW, bg=(0.95, 0.6, 0.4), bg_strength=0.7)
    cam, tgt = L.camera((0, -4.5, 1.2), (0, 2, 0.1), lens=32, dof=3.5)
    L.key(cam, 0, loc=(-0.8, -4.5, 1.1))
    L.key(cam, dur, loc=(0.8, -2.6, 0.7))
    L.light("SUN", (0, 0, 10), 3.5, (1, 0.72, 0.45), rot=(math.radians(75), 0, math.radians(170)))
    L.light("AREA", (2, -3, 3), 300, (0.8, 0.85, 1.0), size=4, target=tgt)
    sand = L.box("areia", (30, 14, 0.4), (0, 1, -0.2), L.mat_sand("areia"), 0)
    _ = sand
    sea = L.ocean(size=60, scale=0.35, mat=L.mat_water("agua", (0.03, 0.25, 0.32)), seconds=dur, choppy=0.5)
    sea.location = (0, 38, -0.15)
    # vidro do mar: fosco e arredondado
    frosted = [L.mat_glass(f"fosco{i}", c, rough=0.45) for i, c in enumerate(GLASS_COLORS)]
    rnd = random.Random(21)
    for i in range(340):
        p = L.pebble(f"seixo{i}", frosted[i % 4], size=rnd.uniform(0.08, 0.2), seed=i)
        p.location = (rnd.uniform(-3, 3), rnd.uniform(-2.2, 4.5), 0.03)
        p.rotation_euler = (0, 0, rnd.uniform(0, 6.3))
    t = L.text3d("PRAIA\nDE VIDRO", 0.55, (0, 4, 1.6), mat=text_mat((1, 1, 1), 1.2), extrude=0.08)
    face(t, cam)
    pop_in(t, 0.5)
    gone = max(1.2, dur - 3.6)
    L.key(t, gone, scale=(1, 1, 1))
    L.key(t, gone + 0.3, scale=(0.001,) * 3)
    q = L.text3d("VOCÊ\nACREDITAVA?", 0.42, (0, 1.5, 1.05), mat=text_mat((1, 0.85, 0.2), 3.0), extrude=0.07)
    face(q, cam)
    pop_in(q, max(0.5, dur - 3.2))


CENAS = {
    "cacos": cena_cacos, "navio": cena_navio, "caixa": cena_caixa, "moveis": cena_moveis,
    "mar": cena_mar, "lenda": cena_lenda, "praia": cena_praia,
}

if __name__ == "__main__":
    argv = sys.argv[sys.argv.index("--") + 1:]
    nome, segundos, saida = argv[0], float(argv[1]), argv[2]
    PREVIEW = "preview" in argv
    still = next((float(a.split("=")[1]) for a in argv if a.startswith("still=")), None)
    CENAS[nome](segundos)
    L.render(saida, still)
