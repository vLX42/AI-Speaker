"""The speaker on a shelf in a living room, with Blender, no window. Writes light passes, not a finished picture:
    /Applications/Blender.app/Contents/MacOS/Blender -b -P render_room.py -- <folder> <size %> <samples> <preview|final>
"static" is the room with the ring dark. "led00" .. "led11" are the light of one LED each, white, everything else
off ("all" in a preview: the twelve at once). room_lights.py adds them up with the colours the real LED code gives.
Everything in the room is made here, nothing is downloaded.
JARVIS_SPEAKER=4inch in front: the version for the 108 mm speaker, from out_4inch/."""
import json
import math
import os
import sys

import bpy
import numpy as np
from mathutils import Vector

args = sys.argv[sys.argv.index("--") + 1:]
OUT, PCT, SAMPLES, MODE = args[0], int(args[1]), int(args[2]), args[3]
HERE = os.path.dirname(os.path.abspath(__file__))
BIG = os.environ.get("JARVIS_SPEAKER") == "4inch"             # the taller body for the 108 mm speaker
SRC = os.path.join(HERE, "out_4inch" if BIG else "out", "assembly")
UP = 51.0 if BIG else 0.0          # mm: everything above the speaker's room sits this much higher
TOP = json.load(open(os.path.join(os.path.dirname(SRC), "report.json")))["levels"]["top"]     # mm, the lid's top face
MM = 0.001
TURN = math.radians(-42)           # the speaker's front faces the camera: the niche points back right, the network plug back left
WALL_Y = -0.190
os.makedirs(OUT, exist_ok=True)

bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene


# ---------------------------------------------------------------- small helpers
def new_mat(name, color=None, rough=None, metal=None):
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    nt = m.node_tree
    b = nt.nodes["Principled BSDF"]
    if color is not None:
        b.inputs["Base Color"].default_value = (*color, 1)
    if rough is not None:
        b.inputs["Roughness"].default_value = rough
    if metal is not None:
        b.inputs["Metallic"].default_value = metal
    return m, nt, b


def node(nt, kind, **props):
    n = nt.nodes.new(kind)
    for k, v in props.items():
        setattr(n, k, v)
    return n


def math_node(nt, op, a, b=None):
    n = node(nt, "ShaderNodeMath", operation=op)
    for i, v in enumerate((a, b)):
        if v is None:
            continue
        if isinstance(v, (int, float)):
            n.inputs[i].default_value = v
        else:
            nt.links.new(v, n.inputs[i])
    return n.outputs[0]


def noise(nt, vec, scale, detail=2.0, rough=0.5, mapping=None):
    if mapping:
        mp = node(nt, "ShaderNodeMapping")
        mp.inputs["Scale"].default_value = mapping
        nt.links.new(vec, mp.inputs["Vector"])
        vec = mp.outputs[0]
    n = node(nt, "ShaderNodeTexNoise")
    n.inputs["Scale"].default_value, n.inputs["Detail"].default_value, n.inputs["Roughness"].default_value = scale, detail, rough
    nt.links.new(vec, n.inputs["Vector"])
    return n


def bump(nt, b, height, strength, distance):
    n = node(nt, "ShaderNodeBump")
    n.inputs["Strength"].default_value, n.inputs["Distance"].default_value = strength, distance
    nt.links.new(height, n.inputs["Height"])
    nt.links.new(n.outputs[0], b.inputs["Normal"])


def mesh_obj(name, verts, faces, mat, smooth=False, uvs=None, parent=None):
    me = bpy.data.meshes.new(name)
    me.from_pydata([tuple(v) for v in verts], [], [tuple(f) for f in faces])
    if uvs is not None:
        layer = me.uv_layers.new(name="UVMap")
        for loop in me.loops:
            layer.data[loop.index].uv = uvs[loop.vertex_index]
    me.update()
    if smooth:
        me.polygons.foreach_set("use_smooth", [True] * len(me.polygons))
    o = bpy.data.objects.new(name, me)
    o.data.materials.append(mat)
    scene.collection.objects.link(o)
    if parent:
        o.parent = parent
    return o


