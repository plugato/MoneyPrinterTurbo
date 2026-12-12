"""Catálogo de tomadas 3D (Cycles + física + assets CC0) para vídeos explicativos.

Cada tomada recebe a duração e parâmetros simples (textos, cores) e o LLM só
escolhe qual usar em cada fala. Uso:

  blender -b --factory-startup -P tomadas.py -- <plano.json> <id_tomada> <saida> [preview] [still=<t>]

O plano é o JSON do roteirista: {"tomadas": [{"id", "tipo", "dur", ...params}]}.
Grava <saida>/sfx.json com os efeitos sonoros (tempo, nome) para a montagem.
"""

import json
import math
import os
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bpy  # noqa: E402
import lib3d as L  # noqa: E402

PREVIEW = False
SEA_GLASS = [(0.45, 0.8, 0.55), (0.88, 0.95, 0.93), (0.5, 0.3, 0.12), (0.35, 0.6, 0.9), (0.2, 0.55, 0.45)]


# ------------------------------------------------------------- comuns
def base(dur, samples=64):
    L.reset(dur, PREVIEW)
    L.setup_cycles(samples, PREVIEW)
    sc = bpy.context.scene
    sc.render.use_motion_blur = not PREVIEW
    sc.render.motion_blur_shutter = 0.5
    return sc


def shake(obj, strength=0.03, scale=12.0):
    """Tremor de câmera na mão: ruído na posição do alvo."""
    if not obj.animation_data or not obj.animation_data.action:
        obj.keyframe_insert("location", frame=1)
    for fc in L._fcurves(obj.animation_data.action):
        if fc.data_path == "location":
            m = fc.modifiers.new("NOISE")
            m.strength = strength
            m.scale = scale
            m.phase = random.uniform(0, 100)


def title(texto, size, loc, cam, mat, extrude=0.08, at=0.3, dur=0.45, sound=True, out=None):
    if not texto:
        return None
    texto = wrap(texto.upper())
    t = L.text3d(texto, size, loc, mat=mat, extrude=extrude, bevel=extrude * 0.25)
    c = t.constraints.new("TRACK_TO")
    c.target = cam
    c.track_axis = "TRACK_Z"
    c.up_axis = "UP_Y"
    L.key(t, max(0, at - 0.01), scale=(0.001,) * 3)
    L.key(t, at + dur * 0.7, scale=(1.1,) * 3)
    L.key(t, at + dur, scale=(1, 1, 1))
    if out:
        L.key(t, out, scale=(1, 1, 1))
        L.key(t, out + 0.25, scale=(0.001,) * 3)
    if sound:
        L.sfx(at, "whoosh")
    return t


def wrap(t: str, width: int = 11) -> str:
    if "\n" in t or len(t) <= width or " " not in t:
        return t
    words = t.split()
    best = min(range(1, len(words)), key=lambda i: abs(len(" ".join(words[:i])) - len(" ".join(words[i:]))))
    return " ".join(words[:best]) + "\n" + " ".join(words[best:])


def hide_lights():
    for o in bpy.data.objects:
        if o.type == "LIGHT":
            o.visible_camera = False
            o.visible_glossy = False


def glass(name, color, rough=0.0):
    m = L.mat_glass(name, color, rough=rough, ior=1.5)
    return m


def floor(mat, size=60, z=0.0):
    f = L.box("chao", (size, size, 0.2), (0, 0, z - 0.1), mat, 0)
    return f


