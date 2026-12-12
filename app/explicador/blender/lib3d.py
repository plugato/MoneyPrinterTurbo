"""Blocos de montagem 3D para os vídeos explicativos (roda DENTRO do Blender).

Estilo: 3D limpo e colorido, bordas arredondadas, luz suave, câmera com
movimento contínuo (ease in/out). Tudo procedural: nenhum arquivo externo além
da fonte do projeto.
"""

import math
import os
import random

import bpy
from mathutils import Vector

FPS = 30
W, H = 1080, 1920
FONT = os.environ.get("EXPLICADOR_FONT", "")


# ------------------------------------------------------------------ cena
def reset(seconds: float, preview: bool = False, bg=(0.02, 0.03, 0.05), bg_strength=1.0):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    sc = bpy.context.scene
    sc.render.engine = "BLENDER_EEVEE_NEXT" if "BLENDER_EEVEE_NEXT" in _engines() else "BLENDER_EEVEE"
    sc.render.resolution_x, sc.render.resolution_y = W, H
    sc.render.resolution_percentage = 35 if preview else 100
    sc.render.fps = FPS
    sc.frame_start = 1
    sc.frame_end = max(2, int(round(seconds * FPS)))
    ee = sc.eevee
    _set(ee, "taa_render_samples", 8 if preview else 32)
    _set(ee, "use_raytracing", True)
    _set(ee, "use_shadows", True)
    _set(ee, "use_gtao", True)
    _set(sc.render, "use_motion_blur", not preview)
    _set(sc.render, "motion_blur_shutter", 0.35)
    try:
        sc.view_settings.view_transform = "AgX"
        sc.view_settings.look = "AgX - Medium High Contrast"
    except Exception:
        pass
    world = bpy.data.worlds.new("mundo")
    sc.world = world
    world.use_nodes = True
    bgn = world.node_tree.nodes.get("Background")
    bgn.inputs[0].default_value = (*bg, 1)
    bgn.inputs[1].default_value = bg_strength
    sc.render.image_settings.file_format = "JPEG"
    sc.render.image_settings.quality = 94
    return sc


def _engines():
    try:
        return [e.identifier for e in bpy.types.RenderSettings.bl_rna.properties["engine"].enum_items]
    except Exception:
        return []


def _set(obj, attr, value):
    if hasattr(obj, attr):
        try:
            setattr(obj, attr, value)
        except Exception:
            pass


def frame(t: float) -> int:
    return 1 + int(round(t * FPS))


# -------------------------------------------------------------- materiais
def _bsdf(mat):
    mat.use_nodes = True
    return mat.node_tree.nodes.get("Principled BSDF")


def _inp(node, *names):
    for n in names:
        if n in node.inputs:
            return node.inputs[n]
    return None


def mat_basic(name, color, rough=0.5, metal=0.0, emission=None, strength=1.0):
    m = bpy.data.materials.new(name)
    b = _bsdf(m)
    b.inputs["Base Color"].default_value = (*color, 1)
    b.inputs["Roughness"].default_value = rough
    b.inputs["Metallic"].default_value = metal
    if emission:
        _inp(b, "Emission Color", "Emission").default_value = (*emission, 1)
        _inp(b, "Emission Strength").default_value = strength
    return m


def mat_glass(name, color=(0.85, 0.95, 0.9), rough=0.02, ior=1.45):
    m = bpy.data.materials.new(name)
    b = _bsdf(m)
    b.inputs["Base Color"].default_value = (*color, 1)
    b.inputs["Roughness"].default_value = rough
    b.inputs["IOR"].default_value = ior
    _inp(b, "Transmission Weight", "Transmission").default_value = 1.0
    for attr in ("use_raytrace_refraction", "use_screen_refraction"):
        _set(m, attr, True)
    _set(m, "surface_render_method", "DITHERED")
    _set(m, "blend_method", "HASHED")
    return m


def mat_wood(name, light=(0.62, 0.36, 0.2), dark=(0.36, 0.17, 0.08), scale=3.0):
    """Madeira procedural (veios com ondas + ruído): tom de cedro."""
    m = bpy.data.materials.new(name)
    b = _bsdf(m)
    nt = m.node_tree
    tc = nt.nodes.new("ShaderNodeTexCoord")
    mp = nt.nodes.new("ShaderNodeMapping")
    mp.inputs["Scale"].default_value = (scale * 0.12, scale, scale)
    wave = nt.nodes.new("ShaderNodeTexWave")
    wave.inputs["Scale"].default_value = 2.5
    wave.inputs["Distortion"].default_value = 1.5
    wave.inputs["Detail"].default_value = 3.0
    ramp = nt.nodes.new("ShaderNodeValToRGB")
    ramp.color_ramp.elements[0].color = (*dark, 1)
    ramp.color_ramp.elements[1].color = (*light, 1)
    nt.links.new(tc.outputs["Object"], mp.inputs["Vector"])
    nt.links.new(mp.outputs["Vector"], wave.inputs["Vector"])
    nt.links.new(wave.outputs["Fac"], ramp.inputs["Fac"])
    nt.links.new(ramp.outputs["Color"], b.inputs["Base Color"])
    b.inputs["Roughness"].default_value = 0.55
    return m


def mat_water(name, color=(0.02, 0.18, 0.3)):
    m = bpy.data.materials.new(name)
    b = _bsdf(m)
    b.inputs["Base Color"].default_value = (*color, 1)
    b.inputs["Roughness"].default_value = 0.06
    _inp(b, "Specular IOR Level", "Specular").default_value = 0.8
    return m


