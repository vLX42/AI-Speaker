"""Jarvis speaker case: a round, down-firing bass-reflex body with the Pi and the mic array on top.

Run (no window needed):
    cd case && /Applications/FreeCAD.app/Contents/Resources/bin/freecadcmd jarvis_case.py

Writes to case/out/:
    print/*.stl      one file per printed part, already lying the way it should be printed
    assembly/*.stl   the same parts and the electronics where they sit when assembled (for pictures)
    jarvis_case.step everything assembled, for other CAD programs
    report.json      volumes, port tuning, clearances and overlap checks

JARVIS_SPEAKER=4inch in front of that builds the case for the 108 mm speaker instead, into case/out_4inch/: another
lower body, feet and fit test. Everything from the joint up is the same, so a printed upper body and lid can stay.

Everything is driven by the numbers in P below. The speaker's numbers are read off photos with a
ruler in them, good to about a millimetre: print fit_test.stl before the big parts.

Frame: z up from the table. x along the Pi's long side towards its USB/Ethernet end, y towards its
GPIO side (so HDMI and USB-C are on the -y side). The centre of the body is the centre of the mic
array, which is the centre of the Pi's four mounting holes.
"""
import json
import math
import os
import sys

import FreeCAD as App
import Part
import MeshPart
from FreeCAD import Vector as V

P = dict(
    # --- speaker driver, read off the photos against the ruler (about +-1 mm) ---
    spk_frame_a=53.5,      # frame, its shorter side
    spk_frame_b=55.0,      # frame, its longer side (the one along the ruler in the photo)
    spk_hole_a=39.5,       # mounting holes, centre to centre across the shorter side
    spk_hole_b=47.0,       # mounting holes, centre to centre along the longer side
    spk_cutout=48.5,       # hole in the baffle the basket goes up through (basket is about 46 behind the rim)
    spk_flange=3.0,        # thickness of the frame's rim
    spk_front=2.5,         # how far the rubber surround stands out in front of the rim
    spk_rear=30.0,         # back of the rim to the back of the magnet
    spk_magnet_d=28.5,
    spk_rot=45.0,          # the frame's shorter side faces the port
    spk_corner=7.0,        # radius of the frame's corners
    # --- stack of Pi + HAT + mic array (from Seeed's photo and drawings, about +-1 mm) ---
    stack_h=26.6,          # underside of the Pi's board to where the mic board's top face is in Seeed's own stack
    head=10.0,             # from there up to the underside of the lid. These two set the height of the body.
                           # It was 6: on paper that left 1.3 mm between the lid's hooks and the USB sockets, in the printed one they touched
                           # The mic board itself no longer stands on the HAT: it hangs from the lid, joined by the flex cable only
    # --- acoustics ---
    gap=23.0,              # air under the body: the speaker hangs in it and the sound comes out of it
    baffle=5.0,
    chamber_h=44.0,        # inside height of the speaker room
    port_d=14.0,           # bore of the port. A best guess: the speaker is a small satellite that gives up below about 150 Hz,
    port_len=37.0,         # so the room is tuned a little under that, and the bore is as wide as the length allows (less wind noise)
    port_od=18.0,          # the tube is part of the lower body
    port_r=42.0, port_ang=45.0,
    back_d=0.0,            # mouth of a port in the back instead, a folded channel inside the back wall. 0: none
    back_len=0.0, back_z=0.0,     # its length, and the height of the mouth's middle
    # --- body ---
    wall=4.0, floor=4.0,
    r_flat=54.0,           # radius of the flat underside: speaker frame and port both sit on it
    r_max=75.0, r_top=68.5,
    r1=40.0, r3=14.0,      # radius of the lower curve and of the top edge
    # --- electronics room ---
    post_h=5.0,            # posts under the Pi
    led_gap=4.0,           # mic board's top face to the underside of the lid: the length of the four posts it screws onto
    lid_t=3.2,
    lid_skirt=5.0,         # how far the lid's rim comes down the side
    lap=2.5,               # overlap of lid and body
    # the seam between the two bodies, which has to be airtight: a groove in the upper one's underside, right over the lower
    # one's wall, for a bead of silicone. And an O-ring round each of the four screws, whose holes go through the floor
    seal_w=2.2, seal_d=1.5, seal_in=0.4,     # the groove's width and depth, and how far out from the wall's inner side it starts
    seal_ring_d=7.2, seal_ring_h=1.35,       # a seat for a 3.15 x 1.8 O-ring, which gets squeezed by a quarter
    mic_oring_id=5.0,      # the O-ring round each mic, squeezed between lid and board: inside diameter (the Parkside set
                           # has this size). 5.0 to 5.3 fits, a smaller one will not go round the mic and a larger
                           # one lands on the LED beside it. Same thickness as the one below
    # the O-ring the mic board rests on at each of its four screws: the smallest in a Parkside 419-piece set
    oring_id=3.15,         # inside diameter (from the box's label; the thickness is the standard one for that size, not measured)
    oring_cs=1.8,          # thickness of the cord
    oring_sq=1.4,          # what it is squeezed to between post and board
    btn_h=2.0,             # height of the push button on the mic board (not measured: such buttons are 1.6 to 2.5)
    diff_t=1.6,            # the clear ring
    # --- feet and sound deflector ---
    foot_r=47.0,           # the screws that hold them
    foot_ovals=((8.0, 13.5, 12.0), (5.0, 10.5, 10.8), (0.0, 6.8, 10.0)),   # a leg at the table, a third up, at the top: how far
                           # out from the screw its middle is, half its depth, half its width
    pad_out=11.5,          # the rubber pad's middle, out from the screw
    cone_r=30.0,
)
WIDEST = P["gap"] + P["r_max"] - P["r1"] + 2 * P["r1"] * math.sqrt(0.5) - P["r_flat"]           # height of the widest point
JOINT_UP = P["gap"] + P["baffle"] + P["chamber_h"] - WIDEST                                     # and of the joint above that
SPEAKER = os.environ.get("JARVIS_SPEAKER", "small")
if SPEAKER == "4inch":
    # A 4 inch woofer, 8 ohm, "S1063ER" on its magnet. Width measured (108 mm), depth measured (58 mm in all), the rest
    # read off photos straightened by the four holes, good to about half a millimetre. From the joint up nothing changes.
    P.update(
        spk_frame_a=108.0, spk_frame_b=108.0, spk_corner=42.0,      # a square with very round corners, 118 mm across them
        spk_hole_a=78.0, spk_hole_b=78.0,                           # photo 77.5, caliper 78.5; the frame's holes are 4.5 mm, so M3 has 0.75 to spare
        spk_cutout=104.0,                                           # the step behind the rim is about 103
        spk_flange=4.0, spk_front=4.0,                              # guesses
        spk_rear=58.0,                                              # the whole depth, to be on the safe side
        spk_magnet_d=60.0, spk_rot=0.0,
        gap=30.0, chamber_h=88.0,                                   # 63 is the least that clears the magnet: 25 mm lower, a third less air
        port_d=0.0,                                                 # no room for a port beside this frame: it is in the back,
        back_d=20.0, back_len=112.0, back_z=103.0,                  # folded against the back wall, part of the lower body. Long, so tuned
                                                                    # low (80 Hz): shorter only adds a hump at 130 to 200 Hz in a box this small
        r_flat=67.2, r1=25.0,
        foot_r=62.0, foot_ovals=((1.0, 10.0, 12.0), (0.6, 7.5, 10.8), (0.0, 5.0, 10.0)), pad_out=0.0,
        cone_r=44.0,
    )
elif SPEAKER != "small":
    sys.exit("JARVIS_SPEAKER is small or 4inch")