def box(name, size, loc, mat, bevel=0.0015, parent=None, rot=(0, 0, 0)):
    sx, sy, sz = (s / 2 for s in size)
    v = [(x, y, z) for x in (-sx, sx) for y in (-sy, sy) for z in (-sz, sz)]
    f = [(0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)]
    o = mesh_obj(name, v, f, mat, parent=parent)
    o.location, o.rotation_euler = loc, rot
    if bevel:
        m = o.modifiers.new("bevel", "BEVEL")
        m.width, m.segments = bevel, 3
        o.data.polygons.foreach_set("use_smooth", [True] * 6)
        try:
            o.data.set_sharp_from_angle(angle=math.radians(40))
        except Exception:
            pass
    return o


def lathe(name, profile, mat, loc, seg=72):
    verts, faces = [], []
    for r, z in profile:
        verts += [(r * math.cos(2 * math.pi * k / seg), r * math.sin(2 * math.pi * k / seg), z) for k in range(seg)]
    for i in range(len(profile) - 1):
        for k in range(seg):
            a, b = i * seg + k, i * seg + (k + 1) % seg
            faces.append((a, b, b + seg, a + seg))
    o = mesh_obj(name, verts, faces, mat, smooth=True)
    o.location = loc
    o.modifiers.new("sub", "SUBSURF").levels = 2
    o.modifiers["sub"].render_levels = 2
    return o


def empty(name, loc=(0, 0, 0), rot=(0, 0, 0), scale=1.0):
    e = bpy.data.objects.new(name, None)
    e.location, e.rotation_euler, e.scale = loc, rot, (scale,) * 3
    scene.collection.objects.link(e)
    return e


# ---------------------------------------------------------------- the speaker
def pla():
    """Black PLA as it comes off the printer: satin, faint bands along the layers, a fine grain on the face that lay on the bed."""
    m, nt, b = new_mat("black pla", (0.022, 0.022, 0.024), 0.42)
    tc = node(nt, "ShaderNodeTexCoord")
    bands = noise(nt, tc.outputs["Object"], 1.0, 2.0, 0.5, mapping=(0.006, 0.006, 0.75))
    grain = noise(nt, tc.outputs["Object"], 1.3, 3.0, 0.75)              # the printer's textured plate, as on the real lid
    nz = node(nt, "ShaderNodeSeparateXYZ")
    nt.links.new(tc.outputs["Normal"], nz.inputs[0])
    flat = node(nt, "ShaderNodeMapRange")
    flat.inputs[1].default_value, flat.inputs[2].default_value = 0.75, 0.95
    nt.links.new(math_node(nt, "ABSOLUTE", nz.outputs[2]), flat.inputs[0])
    mix = node(nt, "ShaderNodeMix", data_type="FLOAT")
    nt.links.new(flat.outputs[0], mix.inputs[0])
    nt.links.new(bands.outputs[0], mix.inputs[2])
    nt.links.new(grain.outputs[0], mix.inputs[3])
    bump(nt, b, mix.outputs[0], 0.22, 0.00025)
    nt.links.new(math_node(nt, "ADD", math_node(nt, "MULTIPLY", flat.outputs[0], 0.6), 0.22), nt.nodes["Bump"].inputs["Strength"])
    nt.links.new(math_node(nt, "ADD", math_node(nt, "MULTIPLY", mix.outputs[0], 0.16), 0.34), b.inputs["Roughness"])
    return m