def mat_sand(name):
    m = bpy.data.materials.new(name)
    b = _bsdf(m)
    nt = m.node_tree
    noise = nt.nodes.new("ShaderNodeTexNoise")
    noise.inputs["Scale"].default_value = 40.0
    ramp = nt.nodes.new("ShaderNodeValToRGB")
    ramp.color_ramp.elements[0].color = (0.55, 0.42, 0.28, 1)
    ramp.color_ramp.elements[1].color = (0.85, 0.72, 0.52, 1)
    nt.links.new(noise.outputs["Fac"], ramp.inputs["Fac"])
    nt.links.new(ramp.outputs["Color"], b.inputs["Base Color"])
    bump = nt.nodes.new("ShaderNodeBump")
    bump.inputs["Strength"].default_value = 0.25
    nt.links.new(noise.outputs["Fac"], bump.inputs["Height"])
    nt.links.new(bump.outputs["Normal"], b.inputs["Normal"])
    b.inputs["Roughness"].default_value = 0.9
    return m


def assign(obj, mat):
    obj.data.materials.clear()
    obj.data.materials.append(mat)
    return obj


# ---------------------------------------------------------------- objetos
def box(name, size, loc=(0, 0, 0), mat=None, bevel=0.02, rot=(0, 0, 0)):
    bpy.ops.mesh.primitive_cube_add(size=1, location=loc, rotation=rot)
    o = bpy.context.active_object
    o.name = name
    o.scale = size
    if bevel:
        bv = o.modifiers.new("bevel", "BEVEL")
        bv.width = bevel
        bv.segments = 3
        _set(bv, "affect", "EDGES")
    if mat:
        assign(o, mat)
    bpy.ops.object.shade_smooth() if bevel else None
    return o


def crate_planks(center=(0, 0, 0), size=(1.6, 1.1, 1.0), mat=None):
    """Caixa feita de tábuas (lista de (objeto, escala)). Tábuas horizontais nas laterais."""
    cx, cy, cz = center
    sx, sy, sz = size
    t = 0.07
    planks = []
    rows = 3
    for r in range(rows):  # frente e trás
        z = cz - sz / 2 + sz * (r + 0.5) / rows
        for side in (-1, 1):
            planks.append(box(f"tabua_fy{side}_{r}", (sx, t, sz / rows * 0.86), (cx, cy + side * sy / 2, z), mat))
    for r in range(rows):  # laterais
        z = cz - sz / 2 + sz * (r + 0.5) / rows
        for side in (-1, 1):
            planks.append(box(f"tabua_fx{side}_{r}", (t, sy, sz / rows * 0.86), (cx + side * sx / 2, cy, z), mat))
    return planks


def shard(name, mat, radius=0.25, seed=0):
    """Caco de vidro: polígono irregular de 3 a 5 pontas, fino."""
    rnd = random.Random(seed)
    n = rnd.choice((3, 4, 4, 5))
    angs = sorted(rnd.uniform(0, 2 * math.pi) for _ in range(n))
    verts = []
    for a in angs:
        r = radius * rnd.uniform(0.45, 1.0)
        verts.append((math.cos(a) * r, math.sin(a) * r, 0))
    th = 0.018
    mesh = bpy.data.meshes.new(name)
    vs = [(x, y, -th) for x, y, _ in verts] + [(x, y, th) for x, y, _ in verts]
    faces = [list(range(n))[::-1], list(range(n, 2 * n))]
    for i in range(n):
        j = (i + 1) % n
        faces.append([i, j, n + j, n + i])
    mesh.from_pydata(vs, [], faces)
    mesh.update()
    o = bpy.data.objects.new(name, mesh)
    bpy.context.collection.objects.link(o)
    assign(o, mat)
    return o


def pebble(name, mat, size=0.12, seed=0):
    rnd = random.Random(seed)
    bpy.ops.mesh.primitive_cube_add(size=1)
    o = bpy.context.active_object
    o.name = name
    o.scale = (size * rnd.uniform(0.8, 1.4), size * rnd.uniform(0.6, 1.1), size * rnd.uniform(0.3, 0.5))
    sub = o.modifiers.new("sub", "SUBSURF")
    sub.levels = sub.render_levels = 2
    bpy.ops.object.shade_smooth()
    assign(o, mat)
    return o


def text3d(body, size=1.0, loc=(0, 0, 0), rot=(math.radians(90), 0, 0), mat=None, extrude=0.08, bevel=0.015):
    curve = bpy.data.curves.new("txt", type="FONT")
    curve.body = body
    curve.size = size
    curve.extrude = extrude
    curve.bevel_depth = bevel
    curve.align_x = "CENTER"
    curve.align_y = "CENTER"
    if FONT and os.path.isfile(FONT):
        curve.font = bpy.data.fonts.load(FONT)
    o = bpy.data.objects.new("txt", curve)
    bpy.context.collection.objects.link(o)
    o.location = loc
    o.rotation_euler = rot
    if mat:
        o.data.materials.append(mat)
    return o


def ocean(size=60, scale=1.0, mat=None, seconds=10.0, choppy=1.0, res=12):
    bpy.ops.mesh.primitive_plane_add(size=2)
    o = bpy.context.active_object
    o.name = "mar"
    oc = o.modifiers.new("oceano", "OCEAN")
    o.location = loc
    oc.geometry_mode = "GENERATE"
    oc.size = size / 10
    oc.spatial_size = int(size)
    oc.resolution = res
    _set(oc, "viewport_resolution", res)
    oc.wave_scale = scale
    oc.choppiness = choppy
    oc.time = 1.0
    oc.keyframe_insert("time", frame=1)
    oc.time = 1.0 + seconds * 0.9
    oc.keyframe_insert("time", frame=frame(seconds))
    linear(o)
    bpy.ops.object.shade_smooth()
    if mat:
        assign(o, mat)
    return o