# fixed by the boards (Raspberry Pi 4 drawing, Seeed's DXF of the mic array and the HAT)
PI_L, PI_W, PCB = 85.0, 56.0, 1.4
PI_OX, PI_OY = -32.5, -28.0                 # Pi corner (SD card end, HDMI side) in the body frame
PI_HOLES = [(-29, -24.5), (29, -24.5), (29, 24.5), (-29, 24.5)]
MIC_R, MIC_H = 46.29, 1.10                  # port radius; mics sit in the six cut corners
MIC_ANG = [30 + 60 * k for k in range(6)]   # in the body frame
LED_R = 41.275
LED_ANG = [30 * k for k in range(12)]
# on the mic board's top face, read off Seeed's top view (scaled by the four holes, 58 x 49 mm)
BTN_X = -14.0                               # the push button: on the centre line, on the far side from the cable slot
FFC_X0, FFC_X1, FFC_Y = 17.6, 24.6, 11.1    # the flex cable's socket; the slot the cable goes down through is at x = 33 to 35
ARR_POST_R = 3.0                            # posts under the lid that the mic board rests on, at its four holes
PIN_R = (P["oring_id"] + 0.25) / 2          # pin on the end of each post: the O-ring is stretched a little over it and stays put
TIP_R = 1.15                                # thinner tip of that pin, through the board's hole (2.75 mm)
PIN_H = 1.0                                 # shorter than the squeezed ring, so the board rests on rubber and not on the pin
ARR_FLAT, ARR_CORNER, ARR_T = 44.0, 49.33, 1.6
HAT_UNDER = 11.0                            # Pi board top to HAT underside
USBC_X, HDMI0_X, ETH_Y = 11.2, 26.0, 45.75  # along the Pi's edges, from its corner

LID_POST_ANG, LID_POST_R = [60, 180, 300], 60.5
JOINT_ANG, JOINT_R = [45, 135, 225, 315], 65.0
FOOT_ANG, FOOT_R = [0, 90, 180, 270], P["foot_r"]

MIC_C = MIC_R + 0.70                         # middle of a mic's can: its sound hole is not in the middle
ARR_Q = [(49.3342, 2.5395), (26.8664, 41.4650), (22.4667, 44.0055)]     # Seeed's outline of the mic board, one twelfth

SQ = math.sqrt(0.5)
Z_B0 = P["gap"]                       # underside of the baffle
Z_B1 = Z_B0 + P["baffle"]             # floor of the speaker room
Z_SF = Z_B0 - P["spk_flange"]         # front face of the speaker's rim: it screws on under the baffle
Z_J = Z_B1 + P["chamber_h"]           # joint between the two body halves
Z_F1 = Z_J + P["floor"]               # floor of the electronics room
Z_PI = Z_F1 + P["post_h"]             # underside of the Pi's board
Z_PT = Z_PI + PCB                     # top of the Pi's board
Z_LU = Z_PI + P["stack_h"] + P["head"]    # underside of the lid
Z_ARR = Z_LU - P["led_gap"]           # top face of the mic board, hanging from the lid
Z_TOP = Z_LU + P["lid_t"]
Z_WS = Z_LU - P["lid_skirt"]          # seam between body and lid
ZC = Z_J - JOINT_UP                   # height of the widest point
ZCL = Z_B0 + P["r_max"] - P["r1"] + 2 * P["r1"] * SQ - P["r_flat"]    # where the lower curve ends; straight up from there to ZC


def _solve_top():
    """The side is a large arc from the widest point up to r_top, then the top edge arc to 45 degrees.
    Find where the large arc must end so the edge arc finishes exactly at the top face."""
    lo, hi = ZC + 5, Z_TOP
    for _ in range(80):
        za = (lo + hi) / 2
        dr = P["r_max"] - P["r_top"]
        r2 = (dr * dr + (za - ZC) ** 2) / (2 * dr)
        th = math.asin((za - ZC) / r2)
        ztop = za + P["r3"] * (SQ - math.sin(th))
        lo, hi = (za, hi) if ztop < Z_TOP else (lo, za)
    return r2, th


R2, TH = _solve_top()
CX1 = P["r_max"] - P["r1"]
CX2 = P["r_max"] - R2
P4 = (CX2 + R2 * math.cos(TH), ZC + R2 * math.sin(TH))
C5 = (P4[0] - P["r3"] * math.cos(TH), P4[1] - P["r3"] * math.sin(TH))


def pv(r, z):
    return V(r, 0, z)


def arc(c, rad, a0, a1):
    pts = [pv(c[0] + rad * math.cos(a), c[1] + rad * math.sin(a)) for a in (a0, (a0 + a1) / 2, a1)]
    return Part.Arc(*pts).toShape()


def line(a, b):
    return Part.LineSegment(a, b).toShape()


def outline(d=0.0, zbot=None):
    """The body's outline moved inward by d, as a solid of revolution. zbot: where its flat bottom is."""
    zb = Z_B0 + d if zbot is None else zbot
    r0 = P["r_flat"] + (zb - Z_B0) - d * math.sqrt(2)
    r1, r2, r3 = P["r1"] - d, R2 - d, P["r3"] - d
    p1 = pv(r0, zb)
    a0 = max(-math.pi / 4, math.asin((zb - ZCL) / r1))         # the flat bottom may lie above the curve's lower end
    p2 = pv(CX1 + r1 * math.cos(a0), ZCL + r1 * math.sin(a0))
    p3 = pv(CX1 + r1, ZC)
    p4 = pv(CX2 + r2 * math.cos(TH), ZC + r2 * math.sin(TH))
    p5 = pv(C5[0] + r3 * SQ, C5[1] + r3 * SQ)
    edges = [line(pv(0, zb), p1), line(p1, p2)] if a0 == -math.pi / 4 else [line(pv(0, zb), p2)]
    edges.append(arc((CX1, ZCL), r1, a0, 0))
    if ZC - ZCL > 1e-6:
        edges.append(line(pv(CX1 + r1, ZCL), p3))
    edges += [arc((CX2, ZC), r2, 0, TH), arc(C5, r3, TH, math.pi / 4),
             line(p5, pv(0, p5.z)), line(pv(0, p5.z), pv(0, zb))]
    return Part.Face(Part.Wire(edges)).revolve(V(0, 0, 0), V(0, 0, 1), 360)


def r_out(z, d=0.0):
    """Outside radius of the body at height z (moved inward by d)."""
    if z <= ZCL - (P["r1"] - d) * SQ:
        return P["r_flat"] + (z - Z_B0) - d * math.sqrt(2)
    if z <= ZCL:
        return CX1 + math.sqrt((P["r1"] - d) ** 2 - (z - ZCL) ** 2)
    if z <= ZC:
        return P["r_max"] - d
    if z <= ZC + (R2 - d) * math.sin(TH):
        return CX2 + math.sqrt((R2 - d) ** 2 - (z - ZC) ** 2)
    return C5[0] + math.sqrt(max((P["r3"] - d) ** 2 - (z - C5[1]) ** 2, 0))


def slab(shape, z0, z1):
    return shape.common(Part.makeCylinder(400, z1 - z0, V(0, 0, z0)))


def cyl(r, z0, z1, x=0.0, y=0.0):
    return Part.makeCylinder(r, z1 - z0, V(x, y, z0))


def cone(r0, r1, z0, z1, x=0.0, y=0.0):
    return Part.makeCone(r0, r1, z1 - z0, V(x, y, z0))


def pol(r, deg):
    a = math.radians(deg)
    return r * math.cos(a), r * math.sin(a)


def spk_xy(u, w):
    """A point in the speaker's own frame (u across its shorter side) to the body's."""
    a = math.radians(P["spk_rot"])
    return u * math.cos(a) - w * math.sin(a), u * math.sin(a) + w * math.cos(a)


SPK_HOLES = [spk_xy(su * P["spk_hole_a"] / 2, sw * P["spk_hole_b"] / 2) for su, sw in ((1, 1), (-1, 1), (-1, -1), (1, -1))]


def rot(shape, deg):
    s = shape.copy()
    s.rotate(V(0, 0, 0), V(0, 0, 1), deg)
    return s


def box(x0, x1, y0, y1, z0, z1):
    return Part.makeBox(x1 - x0, y1 - y0, z1 - z0, V(x0, y0, z0))


def fuse(a, *rest):
    for b in rest:
        a = a.fuse(b)
    return a.removeSplitter()


def cut(a, *rest):
    for b in rest:
        a = a.cut(b)
    return a


def prism(points, axis, a0, a1):
    """Closed polygon given in the plane across `axis` ('x' or 'y'), pushed from a0 to a1 along it."""
    if axis == "y":
        pts = [V(u, a0, w) for u, w in points]
        d = V(0, a1 - a0, 0)
    else:
        pts = [V(a0, u, w) for u, w in points]
        d = V(a1 - a0, 0, 0)
    return Part.Face(Part.makePolygon(pts + [pts[0]])).extrude(d)


def rounded(u0, u1, w0, w1, r, n=6):
    """Corner points of a rectangle with rounded corners."""
    out = []
    for cu, cw, a in ((u1 - r, w0 + r, -90), (u1 - r, w1 - r, 0), (u0 + r, w1 - r, 90), (u0 + r, w0 + r, 180)):
        out += [(cu + r * math.cos(math.radians(a + 90 * i / n)), cw + r * math.sin(math.radians(a + 90 * i / n)))
                for i in range(n + 1)]
    return out