# =========================================================== tomadas
def estilhaco(dur, p):
    """Vidraça estilhaça em câmera lenta e revela o título atrás."""
    base(dur, 96)
    L.world_hdri("studio_small_09", 0.6, bg_strength=0.0)
    cam, tgt = L.camera((0, -7.5, 1.5), (0, 0, 1.6), lens=45, dof=3.2)
    L.key(cam, 0, loc=(0.3, -7.8, 1.6))
    L.key(cam, dur, loc=(-0.2, -5.6, 1.3))
    shake(tgt, 0.02)
    L.light("AREA", (3, -2, 5), 600, (1, 0.9, 0.8), size=3, target=tgt)
    L.light("AREA", (-3, 3, 3), 900, (0.3, 0.55, 1.0), size=3, target=tgt)
    L.light("AREA", (0, 4, 1.5), 700, (1, 0.5, 0.2), size=4, target=tgt)
    floor(L.mat_basic("chao", (0.015, 0.015, 0.02), 0.12))
    title(p.get("texto", ""), 0.62, (0, 2.0, 1.7), cam, L.text_mat_gold(), extrude=0.14, at=0.05, sound=False)
    n = int(frame(dur))
    L.rigid_world(n, time_scale=0.28)
    impact_t = 0.55
    pieces = L.fracture_pane(2.6, 3.4, 0.03, 70, glass("vidraca", (0.85, 0.95, 0.92)),
                             center=(0, 0, 1.75), impact=(0.15, 0.25), seed=int(p.get("seed", 4)))
    floor_rb = bpy.data.objects["chao"]
    L.rigid(floor_rb, "PASSIVE", "BOX")
    for pc in pieces:
        L.rigid(pc, "ACTIVE", "CONVEX_HULL", mass=0.2, bounce=0.25, friction=0.4)
        L.release_at(pc, impact_t)
    bpy.ops.mesh.primitive_uv_sphere_add(radius=0.45, location=(0.15, -3, 2.0))
    ball = bpy.context.active_object
    ball.hide_render = True
    L.rigid(ball, "ACTIVE", "SPHERE", mass=40)
    ball.rigid_body.kinematic = True
    L.key(ball, 0, loc=(0.15, -3.0, 2.0))
    L.key(ball, impact_t, loc=(0.15, -0.3, 2.0))
    L.key(ball, impact_t + 0.6, loc=(0.15, 2.6, 2.0))
    L.linear(ball)
    L.bake_physics()
    L.sfx(impact_t, "vidro")
    L.sfx(impact_t, "impacto")


def chuva(dur, p):
    """Objetos caem e se empilham (cacos, seixos de vidro ou caixas de madeira)."""
    base(dur, 64)
    obj = p.get("objeto", "cacos")
    L.world_hdri("brown_photostudio_02", 0.8, bg_strength=0.15)
    cam, tgt = L.camera((0, -7, 2.2), (0, 0, 0.6), lens=38, dof=4.0)
    L.key(cam, 0, loc=(1.2, -7.5, 2.6))
    L.key(cam, dur, loc=(-0.8, -6.0, 1.6))
    shake(tgt, 0.02)
    L.light("AREA", (2, -3, 6), 800, (1, 0.92, 0.82), size=4, target=tgt)
    L.light("AREA", (-4, 2, 2), 500, (0.4, 0.6, 1.0), size=3, target=tgt)
    fl = floor(L.mat_pbr("concreto", "concrete_floor_02", 1.5, tint=(0.45, 0.45, 0.5)))
    L.rigid_world(int(frame(dur)), time_scale=0.9)
    L.rigid(fl, "PASSIVE", "BOX")
    rnd = random.Random(int(p.get("seed", 9)))
    mats = [glass(f"v{i}", c, 0.02) for i, c in enumerate(SEA_GLASS)]
    count = {"caixas": 14, "seixos": 160}.get(obj, 120)
    src = None
    if obj == "caixas":
        src, _ = L.import_model("wooden_crate_02", 0.9)
        src.location = (0, 0, -50)
    for i in range(count):
        z = 4 + i * (10.0 / count) + rnd.uniform(0, 1)
        loc = (rnd.gauss(0, 0.9), rnd.gauss(0, 0.6), z)
        if obj == "caixas":
            bpy.ops.mesh.primitive_cube_add(size=0.9, location=loc)
            proxy = bpy.context.active_object
            proxy.hide_render = True
            inst = bpy.data.objects.new(f"cx{i}", None)
            bpy.context.collection.objects.link(inst)
            inst.instance_type = "COLLECTION"
            if "caixa_col" not in bpy.data.collections:
                col = bpy.data.collections.new("caixa_col")
                for o in [src] + list(src.children_recursive):
                    col.objects.link(o)
                src.location = (0, 0, -0.45)
            inst.instance_collection = bpy.data.collections["caixa_col"]
            inst.parent = proxy
            L.rigid(proxy, "ACTIVE", "BOX", mass=8, bounce=0.1)
            proxy.rotation_euler = (rnd.uniform(-0.3, 0.3), rnd.uniform(-0.3, 0.3), rnd.uniform(0, 3))
        elif obj == "seixos":
            o = L.pebble(f"s{i}", mats[i % len(mats)], size=rnd.uniform(0.07, 0.16), seed=i)
            o.location = loc
            L.rigid(o, "ACTIVE", "CONVEX_HULL", mass=0.1, bounce=0.2)
        else:
            o = L.shard(f"c{i}", mats[i % len(mats)], radius=rnd.uniform(0.12, 0.32), seed=i)
            o.location = loc
            o.rotation_euler = (rnd.uniform(0, 6), rnd.uniform(0, 6), rnd.uniform(0, 6))
            L.rigid(o, "ACTIVE", "CONVEX_HULL", mass=0.1, bounce=0.3, friction=0.5)
    L.bake_physics()
    title(p.get("texto", ""), 0.5, (0, 1.5, 2.9), cam, L.text_mat_gold(), at=0.8)
    for k in range(4):
        L.sfx(0.5 + k * dur / 5, "vidro" if obj != "caixas" else "impacto")