def ship(loc=(0, 0, 0), crate_mat=None):
    """Cargueiro estilizado (casco, ponte, chaminé, contêineres de madeira)."""
    hull_m = mat_basic("casco", (0.55, 0.05, 0.04), 0.45)
    top_m = mat_basic("convés", (0.12, 0.12, 0.14), 0.6)
    white = mat_basic("branco", (0.9, 0.9, 0.88), 0.4)
    parts = []
    hull = box("casco", (1.4, 5.0, 0.8), (0, 0, 0.1), hull_m, 0.18)
    tp = hull.modifiers.new("afina", "SIMPLE_DEFORM")
    tp.deform_method = "TAPER"
    tp.factor = -0.25
    tp.deform_axis = "Z"
    parts.append(hull)
    parts.append(box("conves", (1.3, 4.8, 0.08), (0, 0, 0.52), top_m, 0.03))
    parts.append(box("ponte", (1.1, 0.9, 0.9), (0, -1.9, 1.0), white, 0.06))
    parts.append(box("janelas", (1.12, 0.6, 0.15), (0, -1.9, 1.25), mat_basic("vidro_p", (0.05, 0.1, 0.15), 0.1), 0.02))
    parts.append(box("chamine", (0.35, 0.35, 0.8), (0, -2.1, 1.7), mat_basic("chamine", (0.9, 0.75, 0.1), 0.4), 0.05))
    for i in range(3):
        for j in range(2):
            parts.append(box(f"cx{i}{j}", (0.5, 0.75, 0.45), (-0.28 + j * 0.56, -0.6 + i * 0.95, 0.8),
                             crate_mat, 0.03))
    root = bpy.data.objects.new("navio", None)
    bpy.context.collection.objects.link(root)
    for p in parts:
        p.parent = root
    root.location = loc
    return root


def island(name, loc, radius=4.0, height=0.8, seed=1, color=(0.25, 0.45, 0.2)):
    bpy.ops.mesh.primitive_uv_sphere_add(radius=1, location=loc, segments=48, ring_count=24)
    o = bpy.context.active_object
    o.name = name
    o.scale = (radius, radius * 0.75, height)
    tex = bpy.data.textures.new(name + "_tex", "CLOUDS")
    tex.noise_scale = 0.6
    d = o.modifiers.new("relevo", "DISPLACE")
    d.texture = tex
    d.strength = 0.35
    _ = seed
    bpy.ops.object.shade_smooth()
    assign(o, mat_basic(name + "_m", color, 0.85))
    return o


# --------------------------------------------------------- câmera e luzes
def camera(loc, target, lens=35, dof=None):
    cam_data = bpy.data.cameras.new("cam")
    cam_data.lens = lens
    cam = bpy.data.objects.new("cam", cam_data)
    bpy.context.collection.objects.link(cam)
    bpy.context.scene.camera = cam
    tgt = bpy.data.objects.new("alvo", None)
    bpy.context.collection.objects.link(tgt)
    tgt.location = target
    c = cam.constraints.new("TRACK_TO")
    c.target = tgt
    c.track_axis = "TRACK_NEGATIVE_Z"
    c.up_axis = "UP_Y"
    cam.location = loc
    if dof:
        cam_data.dof.use_dof = True
        cam_data.dof.focus_object = tgt
        cam_data.dof.aperture_fstop = dof
    return cam, tgt


def light(kind, loc, energy, color=(1, 1, 1), size=1.0, rot=None, target=None):
    ld = bpy.data.lights.new(kind.lower(), kind)
    ld.energy = energy
    ld.color = color
    if hasattr(ld, "size"):
        ld.size = size
    lo = bpy.data.objects.new(kind.lower(), ld)
    bpy.context.collection.objects.link(lo)
    lo.location = loc
    if rot:
        lo.rotation_euler = rot
    if target is not None:
        c = lo.constraints.new("TRACK_TO")
        c.target = target
        c.track_axis = "TRACK_NEGATIVE_Z"
        c.up_axis = "UP_Y"
    return lo


def key(obj, t, loc=None, rot=None, scale=None):
    f = frame(t)
    if loc is not None:
        obj.location = loc
        obj.keyframe_insert("location", frame=f)
    if rot is not None:
        obj.rotation_euler = rot
        obj.keyframe_insert("rotation_euler", frame=f)
    if scale is not None:
        obj.scale = scale
        obj.keyframe_insert("scale", frame=f)


def linear(obj):
    ad = obj.animation_data
    if not ad or not ad.action:
        return
    for fc in _fcurves(ad.action):
        for kp in fc.keyframe_points:
            kp.interpolation = "LINEAR"


def _fcurves(action):
    if hasattr(action, "fcurves") and action.fcurves is not None:
        try:
            return list(action.fcurves)
        except Exception:
            pass
    out = []  # Blender 5: ações em camadas
    for layer in getattr(action, "layers", []):
        for strip in layer.strips:
            for bag in getattr(strip, "channelbags", []):
                out += list(bag.fcurves)
    return out