OUT = outline(0.0)
INNER = outline(P["wall"], zbot=Z_B1)


# ---------------------------------------------------------------- lower body: the speaker room
def make_cup():
    s = cut(slab(OUT, Z_B0, Z_J), slab(INNER, Z_B1, Z_J + 1))
    inside = slab(outline(0.8), Z_B1 - 0.5, Z_J)
    add = []
    for a in FOOT_ANG:                                      # where the feet screw in
        x, y = pol(FOOT_R, a)
        add.append(cyl(4.5, Z_B1 - 0.5, Z_B1 + 6, x, y))
    for x, y in SPK_HOLES:                                  # what the speaker's screws bite into, from below
        add.append(cyl(4.0, Z_B1 - 0.5, Z_B1 + 7, x, y))
    for a in JOINT_ANG:                                     # columns the upper body screws into
        x, y = pol(JOINT_R, a)
        col = fuse(cyl(4.5, Z_B1, Z_J, x, y), rot(box(JOINT_R, JOINT_R + 12, -4.5, 4.5, Z_B1, Z_J), a))
        add.append(col.common(inside))
    if P["back_d"]:
        add.append(back_walls().common(inside))
    s = fuse(s, *add, *([port_tube()] if P["port_d"] else []))
    holes = [cyl(P["spk_cutout"] / 2, Z_B0 - 1, Z_B1 + 8)]  # the basket and magnet go up through this
    for x, y in SPK_HOLES:
        holes.append(cyl(1.3, Z_B0 - 1, Z_B1 + 5.5, x, y))  # speaker screws, M3 into the plastic; closed at the top, so airtight
    for a in FOOT_ANG:
        x, y = pol(FOOT_R, a)
        holes.append(cyl(1.3, Z_B0 - 1, Z_B1 + 4.5, x, y))  # foot screws, from below
    if P["port_d"]:
        x, y = pol(P["port_r"], P["port_ang"])
        r, top = P["port_d"] / 2, Z_B0 + P["port_len"]
        holes += [cyl(r, Z_B0 - 1, top + 1, x, y), cone(r + PORT_FLARE, r, Z_B0 - 0.01, Z_B0 + 5.0, x, y),     # bore, flared at the mouth
                  cone(r, r + 0.9, top - 1.5, top + 0.01, x, y)]                                                # and eased at the inner end
    if P["back_d"]:
        holes += [back_channel(), back_mouth()]
    for a in JOINT_ANG:
        x, y = pol(JOINT_R, a)
        holes.append(cyl(1.3, Z_J - 12, Z_J + 1, x, y))
    return cut(s, *holes, seam(Z_J))


def seam(z):
    """A small V groove around the body where two parts meet: hides a slight mismatch."""
    r = r_out(z) + 0.15
    pts = [pv(r - 0.8, z), pv(r, z + 0.8), pv(r + 0.8, z), pv(r, z - 0.8)]
    return Part.Face(Part.makePolygon(pts + [pts[0]])).revolve(V(0, 0, 0), V(0, 0, 1), 360)


# ---------------------------------------------------------------- feet and sound deflector
R_CONE, Z_TIP = P["cone_r"], P["gap"] - (5.0 if SPEAKER == "small" else 14.0)


def deflector_z(r):
    """Height of the deflector's surface at radius r."""
    a, b = R_CONE - 2.0, Z_TIP - 3.0
    return Z_TIP - b * math.sin(math.acos(min(max((R_CONE - r) / a, -1), 1))) if r < R_CONE else 0.0


def oval(cx, rx, ry, z, n=24):
    pts = [V(cx + rx * math.cos(2 * math.pi * i / n), ry * math.sin(2 * math.pi * i / n), z) for i in range(n)]
    c = Part.BSplineCurve()
    c.interpolate(pts, PeriodicFlag=True)
    return Part.Wire(c.toShape())


def make_spider():
    a, b = R_CONE - 2.0, Z_TIP - 3.0
    pts = [pv(R_CONE - a * math.cos(t), Z_TIP - b * math.sin(t)) for t in [math.radians(90 - 6 * i) for i in range(16)]]
    curve = Part.BSplineCurve()
    curve.interpolate(pts)
    edges = [line(pv(0, 0), pv(R_CONE, 0)), line(pv(R_CONE, 0), pts[0]), curve.toShape(),
             line(pts[-1], pv(0, Z_TIP + 0.5)), line(pv(0, Z_TIP + 0.5), pv(0, 0))]
    body = Part.Face(Part.Wire(edges)).revolve(V(0, 0, 0), V(0, 0, 1), 360)
    leg = Part.makeLoft([oval(FOOT_R + o, rx, ry, k * Z_B0) for k, (o, rx, ry) in zip((0, 0.35, 1), P["foot_ovals"])], True)
    arm = box(R_CONE - 4, FOOT_R + 3, -6, 6, 0, 4.5)
    arm = arm.makeFillet(2.0, [e for e in arm.Edges if abs(e.Vertexes[0].Z - 4.5) < 1e-6 and abs(e.Vertexes[1].Z - 4.5) < 1e-6
                               and abs(e.Vertexes[0].Y - e.Vertexes[1].Y) < 1e-6])
    parts, holes = [body], []
    for ang in FOOT_ANG:
        parts += [rot(leg, ang), rot(arm, ang)]
        x, y = pol(FOOT_R, ang)
        holes += [cyl(1.7, -1, Z_B0 + 1, x, y), cyl(3.3, -1, Z_B0 - 8, x, y)]     # M3 x 16 from below
        x, y = pol(FOOT_R + P["pad_out"], ang)
        holes.append(cyl(6.3, -1, 1.0, x, y))                                     # stick-on rubber pad
    return cut(fuse(*parts), *holes)


# ---------------------------------------------------------------- port
PORT_FLARE = 3.0


def port_tube():
    """The port's tube before it is bored: it stands on the baffle, inside the speaker room."""
    x, y = pol(P["port_r"], P["port_ang"])
    return cyl(P["port_od"] / 2, Z_B0, Z_B0 + P["port_len"], x, y)


# The port in the back: a channel against the back wall, as wide open as its round mouth all the way. From the mouth it goes
# down, turns round the lower end of a dividing wall and comes up again beside itself, open at the top. All of it stands on
# the floor of the speaker room, so it prints with the lower body and without supports.
BK_R0, BK_R1, BK_W = 57.0, 71.0, 2.4                 # the channel's inner and outer radius (the body's wall), its own walls
BK_RM = (BK_R0 + BK_R1) / 2
BK_A = math.degrees(math.pi * P["back_d"] ** 2 / 4 / (BK_R1 - BK_R0) / BK_RM)       # width of one leg, degrees
BK_AW = math.degrees(BK_W / BK_RM)
BK_LEG1 = (270 - BK_A / 2, 270 + BK_A / 2)           # under the mouth
BK_LEG2 = (BK_LEG1[1] + BK_AW, BK_LEG1[1] + BK_AW + BK_A)
BK_Z0 = Z_B1 + 8.0                                   # floor of the turn, over the foot's screw
BK_H = math.radians(BK_A) * BK_RM                    # the turn is as high as a leg is wide
BK_ROOF = P["back_z"] + P["back_d"] / 2 + 1.0
BK_ACROSS = math.radians(BK_A + BK_AW) * BK_RM
BK_DOWN = P["back_z"] - (BK_Z0 + BK_H / 2)
BK_TOP = BK_Z0 + BK_H / 2 + P["back_len"] - (P["r_max"] - BK_RM) - BK_DOWN - BK_ACROSS      # where the second leg ends


def sector(r0, r1, a0, a1, z0, z1):
    """A piece of a ring between two angles."""
    return rot(Part.makeCylinder(r1, z1 - z0, V(0, 0, z0), V(0, 0, 1), a1 - a0).cut(cyl(r0, z0 - 1, z1 + 1)), a0)


def bend(a, z, rad, up, left):
    """What rounds off a corner of the channel, at angle a and height z: a square bar with a quarter round taken out."""
    x, d = 0.0, (1 if left else -1)
    pts = [(x, z), (x + d * rad, z), (x, z + up * rad)]
    k = math.sqrt(0.5)
    mid = (x + d * rad * (1 - k), z + up * rad * (1 - k))
    to = lambda q, y: V(q[0], y, q[1])
    e = [line(to(pts[0], 40), to(pts[1], 40)), Part.Arc(to(pts[1], 40), to(mid, 40), to(pts[2], 40)).toShape(), line(to(pts[2], 40), to(pts[0], 40))]
    b = Part.Face(Part.Wire(e)).extrude(V(0, 45, 0))
    return rot(b, a - 90)