def rota(dur, p):
    """Graneleiro real vindo na direção da câmera (3/4 pela proa) ao pôr do sol."""
    base(dur, 48)
    sol = p.get("sol", 200)
    L.world_hdri("belfast_sunset_puresky", 1.0, rot_z=math.radians(sol))
    L.light("SUN", (0, 0, 10), 2.5, (1, 0.7, 0.45), rot=(math.radians(80), 0, math.radians(sol - 90)))
    L.sea(400, dur, scale=1.1, choppy=1.1, res=24)
    ship = L.real_ship(length=38)
    head = math.radians(200)  # proa apontando para -Y, levemente para +X
    vx, vy = -math.sin(head) * 2.2, math.cos(head) * 2.2  # 2,2 m/s na escala da cena
    L.key(ship, 0, loc=(-4, 18, 0), rot=(0, 0, head))
    L.key(ship, dur, loc=(-4 + vx * dur, 18 + vy * dur, 0), rot=(0, 0, head))
    L.linear(ship)
    for k in range(int(dur * 2) + 1):  # arfagem e balanço lentos
        t = k / 2
        ship.rotation_euler[0] = math.radians(0.7 * math.sin(t * 1.1))
        ship.rotation_euler[1] = math.radians(1.1 * math.sin(t * 0.8 + 1))
        ship.keyframe_insert("rotation_euler", frame=L.frame(t))
    cam, tgt = L.camera((22, -30, 4.5), (0, 6, 4), lens=32)
    L.key(cam, 0, loc=(24, -32, 5.0))
    L.key(cam, dur, loc=(19, -27, 3.6))
    L.key(tgt, 0, loc=(-3, 14, 5))
    L.key(tgt, dur, loc=(-2, 8, 4))
    shake(tgt, 0.08, 24)
    gold = L.text_mat_gold()
    title(p.get("origem", ""), 2.6, (6, -4, 15), cam, gold, at=0.2, extrude=0.22, out=dur * 0.42)
    title(p.get("destino", ""), 2.6, (6, -4, 15), cam, gold, at=dur * 0.45, extrude=0.22)
    L.sfx(0.0, "mar")


def caixa_cai(dur, p):
    """Caixa de madeira (modelo real) despenca no chão com poeira de impacto e título."""
    base(dur, 64)
    L.world_hdri("brown_photostudio_02", 0.7, bg_strength=0.08)
    cam, tgt = L.camera((2.0, -3.4, 1.0), (0, 0, 0.6), lens=40, dof=2.6)
    L.key(cam, 0, loc=(2.2, -3.8, 0.9))
    L.key(cam, dur, loc=(1.2, -2.7, 1.1))
    L.light("SPOT", (0.5, -0.5, 6), 2500, (1, 0.88, 0.7), size=0.5, target=tgt).data.spot_size = math.radians(55)
    L.light("AREA", (-3, 2, 2), 400, (0.4, 0.6, 1.0), size=3, target=tgt)
    fl = floor(L.mat_pbr("madeira_chao", "dark_wooden_planks", 0.5))
    crate, _ = L.import_model("wooden_crate_02", 1.1)
    bpy.ops.mesh.primitive_cube_add(size=1)
    proxy = bpy.context.active_object
    proxy.hide_render = True
    dims = crate["dims"]
    proxy.scale = dims
    crate.parent = proxy
    crate.location = (0, 0, -0.5 / 1)  # base do modelo na base do proxy (escala do pai)
    crate.scale = (crate.scale[0] / dims[0], crate.scale[1] / dims[1], crate.scale[2] / dims[2])
    proxy.location = (0, 0, 4.5)
    proxy.rotation_euler = (0.25, 0.15, 0.4)
    L.rigid_world(int(frame(dur)), time_scale=0.8)
    L.rigid(fl, "PASSIVE", "BOX")
    L.rigid(proxy, "ACTIVE", "BOX", mass=20, bounce=0.25, friction=0.8)
    L.bake_physics()
    title(p.get("texto", ""), 0.3, (0, 0.8, 1.75), cam, L.text_mat_gold(), at=1.1)
    L.sfx(0.0, "whoosh")
    L.sfx(0.72, "impacto")