def render(out_dir: str, still_t: float | None = None):
    sc = bpy.context.scene
    os.makedirs(out_dir, exist_ok=True)
    if still_t is not None:
        sc.frame_set(frame(still_t))
        sc.render.filepath = os.path.join(out_dir, f"still_{still_t:05.2f}.jpg")
        bpy.ops.render.render(write_still=True)
        return
    sc.render.filepath = os.path.join(out_dir, "f_")
    sc.render.use_overwrite = False  # retoma: pula quadros que já existem
    bpy.ops.render.render(animation=True)


# ======================================================================
# v2: Cycles, HDRI, PBR, modelos glTF, física, efeitos sonoros
# ======================================================================
ASSETS = os.environ.get("EXPLICADOR_ASSETS", "")
SFX: list = []  # eventos de som [(t, nome)] que a montagem toca


def sfx(t: float, nome: str):
    SFX.append((round(t, 3), nome))


def setup_cycles(samples=64, preview=False):
    sc = bpy.context.scene
    sc.render.engine = "CYCLES"
    prefs = bpy.context.preferences.addons["cycles"].preferences
    for kind in ("OPTIX", "CUDA"):
        try:
            prefs.compute_device_type = kind
            prefs.get_devices()
            ok = False
            for d in prefs.devices:
                d.use = d.type == kind
                ok = ok or d.use
            if ok:
                break
        except Exception:
            continue
    sc.cycles.device = "CPU" if os.environ.get("EXPLICADOR_CPU") else "GPU"
    sc.cycles.samples = 16 if preview else samples
    sc.cycles.use_adaptive_sampling = True
    sc.cycles.adaptive_threshold = 0.03
    sc.cycles.use_denoising = True
    _set(sc.cycles, "denoiser", "OPENIMAGEDENOISE")
    cpu = bool(os.environ.get("EXPLICADOR_CPU"))
    _set(sc.cycles, "denoising_use_gpu", not cpu)
    if cpu and not preview:  # CPU: menos amostras e 75% da resolução (a montagem amplia)
        sc.cycles.samples = min(sc.cycles.samples, 24)
        sc.render.resolution_percentage = 75
    sc.cycles.max_bounces = 8
    sc.cycles.transmission_bounces = 8
    sc.cycles.glossy_bounces = 4
    sc.cycles.caustics_reflective = False
    sc.cycles.caustics_refractive = False
    _set(sc.render, "use_persistent_data", True)
    _set(sc.cycles, "blur_glossy", 1.0)


def world_hdri(name: str, strength=1.0, rot_z=0.0, bg_strength=None):
    """HDRI do Poly Haven como luz do mundo (bg_strength separado se quiser fundo mais escuro)."""
    path = os.path.join(ASSETS, "hdri", name + "_2k.hdr")
    w = bpy.context.scene.world
    w.use_nodes = True
    nt = w.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputWorld")
    env = nt.nodes.new("ShaderNodeTexEnvironment")
    env.image = bpy.data.images.load(path)
    tc = nt.nodes.new("ShaderNodeTexCoord")
    mp = nt.nodes.new("ShaderNodeMapping")
    mp.inputs["Rotation"].default_value = (0, 0, rot_z)
    nt.links.new(tc.outputs["Generated"], mp.inputs["Vector"])
    nt.links.new(mp.outputs["Vector"], env.inputs["Vector"])
    bg = nt.nodes.new("ShaderNodeBackground")
    bg.inputs["Strength"].default_value = strength
    nt.links.new(env.outputs["Color"], bg.inputs["Color"])
    if bg_strength is None:
        nt.links.new(bg.outputs[0], out.inputs["Surface"])
        return
    # luz do HDRI, mas o fundo visto pela câmera em outra intensidade
    bg2 = nt.nodes.new("ShaderNodeBackground")
    bg2.inputs["Strength"].default_value = bg_strength
    nt.links.new(env.outputs["Color"], bg2.inputs["Color"])
    lp = nt.nodes.new("ShaderNodeLightPath")
    mix = nt.nodes.new("ShaderNodeMixShader")
    nt.links.new(lp.outputs["Is Camera Ray"], mix.inputs[0])
    nt.links.new(bg.outputs[0], mix.inputs[1])
    nt.links.new(bg2.outputs[0], mix.inputs[2])
    nt.links.new(mix.outputs[0], out.inputs["Surface"])


def world_color(color, strength=1.0):
    w = bpy.context.scene.world
    w.use_nodes = True
    bgn = w.node_tree.nodes.get("Background")
    bgn.inputs[0].default_value = (*color, 1)
    bgn.inputs[1].default_value = strength


