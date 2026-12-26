"""Pictures of the case with Blender, no window:
    /Applications/Blender.app/Contents/MacOS/Blender -b -P render.py -- <view> <out.png> [samples]
views: front, back, section, exploded, under, top, lid (the lid alone from below, with the O-rings in their seats),
       bracket (mic board in its bracket, from above, no lid), bracket_under (the same from below),
       lock (lid from below with mic board, bracket and lock ring in it)
JARVIS_SPEAKER=4inch in front: the version for the 108 mm speaker, from out_4inch/ (front, back, section, exploded, under)
"""
import math
import os
import sys

import bpy
from mathutils import Vector

args = sys.argv[sys.argv.index("--") + 1:]
VIEW, OUTFILE = args[0], args[1]
SAMPLES = int(args[2]) if len(args) > 2 else 48
HERE = os.path.dirname(os.path.abspath(__file__))
BIG = os.environ.get("JARVIS_SPEAKER") == "4inch"             # the taller body for the 108 mm speaker
SRC = os.path.join(HERE, "out_4inch" if BIG else "out", "section" if VIEW == "section" else "assembly")

bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene


def material(name, color, rough=0.5, metal=0.0, emit=None, strength=0.0, alpha=1.0):
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    b = m.node_tree.nodes["Principled BSDF"]
    b.inputs["Base Color"].default_value = (*color, 1)
    b.inputs["Roughness"].default_value = rough
    b.inputs["Metallic"].default_value = metal
    if emit:
        b.inputs["Emission Color"].default_value = (*emit, 1)
        b.inputs["Emission Strength"].default_value = strength
    if alpha < 1:
        b.inputs["Alpha"].default_value = alpha
    return m


BLACK = material("black pla", (0.02, 0.02, 0.023), 0.55)
ORANGE = os.environ.get("JARVIS_GLOW") == "orange"            # the ring as it looks when idle
LIT = (1.0, 0.16, 0.0) if ORANGE else (0.15, 0.55, 1.0)
GLOW = material("clear pla lit", (0.35, 0.07, 0.0) if ORANGE else (0.75, 0.9, 1.0), 0.35, emit=LIT, strength=1.6 if ORANGE else 2.5)   # a dark base: the lamps wash a light one out
CLOSE = VIEW in ("lid", "bracket", "bracket_under", "lock")
ONLY = {"lock": ("lid", "mic_bracket", "lock_ring", "x_array", "x_mic_orings"), "lid": ("lid", "x_orings", "x_mic_orings"),
        "bracket": ("mic_bracket", "x_array", "x_leds", "x_orings", "x_mic_orings"),
        "bracket_under": ("mic_bracket", "x_array", "lock_ring")}.get(VIEW)
MATS = {
    "light_ring": GLOW,
    "x_pi": material("pi", (0.02, 0.22, 0.08), 0.5), "x_hat": material("hat", (0.03, 0.26, 0.12), 0.5),
    "x_array": material("array", (0.02, 0.3, 0.14), 0.5), "x_leds": material("led", (1, 1, 1), 0.3, emit=LIT if ORANGE else (0.2, 0.6, 1.0), strength=30),
    "x_standoffs": material("nylon", (0.85, 0.85, 0.8), 0.6), "x_speaker": material("speaker frame", (0.06, 0.06, 0.065), 0.35, 0.6),
    "x_basket": material("steel", (0.55, 0.56, 0.58), 0.3, 0.9),
    "x_orings": material("rubber", (0.5, 0.05, 0.03) if CLOSE else (0.015, 0.015, 0.015), 0.6),   # red in the close-ups, to tell them from the lid
    "x_cone": material("cone", (0.03, 0.03, 0.03), 0.25),
}
MATS["x_mic_orings"] = MATS["x_orings"]
if VIEW in ("bracket", "bracket_under", "lock"):
    MATS["lock_ring"] = material("lock ring", (0.75, 0.42, 0.12), 0.5)
    MATS["mic_bracket"] = material("bracket", (0.55, 0.56, 0.6), 0.5)       # grey here only, so it shows; it is printed black
LIFT = {}
if VIEW == "exploded":
    LIFT = {"feet": 0, "x_speaker": 26, "x_basket": 26, "x_cone": 26, "body_lower": 62, "body_upper": 122, "x_pi": 160, "x_hat": 160,
            "x_standoffs": 160, "lock_ring": 164, "mic_bracket": 174, "x_array": 184, "x_leds": 184, "x_orings": 194, "x_mic_orings": 194, "lid": 204, "light_ring": 226, "button": 246}