def ring_mat():
    """The clear ring. Its light is one LED's share: the LED itself, a bright point seen through the plastic, and a soft
    glow round it in the direction in `aim`. Or the whole ring at once."""
    m, nt, b = new_mat("clear pla", (0.42, 0.40, 0.38), 0.32)
    b.inputs["Coat Weight"].default_value = 0.3
    tc = node(nt, "ShaderNodeTexCoord")
    flat = node(nt, "ShaderNodeVectorMath", operation="MULTIPLY")
    flat.inputs[1].default_value = (1, 1, 0)
    nt.links.new(tc.outputs["Object"], flat.inputs[0])
    nrm = node(nt, "ShaderNodeVectorMath", operation="NORMALIZE")
    nt.links.new(flat.outputs[0], nrm.inputs[0])
    aim = node(nt, "ShaderNodeCombineXYZ")
    dot = node(nt, "ShaderNodeVectorMath", operation="DOT_PRODUCT")
    nt.links.new(nrm.outputs[0], dot.inputs[0])
    nt.links.new(aim.outputs[0], dot.inputs[1])
    ang = math_node(nt, "ARCCOSINE", math_node(nt, "MINIMUM", dot.outputs["Value"], 1.0))
    spot = math_node(nt, "EXPONENT", math_node(nt, "MULTIPLY", math_node(nt, "POWER", math_node(nt, "DIVIDE", ang, math.radians(12)), 2.0), -1.0))
    where = node(nt, "ShaderNodeVectorMath", operation="SCALE")
    where.inputs["Scale"].default_value = 41.3                                             # mm from the middle to the LEDs
    nt.links.new(aim.outputs[0], where.inputs[0])
    off = node(nt, "ShaderNodeVectorMath", operation="DISTANCE")
    nt.links.new(flat.outputs[0], off.inputs[0])
    nt.links.new(where.outputs[0], off.inputs[1])
    point = math_node(nt, "EXPONENT", math_node(nt, "MULTIPLY", math_node(nt, "POWER", math_node(nt, "DIVIDE", off.outputs["Value"], 1.7), 2.0), -1.0))
    spot = math_node(nt, "ADD", math_node(nt, "MULTIPLY", spot, 0.28), math_node(nt, "MULTIPLY", point, 7.0))
    far = node(nt, "ShaderNodeVectorMath", operation="LENGTH")                             # the lines the nozzle left, round and round
    nt.links.new(flat.outputs[0], far.inputs[0])
    bump(nt, b, math_node(nt, "SINE", math_node(nt, "MULTIPLY", far.outputs["Value"], 2 * math.pi / 0.8)), 0.35, 0.0001)
    whole = node(nt, "ShaderNodeValue")
    power = node(nt, "ShaderNodeValue")
    nt.links.new(math_node(nt, "MULTIPLY", math_node(nt, "MAXIMUM", spot, whole.outputs[0]), power.outputs[0]), b.inputs["Emission Strength"])
    b.inputs["Emission Color"].default_value = (1, 1, 1, 1)
    return m, aim, whole.outputs[0], power.outputs[0]


PLA = pla()
RING, AIM, WHOLE, POWER = ring_mat()
PLUG, _, _ = new_mat("plug", (0.02, 0.02, 0.022), 0.3)
INSIDE, _, _ = new_mat("inside", (0.02, 0.03, 0.02), 0.6)
root = empty("speaker", rot=(0, 0, TURN), scale=MM)
for f in sorted(os.listdir(SRC)):
    name = f[:-4]
    if not f.endswith(".stl"):
        continue
    bpy.ops.wm.stl_import(filepath=os.path.join(SRC, f))
    o = bpy.context.selected_objects[0]
    o.name = name
    o.data.materials.append(RING if name == "light_ring" else PLUG if "plug" in name else INSIDE if name.startswith("x_") else PLA)
    bpy.context.view_layer.objects.active = o
    try:
        bpy.ops.object.shade_auto_smooth(angle=math.radians(35))
    except Exception:
        pass
    if "plug" in name:
        bv = o.modifiers.new("bevel", "BEVEL")
        bv.width, bv.segments = 1.4, 3
    o.parent = root