def macro_madeira(dur, p):
    """Close de tábuas de madeira nobre com luz varrendo e título."""
    base(dur, 64)
    L.world_color((0.01, 0.01, 0.01), 0.2)
    cam, tgt = L.camera((0, -2.2, 0.6), (0, 0.5, 0.22), lens=65, dof=1.6)
    L.key(cam, 0, loc=(-0.5, -2.2, 0.7))
    L.key(cam, dur, loc=(0.5, -1.7, 0.45))
    wood = L.mat_pbr("cedro", p.get("textura", "brown_planks_05"), 0.7, disp=0.02, tint=(0.95, 0.55, 0.32))
    bpy.ops.mesh.primitive_plane_add(size=8)
    pl = bpy.context.active_object
    sub = pl.modifiers.new("sub", "SUBSURF")
    sub.subdivision_type = "SIMPLE"
    sub.levels = sub.render_levels = 2
    L.assign(pl, wood)
    sweep = L.light("AREA", (-3, -1, 1.2), 900, (1, 0.8, 0.6), size=1.5, target=tgt)
    L.key(sweep, 0, loc=(-3.5, -1, 1.2))
    L.key(sweep, dur, loc=(3.5, -1, 1.2))
    L.light("AREA", (0, 3, 2), 120, (0.5, 0.6, 1.0), size=3, target=tgt)
    title(p.get("texto", ""), 0.14, (0, 0.3, 0.3), cam, L.text_mat_gold(), extrude=0.04, at=0.4)


def movel(dur, p):
    """A caixa se desmancha em tábuas que voam e um móvel de luxo surge no lugar."""
    base(dur, 64)
    L.world_hdri("brown_photostudio_02", 1.0, bg_strength=0.25)
    cam, tgt = L.camera((3.2, -5.2, 1.6), (0, 0, 0.8), lens=38, dof=4.5)
    L.key(cam, 0, loc=(3.4, -5.4, 1.7))
    L.key(cam, dur, loc=(-2.6, -5.0, 1.4))
    shake(tgt, 0.015)
    L.light("AREA", (2, -3, 5), 700, (1, 0.88, 0.7), size=4, target=tgt)
    L.light("AREA", (-3, 1, 3), 300, (0.5, 0.65, 1), size=3, target=tgt)
    floor(L.mat_pbr("piso", "dark_wooden_planks", 0.5))
    wall = L.box("parede", (30, 0.2, 10), (0, 3.5, 5), L.mat_basic("parede", (0.35, 0.28, 0.22), 0.8), 0)
    _ = wall
    wood = L.mat_pbr("cedro", "brown_planks_05", 1.5, tint=(1.0, 0.85, 0.7))
    planks = L.crate_planks((0, 0, 0.5), (1.4, 1.0, 1.0), wood)
    rnd = random.Random(2)
    t_burst = 0.6
    for pl in planks:
        loc0 = tuple(pl.location)
        L.key(pl, 0, loc=loc0, rot=(0, 0, 0), scale=tuple(pl.scale))
        L.key(pl, t_burst, loc=loc0, rot=(0, 0, 0))
        out = (loc0[0] * 4 + rnd.uniform(-1, 1), loc0[1] * 3 + rnd.uniform(-1, 1) - 1, 2.5 + rnd.uniform(0, 1.5))
        L.key(pl, t_burst + 0.9, loc=out, rot=(rnd.uniform(-3, 3), rnd.uniform(-3, 3), rnd.uniform(-3, 3)))
        L.key(pl, t_burst + 1.5, loc=(0, 0, 1.0), scale=(0.001,) * 3)
    model = p.get("modelo", "chinese_cabinet")
    mv, _ = L.import_model(model, 1.9, axis="z")
    s = mv.scale[0]
    L.key(mv, 0, scale=(0.001,) * 3)
    L.key(mv, t_burst + 1.2, scale=(0.001,) * 3)
    L.key(mv, t_burst + 1.7, scale=(s * 1.06,) * 3)
    L.key(mv, t_burst + 2.0, scale=(s,) * 3)
    title(p.get("texto", ""), 0.32, (0, 0.3, 2.5), cam, L.text_mat_gold(), at=min(dur - 0.8, t_burst + 2.0))
    L.sfx(t_burst, "impacto")
    L.sfx(t_burst + 1.2, "brilho")