def mat_pbr(name: str, tex: str, scale=1.0, disp=0.0, tint=None):
    """Material com as texturas PBR baixadas (diff/rough/nor) em coordenadas de objeto."""
    import json as _json
    folder = os.path.join(ASSETS, "tex", tex)
    idx = _json.load(open(os.path.join(folder, "index.json")))
    m = bpy.data.materials.new(name)
    b = _bsdf(m)
    nt = m.node_tree
    tc = nt.nodes.new("ShaderNodeTexCoord")
    mp = nt.nodes.new("ShaderNodeMapping")
    mp.inputs["Scale"].default_value = (scale, scale, scale)
    nt.links.new(tc.outputs["UV" if tex.startswith("_uv") else "Object"], mp.inputs["Vector"])

    def img(key, non_color=False):
        if key not in idx:
            return None
        n = nt.nodes.new("ShaderNodeTexImage")
        n.image = bpy.data.images.load(idx[key])
        n.projection = "BOX"
        n.projection_blend = 0.3
        if non_color:
            n.image.colorspace_settings.name = "Non-Color"
        nt.links.new(mp.outputs["Vector"], n.inputs["Vector"])
        return n

    d = img("diff")
    if d:
        if tint:
            mx = nt.nodes.new("ShaderNodeMix")
            mx.data_type = "RGBA"
            mx.blend_type = "MULTIPLY"
            mx.inputs["Factor"].default_value = 1.0
            mx.inputs[7].default_value = (*tint, 1)
            nt.links.new(d.outputs["Color"], mx.inputs[6])
            nt.links.new(mx.outputs[2], b.inputs["Base Color"])
        else:
            nt.links.new(d.outputs["Color"], b.inputs["Base Color"])
    r = img("rough", True)
    if r:
        nt.links.new(r.outputs["Color"], b.inputs["Roughness"])
    n = img("nor", True)
    if n:
        nm = nt.nodes.new("ShaderNodeNormalMap")
        nt.links.new(n.outputs["Color"], nm.inputs["Color"])
        nt.links.new(nm.outputs["Normal"], b.inputs["Normal"])
    if disp and "disp" in idx:
        dn = img("disp", True)
        dd = nt.nodes.new("ShaderNodeDisplacement")
        dd.inputs["Scale"].default_value = disp
        nt.links.new(dn.outputs["Color"], dd.inputs["Height"])
        out = nt.nodes.get("Material Output")
        nt.links.new(dd.outputs[0], out.inputs["Displacement"])
        _set(m, "displacement_method", "BUMP")  # relevo só no sombreamento: leve na VRAM
    return m


def import_model(asset: str, size: float = 1.0, loc=(0, 0, 0), rot_z=0.0, axis="max"):
    """Importa um glTF do Poly Haven, junta sob um vazio e escala para `size`
    (maior dimensão, ou a altura se axis='z'). Base apoiada em z=0."""
    path = os.path.join(ASSETS, "models", asset, asset + ".gltf")
    before = set(bpy.data.objects)
    bpy.ops.import_scene.gltf(filepath=path)
    new = [o for o in bpy.data.objects if o not in before]
    meshes = [o for o in new if o.type == "MESH"]
    bpy.context.view_layer.update()
    pts = [o.matrix_world @ Vector(c) for o in meshes for c in o.bound_box]
    mn = Vector((min(p.x for p in pts), min(p.y for p in pts), min(p.z for p in pts)))
    mx = Vector((max(p.x for p in pts), max(p.y for p in pts), max(p.z for p in pts)))
    dims = mx - mn
    ref = dims.z if axis == "z" else max(dims)
    k = size / ref if ref else 1.0
    root = bpy.data.objects.new(asset, None)
    bpy.context.collection.objects.link(root)
    center = Vector(((mn.x + mx.x) / 2, (mn.y + mx.y) / 2, mn.z))
    for o in new:
        if o.parent is None:
            o.parent = root
            o.location = o.location - center
    root.scale = (k, k, k)
    root.location = loc
    root.rotation_euler = (0, 0, rot_z)
    for o in meshes:
        for slot in o.material_slots:
            if slot.material:
                _set(slot.material, "use_backface_culling", False)
    root["dims"] = tuple(dims * k)
    return root, meshes


# ------------------------------------------------------------- física
def rigid_world(frames: int, time_scale=1.0, substeps=20):
    sc = bpy.context.scene
    if sc.rigidbody_world is None:
        bpy.ops.rigidbody.world_add()
    rw = sc.rigidbody_world
    rw.time_scale = time_scale
    _set(rw, "substeps_per_frame", substeps)
    _set(rw, "solver_iterations", 20)
    rw.point_cache.frame_start = 1
    rw.point_cache.frame_end = frames + 1
    return rw


def rigid(obj, kind="ACTIVE", shape="CONVEX_HULL", mass=1.0, friction=0.6, bounce=0.15, margin=0.002):
    bpy.context.view_layer.objects.active = obj
    for o in bpy.context.selected_objects:
        o.select_set(False)
    obj.select_set(True)
    bpy.ops.rigidbody.object_add(type=kind)
    rb = obj.rigid_body
    rb.collision_shape = shape
    rb.mass = mass
    rb.friction = friction
    rb.restitution = bounce
    rb.use_margin = True
    rb.collision_margin = margin
    return rb


def release_at(obj, t: float):
    """Objeto fica preso (animado) até t e então a física assume."""
    rb = obj.rigid_body
    rb.kinematic = True
    rb.keyframe_insert("kinematic", frame=1)
    rb.keyframe_insert("kinematic", frame=max(1, frame(t) - 1))
    rb.kinematic = False
    rb.keyframe_insert("kinematic", frame=frame(t))


def bake_physics():
    bpy.context.view_layer.update()
    try:
        with bpy.context.temp_override(scene=bpy.context.scene):
            bpy.ops.ptcache.bake_all(bake=True)
    except Exception as e:  # sem bake, o render avalia quadro a quadro em ordem
        print("bake falhou:", e)


def _clip(poly, a, b):
    """Recorta polígono convexo pelo semiplano mais perto de a que de b."""
    mx, my = (a[0] + b[0]) / 2, (a[1] + b[1]) / 2
    nx, ny = b[0] - a[0], b[1] - a[1]

    def side(p):
        return (p[0] - mx) * nx + (p[1] - my) * ny

    out = []
    for i, p in enumerate(poly):
        q = poly[(i + 1) % len(poly)]
        sp, sq = side(p), side(q)
        if sp <= 0:
            out.append(p)
        if (sp <= 0) != (sq <= 0):
            t = sp / (sp - sq)
            out.append((p[0] + (q[0] - p[0]) * t, p[1] + (q[1] - p[1]) * t))
    return out