STEEL, _, _ = new_mat("steel", (0.60, 0.60, 0.61), 0.28, 1.0)
HOLE, _, _ = new_mat("hex hole", (0.01, 0.01, 0.01), 0.6)
for a in (60, 180, 300):                                    # the lid's three screws, M3 socket heads
    x, y, z = 60.5 * math.cos(math.radians(a)), 60.5 * math.sin(math.radians(a)), TOP - 0.65
    for nm, r, h, seg, mat in (("screw", 2.75, 3.0, 48, STEEL), ("hex", 1.45, 0.05, 6, HOLE)):
        bpy.ops.mesh.primitive_cylinder_add(radius=r, depth=h, vertices=seg, location=(x, y, z + (1.5 if nm == "screw" else 3.02)))
        o = bpy.context.object
        o.name = f"{nm} {a}"
        o.data.materials.append(mat)
        if nm == "screw":
            bv = o.modifiers.new("bevel", "BEVEL")
            bv.width, bv.segments = 0.35, 3
        o.parent = root


def S(x, y, z):
    """A point given in the speaker's own millimetres, as a point in the room (still millimetres)."""
    c, s = math.cos(TURN), math.sin(TURN)
    return np.array([x * c - y * s, x * s + y * c, z])


# ---------------------------------------------------------------- braided cables
def braid_images(name, base, fleck, n=4, size=256):
    """One tile of a braid: strands crossing at 45 degrees, over and under. Returns colour and height pictures."""
    v, u = np.meshgrid((np.arange(size) + 0.5) / size, (np.arange(size) + 0.5) / size, indexing="ij")
    p, q = (u + v) * n, (u - v) * n
    a, b, ia, ib = p % 1, q % 1, np.floor(p), np.floor(q)
    ha, hb = np.sin(np.pi * a), np.sin(np.pi * b)
    a_over = (ia + ib) % 2 == 0
    is_a = np.where(a_over, ha >= 0.55 * hb, 0.55 * ha > hb)
    h = np.where(a_over, np.maximum(ha, 0.55 * hb), np.maximum(hb, 0.55 * ha))
    h = h * (0.82 + 0.18 * np.sin(2 * np.pi * 3 * np.where(is_a, a, b)) ** 2)              # the threads in a strand
    marked = np.where(is_a, ia % n == 0, ib % n == 2)                                    # some strands in the second colour
    col = np.where(marked[..., None], np.array(fleck), np.array(base)) * (0.45 + 0.55 * h[..., None])
    out = []
    for tag, rgb, space in (("colour", col, "sRGB"), ("height", np.repeat(h[..., None], 3, 2), "Non-Color")):
        img = bpy.data.images.new(f"{name} {tag}", size, size, alpha=False)
        img.colorspace_settings.name = space
        img.pixels.foreach_set(np.dstack([rgb, np.ones((size, size))]).astype(np.float32).ravel())
        img.pack()
        out.append(img)
    return out


def braid_mat(name, base, fleck):
    m, nt, b = new_mat(name, rough=0.72)
    b.inputs["Sheen Weight"].default_value = 0.35
    col_img, h_img = braid_images(name, base, fleck)
    uv = node(nt, "ShaderNodeTexCoord")
    col, h = node(nt, "ShaderNodeTexImage", image=col_img), node(nt, "ShaderNodeTexImage", image=h_img)
    for t in (col, h):
        nt.links.new(uv.outputs["UV"], t.inputs["Vector"])
    nt.links.new(col.outputs["Color"], b.inputs["Base Color"])
    bump(nt, b, h.outputs["Color"], 0.9, 0.0004)
    return m


def spline(pts, step=1.5):
    """A smooth line through the points (centripetal Catmull-Rom: no loops, no overshoot), a point every `step` mm."""
    p = np.array(pts, float)
    p = np.vstack([2 * p[0] - p[1], p, 2 * p[-1] - p[-2]])
    out = []
    for i in range(1, len(p) - 2):
        p0, p1, p2, p3 = p[i - 1:i + 3]
        t0 = 0.0
        t1 = t0 + np.linalg.norm(p1 - p0) ** 0.5
        t2 = t1 + np.linalg.norm(p2 - p1) ** 0.5
        t3 = t2 + np.linalg.norm(p3 - p2) ** 0.5
        for t in np.linspace(t1, t2, max(2, int(np.linalg.norm(p2 - p1) / step)), endpoint=False):
            a1 = (t1 - t) / (t1 - t0) * p0 + (t - t0) / (t1 - t0) * p1
            a2 = (t2 - t) / (t2 - t1) * p1 + (t - t1) / (t2 - t1) * p2
            a3 = (t3 - t) / (t3 - t2) * p2 + (t - t2) / (t3 - t2) * p3
            b1 = (t2 - t) / (t2 - t0) * a1 + (t - t0) / (t2 - t0) * a2
            b2 = (t3 - t) / (t3 - t1) * a2 + (t - t1) / (t3 - t1) * a3
            out.append((t2 - t) / (t2 - t1) * b1 + (t - t1) / (t2 - t1) * b2)
    out.append(p[-2])
    return np.array(out)