def despejo(dur, p):
    """Ao lado do graneleiro real, uma caixa pendurada tomba e os cacos caem no mar."""
    base(dur, 48)
    L.world_hdri("kloofendal_48d_partly_cloudy_puresky", 1.0, rot_z=math.radians(120))
    L.sea(160, dur, scale=0.8, choppy=1.0, res=26)
    ship = L.real_ship(length=60, wake=False)
    ship.location = (-9.5, 10, 0)
    for k in range(int(dur * 2) + 1):
        t = k / 2
        ship.rotation_euler[1] = math.radians(0.6 * math.sin(t * 1.2))
        ship.keyframe_insert("rotation_euler", frame=L.frame(t))
    cam, tgt = L.camera((4.2, -6.0, 0.6), (0, 0, 1.6), lens=26)
    L.key(cam, 0, loc=(4.8, -6.6, 0.9))
    L.key(cam, dur, loc=(3.8, -5.4, 0.4))
    L.key(tgt, 0, loc=(-0.6, 0, 2.6))
    L.key(tgt, dur, loc=(-0.2, 0, 0.6))
    shake(tgt, 0.03, 16)
    steel = L.mat_basic("aco", (0.1, 0.1, 0.1), 0.3, metal=1)
    L.box("cabo", (0.03, 0.03, 6), (-0.6, 0, 6.3), steel, 0)
    L.box("lanca", (0.25, 0.25, 9.5), (-4.6, 0, 7.6), L.mat_basic("guindaste", (0.85, 0.62, 0.08), 0.45), 0.03,
          rot=(0, math.radians(58), 0))
    wood = L.mat_pbr("cedro", "brown_planks_05", 1.6, tint=(1.0, 0.68, 0.45))
    crate = L.box("caixa", (1.2, 1.0, 0.9), (0, 0, 0), wood, 0.03)
    piv = bpy.data.objects.new("pivo", None)
    bpy.context.collection.objects.link(piv)
    crate.parent = piv
    crate.location = (0.6, 0, -0.45)
    L.key(piv, 0, loc=(-0.6, 0, 3.3), rot=(0, 0, 0))
    L.key(piv, 0.4, loc=(-0.6, 0, 3.3), rot=(0, 0, 0))
    L.key(piv, 1.0, loc=(-0.6, 0, 3.3), rot=(0, math.radians(75), 0))
    mats = [glass(f"v{i}", c, 0.02) for i, c in enumerate(SEA_GLASS)]
    rnd = random.Random(5)
    L.rigid_world(int(frame(dur)), time_scale=0.8)
    for i in range(110):
        o = L.shard(f"c{i}", mats[i % len(mats)], radius=rnd.uniform(0.08, 0.2), seed=500 + i)
        t0 = 0.85 + rnd.uniform(0, dur * 0.5)
        start = (1.0 + rnd.uniform(-0.1, 0.1), rnd.uniform(-0.35, 0.35), 2.6 + rnd.uniform(-0.2, 0.2))
        L.key(o, 0, loc=start, scale=(0.001,) * 3, rot=(rnd.uniform(0, 6),) * 3)
        L.key(o, t0 - 0.05, loc=start, scale=(0.001,) * 3)
        L.key(o, t0, loc=start, scale=(1, 1, 1))
        L.rigid(o, "ACTIVE", "CONVEX_HULL", mass=0.1)
        L.release_at(o, t0 + 0.04)
    L.bake_physics()
    title(p.get("texto", ""), 0.42, (-0.4, 2.0, 4.6), cam, L.text_mat_gold(), at=1.0)
    L.sfx(0.9, "vidro")
    L.sfx(1.5, "agua")
    L.sfx(0.0, "mar")