def fracture_pane(w, h, thick, n, mat, center=(0, 0, 0), impact=(0, 0), seed=1, name="caco"):
    """Vidraça (plano XZ) quebrada em n pedaços Voronoi, mais miúdos perto do impacto."""
    rnd = random.Random(seed)
    seeds = []
    for i in range(n):
        if i < n * 0.55:
            r = abs(rnd.gauss(0, min(w, h) * 0.22))
            a = rnd.uniform(0, 2 * math.pi)
            seeds.append((impact[0] + math.cos(a) * r, impact[1] + math.sin(a) * r))
        else:
            seeds.append((rnd.uniform(-w / 2, w / 2), rnd.uniform(-h / 2, h / 2)))
    rect = [(-w / 2, -h / 2), (w / 2, -h / 2), (w / 2, h / 2), (-w / 2, h / 2)]
    pieces = []
    for i, s in enumerate(seeds):
        poly = rect
        for j, o in enumerate(seeds):
            if i != j and poly:
                poly = _clip(poly, s, o)
        if len(poly) < 3:
            continue
        cx = sum(p[0] for p in poly) / len(poly)
        cz = sum(p[1] for p in poly) / len(poly)
        k = len(poly)
        vs = [(p[0] - cx, -thick / 2, p[1] - cz) for p in poly] + [(p[0] - cx, thick / 2, p[1] - cz) for p in poly]
        faces = [list(range(k)), list(range(k, 2 * k))[::-1]]
        for a in range(k):
            b = (a + 1) % k
            faces.append([a, k + a, k + b, b])
        mesh = bpy.data.meshes.new(f"{name}{i}")
        mesh.from_pydata(vs, [], faces)
        mesh.update()
        ob = bpy.data.objects.new(f"{name}{i}", mesh)
        bpy.context.collection.objects.link(ob)
        ob.location = (center[0] + cx, center[1], center[2] + cz)
        assign(ob, mat)
        pieces.append(ob)
    return pieces


# ---------------------------------------------------------------- mar
def sea(size=120, seconds=10.0, scale=1.0, choppy=1.2, res=28, color=(0.01, 0.08, 0.12), foam=True, loc=(0, 0, 0)):
    bpy.ops.mesh.primitive_plane_add(size=2, location=loc)
    o = bpy.context.active_object
    o.name = "mar"
    oc = o.modifiers.new("oceano", "OCEAN")
    o.location = loc
    oc.geometry_mode = "GENERATE"
    # malha centrada de `size` m; ondas definidas em blocos de 50 m
    oc.spatial_size = 50
    oc.size = size / 50
    oc.resolution = res
    _set(oc, "viewport_resolution", res)
    oc.wave_scale = scale
    oc.choppiness = choppy
    oc.wind_velocity = 30
    oc.wave_scale_min = 0.01
    if foam:
        oc.use_foam = True
        oc.foam_layer_name = "espuma"
        oc.foam_coverage = 0.25
    oc.time = 1.0
    oc.keyframe_insert("time", frame=1)
    oc.time = 1.0 + seconds
    oc.keyframe_insert("time", frame=frame(seconds))
    linear(o)
    bpy.ops.object.shade_smooth()
    m = bpy.data.materials.new("agua")
    b = _bsdf(m)
    b.inputs["Base Color"].default_value = (*color, 1)
    b.inputs["Roughness"].default_value = 0.03
    b.inputs["IOR"].default_value = 1.333
    _inp(b, "Transmission Weight", "Transmission").default_value = 0.0
    nt = m.node_tree
    # marolas finas (bump) para o brilho do sol quebrar na superfície
    nz = nt.nodes.new("ShaderNodeTexNoise")
    nz.inputs["Scale"].default_value = 3.0
    nz.inputs["Detail"].default_value = 8.0
    bump = nt.nodes.new("ShaderNodeBump")
    bump.inputs["Strength"].default_value = 0.25
    bump.inputs["Distance"].default_value = 0.05
    nt.links.new(nz.outputs["Fac"], bump.inputs["Height"])
    nt.links.new(bump.outputs["Normal"], b.inputs["Normal"])
    # horizonte: plano grande com o mesmo material para não acabar o mar
    if foam:
        at = nt.nodes.new("ShaderNodeAttribute")
        at.attribute_name = "espuma"
        ramp = nt.nodes.new("ShaderNodeValToRGB")
        ramp.color_ramp.elements[0].position = 0.35
        ramp.color_ramp.elements[1].position = 0.9
        nt.links.new(at.outputs["Fac"], ramp.inputs["Fac"])
        mix = nt.nodes.new("ShaderNodeMix")
        mix.data_type = "RGBA"
        mix.inputs[6].default_value = (*color, 1)
        mix.inputs[7].default_value = (0.85, 0.88, 0.9, 1)
        nt.links.new(ramp.outputs["Color"], mix.inputs["Factor"])
        nt.links.new(mix.outputs[2], b.inputs["Base Color"])
        rmix = nt.nodes.new("ShaderNodeMapRange")
        rmix.inputs["To Min"].default_value = 0.03
        rmix.inputs["To Max"].default_value = 0.6
        nt.links.new(ramp.outputs["Color"], rmix.inputs["Value"])
        nt.links.new(rmix.outputs["Result"], b.inputs["Roughness"])
    assign(o, m)
    bpy.ops.mesh.primitive_plane_add(size=4000, location=(loc[0], loc[1], loc[2] - 0.4))
    far = bpy.context.active_object
    far.name = "mar_longe"
    assign(far, m)
    return o


