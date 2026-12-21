# Jarvis case

Round body, 150 mm wide and 117 mm tall, on four feet. The speaker screws on from below, under the
body, and fires down into a 23 mm gap over a cone that turns the sound outward. Its magnet goes up
into a closed room with a tuned port. Pi, HAT and mic array sit in their own room above that.

Pictures: `renders/` (front, back, section, exploded, top, under).
Print files: `out/print/*.stl`, each already lying the way it prints. `out/jarvis_case.step` for CAD.

## Sizes, read off the photos

Nothing here was measured by hand. The speaker's sizes come from the photos with the folding ruler
across it (8 pixels per mm, ruler width 16 mm used as a cross-check), with 2.5 % added because the
ruler's face is a few mm nearer the camera than the frame. Good to about a millimetre.

| What | Value | Name in the script |
|---|---|---|
| Speaker frame | 53.5 x 55 mm | `spk_frame_a`, `spk_frame_b` |
| Screw holes, centre to centre | 39.5 x 47 mm, holes about 3 mm | `spk_hole_a`, `spk_hole_b` |
| Basket just behind the frame's rim | about 46 mm, hole in the baffle is 48.5 | `spk_cutout` |
| Rim thickness, surround in front of it | 3 mm, 2.5 mm | `spk_flange`, `spk_front` |
| Back of the rim to back of the magnet | 30 mm (room for 49) | `spk_rear` |
| Magnet | 28.5 mm across | `spk_magnet_d` |
| Stack: underside of the Pi's board to top face of the mic board | 26.6 mm | `stack_h` |

The screw holes are the one place where a millimetre matters. So print `fit_test.stl` first (ten
minutes): lay the speaker in it face up. The magnet goes down through the hole, the frame drops into
the shallow pocket and you see the four holes line up, or not. The port pushes into the socket from
the other side. If something is off, change the number at the top of `jarvis_case.py` and run it
again (takes 20 seconds).

The stack height is Seeed's drawings plus their photo, where the upper standoffs look as tall as the
lower 11 mm ones. The mic tubes in the lid stop 1.5 mm above the mics, so a millimetre either way is
taken up by the foam rings. Also check what sticks out under the Pi at its four holes: the posts
have 6.2 mm wide, 2.3 mm deep pockets for screw heads or nuts.

```bash
cd case && /Applications/FreeCAD.app/Contents/Resources/bin/freecadcmd jarvis_case.py
```

## Printing

All parts print without supports. Bed at least 160 x 160 mm.

| File | Material | Notes |
|---|---|---|
| `body_lower.stl` | black | baffle on the bed: the face the speaker seals against comes out flat |
| `body_upper.stl` | black | floor on the bed. The cable niche has a 31 mm bridge |
| `feet.stl` | black | |
| `lid.stl` | black | top face on the bed, so a smooth plate gives a smooth top |
| `light_ring.stl` | clear | wide face down, 100 % infill |
| `port_12mm.stl` | black | start with this one |
| `port_14mm.stl`, `port_10mm.stl`, `port_plug.stl` | black | for tuning, see below |

0.2 mm layers, 4 walls, 30 to 40 % infill for weight. About 270 g of black in all. Largest part is
150 x 150 x 49 mm.

## Hardware

All screws go straight into 2.6 mm printed holes.

- 4 x M3 x 10: speaker to the underside of the body, from below (the holes are closed at the top, so no leak)
- 4 x M3 x 16: feet, from below
- 4 x M3 x 12: upper body to lower body, from inside the electronics room
- 3 x M3 x 10 countersunk: lid
- Soft foam about 2 mm: a small ring on each mic tube, and a strip between the two body halves
- Thin foam tape or a bead of flexible glue: a ring on the back of the speaker's rim. The flat it seals on is
  only 2.5 mm wide at the sides
- Hot glue or putty for the speaker wire hole
- Optional: four 12 mm rubber pads, a handful of wadding in the speaker room

## Assembly

1. Speaker wire: push the bare end down through the hole in the upper body's floor, so the plug for
   the HAT stays in the electronics room.
2. Foam strip on the rim, upper body onto lower body, four screws from the electronics room. Pull the
   wire out through the big hole in the underside. Seal the wire hole.
3. Solder the wire to the speaker, outside the case. Foam ring on the back of its rim, magnet up
   through the hole, four screws from below. The frame's shorter sides point at the port socket and
   away from it.
4. Push a port into its socket from below. Screw the feet on.
5. Lower the Pi stack onto the four posts. HDMI and USB-C face the niche, network faces the funnel.
6. Clear ring into the lid's groove from the top (a drop of glue if loose). Foam rings on the six tubes.
7. Lid on, three screws. It fits in any of its three positions.

To change the speaker later: feet off, four screws, done. Nothing else has to open.

## Tuning the port

The speaker's data is unknown, so the port is a guess that can be changed. With 0.59 litre of air:

| Insert | Tuned to |
|---|---|
| `port_14mm` | about 128 Hz |
| `port_12mm` | about 112 Hz |
| `port_10mm` | about 95 Hz |
| `port_plug` | closed box |

Booming on one note: go one size smaller or use the plug. Thin: go one size larger.

## Not verified

Nothing has been printed and nothing was measured with a caliper. Checked in the model only: no part
overlaps another or the boards, and the clearances in `out/report.json` (speaker frame to the port's
rim 4.3 mm, to the feet 4.8 mm, basket to the hole 1.25 mm, cone to the deflector 7.5 mm). Not
checked: real fit, the sound, mic pickup through the tubes, and heat. The Pi runs at 64 C in open air today; the case has cable openings low and fourteen gills
high, but a heatsink on the Pi is a good idea.