def carimbo(dur, p):
    """Mesa com documentos em branco e lupa; um carimbo (LENDA/MITO/FATO) desce com força."""
    base(dur, 64)
    L.world_hdri("brown_photostudio_02", 0.5, bg_strength=0.05)
    cam, tgt = L.camera((0, -4.2, 5.4), (0, 0.2, 0), lens=40, dof=6.0)
    L.key(cam, 0, loc=(0.4, -4.6, 5.8))
    L.key(cam, dur, loc=(-0.2, -3.8, 5.0))
    stamp_t = min(float(p.get("quando", dur * 0.45)), dur - 1.2)
    L.light("SPOT", (0.5, -0.5, 6), 2000, (1, 0.9, 0.75), size=0.6, target=tgt).data.spot_size = math.radians(60)
    floor(L.mat_pbr("mesa", "wood_table_001", 0.6))
    paper = L.mat_basic("papel", (0.85, 0.82, 0.72), 0.85)
    rnd = random.Random(4)
    for i in range(7):
        L.box(f"doc{i}", (1.1, 1.5, 0.004), (rnd.uniform(-1.4, 1.4), rnd.uniform(-0.8, 1.6), 0.004 + i * 0.003),
              paper, 0.001, rot=(0, 0, rnd.uniform(-0.6, 0.6)))
    lupa, _ = L.import_model("magnifying_glass_01", 0.9, loc=(1.1, -0.2, 0.0), rot_z=0.7)
    _ = lupa
    cor = tuple(p.get("cor", (0.9, 0.06, 0.04)))
    tinta = L.mat_basic("tinta", cor, 0.6, emission=cor, strength=0.4)
    s = L.text3d(p.get("texto", "LENDA").upper(), 0.62, (0, 0.2, 0.02), rot=(0, 0, math.radians(-8)),
                 mat=tinta, extrude=0.005, bevel=0.0)
    w = 0.42 * len(p.get("texto", "LENDA")) + 0.4
    moldura = L.box("moldura", (w, 0.95, 0.004), (0, 0.2, 0.012), tinta, 0, rot=(0, 0, math.radians(-8)))
    miolo = L.box("miolo", (w - 0.12, 0.83, 0.006), (0, 0.2, 0.014), paper, 0, rot=(0, 0, math.radians(-8)))
    for o in (s, moldura, miolo):
        sc0 = tuple(o.scale)
        L.key(o, 0, scale=(0.001,) * 3)
        L.key(o, stamp_t - 0.01, scale=(0.001,) * 3)
        L.key(o, stamp_t, scale=sc0)
    s.location[2] = 0.025
    # bloco do carimbo descendo e subindo
    head = L.box("carimbo", (w * 0.95, 1.0, 0.3), (0, 0.2, 3), L.mat_basic("cabo", (0.12, 0.06, 0.03), 0.4), 0.04,
                 rot=(0, 0, math.radians(-8)))
    L.key(head, 0, loc=(0, 0.2, 4.5))
    L.key(head, stamp_t - 0.18, loc=(0, 0.2, 2.2))
    L.key(head, stamp_t, loc=(0, 0.2, 0.16))
    L.key(head, stamp_t + 0.25, loc=(0, 0.2, 0.2))
    L.key(head, stamp_t + 0.7, loc=(0, 0.2, 6))
    L.key(tgt, stamp_t, loc=(0, 0.2, 0))
    L.key(tgt, stamp_t + 0.05, loc=(0, 0.2, -0.12))
    L.key(tgt, stamp_t + 0.16, loc=(0, 0.2, 0.03))
    L.key(tgt, stamp_t + 0.3, loc=(0, 0.2, 0))
    L.sfx(stamp_t - 0.25, "whoosh")
    L.sfx(stamp_t, "carimbo")