def cargo_ship(container_colors=None, seed=3, wood_mat=None):
    """Cargueiro anos 60: casco preto/vermelho com proa afinada, contêineres, ponte, guindastes."""
    import bmesh
    rnd = random.Random(seed)
    L_, W_, H_ = 14.0, 2.6, 1.6
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.0)
    for v in bm.verts:
        v.co.x *= W_
        v.co.y *= L_
        v.co.z *= H_
    bmesh.ops.subdivide_edges(bm, edges=[e for e in bm.edges if abs(e.verts[0].co.y - e.verts[1].co.y) > 1e-3],
                              cuts=10, use_grid_fill=True)
    for v in bm.verts:
        y = v.co.y / (L_ / 2)  # -1 popa .. 1 proa
        z = (v.co.z + H_ / 2) / H_  # 0 fundo .. 1 convés
        if y > 0.55:  # proa afinando
            k = (y - 0.55) / 0.45
            v.co.x *= max(0.05, 1 - k ** 1.6 * (1.0 - 0.15 * z))
            v.co.z += k * k * 0.5 * z
        if y < -0.85:
            v.co.x *= 1 - ((-y - 0.85) / 0.15) * 0.25
        v.co.x *= 0.55 + 0.45 * min(1, z * 2.2)  # fundo arredondado
    mesh = bpy.data.meshes.new("casco")
    bm.to_mesh(mesh)
    bm.free()
    hull = bpy.data.objects.new("casco", mesh)
    bpy.context.collection.objects.link(hull)
    hull.location = (0, 0, H_ / 2 - 0.55)
    sub = hull.modifiers.new("sub", "SUBSURF")
    sub.levels = sub.render_levels = 1
    for p in mesh.polygons:
        p.use_smooth = True
    hm = bpy.data.materials.new("casco")
    b = _bsdf(hm)
    nt = hm.node_tree
    geo = nt.nodes.new("ShaderNodeNewGeometry")
    sep = nt.nodes.new("ShaderNodeSeparateXYZ")
    nt.links.new(geo.outputs["Position"], sep.inputs[0])
    ramp = nt.nodes.new("ShaderNodeValToRGB")
    mr = nt.nodes.new("ShaderNodeMapRange")
    mr.inputs["From Min"].default_value = -0.6
    mr.inputs["From Max"].default_value = 1.2
    nt.links.new(sep.outputs["Z"], mr.inputs["Value"])
    nt.links.new(mr.outputs["Result"], ramp.inputs["Fac"])
    ramp.color_ramp.interpolation = "CONSTANT"
    ramp.color_ramp.elements[0].color = (0.35, 0.03, 0.02, 1)
    ramp.color_ramp.elements[1].position = 0.32
    ramp.color_ramp.elements[1].color = (0.02, 0.025, 0.03, 1)
    e = ramp.color_ramp.elements.new(0.3)
    e.color = (0.8, 0.8, 0.78, 1)
    nt.links.new(ramp.outputs["Color"], b.inputs["Base Color"])
    b.inputs["Roughness"].default_value = 0.45
    assign(hull, hm)
    parts = [hull]
    deck = mat_basic("conves", (0.25, 0.08, 0.05), 0.7)
    parts.append(box("conves", (W_ * 0.96, L_ * 0.8, 0.06), (0, -0.4, 1.06), deck, 0.02))
    white = mat_basic("branco", (0.85, 0.85, 0.82), 0.35)
    glass = mat_basic("janela", (0.02, 0.03, 0.04), 0.05, emission=(1, 0.75, 0.4), strength=0.6)
    parts.append(box("ponte", (W_ * 0.9, 2.0, 1.6), (0, -5.4, 1.9), white, 0.05))
    parts.append(box("ponte2", (W_ * 1.15, 1.2, 0.7), (0, -5.4, 3.0), white, 0.04))
    parts.append(box("janelas", (W_ * 1.17, 0.05, 0.22), (0, -4.8, 3.05), glass, 0.01))
    parts.append(box("janelas2", (W_ * 0.92, 0.05, 0.18), (0, -4.39, 2.2), glass, 0.01))
    funnel = mat_basic("chamine", (0.75, 0.08, 0.05), 0.4)
    parts.append(box("chamine", (0.7, 0.9, 1.3), (0, -6.2, 3.3), funnel, 0.12))
    parts.append(box("faixa", (0.72, 0.92, 0.25), (0, -6.2, 3.6), mat_basic("amarelo", (0.9, 0.7, 0.05), 0.4), 0.06))
    colors = container_colors or [(0.55, 0.08, 0.05), (0.08, 0.22, 0.45), (0.65, 0.45, 0.1), (0.15, 0.35, 0.2)]
    cmats = [mat_basic(f"cont{i}", c, 0.55) for i, c in enumerate(colors)]
    if wood_mat:
        cmats = [wood_mat]
    for row in range(5):
        for col in (-1, 0, 1):
            for lvl in range(rnd.choice((1, 2, 2, 3))):
                parts.append(box("cont", (0.78, 1.9, 0.72), (col * 0.82, -2.8 + row * 2.0, 1.45 + lvl * 0.74),
                                 cmats[rnd.randrange(len(cmats))], 0.02))
    crane = mat_basic("guindaste", (0.85, 0.6, 0.1), 0.45)
    for y in (-1.8, 2.2):
        parts.append(box("mastro", (0.18, 0.18, 2.6), (W_ * 0.42, y, 2.3), crane, 0.03))
        parts.append(box("lanca", (0.1, 3.2, 0.1), (W_ * 0.42, y + 1.2, 3.0), crane, 0.02, rot=(math.radians(25), 0, 0)))
    root = bpy.data.objects.new("navio", None)
    bpy.context.collection.objects.link(root)
    for p in parts:
        p.parent = root
    return root