def back_walls():
    return fuse(sector(BK_R0 - BK_W, 76, BK_LEG1[0] - BK_AW, BK_LEG1[1] + BK_AW, Z_B1 - 0.5, BK_ROOF + BK_W),
                sector(BK_R0 - BK_W, 76, BK_LEG1[1], BK_LEG2[1] + BK_AW, Z_B1 - 0.5, BK_TOP))


def back_channel():
    one = sector(BK_R0, 80, *BK_LEG1, BK_Z0, BK_ROOF)
    two = sector(BK_R0, 80, *BK_LEG2, BK_Z0, BK_TOP + 1)
    turn = sector(BK_R0, 80, BK_LEG1[1] - 1, BK_LEG2[0] + 1, BK_Z0, BK_Z0 + BK_H)
    c = fuse(one, two, turn).cut(bend(BK_LEG1[0], BK_Z0, 10.0, 1, False)).cut(bend(BK_LEG2[1], BK_Z0, 10.0, 1, True))
    return c.common(slab(INNER, BK_Z0 - 1, Z_J))


def back_mouth():
    r, at, d = P["back_d"] / 2, P["back_z"], V(0, -1, 0)
    return fuse(Part.makeCylinder(r, 12, V(0, -66, at), d), Part.makeCone(r, r + 5.0, 5.5, V(0, -70, at), d))


# ---------------------------------------------------------------- upper body: the electronics room
N_X0, N_X1 = PI_OX + USBC_X - 12.0, PI_OX + HDMI0_X + 12.5       # cable niche, inside width
N_Y = PI_OY - 5.0                                                # outer face of the niche's back wall
N_ZT = 10.5                                                      # niche ceiling above the Pi's board top
ETH = dict(y0=PI_OY + ETH_Y - 10.5, y1=PI_OY + ETH_Y + 10.5, z0=-3.5, z1=15.0)
VENT_ANG = [-49 + 5.2 * i for i in range(7)] + [191 + 5.2 * i for i in range(7)]
VENT_H = [8, 12, 15, 16, 15, 12, 8] * 2


def niche_profile(grow):
    x0, x1 = N_X0 - grow, N_X1 + grow
    zt, zb = Z_PT + N_ZT + grow, Z_F1 - 0.6
    c = 4.0 + grow * 0.4
    return [(x0, zb), (x1, zb), (x1, zt - c), (x1 - c, zt), (x0 + c, zt), (x0, zt - c)]


def make_upper():
    s = cut(slab(OUT, Z_J, Z_WS), slab(INNER, Z_F1, Z_WS + 1))
    lip = cut(slab(outline(2.0), Z_WS - 0.5, Z_WS + P["lap"]), slab(INNER, Z_WS - 1, Z_WS + P["lap"] + 1))
    add = [lip]
    under_pi = box(PI_OX - 2, PI_OX + PI_L, PI_OY - 0.1, PI_OY + PI_W + 0.1, Z_F1 - 1, Z_PI + 1)
    for x, y in PI_HOLES:
        add.append(cyl(4.9, Z_F1 - 0.5, Z_PI, x, y).common(under_pi))       # not past the board's edge: plugs hang lower than the board
    low = slab(outline(0.8), Z_F1 - 0.5, Z_WS)
    high = slab(outline(P["wall"] + 0.3), Z_WS, Z_LU)
    for a in LID_POST_ANG:                                  # posts the lid screws into
        x, y = pol(LID_POST_R, a)
        post = fuse(cyl(4.0, Z_F1 - 0.5, Z_LU, x, y), rot(box(LID_POST_R, LID_POST_R + 14, -4.0, 4.0, Z_F1 - 0.5, Z_LU), a))
        add += [post.common(low), post.common(high)]
    shell = prism(niche_profile(2.0), "y", N_Y + 2.0, -120).common(slab(outline(0.8), Z_F1 - 0.5, Z_WS))
    s = fuse(s, *add, shell)
    holes = [prism(niche_profile(0.0), "y", N_Y, -120)]                               # the niche itself
    wx0, wx1 = PI_OX + USBC_X - 8.5, PI_OX + HDMI0_X + 9.5                            # window for the two plugs
    holes.append(prism(rounded(wx0, wx1, Z_PT - 4.6, Z_PT + 8.6, 2.0), "y", N_Y + 3.0, N_Y - 1.0))
    e = ETH                                                                           # Ethernet: a funnel
    a = [V(52, u, w) for u, w in rounded(e["y0"], e["y1"], Z_PT + e["z0"], Z_PT + e["z1"], 2.5)]
    b = [V(80, u, w) for u, w in rounded(e["y0"] - 5, e["y1"] + 5, Z_PT + e["z0"], Z_PT + e["z1"] + 4, 4.0)]
    inner, outer = Part.makePolygon(a + [a[0]]), Part.makePolygon(b + [b[0]])
    holes.append(Part.makeLoft([inner, outer], True, True))
    for a, h in zip(VENT_ANG, VENT_H):                                                # gills for warm air
        zt = Z_WS - 3.0
        holes.append(rot(prism(rounded(-1.3, 1.3, zt - h, zt, 1.29), "x", 55, 90), a))
    for x, y in PI_HOLES:
        holes.append(cyl(3.1, Z_PI - 2.3, Z_PI + 1, x, y))                            # the stack's screw heads sit in these
    for a in LID_POST_ANG:
        x, y = pol(LID_POST_R, a)
        holes.append(cyl(1.3, Z_LU - 11, Z_LU + 1, x, y))
    for a in JOINT_ANG:
        x, y = pol(JOINT_R, a)
        holes.append(cyl(1.7, Z_J - 1, Z_F1 + 1, x, y))
    holes += [cyl(2.0, Z_J - 1, Z_F1 + 1, *WIRE), cone(2.0, 4.5, Z_F1 - 1.5, Z_F1 + 0.01, *WIRE)]     # speaker wire, sealed with glue
    holes.append(ring(SEAL_R0, SEAL_R0 + P["seal_w"], Z_J - 1, Z_J + P["seal_d"]))     # the groove for the seal
    for a in JOINT_ANG:
        holes.append(cyl(P["seal_ring_d"] / 2, Z_J - 1, Z_J + P["seal_ring_h"], *pol(JOINT_R, a)))
    return cut(s, *holes, seam(Z_J), seam(Z_WS))


SEAL_R0 = r_out(Z_J, P["wall"]) + P["seal_in"]
WIRE = (-44.0, -36.0)

# ---------------------------------------------------------------- lid and light ring
G_IN, G_OUT = 36.7, 44.7          # groove the clear ring lies in
W_IN, W_OUT = 38.3, 43.1          # opening under it, above the LEDs
BITE = 3.9                        # the ring is cut away around each mic
FUN_R = 3.0                       # mic funnel radius at the top face
SPOKES = [15 + 60 * k for k in range(6)]
MIC_CLEAR = 0.6                   # air between a mic and the lid: more than the board can still move up (to the pins)
Z_SEAT = Z_ARR + P["oring_sq"]      # the lid comes down to here round each mic and at the four posts: the O-rings fill the rest
MRING_R = P["mic_oring_id"] / 2 + P["oring_cs"] + 0.1      # outside of a mic's O-ring when squeezed
SEAT_WALL = 0.8                   # rim round each mic's O-ring, on three sides: the ring lies in it while the board goes on
Z_BR0 = Z_ARR - ARR_T - 3.4       # underside of the bracket under the mic board
BR_R = 53.0                       # its outside radius
TAB_R = MRING_R + 1.0             # the tabs beside the mics
BR_SLACK, TAB_SLACK = 1.2, 0.8    # room round the board in the frame, and at its corners by the mics (0.2 there was too tight in print)