def sweep(name, path, radius, mat, seg=20):
    """A round tube along a path (millimetres). radius: one number, or one per point. The braid tile goes twice round."""
    path = np.asarray(path, float)
    n = len(path)
    rad = np.full(n, radius, float) if np.isscalar(radius) else np.asarray(radius, float)
    tan = np.gradient(path, axis=0)
    tan /= np.linalg.norm(tan, axis=1)[:, None]
    nor = np.zeros_like(path)
    start = np.cross(tan[0], np.cross([0, 0, 1.0], tan[0]))
    nor[0] = start / np.linalg.norm(start) if np.linalg.norm(start) > 1e-6 else [1.0, 0, 0]
    for i in range(1, n):
        v = nor[i - 1] - tan[i] * np.dot(nor[i - 1], tan[i])
        nor[i] = v / np.linalg.norm(v)
    bi = np.cross(tan, nor)
    along = np.concatenate([[0], np.cumsum(np.linalg.norm(np.diff(path, axis=0), axis=1))])
    tile = math.pi * 2 * float(np.median(rad)) / 2
    verts, uvs, faces = [], [], []
    for i in range(n):
        for k in range(seg + 1):
            a = 2 * math.pi * k / seg
            verts.append((path[i] + rad[i] * (math.cos(a) * nor[i] + math.sin(a) * bi[i])) * MM)
            uvs.append((along[i] / tile, 2.0 * k / seg))
    for i in range(n - 1):
        for k in range(seg):
            a = i * (seg + 1) + k
            faces.append((a, a + 1, a + seg + 2, a + seg + 1))
    return mesh_obj(name, verts, faces, mat, smooth=True, uvs=uvs)


def cable(name, start, heading, radius, mat, on_shelf, relief=5.0):
    """From a plug's outer end: a strain relief, a short straight piece, a droop to the shelf, then along the shelf."""
    d = np.array(heading) / np.linalg.norm(heading)
    z0 = start[2]
    first = np.array(on_shelf[0] + (radius,), float)
    r1, r2 = 26.0, 24.0                                             # the bend out of the plug, and the bend onto the shelf
    top = start + 16 * d
    drop = [start, start + 8 * d, top] + [top + r1 * math.sin(a) * d + [0, 0, -r1 * (1 - math.cos(a))] for a in np.radians([30, 60, 90])]
    foot = top + r1 * d
    e = first - foot
    e[2] = 0
    e /= np.linalg.norm(e)
    drop += [np.array([foot[0], foot[1], radius + r2]) + r2 * (1 - math.cos(a)) * e + [0, 0, -r2 * math.sin(a)] for a in np.radians([0, 30, 60, 90])]
    path = spline(drop + [np.array(p + (radius,), float) for p in on_shelf])
    sweep(name, path, radius, mat)
    grip = spline([start - 1.0 * d, start + 6 * d, start + 13 * d], 1.0)
    sweep(name + " relief", grip, np.linspace(relief, radius + 0.5, len(grip)), PLUG)


c, s = math.cos(TURN), math.sin(TURN)
BACK, SIDE = (s, -c, 0), (c, s, 0)                                # where the niche and the network funnel point, in the room
cable("usb-c", S(-21.3, -58.0, 84.1 + UP), BACK, 2.0, braid_mat("braid sand", (0.50, 0.44, 0.34), (0.12, 0.11, 0.10)),
      [(-126, -128), (-170, -160), (-255, -166), (-460, -166)], relief=3.6)                           # these two go behind the books