PLUG = material("plug", (0.75, 0.75, 0.78), 0.5)
for n in ("x_plug_usbc", "x_plug_hdmi", "x_plug_net"):
    MATS[n] = PLUG
SKIP = set() if VIEW in ("back", "section") else set(MATS) & {"x_plug_usbc", "x_plug_hdmi", "x_plug_net"}

for f in sorted(os.listdir(SRC)):
    name = f[:-4]
    if not f.endswith(".stl") or name in SKIP or (ONLY and name not in ONLY):
        continue
    bpy.ops.wm.stl_import(filepath=os.path.join(SRC, f))
    o = bpy.context.selected_objects[0]
    o.name = name
    o.data.materials.append(MATS.get(name, BLACK))
    o.location.z += LIFT.get(name, 0)
    bpy.context.view_layer.objects.active = o
    try:
        bpy.ops.object.shade_auto_smooth(angle=math.radians(35))
    except Exception:
        pass

# table, light, camera
bpy.ops.mesh.primitive_plane_add(size=6000, location=(0, 0, 0 if VIEW not in ("under", "lid", "bracket_under", "lock") else -400))
bpy.context.object.data.materials.append(material("table", (0.78, 0.76, 0.72), 0.6))
world = bpy.data.worlds.new("w")
world.use_nodes = True
world.node_tree.nodes["Background"].inputs[0].default_value = (0.9, 0.9, 0.92, 1)
world.node_tree.nodes["Background"].inputs[1].default_value = 0.35
scene.world = world


def lamp(loc, energy, size):
    d = bpy.data.lights.new("l", "AREA")
    d.energy, d.size = energy, size
    o = bpy.data.objects.new("l", d)
    o.location = loc
    o.rotation_euler = (Vector((0, 0, 60)) - Vector(loc)).to_track_quat("-Z", "Y").to_euler()
    scene.collection.objects.link(o)


CAM = {  # position, look at, lens
    "front": ((-330, 330, 230), (0, 0, 52), 70), "back": ((300, -360, 170), (0, 0, 58), 70),
    "section": ((150, -430, 190), (0, 0, 56), 70), "exploded": ((-720, 720, 540), (0, 0, 150), 62),
    "under": ((-260, 300, -210), (0, 0, 40), 70), "top": ((-1, 1, 620), (0, 0, 100), 85),
    "lock": ((-150, 170, -70), (0, 0, 108), 60), "lid": ((-88, 96, 62), (-14, 12, 112), 60),
    "bracket": ((-84, 64, 150), (-37, 21, 108), 60), "bracket_under": ((-95, 105, 30), (-8, 8, 108), 60),
}[VIEW]
if VIEW in ("under", "lid", "bracket_under", "lock"):
    lamp((-300, 200, -300), 3e6 if VIEW == "under" else 1.2e7, 400)
    lamp((300, 300, -100), 1.5e6, 400)
else:
    lamp((-420, 150, 420), 3.2e6, 500)
    lamp((450, -350, 260), 1.6e6, 500)
    lamp((100, 520, 120), 1.2e6, 400)
cd = bpy.data.cameras.new("c")
cd.lens, cd.clip_start, cd.clip_end = CAM[2], 10, 20000
cam = bpy.data.objects.new("c", cd)
if BIG:                                                      # 51 mm taller: aim higher, stand further back
    CAM = (tuple(1.2 * c for c in CAM[0]), (CAM[1][0], CAM[1][1], CAM[1][2] + 26), CAM[2])
cam.location = CAM[0]
cam.rotation_euler = (Vector(CAM[1]) - Vector(CAM[0])).to_track_quat("-Z", "Y").to_euler()
scene.collection.objects.link(cam)
scene.camera = cam
scene.render.engine = "CYCLES"
scene.cycles.samples = SAMPLES
scene.cycles.use_denoising = True
scene.render.resolution_x, scene.render.resolution_y = 1400, 1050
scene.render.filepath = OUTFILE
scene.view_settings.view_transform = "AgX"
scene.view_settings.look = "AgX - Medium High Contrast"
bpy.ops.render.render(write_still=True)