# The lock ring holds bracket and board up against the O-rings, without screws: six ears on it turn in under six hooks on the
# lid. Where they meet, both slope 45 degrees, so the hooks print without supports. Seen from below it closes clockwise: each
# ear is a ramp, a crest it clicks over, a flat it rests on and a stop.
LK_T = 4.4                        # its thickness
LK_IN, LK_R, LK_EAR = 48.5, 53.1, 55.5        # inside, outside, and outside of the ears
HK_TIP, HK_IN, HK_OUT, HK_HALF = 53.8, 56.1, 60.5, 6.0        # the hooks: tip, face, back, half their width in degrees
Z_LK = Z_BR0 - LK_T               # its underside
LK_CREST, LK_START, LK_RAMP = 0.2, 1.1, 14.0   # height of the click, room for an ear when it goes in, length of the ramp in degrees
LK_TURN = 29.0                    # from where it goes in to where it is locked


def spin(points, a0, a1):
    """A closed outline (radius, height) swept from angle a0 to a1."""
    f = Part.Face(Part.makePolygon([pv(*q) for q in points + points[:1]]))
    return rot(f.revolve(V(0, 0, 0), V(0, 0, 1), a1 - a0), a0)


def hook(a):
    z = Z_LK + HK_TIP - LK_R      # the slope at the tip
    return spin([(HK_OUT, Z_LU + 0.5), (HK_IN, Z_LU + 0.5), (HK_IN, z + HK_IN - HK_TIP), (HK_TIP, z), (HK_TIP, z - 1.2), (HK_OUT, z - 1.2)], a - HK_HALF, a + HK_HALF)


def make_lock():
    """The lock ring, in its locked position."""
    parts, n = [ring(LK_IN, LK_R, Z_LK, Z_BR0)], 14
    for a in MIC_ANG:
        steps = [(-HK_HALF - 3.6, -HK_HALF - 0.6, None), (-HK_HALF - 0.6, HK_HALF + 0.5, 0.0), (HK_HALF + 0.5, HK_HALF + 2.0, -LK_CREST)]
        w = LK_RAMP / n
        steps += [(HK_HALF + 2.0 + k * w, HK_HALF + 2.0 + (k + 1) * w, -LK_CREST + (LK_START + LK_CREST) * (k + 1) / n) for k in range(n)]
        for d0, d1, h in steps:
            low = [(LK_EAR, Z_LK)] if h is None else [(LK_EAR, Z_LK + LK_EAR - LK_R + h), (LK_R, Z_LK + h)]
            parts.append(spin([(LK_R - 0.5, Z_BR0), (LK_EAR, Z_BR0)] + low + [(LK_R - 0.5, low[-1][1])], a + d0, a + d1))
    for a in (90, 210, 330):                                             # to push with the thumbs
        parts.append(rot(box(44.5, LK_IN + 1, -6, 6, Z_LK, Z_BR0), a))
    return fuse(*parts)


def array_plate(grow, z0, z1):
    """The mic board's outline (a hexagon with cut corners, one mic in each), made larger by grow, from z0 to z1."""
    a = ARR_Q + [(-x, y) for x, y in reversed(ARR_Q)] + [(-x, -y) for x, y in ARR_Q] + [(x, -y) for x, y in reversed(ARR_Q)]
    verts = [V(y, -x, z0) for x, y in a]                                       # the board's frame to the body's
    face = Part.Face(Part.makePolygon(verts + [verts[0]]))
    if grow:
        face = Part.Face(face.makeOffset2D(grow, join=2).Wires[0])
    return face.extrude(V(0, 0, z1 - z0))


def ring(r0, r1, z0, z1):
    return cyl(r1, z0, z1).cut(cyl(r0, z0 - 1, z1 + 1))


def make_lid():
    s = cut(slab(OUT, Z_WS, Z_TOP + 1), slab(INNER, Z_WS - 1, Z_LU), slab(outline(1.8), Z_WS - 1, Z_WS + P["lap"] + 0.3))
    add, holes = [], []
    for a in MIC_ANG:
        x, y = pol(MIC_R, a)
        cx, cy = pol(MIC_C, a)
        inner = cyl(MIC_R - BITE, Z_ARR, Z_LU + 1)                                     # nothing new over the LED beside the mic
        add += [cyl(MRING_R + SEAT_WALL, Z_SEAT, Z_LU + 0.5, cx, cy).cut(inner),       # flat face the mic's O-ring is squeezed against
                cyl(MRING_R + SEAT_WALL, Z_SEAT - 0.8, Z_SEAT + 0.1, cx, cy).cut(cyl(MRING_R, Z_SEAT - 1, Z_SEAT + 1, cx, cy))
                .cut(cyl(MIC_R - 2.1, Z_ARR, Z_LU))]                                   # and the rim that keeps it in place
    for x, y in PI_HOLES:
        zs = Z_ARR + P["oring_sq"]                                                     # the post ends here: an O-ring fills the rest
        add += [cyl(ARR_POST_R, zs, Z_LU + 0.5, x, y),                                 # the mic board rests on these
                cyl(PIN_R, zs - PIN_H + 0.3, zs + 0.1, x, y), cone(PIN_R - 0.3, PIN_R, zs - PIN_H, zs - PIN_H + 0.3, x, y),
                cyl(TIP_R, Z_ARR - 0.8, zs, x, y), cone(TIP_R - 0.4, TIP_R, Z_ARR - 1.3, Z_ARR - 0.8, x, y)]      # the tip goes through the board's hole and centres it
    add += [hook(a) for a in MIC_ANG]                                                  # for the lock ring
    s = fuse(s, *add)
    zg = Z_TOP - P["diff_t"]
    groove = wedge_ring(0.0)
    window = ring(W_IN, W_OUT, Z_LU - 1, Z_TOP + 1)
    for a in SPOKES:
        window = window.cut(rot(box(30, 50, -1.2, 1.2, Z_LU - 2, zg), a))
    for x, y in PI_HOLES:                                                              # the posts stand partly under the light ring
        window = window.cut(cyl(ARR_POST_R, Z_LU - 2, zg, x, y))
    keep = [cyl(BITE, Z_LU - 2, Z_TOP + 2, *pol(MIC_R, a)) for a in MIC_ANG]
    holes += [cut(groove, *keep), cut(window, *keep)]
    for a in MIC_ANG:
        x, y = pol(MIC_R, a)
        holes += [cone(1.1, FUN_R, Z_SEAT + 1.0, Z_TOP + 0.01, x, y), cyl(1.1, Z_SEAT - 1, Z_SEAT + 1.05, x, y),
                  rot(box(MIC_R - 1.18 - 0.3, MIC_R + 2.58 + 0.3, -1.78, 1.78, Z_ARR, Z_ARR + MIC_H + MIC_CLEAR), a)]    # room over the mic's can
    for a in LID_POST_ANG:
        x, y = pol(LID_POST_R, a)
        holes += [cyl(1.75, Z_LU - 1, Z_TOP + 1, x, y), cone(1.75, 3.4, Z_TOP - 1.7, Z_TOP + 0.01, x, y)]
    # room over the flex cable's socket and the bend of the cable on its way to the slot
    holes.append(box(FFC_X0 - 3, 38, -14, 14, Z_LU - 1, Z_LU + 1.4).common(cyl(35.5, Z_LU - 2, Z_TOP)))
    # the button cap's hole, right over the push button, with a groove for the cap's rib (it stops 1 mm under the top face)
    holes += [cyl(CAP_HOLE_R, Z_LU - 1, Z_TOP + 1, BTN_X, 0), cap_rib(0.25, Z_LU - 1, Z_TOP - 1.0)]
    return cut(s, *holes, seam(Z_WS))


# ---------------------------------------------------------------- bracket under the mic board
def make_bracket():
    """A frame the mic board lies in, held up by the lock ring. Each mic sits half a millimetre from the board's edge, so an
    O-ring round it hangs two millimetres out over nothing. The frame has a tab beside every mic, level with the board's top
    face: the ring lies on board and tab, and the lid squeezes it all the way round. Pairs of ears on either side of three of
    the lid's hooks keep it from turning along with the lock ring."""
    zu = Z_ARR - ARR_T                                                   # the board's underside
    frame = cyl(BR_R, Z_BR0, Z_ARR).cut(array_plate(BR_SLACK, Z_BR0 - 1, Z_ARR + 1))
    add = []
    for a in MIC_ANG:
        cx, cy = pol(MIC_C, a)
        tab = cyl(TAB_R, Z_BR0, Z_ARR, cx, cy).cut(array_plate(TAB_SLACK, zu, Z_ARR + 1))      # beside the board
        add.append(tab.cut(cyl(ARR_CORNER - 1.5, Z_BR0 - 1, zu + 1)))                          # and 1.5 mm in under its edge
    for a in MIC_ANG[::2]:
        for d in (-HK_HALF - 4.5, HK_HALF + 0.5):
            add.append(sector(BR_R - 1, 57.0, a + d, a + d + 4.0, Z_BR0, Z_ARR))
    return fuse(frame, *add)