cable("hdmi", S(-6.5, -62.0, 83.9 + UP), BACK, 3.3, braid_mat("braid charcoal", (0.045, 0.045, 0.05), (0.30, 0.30, 0.32)),
      [(-98, -150), (-135, -178), (-235, -182), (-460, -182)], relief=5.0)
cable("network", S(92.5, 17.7, 88.6 + UP), SIDE, 2.8, braid_mat("braid rust", (0.42, 0.10, 0.035), (0.08, 0.05, 0.04)),
      [(178, -122), (235, -132), (320, -134), (450, -130), (760, -132)], relief=5.5)                  # this one runs off along the wall


# ---------------------------------------------------------------- the room
def wood():
    m, nt, b = new_mat("oak", rough=0.42)
    b.inputs["Coat Weight"].default_value = 0.08
    tc = node(nt, "ShaderNodeTexCoord")
    grain = noise(nt, tc.outputs["Object"], 5.0, 8.0, 0.62, mapping=(1.1, 16.0, 16.0))
    grain.inputs["Distortion"].default_value = 0.7
    fibre = noise(nt, tc.outputs["Object"], 40.0, 3.0, 0.5, mapping=(1.0, 60.0, 60.0))
    ramp = node(nt, "ShaderNodeValToRGB")
    ramp.color_ramp.elements[0].position, ramp.color_ramp.elements[0].color = 0.32, (0.21, 0.115, 0.05, 1)
    ramp.color_ramp.elements[1].position, ramp.color_ramp.elements[1].color = 0.72, (0.47, 0.30, 0.15, 1)
    both = math_node(nt, "ADD", math_node(nt, "MULTIPLY", grain.outputs[0], 0.8), math_node(nt, "MULTIPLY", fibre.outputs[0], 0.2))
    nt.links.new(both, ramp.inputs[0])
    nt.links.new(ramp.outputs[0], b.inputs["Base Color"])
    bump(nt, b, both, 0.25, 0.0004)
    return m


def paint():
    m, nt, b = new_mat("wall", (0.30, 0.345, 0.29), 0.88)
    tc = node(nt, "ShaderNodeTexCoord")
    bump(nt, b, noise(nt, tc.outputs["Object"], 260.0, 4.0, 0.6).outputs[0], 0.25, 0.0006)
    return m


def art():
    m, nt, b = new_mat("print", rough=0.6)
    tc = node(nt, "ShaderNodeTexCoord")
    shapes = noise(nt, tc.outputs["Object"], 5.5, 0.0, 0.5)
    ramp = node(nt, "ShaderNodeValToRGB")
    ramp.color_ramp.interpolation = "CONSTANT"
    for i, (pos, col) in enumerate([(0.0, (0.80, 0.74, 0.62)), (0.44, (0.62, 0.22, 0.09)), (0.52, (0.80, 0.52, 0.18)), (0.60, (0.20, 0.27, 0.20))]):
        e = ramp.color_ramp.elements[i] if i < 2 else ramp.color_ramp.elements.new(pos)
        e.position, e.color = pos, (*col, 1)
    nt.links.new(shapes.outputs[0], ramp.inputs[0])
    nt.links.new(ramp.outputs[0], b.inputs["Base Color"])
    return m


shelf = box("shelf", (2.4, 0.345, 0.036), (0.2, WALL_Y + 0.1725, -0.018), wood(), bevel=0.003)
wall = box("wall", (5.0, 0.05, 3.0), (0.2, WALL_Y - 0.025, 0.6), paint(), bevel=0)