def handheld(cam, strength=0.004, scale=18.0):
    """Tremor de câmera na mão (modificador de ruído na rotação)."""
    if not cam.animation_data or not cam.animation_data.action:
        cam.keyframe_insert("rotation_euler", frame=1)
    for fc in _fcurves(cam.animation_data.action):
        if fc.data_path == "rotation_euler":
            m = fc.modifiers.new("NOISE")
            m.strength = strength * 10
            m.scale = scale
            m.phase = random.uniform(0, 100)


def text_mat_gold():
    m = bpy.data.materials.new("ouro")
    b = _bsdf(m)
    b.inputs["Base Color"].default_value = (1.0, 0.72, 0.25, 1)
    b.inputs["Metallic"].default_value = 1.0
    b.inputs["Roughness"].default_value = 0.22
    return m


def text_mat_glow(color, strength=6.0):
    return mat_basic("brilho", color, 0.3, emission=color, strength=strength)


def real_ship(length=19.0, draft_frac=0.45, wake=True):
    """Graneleiro real (Innerscene, CC0) apontando para +Y, linha d'água em z=0.

    length: comprimento final em metros de cena; draft_frac: fração da altura do
    casco abaixo d'água (calado). Devolve o vazio raiz."""
    path = os.path.join(ASSETS, "models", "bulk_carrier", "bulk_carrier.glb")
    before = set(bpy.data.objects)
    bpy.ops.import_scene.gltf(filepath=path)
    new = [o for o in bpy.data.objects if o not in before]
    meshes = [o for o in new if o.type == "MESH"]
    bpy.context.view_layer.update()
    pts = [o.matrix_world @ Vector(c) for o in meshes for c in o.bound_box]
    mnx, mxx = min(p.x for p in pts), max(p.x for p in pts)
    k = length / (mxx - mnx)
    inner = bpy.data.objects.new("navio_modelo", None)
    bpy.context.collection.objects.link(inner)
    for o in new:
        if o.parent is None:
            o.parent = inner
    # modelo: proa em +X; gira para +Y, centraliza e afunda até o calado
    inner.rotation_euler = (0, 0, math.radians(90))
    inner.scale = (k, k, k)
    inner.location = (0, -((mnx + mxx) / 2) * k, -draft_frac * 23.0 * k)
    root = bpy.data.objects.new("navio", None)
    bpy.context.collection.objects.link(root)
    inner.parent = root
    for o in meshes:  # sombra suave + materiais com um pouco de desgaste
        for slot in o.material_slots:
            m = slot.material
            if m and m.use_nodes:
                b = m.node_tree.nodes.get("Principled BSDF")
                if b and b.inputs["Roughness"].default_value < 0.35:
                    b.inputs["Roughness"].default_value = 0.45
    if wake:
        bpy.ops.mesh.primitive_plane_add(size=1, location=(0, -length * 0.9, 0.03))
        w = bpy.context.active_object
        w.name = "esteira"
        w.scale = (length * 0.22, length * 1.3, 1)
        m = bpy.data.materials.new("espuma")
        b = _bsdf(m)
        nt = m.node_tree
        tc = nt.nodes.new("ShaderNodeTexCoord")
        nz = nt.nodes.new("ShaderNodeTexNoise")
        nz.inputs["Scale"].default_value = 18
        nz.inputs["Detail"].default_value = 10
        grad = nt.nodes.new("ShaderNodeMapRange")  # some mais forte perto da popa
        sep = nt.nodes.new("ShaderNodeSeparateXYZ")
        nt.links.new(tc.outputs["Generated"], sep.inputs[0])
        nt.links.new(tc.outputs["Generated"], nz.inputs["Vector"])
        nt.links.new(sep.outputs["Y"], grad.inputs["Value"])
        side = nt.nodes.new("ShaderNodeMath")
        side.operation = "PINGPONG"
        side.inputs[1].default_value = 0.5
        nt.links.new(sep.outputs["X"], side.inputs[0])
        mul = nt.nodes.new("ShaderNodeMath")
        mul.operation = "MULTIPLY"
        nt.links.new(grad.outputs["Result"], mul.inputs[0])
        nt.links.new(side.outputs[0], mul.inputs[1])
        mul2 = nt.nodes.new("ShaderNodeMath")
        mul2.operation = "MULTIPLY"
        nt.links.new(mul.outputs[0], mul2.inputs[0])
        nt.links.new(nz.outputs["Fac"], mul2.inputs[1])
        ramp = nt.nodes.new("ShaderNodeValToRGB")
        ramp.color_ramp.elements[0].position = 0.12
        ramp.color_ramp.elements[1].position = 0.35
        nt.links.new(mul2.outputs[0], ramp.inputs["Fac"])
        b.inputs["Base Color"].default_value = (0.9, 0.93, 0.95, 1)
        b.inputs["Roughness"].default_value = 0.8
        _inp(b, "Alpha").default_value = 1.0
        nt.links.new(ramp.outputs["Color"], _inp(b, "Alpha"))
        _set(m, "blend_method", "HASHED")
        assign(w, m)
        w.parent = root
    return root