# ---------------------------------------------------------------- button cap
CAP_R, CAP_HOLE_R, CAP_FOOT_R = 7.5, 7.75, 8.5     # a 15 mm cap; its foot is wider than the hole, so it cannot come out
CAP_PROUD = 0.8                    # how far the cap stands above the lid when it rests on the push button
RIB_W, RIB_H = 2.4, 0.8            # a rib on the cap's side runs in a groove in the hole: the symbol stays the right way up
LOGO_TURN = -135.0                 # the symbol's top points away from someone standing at the front (the side without cables)


def cap_rib(grow, z0, z1, chamfer=False):
    x0, x1, w = -CAP_R - RIB_H - grow, -CAP_R + 0.4, RIB_W / 2 + grow
    pts = [V(x1, -w, z0), V(x0, -w, z0), V(x0, -w, z1 - (RIB_H if chamfer else 0)), V(-CAP_R if chamfer else x0, -w, z1), V(x1, -w, z1)]
    rib = Part.Face(Part.makePolygon(pts + [pts[0]])).extrude(V(0, 2 * w, 0))
    rib.translate(V(BTN_X, 0, 0))
    return rib


def mic_symbol(z0, z1):
    """A microphone, 7.5 mm tall, lines 0.8 mm or wider: capsule, cradle, stem and base."""
    cap = fuse(box(-1.2, 1.2, 0.95, 2.55, z0, z1), cyl(1.2, z0, z1, 0, 2.55), cyl(1.2, z0, z1, 0, 0.95))
    cradle = ring(2.0, 2.8, z0, z1).cut(box(-4, 4, 0, 4, z0 - 1, z1 + 1))
    cradle.translate(V(0, 1.15, 0))
    sym = fuse(cap, cradle, box(-0.45, 0.45, -2.95, -1.55, z0, z1), box(-1.7, 1.7, -3.75, -2.95, z0, z1))
    sym = rot(sym, LOGO_TURN)
    sym.translate(V(BTN_X, 0, 0))
    return sym


def make_button():
    """The press-to-talk button: a loose 15 mm cap in the lid, standing on the mic board's push button. Its foot is
    wider than the hole, so it goes in from below before the mic board and cannot come out. Nothing bends."""
    zt = Z_TOP + CAP_PROUD
    zb = Z_ARR + P["btn_h"]                                              # it stands on the push button
    body = Part.Face(Part.makePolygon([pv(0, zb), pv(CAP_FOOT_R, zb), pv(CAP_FOOT_R, zb + 0.4), pv(CAP_R, zb + 0.4 + CAP_FOOT_R - CAP_R),
                                       pv(CAP_R, zt - 0.5), pv(CAP_R - 0.5, zt), pv(0, zt), pv(0, zb)]))
    body = body.revolve(V(0, 0, 0), V(0, 0, 1), 360)
    body.translate(V(BTN_X, 0, 0))
    return cut(fuse(body, cap_rib(0.0, zb, Z_TOP - 2.2, chamfer=True)), mic_symbol(zt - 0.5, zt + 1))


def wedge_ring(shrink):
    """The clear ring's cross-section: wide at the top face, 45 degree sides."""
    t, zt = P["diff_t"], Z_TOP
    pts = [pv(G_IN + shrink, zt + (0 if shrink else 1)), pv(G_OUT - shrink, zt + (0 if shrink else 1)), pv(G_OUT - shrink, zt),
           pv(G_OUT - shrink - t, zt - t), pv(G_IN + shrink + t, zt - t), pv(G_IN + shrink, zt)]
    return Part.Face(Part.makePolygon(pts + [pts[0]])).revolve(V(0, 0, 0), V(0, 0, 1), 360)


def make_diffuser():
    s = wedge_ring(0.15)
    return cut(s, *[cyl(BITE + 0.15, Z_TOP - 3, Z_TOP + 1, *pol(MIC_R, a)) for a in MIC_ANG])


def spk_outline(grow, z0, z1):
    """The speaker's frame seen from the front, as a plate from z0 to z1."""
    a, b = P["spk_frame_a"] / 2 + grow, P["spk_frame_b"] / 2 + grow
    pts = [V(*spk_xy(u, w), z0) for u, w in rounded(-a, a, -b, b, P["spk_corner"] + grow, 6 if SPEAKER == "small" else 24)]
    return Part.Face(Part.makePolygon(pts + [pts[0]])).extrude(V(0, 0, z1 - z0))


def make_coupon():
    """A ten minute test print. Lay the speaker in it face up: the magnet goes down through the hole, the
    frame drops into the shallow pocket and the four holes line up, or they do not. The solder tabs have
    to pass the hole too."""
    s = cyl(40 if SPEAKER == "small" else 64, 0, 3.0).cut(cyl(P["spk_cutout"] / 2, -1, 4))
    holes = [cyl(1.6, -1, 4, hx, hy) for hx, hy in SPK_HOLES] + [spk_outline(0.3, 2.2, 4)]
    return cut(s, *holes)


# ---------------------------------------------------------------- stand-ins for the bought parts
def pi_box(x0, x1, y0, y1, z0, z1):
    """A box given in the Pi's own frame: x, y from its corner, z above the top of its board."""
    return box(PI_OX + x0, PI_OX + x1, PI_OY + y0, PI_OY + y1, Z_PT + z0, Z_PT + z1)