# three books lying in a stack to the right, a vase on top
z = 0.0
for i, (thick, col, turn, dx) in enumerate([(0.034, (0.035, 0.085, 0.07), 3, 0.0), (0.027, (0.40, 0.12, 0.05), -4, 0.012), (0.021, (0.62, 0.55, 0.42), 2, -0.006)]):
    cover, nt, b = new_mat(f"cloth {i}", col, 0.8)
    b.inputs["Sheen Weight"].default_value = 0.4
    tc = node(nt, "ShaderNodeTexCoord")
    bump(nt, b, noise(nt, tc.outputs["Object"], 900.0, 2.0, 0.5).outputs[0], 0.3, 0.0002)
    pages, nt, b = new_mat(f"pages {i}", (0.78, 0.74, 0.64), 0.75)
    tc = node(nt, "ShaderNodeTexCoord")
    bump(nt, b, noise(nt, tc.outputs["Object"], 1.0, 1.0, 0.5, mapping=(4.0, 4.0, 2600.0)).outputs[0], 0.5, 0.0002)
    book = empty(f"book {i}", (-0.268 + dx, -0.072, z), (0, 0, math.radians(turn)))
    L, W = 0.245 - 0.012 * i, 0.168 - 0.008 * i
    box("lower", (L, W, 0.0026), (0, 0, 0.0013), cover, 0.0008, book)
    box("upper", (L, W, 0.0026), (0, 0, thick - 0.0013), cover, 0.0008, book)
    box("spine", (L, 0.0026, thick), (0, W / 2 - 0.0013, thick / 2), cover, 0.0008, book)
    box("pages", (L - 0.008, W - 0.007, thick - 0.0052), (0, -0.0022, thick / 2), pages, 0.0004, book)
    z += thick
glaze, nt, b = new_mat("glaze", rough=0.5)
tc = node(nt, "ShaderNodeTexCoord")
speck = noise(nt, tc.outputs["Object"], 700.0, 0.0, 0.5)
ramp = node(nt, "ShaderNodeValToRGB")
ramp.color_ramp.elements[0].position, ramp.color_ramp.elements[0].color = 0.28, (0.12, 0.09, 0.07, 1)
ramp.color_ramp.elements[1].position, ramp.color_ramp.elements[1].color = 0.34, (0.66, 0.61, 0.53, 1)
nt.links.new(speck.outputs[0], ramp.inputs[0])
nt.links.new(ramp.outputs[0], b.inputs["Base Color"])
lathe("vase", [(0.0, 0.0), (0.034, 0.0), (0.046, 0.022), (0.05, 0.058), (0.041, 0.097), (0.022, 0.126), (0.017, 0.15), (0.021, 0.162), (0.017, 0.160), (0.014, 0.15)],
      glaze, (-0.292, -0.085, z))

# a framed print leaning against the wall on the left
frame_mat, _, _ = new_mat("frame", (0.016, 0.015, 0.014), 0.38)
card, _, _ = new_mat("card", (0.80, 0.77, 0.70), 0.8)
FW, FH, lean = 0.32, 0.43, math.asin(0.028 / 0.43)
frame = empty("frame", (0.305, WALL_Y + 0.030, 0.0), (-lean, 0, math.radians(-3)))
for nm, size, loc in (("l", (0.018, 0.022, FH), (-FW / 2 + 0.009, 0, FH / 2)), ("r", (0.018, 0.022, FH), (FW / 2 - 0.009, 0, FH / 2)),
                      ("b", (FW, 0.022, 0.018), (0, 0, 0.009)), ("t", (FW, 0.022, 0.018), (0, 0, FH - 0.009))):
    box("frame " + nm, size, loc, frame_mat, 0.001, frame)
box("card", (FW - 0.03, 0.002, FH - 0.03), (0, 0.004, FH / 2), card, 0, frame)
box("print", (FW - 0.13, 0.002, FH - 0.15), (0, 0.0055, FH / 2), art(), 0, frame)


# ---------------------------------------------------------------- light and camera
def light(name, kind, loc, energy, color, size, aim=None):
    d = bpy.data.lights.new(name, kind)
    d.energy, d.color = energy, color
    if kind == "AREA":
        d.size = size
    else:
        d.shadow_soft_size = size
    o = bpy.data.objects.new(name, d)
    o.location = loc
    if aim:
        o.rotation_euler = (Vector(aim) - Vector(loc)).to_track_quat("-Z", "Y").to_euler()
    scene.collection.objects.link(o)
    return d