def praia(dur, p):
    """Praia realista coberta de vidro do mar: areia PBR, rochas, ondas com espuma."""
    base(dur, 64)
    L.world_hdri("belfast_sunset_puresky", 1.1, rot_z=math.radians(160))
    cam, tgt = L.camera((0, -3.6, 0.55), (0, 1.5, 0.05), lens=30, dof=2.2)
    L.key(cam, 0, loc=(-0.8, -3.8, 0.6))
    L.key(cam, dur, loc=(0.7, -2.4, 0.4))
    shake(tgt, 0.01)
    L.light("SUN", (0, 0, 10), 3.0, (1, 0.7, 0.45), rot=(math.radians(78), 0, math.radians(-20)))
    sand = L.mat_pbr("areia", "coast_sand_01", 0.6, disp=0.03)
    bpy.ops.mesh.primitive_plane_add(size=40, location=(0, 8, 0))
    sp = bpy.context.active_object
    sub = sp.modifiers.new("sub", "SUBSURF")
    sub.subdivision_type = "SIMPLE"
    sub.levels = sub.render_levels = 2
    L.assign(sp, sand)
    L.sea(120, dur, scale=0.35, choppy=0.9, loc=(0, 75, -0.6))
    for k, (a, x, y) in enumerate((("coast_rocks_02", -3.2, 6), ("coast_land_rocks_03", 4.5, 9))):
        r, _ = L.import_model(a, 3.5, loc=(x, y, -0.1), rot_z=k * 1.3)
        _ = r
    frosted = [glass(f"fosco{i}", c, 0.5) for i, c in enumerate(SEA_GLASS)]
    rnd = random.Random(21)
    for i in range(int(p.get("quantidade", 700))):
        y = rnd.uniform(-2.5, 6)
        o = L.pebble(f"sx{i}", frosted[i % len(frosted)], size=rnd.uniform(0.05, 0.13), seed=i)
        o.location = (rnd.uniform(-2.5 - y * 0.4, 2.5 + y * 0.4), y, 0.025)
        o.rotation_euler = (0, 0, rnd.uniform(0, 6.3))
    title(p.get("texto", ""), 0.32, (0, 1.6, 0.85), cam, L.text_mat_gold(), at=0.6)
    L.sfx(0.0, "mar")


def pergunta(dur, p):
    """Grande '?' de vidro girando sobre fundo escuro e a pergunta final."""
    base(dur, 96)
    L.world_hdri("studio_small_09", 1.2, bg_strength=0.0)
    cam, tgt = L.camera((0, -6, 1.6), (0, 0, 1.5), lens=50, dof=6)
    L.key(cam, 0, loc=(0, -6.5, 1.7))
    L.key(cam, dur, loc=(0, -5.2, 1.5))
    L.light("AREA", (3, -2, 4), 500, (1, 0.6, 0.3), size=2, target=tgt)
    L.light("AREA", (-3, 2, 3), 800, (0.3, 0.6, 1), size=2, target=tgt)
    floor(L.mat_basic("chao", (0.01, 0.01, 0.012), 0.6))
    q = L.text3d("?", 2.1, (0, 0.6, 1.45), rot=(math.radians(90), 0, 0), mat=glass("q", (0.95, 0.85, 0.5), 0.02),
                 extrude=0.3, bevel=0.06)
    L.key(q, 0, rot=(math.radians(90), 0, math.radians(-40)))
    L.key(q, dur, rot=(math.radians(90), 0, math.radians(320)))
    L.linear(q)
    cam_title = p.get("texto", "")
    title(cam_title, 0.26, (0, -0.8, 2.72), cam, L.text_mat_glow((1, 0.85, 0.3), 4), at=0.5)


def frame(t):
    return L.frame(t)


TOMADAS = {
    "estilhaco": estilhaco, "chuva": chuva, "rota": rota, "caixa_cai": caixa_cai, "macro_madeira": macro_madeira,
    "movel": movel, "despejo": despejo, "carimbo": carimbo, "praia": praia, "pergunta": pergunta,
}

if __name__ == "__main__":
    argv = sys.argv[sys.argv.index("--") + 1:]
    plano, tid, saida = argv[0], argv[1], argv[2]
    PREVIEW = "preview" in argv
    still = next((float(a.split("=")[1]) for a in argv if a.startswith("still=")), None)
    shot = next(s for s in json.load(open(plano, encoding="utf-8"))["tomadas"] if s["id"] == tid)
    random.seed(tid)
    TOMADAS[shot["tipo"]](float(shot["dur"]), shot)
    hide_lights()
    os.makedirs(saida, exist_ok=True)
    json.dump(L.SFX, open(os.path.join(saida, "sfx.json"), "w"))
    L.render(saida, still)