def dummies():
    d = {}
    pi = [pi_box(0, PI_L, 0, PI_W, -PCB, 0),
          pi_box(67, 88, ETH_Y - 8, ETH_Y + 8, 0, 13.5),            # Ethernet
          pi_box(70.5, 88, 27 - 7.3, 27 + 7.3, 0, 16.0), pi_box(70.5, 88, 9 - 7.3, 9 + 7.3, 0, 16.0),   # USB
          pi_box(USBC_X - 4.5, USBC_X + 4.5, -1.2, 6.5, 0, 3.3),
          pi_box(HDMI0_X - 3.6, HDMI0_X + 3.6, -1.5, 6.5, 0, 3.1), pi_box(39.5 - 3.6, 39.5 + 3.6, -1.5, 6.5, 0, 3.1),
          pi_box(54 - 3.5, 54 + 3.5, -2.5, 12, 0, 6.0),
          pi_box(7, 58, 50, 55, 0, 8.5),                            # GPIO header
          pi_box(-2.5, 13, 22, 34, -PCB - 1.6, -PCB)]               # SD card
    d["pi"] = fuse(*pi)
    hz = HAT_UNDER
    hat = [pi_box(0, 65, 0, 56, hz, hz + 1.6), pi_box(7, 58, 50, 55, 2.5, hz),
           pi_box(17.6, 25.6, 1.2, 9.0, hz + 1.6, hz + 7.0), pi_box(31.9, 37.9, -1.5, 13.0, hz + 1.6, hz + 7.6),
           pi_box(46.5, 58.7, 1.3, 10.5, hz + 1.6, hz + 9.0), pi_box(1.5, 10.7, 6.7, 18.9, hz + 1.6, hz + 9.0),
           pi_box(57.2, 62.3, 18.8, 37.3, hz + 1.6, hz + 3.6)]
    d["hat"] = fuse(*hat)
    # mic array: a hexagon with cut corners. Its cable slot side points along +x here.
    board = array_plate(0, Z_ARR - ARR_T, Z_ARR)
    for x, y in PI_HOLES:
        board = board.cut(cyl(1.4, Z_ARR - ARR_T - 1, Z_ARR + 1, x, y))
    board = board.cut(box(32.9, 34.9, -12.1, 12.1, Z_ARR - ARR_T - 1, Z_ARR + 1))     # the slot for the flex cable
    d["array"] = fuse(board, mic_cans(), array_button(), array_socket())
    d["leds"] = fuse(*[rot(box(LED_R - 1, LED_R + 1, -1, 1, Z_ARR, Z_ARR + 0.9), a) for a in LED_ANG])
    st = []
    for x, y in PI_HOLES:
        st += [cyl(2.5, Z_PT, Z_PT + HAT_UNDER, x, y), cyl(2.4, Z_PI - 1.9, Z_PI, x, y),
               cyl(2.4, Z_PT + HAT_UNDER + 1.6, Z_PT + HAT_UNDER + 3.5, x, y)]         # screw heads on top of the HAT
    d["standoffs"] = fuse(*st)
    d["orings"] = fuse(*[cyl(P["oring_id"] / 2 + P["oring_cs"] + 0.15, Z_ARR, Z_ARR + P["oring_sq"], x, y)
                         .cut(cyl(PIN_R, Z_ARR - 1, Z_ARR + 3, x, y)) for x, y in PI_HOLES])      # squeezed between post and board
    d["mic_orings"] = fuse(*[cyl(MRING_R, Z_ARR, Z_SEAT, *pol(MIC_C, a)).cut(cyl(P["mic_oring_id"] / 2 - 0.1, Z_ARR - 1, Z_ARR + 3, *pol(MIC_C, a)))
                             for a in MIC_ANG])                                                    # squeezed between lid and board + tab
    # speaker, screwed on under the baffle: its rim and rubber surround hang below, basket and magnet go up inside
    big = SPEAKER == "4inch"
    frame = spk_outline(0.0, Z_SF, Z_B0).cut(cyl(47.0 if big else 20.5, Z_SF - 1, Z_B0 + 1))
    for hx, hy in SPK_HOLES:
        frame = frame.cut(cyl(1.6, Z_SF - 1, Z_B0 + 1, hx, hy))
    surround = ring(*((36.0, 47.5) if big else (20.0, 24.5)), Z_SF - P["spk_front"], Z_SF)
    d["speaker"] = fuse(frame, surround)
    zb = Z_B0 + P["spk_rear"]
    d["basket"] = fuse(cone(23.0, 17.0, Z_B0, zb - 12).cut(cone(21.5, 15.5, Z_B0 - 0.01, zb - 13)), cyl(P["spk_magnet_d"] / 2, zb - 12, zb))
    d["cone"] = fuse(cone(20.0, 7.0, Z_SF, Z_SF + 10).cut(cone(19.3, 6.3, Z_SF - 0.01, Z_SF + 10.01)),
                     cyl(7.0, Z_SF + 6.0, Z_SF + 10))               # the dust cap bulges back towards the listener
    if big:
        m = P["spk_magnet_d"] / 2
        d["basket"] = fuse(cyl(51.5, Z_B0, Z_B0 + 4), cone(47.0, 32.0, Z_B0 + 4, zb - 22), cyl(m, zb - 22, zb)).cut(cone(49.0, 30.0, Z_B0 - 0.01, zb - 23))
        d["cone"] = fuse(cone(36.0, 19.0, Z_SF, Z_SF + 16).cut(cone(35.3, 18.3, Z_SF - 0.01, Z_SF + 16.01)), cyl(19.0, Z_SF + 11, Z_SF + 16))
    # plugs, as the largest ones likely: USB-C, micro HDMI, network
    d["plug_usbc"] = pi_box(USBC_X - 6.5, USBC_X + 6.5, -30, -1.2, 1.65 - 4.0, 1.65 + 4.0)
    d["plug_hdmi"] = pi_box(HDMI0_X - 7.5, HDMI0_X + 7.5, -34, -1.5, 1.55 - 5.0, 1.55 + 5.0)
    d["plug_net"] = fuse(pi_box(88, 88 + 9, ETH_Y - 6, ETH_Y + 6, 1.5, 11.5), pi_box(97, 125, ETH_Y - 7.5, ETH_Y + 7.5, -1.0, 13.5))
    return d


def mic_cans():
    return fuse(*[rot(box(MIC_R - 1.18, MIC_R + 2.58, -1.48, 1.48, Z_ARR, Z_ARR + MIC_H), a) for a in MIC_ANG])


def array_button():
    return box(BTN_X - 1.8, BTN_X + 1.8, -2.35, 2.35, Z_ARR, Z_ARR + P["btn_h"])


def array_socket():
    return box(FFC_X0, FFC_X1, -FFC_Y, FFC_Y, Z_ARR, Z_ARR + 2.0)


# ---------------------------------------------------------------- build, check, write
def mesh(shape, path, fine=0.04):
    m = MeshPart.meshFromShape(Shape=shape, LinearDeflection=fine, AngularDeflection=0.12, Relative=False)
    m.write(path)
    return m.CountFacets


def moved(shape, dz=0.0, flip=False):
    s = shape.copy()
    if flip:
        s.rotate(V(0, 0, 0), V(1, 0, 0), 180)
    s.translate(V(0, 0, dz))
    return s