LAMP = light("lamp", "POINT", (-0.52, 0.42, 0.56), 26.0, (1.0, 0.62, 0.33), 0.07)                # a table lamp, out of the picture
WINDOW = light("window", "AREA", (0.9, 1.1, 0.75), 26.0, (0.62, 0.76, 1.0), 1.2, aim=(0, 0, 0.05))     # dusk through a window
world = bpy.data.worlds.new("w")
world.use_nodes = True
wn = world.node_tree
bg = wn.nodes["Background"]
try:
    exr = os.path.join(bpy.utils.system_resource("DATAFILES"), "studiolights", "world", "interior.exr")
    env = wn.nodes.new("ShaderNodeTexEnvironment")
    env.image = bpy.data.images.load(exr)
    wn.links.new(env.outputs[0], bg.inputs[0])
except Exception as e:
    print("no light map:", e)
WORLD = 0.10
scene.world = world

cd = bpy.data.cameras.new("c")
cd.lens, cd.sensor_width, cd.clip_start, cd.clip_end = 55, 36, 0.05, 50
cam = bpy.data.objects.new("c", cd)
CAM, LOOK = Vector((0.26, 0.87, 0.42)), Vector((0.02, -0.02, 0.07))
if BIG:                                                      # aim higher, stand a little further back
    CAM, LOOK = Vector((0.28, 0.95, 0.47)), Vector((0.02, -0.02, 0.092))
cam.location = CAM
cam.rotation_euler = (LOOK - CAM).to_track_quat("-Z", "Y").to_euler()
cd.dof.use_dof, cd.dof.aperture_fstop = True, 9.0
cd.dof.focus_distance = (Vector((0.03, 0.05, 0.085 + UP * MM)) - CAM).length
scene.collection.objects.link(cam)
scene.camera = cam

scene.render.engine = "CYCLES"
try:
    prefs = bpy.context.preferences.addons["cycles"].preferences
    prefs.compute_device_type = "METAL"
    prefs.get_devices()
    for dev in prefs.devices:
        dev.use = True
    scene.cycles.device = "GPU"
except Exception as e:
    print("no gpu:", e)
scene.cycles.samples = SAMPLES
scene.cycles.use_denoising = True
scene.cycles.max_bounces = 8
scene.render.use_persistent_data = True
scene.render.resolution_x, scene.render.resolution_y, scene.render.resolution_percentage = 1600, 1000, PCT
scene.render.image_settings.file_format = "OPEN_EXR"
scene.render.image_settings.color_depth = "16"


def shoot(tag, room, led=None):
    """room: the room's own lights on, ring dark. led: a direction in degrees for one LED, or "all"."""
    LAMP.energy, WINDOW.energy = (26.0, 26.0) if room else (0.0, 0.0)
    bg.inputs[1].default_value = WORLD if room else 0.0
    POWER.default_value = 0.0 if led is None else 30.0
    WHOLE.default_value = 1.0 if led == "all" else 0.0
    if isinstance(led, (int, float)):
        AIM.inputs[0].default_value, AIM.inputs[1].default_value = math.cos(math.radians(led)), math.sin(math.radians(led))
    path = os.path.join(OUT, tag + ".exr")
    scene.render.filepath = path
    bpy.ops.render.render(write_still=True)
    img = bpy.data.images.load(path)
    w, h = img.size
    px = np.empty(w * h * 4, np.float32)
    img.pixels.foreach_get(px)
    np.save(os.path.join(OUT, tag + ".npy"), px.reshape(h, w, 4)[::-1, :, :3].astype(np.float16))
    bpy.data.images.remove(img)
    os.remove(path)


shoot("static", True)
if MODE == "preview":
    shoot("all", False, "all")
else:
    for i in range(12):
        shoot(f"led{i:02d}", False, i * 30.0)