def main():
    out = os.environ.get("JARVIS_OUT", os.path.join(os.getcwd(), "out" if SPEAKER == "small" else "out_" + SPEAKER))
    for sub in ("print", "assembly"):
        os.makedirs(os.path.join(out, sub), exist_ok=True)
    parts = {"body_lower": make_cup(), "feet": make_spider(), "body_upper": make_upper(), "lid": make_lid(),
             "light_ring": make_diffuser(), "button": make_button(), "mic_bracket": make_bracket(), "lock_ring": make_lock()}
    report = {"parts": {}, "levels": dict(speaker_lowest=Z_SF - P["spk_front"], baffle_under=Z_B0, speaker_floor=Z_B1, joint=Z_J, pi_board_under=Z_PI,
                                          mic_array_top=Z_ARR, lid_under=Z_LU, top=Z_TOP, lid_seam=Z_WS)}
    for name, s in parts.items():
        b = s.optimalBoundingBox(False)
        report["parts"][name] = dict(valid=s.isValid(), solids=len(s.Solids), volume_cm3=round(s.Volume / 1000, 1),
                                     size_mm=[round(b.XLength, 1), round(b.YLength, 1), round(b.ZLength, 1)])
        mesh(s, os.path.join(out, "assembly", name + ".stl"))
    lay = {"body_lower": moved(parts["body_lower"], -Z_B0), "feet": parts["feet"], "body_upper": moved(parts["body_upper"], -Z_J),
           "lid": moved(parts["lid"], Z_TOP, flip=True), "light_ring": moved(parts["light_ring"], -(Z_TOP - P["diff_t"])),
           "button": moved(moved(parts["button"], 0).translated(V(-BTN_X, 0, 0)), Z_TOP + CAP_PROUD, flip=True),
           "mic_bracket": moved(parts["mic_bracket"], -Z_BR0), "lock_ring": moved(parts["lock_ring"], Z_BR0, flip=True), "fit_test": make_coupon()}
    for name, s in lay.items():
        mesh(s, os.path.join(out, "print", name + ".stl"))
    dm = dummies()
    for name, s in dm.items():
        mesh(s, os.path.join(out, "assembly", "x_" + name + ".stl"), fine=0.08)

    # overlaps: every printed part against every other, and against the bought parts
    over = {}
    names = list(parts)
    for i, a in enumerate(names):
        for b in names[i + 1:]:
            v = parts[a].common(parts[b]).Volume
            if v > 0.5:
                over[a + " / " + b] = round(v, 1)
        for b, s in dm.items():
            v = parts[a].common(s).Volume
            if v > 0.5:
                over[a + " / " + b] = round(v, 1)
    report["overlaps_mm3"] = over

    def gap(a, b):
        return round(a.distToShape(b)[0], 2)

    report["clearance_mm"] = {
        "pi to upper body": gap(dm["pi"], parts["body_upper"].cut(cyl(200, Z_J, Z_PI + 0.01))),
        "mic array to upper body": gap(dm["array"], parts["body_upper"]),
        "mics to the lid above them": gap(mic_cans(), parts["lid"]),
        "mic O-ring to the LED beside it": gap(dm["mic_orings"], dm["leds"]),
        "mic O-ring: how far it hangs out past the board's edge (the bracket's tab is under that part)": round(MIC_C + MRING_R - ARR_CORNER, 2),
        "mic O-ring: room round the mic's corners inside it": round(P["mic_oring_id"] / 2 - math.hypot(1.88, 1.48), 2),
        "bracket's tabs to the board's edge": gap(parts["mic_bracket"].common(cyl(200, Z_ARR - ARR_T + 0.05, Z_ARR)), array_plate(0, Z_ARR - ARR_T, Z_ARR)),
        "bracket to the lid": gap(parts["mic_bracket"], parts["lid"]),
        "bracket to the upper body": gap(parts["mic_bracket"], parts["body_upper"]),
        "bracket to the hat's tallest part": round(Z_BR0 - (Z_PT + HAT_UNDER + 9.0), 2),
        "button cap to the lid, all round": gap(parts["button"], parts["lid"]),
        "button cap: how far it can lift before its foot meets the lid": round(Z_LU - (Z_ARR + P["btn_h"] + 0.4 + CAP_FOOT_R - CAP_HOLE_R), 2),
        "button cap's foot to the mic board under it": gap(parts["button"], dm["array"].cut(cyl(6, Z_ARR - 5, Z_ARR + 5, BTN_X, 0))),
        "flex cable socket (2 mm tall assumed) to lid": gap(array_socket(), parts["lid"]),
        "hat's tallest part to the mic board": round(Z_ARR - ARR_T - (Z_PT + HAT_UNDER + 9.0), 2),
        "lock ring to the lid, apart from where they press together": gap(parts["lock_ring"].common(cyl(LK_R, Z_LK, Z_BR0)), parts["lid"]),
        "lock ring to the upper body": gap(parts["lock_ring"], parts["body_upper"]),
        "lid's hooks to the upper body": gap(fuse(*[hook(a) for a in MIC_ANG]).common(slab(OUT, 0, Z_LU - 0.2)), parts["body_upper"]),
        "lid's hooks to the pi's tallest socket": round(Z_LK + HK_TIP - LK_R - 1.2 - (Z_PT + 16.0), 2),
        "seal groove: flat left outside it, and between it and the O-ring seats": [round(r_out(Z_J) + 0.15 - 0.8 - SEAL_R0 - P["seal_w"], 2), round(SEAL_R0 - JOINT_R - P["seal_ring_d"] / 2, 2)],
        "O-ring seat to the edge of the screw column under it": round(4.5 - P["seal_ring_d"] / 2, 2),
        "O-ring round a joint screw: how much it is squeezed, percent": round(100 * (1 - P["seal_ring_h"] / P["oring_cs"])),
        "lock ring to the pi's tallest socket": round(Z_LK - (Z_PT + 16.0), 2),
        "lock ring to the hat": gap(parts["lock_ring"], dm["hat"]),
        "mic board to the pins on the posts (it rests on the O-rings, not on these)": round(P["oring_sq"] - PIN_H, 2),
        "O-ring: how much it is squeezed, percent": round(100 * (1 - P["oring_sq"] / P["oring_cs"])),
        "O-ring: how much it is stretched over its pin, percent": round(100 * (2 * PIN_R / P["oring_id"] - 1)),
        "hat to upper body": gap(dm["hat"], parts["body_upper"]),
        "usb-c plug to upper body": gap(dm["plug_usbc"], parts["body_upper"]),
        "hdmi plug to upper body": gap(dm["plug_hdmi"], parts["body_upper"]),
        "network plug to upper body": gap(dm["plug_net"], parts["body_upper"]),
        "speaker magnet to the floor above": round(Z_J - (Z_B0 + P["spk_rear"]), 2),
        "speaker basket to the hole in the baffle, bosses, walls": gap(dm["basket"], parts["body_lower"]),
        "speaker frame to the feet": gap(dm["speaker"], parts["feet"]),
        "sealing rim around the baffle hole, narrowest": round(P["spk_frame_a"] / 2 - P["spk_cutout"] / 2, 2),
        "speaker screw hole to the edge of the baffle hole": round(math.hypot(*SPK_HOLES[0]) - 1.3 - P["spk_cutout"] / 2, 2),
        "speaker cone to deflector tip": gap(dm["cone"], parts["feet"]),
        "leds to lid": gap(dm["leds"], parts["lid"]),
    }
    if P["port_d"]:
        px, py = pol(P["port_r"], P["port_ang"])
        report["clearance_mm"].update({
            "speaker basket to port tube": gap(dm["basket"], port_tube()),
            "speaker frame to the port's mouth": gap(dm["speaker"], cyl(P["port_d"] / 2 + PORT_FLARE, Z_SF, Z_B0, px, py)),
            "port tube to the room's wall": gap(port_tube().cut(cyl(200, Z_B0 - 1, Z_B1 + 1)), slab(OUT, Z_B1, Z_J).cut(slab(INNER, Z_B1 - 1, Z_J + 1))),
            "port top to the floor above": round(Z_J - (Z_B0 + P["port_len"]), 2)})
    if P["back_d"]:
        report["clearance_mm"].update({
            "back port's wall to the speaker's basket": gap(back_walls().common(slab(OUT, Z_B1 + 0.5, Z_J)), dm["basket"]),
            "back port's open end to the floor above": round(Z_J - BK_TOP, 2),
            "back port's roof to the floor above": round(Z_J - BK_ROOF - BK_W, 2)})
    # the little room round each mic, under the lid and inside its O-ring, and the short hole up from it: where they ring
    room = math.pi * (P["mic_oring_id"] / 2) ** 2 * P["oring_sq"] + 4.36 * 3.56 * (MIC_H + MIC_CLEAR - P["oring_sq"]) - 3.76 * 2.96 * MIC_H
    neck = 1.05 + 1.45 * 1.1                                          # the 2.2 mm hole, plus the air that moves with it at both ends
    report["mic_channel"] = dict(room_mm3=round(room, 1), rings_at_khz=round(343 / (2 * math.pi) * math.sqrt(math.pi * 1.1 ** 2 / (room * neck)), 1))
    # air in the speaker room and what each port tunes it to
    air = slab(INNER, Z_B1, Z_J).cut(parts["body_lower"]).Volume
    inside = dm["basket"].common(cyl(200, Z_B1, Z_J))
    air -= inside.Volume + cone(*((47.0, 30.0) if SPEAKER == "4inch" else (21.5, 15.5)), Z_B1, Z_B0 + P["spk_rear"] - 13).Volume * 0.35     # metal, and a guess for cone and coil
    d = P["port_d"]
    bore = math.pi * (d / 2) ** 2 * (Z_B0 + P["port_len"] - Z_B1)                 # the port's own air, inside the room
    report["speaker_room_litres"] = round((air - bore) / 1e6, 3)
    if d:
        s_, leff = math.pi * (d / 2000) ** 2, P["port_len"] / 1000 + 0.73 * d / 1000
        report["port"] = dict(bore_mm=d, length_mm=P["port_len"], tuned_to_hz=round(343 / (2 * math.pi) * math.sqrt(s_ / (air * 1e-9 * leff))))
    if P["back_d"]:
        left = (air - back_channel().Volume) * 1e-9                                  # the channel's own air does not count
        r, n = P["back_d"] / 2000, P["back_len"]
        report["speaker_room_litres"] = round(left * 1e3, 3)
        report["port"] = dict(mouth_mm=P["back_d"], length_mm=n, second_leg_ends_at=round(BK_TOP, 1), area_mm2=[round(math.pi * r * r * 1e6), round(math.radians(BK_A) * BK_RM * (BK_R1 - BK_R0))],
                              tuned_to_hz=round(343 / (2 * math.pi) * math.sqrt(math.pi * r * r / (left * (n / 1000 + 1.46 * r)))))
    sd = math.pi * (20.0 if SPEAKER == "small" else 41.5) ** 2      # cone plus half the surround
    rf = P["spk_frame_a"] / 2
    report["exit_area_vs_cone_area"] = {
        "cone_mm2": round(sd),
        "ring_under_the_speaker_frame_mm2": round(2 * math.pi * rf * (Z_SF - P["spk_front"] - deflector_z(rf))),
        "open_part_between_feet": round(1 - 4 * 14.0 / (2 * math.pi * FOOT_R), 2)}
    report["speaker_as_modelled"] = {k: v for k, v in P.items() if k.startswith("spk_")}
    report["speaker_screw_holes_xy"] = [[round(x, 2), round(y, 2)] for x, y in SPK_HOLES]
    report["outside_mm"] = dict(diameter=round(2 * P["r_max"], 1), height=round(Z_TOP, 1))
    json.dump(report, open(os.path.join(out, "report.json"), "w"), indent=1)
    comp = Part.makeCompound(list(parts.values()) + list(dm.values()))
    comp.exportStep(os.path.join(out, "jarvis_case.step"))
    # a cut-open view for the pictures
    half = box(-200, 200, -200, 0, -10, 300)
    half.rotate(V(0, 0, 0), V(0, 0, 1), float(os.environ.get("JARVIS_CUT", "-20")))
    os.makedirs(os.path.join(out, "section"), exist_ok=True)
    for name, s in list(parts.items()) + [("x_" + k, v) for k, v in dm.items()]:
        c = s.cut(half)
        if c.Volume > 1:
            mesh(c, os.path.join(out, "section", name + ".stl"), fine=0.06)
    print(json.dumps(report, indent=1))


main()
