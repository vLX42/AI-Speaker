# Jarvis case

Round body, 150 mm wide and 117 mm tall, on four feet. The speaker screws on from below, under the
body, and fires down into a 23 mm gap over a cone that turns the sound outward. Its magnet goes up
into a closed room with a tuned port. Pi and HAT sit in their own room above that. The mic board
hangs under the lid on four screws, joined to the HAT by its flex cable only. A 15 mm cap
in the lid, with a microphone on it, stands on the board's push button: press to talk.

Pictures: `renders/` (front, back, section, exploded, top, under, lid_orings, bracket, bracket_under), made with `render.py`.
`renders/room.webp` is the living room picture: `render_room.py` renders the room once and the light of
each of the 12 LEDs on its own, `room_lights.py` adds them up frame by frame with the colours `pi/leds.py` gives.
Print files: `out/print/*.stl`, eight of them, each already lying the way it prints. `out/jarvis_case.step` for CAD.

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
| Stack as Seeed builds it: underside of the Pi's board to top face of the mic board | 26.6 mm | `stack_h` |
| Push button on the mic board | 14 mm from the centre, away from the cable slot. Height 2 mm is a guess | `BTN_X`, `btn_h` |

The screw holes are the one place where a millimetre matters. So print `fit_test.stl` first (ten
minutes): lay the speaker in it face up. The magnet goes down through the hole, the frame drops into
the shallow pocket and you see the four holes line up, or not. The two solder tabs have to pass the
48.5 mm hole as well: bend them in towards the basket first. If something is off, change the number
at the top of `jarvis_case.py` and run it again (takes 20 seconds).

The stack height no longer decides where the mics sit. The mic board screws to posts under the lid,
so lid, posts and the mics' sound holes are one printed part and the mics end up right under their holes
whatever the stack does. `stack_h` and `head` only set how tall the body is. Under the mic board there are
5.6 mm to the tallest part of the HAT, which is where the spare flex cable folds away. Still check
what sticks out under the Pi at its four holes: the posts have 6.2 mm wide, 2.3 mm deep pockets for
screw heads or nuts.

```bash
cd case && /Applications/FreeCAD.app/Contents/Resources/bin/freecadcmd jarvis_case.py
```

## Printing

All parts print without supports. Bed at least 160 x 160 mm.

| File | Material | Notes |
|---|---|---|
| `body_lower.stl` | black | baffle on the bed: the face the speaker seals against comes out flat. The port tube is part of it |
| `body_upper.stl` | black | floor on the bed. The cable niche has a 31 mm bridge |
| `feet.stl` | black | |
| `lid.stl` | black | top face on the bed, so a smooth plate gives a smooth top. |
| `mic_bracket.stl` | black | as it lies. The frame the mic board sits in: its six tabs carry the mics' O-rings where they hang out past the board |
| `button.stl` | black | top face on the bed. The microphone is a 0.5 mm deep mark in that face; fill it with paint if you like |
| `light_ring.stl` | clear | wide face down, 100 % infill |

0.2 mm layers, 4 walls, 30 to 40 % infill for weight. About 280 g of black in all. Largest part is
150 x 150 x 49 mm.

## Hardware

All screws go straight into 2.6 mm printed holes.

- 4 x M3 x 10: speaker to the underside of the body, from below (the holes are closed at the top, so no leak)
- 4 x M3 x 16: feet, from below
- 4 x M3 x 12: upper body to lower body, from inside the electronics room
- 3 x M3 x 10 countersunk: lid
- 4 x M2.5 x 8: bracket and mic board to the posts under the lid, from below, into 2.1 mm printed holes
- 4 x O-ring 3.15 mm inside, 1.8 mm thick (the smallest in Lidl's Parkside 419-piece set): one on the pin of each
  of those posts. The mic board rests on them
- 6 x O-ring 5 mm inside, 1.8 mm thick (also in the Parkside set): one round each mic, squeezed between lid and board. 5.3 mm inside also
  fits. Smaller does not go round the mic, larger lands on the LED beside it (there is 0.3 mm to spare)
- A strip of soft foam, 2 to 3 mm thick, between the two body halves
- Thin foam tape or a bead of flexible glue: a ring on the back of the speaker's rim. The flat it seals on is
  only 2.5 mm wide at the sides
- Hot glue or putty for the speaker wire hole
- Optional: four 12 mm rubber pads, a handful of wadding in the speaker room

## Assembly

1. Speaker wire: push the bare end down through the hole in the upper body's floor, so the plug for
   the HAT stays in the electronics room.
2. Foam strip on the rim, upper body onto lower body, four screws from the electronics room. Pull the
   wire out through the big hole in the underside. Seal the wire hole.
3. Bend the speaker's solder tabs in. Solder the wire to the speaker, outside the case. Foam ring on
   the back of its rim, magnet up through the hole, four screws from below. The frame's shorter sides
   point at the port and away from it.
4. Screw the feet on.
5. Pi and HAT, without the mic board and without the upper standoffs, onto the four posts. HDMI and
   USB-C face the niche, network faces the funnel. The screws that held the mic board now hold the HAT.
6. Lid upside down on the table. Clear ring into its groove from the top (a drop of glue if loose).
   Drop the button cap into its hole, foot up, rib in the groove. Push an O-ring over the pin on each of
   the four posts: it is a little tight, so it stays there, also the next time the lid comes off.
   Lay a 5 mm O-ring in the round seat at each of the six mics: the rim round it keeps it where it belongs.
   Flex cable into the mic board's socket, then the board face down onto the rings, its push button over
   the cap. Bracket on top, tabs down: they drop in beside the six mic corners, so it only goes on one way.
   Four M2.5 x 8 screws through bracket and board: stop about one turn after the screw meets the bracket,
   when the rings are squeezed to roughly three quarters. The cap is now caught between lid and board.

![The lid from below, O-rings in their seats](renders/lid_orings.jpg)

Why the bracket: each mic sits half a millimetre from the board's edge, so a ring round it hangs 2 mm out
past the edge and the lid would press that part against nothing. The bracket's tab is level with the
board's top face right there, so the ring lies on board and tab and is squeezed all the way round.

![Mic board in its bracket, from above](renders/bracket.jpg)
![The same from below](renders/bracket_under.jpg)

(Rings red and bracket grey in the pictures only, so they show. Print the bracket black.)
7. Lid beside the body, other end of the flex cable into the HAT, fold the spare cable in over the HAT.
8. Lid on, three screws. It only fits one way round now, the way the cable reaches.

To change the speaker later: feet off, four screws, done. Nothing else has to open.

## The button

A loose 15 mm cap in the lid, right over the push button on the mic board (14 mm from the centre). It
stands on the push button and sticks 0.8 mm up out of the lid. Its foot is 17 mm wide, the hole is
15.5 mm, so it goes in from below before the mic board and cannot come out. A rib on its side runs in
a groove in the hole and keeps the microphone the right way up. Nothing bends, so nothing can snap.
The cap can lift 0.85 mm before its foot meets the lid.

The push button's height is a guess (2 mm). Taller than about 2.8 mm and the lid holds it down all
the time: `btn_h` up, or file a little off the cap's foot. Lower than 2 mm and the cap just sits a
bit deeper.

The software for it is not written yet. The board's button is said to be on GPIO26.

## The port

One tube, 14 mm bore and 37 mm long, printed as part of the lower body. With 0.59 litre of air that
tunes the room to about 128 Hz. A best guess: the speaker is a satellite from a 2.1 set, 4 ohm, made
to hand over to a subwoofer at about 150 Hz, so the room is tuned a little under where the speaker
gives up, and the bore is as wide as the length allows to keep wind noise down.

It cannot be swapped any more. Booming on one note: push a wad of foam into the tube, that makes it a
closed box. Thin: nothing to gain from the port, this speaker has no more bass to give.

## Not verified

Nothing has been printed and nothing was measured with a caliper. Checked in the model only: no part
overlaps another or the boards, and the clearances in `out/report.json` (speaker frame to the port's
mouth 5.3 mm, to the feet 4.8 mm, basket to the hole 1.25 mm, cone to the deflector 7.5 mm, flex cable
socket to the lid 3.4 mm if the socket is 2 mm tall). Calculated, not measured: the mic channel
(the little room inside the O-ring, 1 mm of 2.2 mm bore, 5 mm funnel) resonates at about 15 kHz, above the
8 kHz Jarvis uses.
The O-rings' thickness is assumed, not measured: 1.8 mm, the standard for these sizes. If yours differ, set
`oring_cs`, `oring_sq` and `mic_oring_id` in `jarvis_case.py` and rebuild. The rings at the posts give the board a soft
seat that cannot buzz; the screws still touch the board, so this is not full vibration isolation.
The mic board itself was only read off Seeed's drawing of its top face. Look at yours before printing: the
mic rings need 4.5 mm of bare board round the middle of each mic (only the mic inside, no small parts under
the ring), and the bracket touches the underside at the four screw holes and 1.5 mm in from the edge at the
six mic corners. Between the tab and the board's edge there is a 0.2 mm slit under each ring, a small leak.
O-rings are much stiffer than foam: the ten of them push back with roughly 100 N in all, which the four
screws hold, and the two mics furthest from a screw are squeezed a little less than the other four.
Not checked: real fit, the sound, mic pickup through the holes, the feel of the button, whether
the cap rattles when the speaker plays, and heat. The Pi runs at 64 C in open air today; the case has
cable openings low and fourteen gills high, but a heatsink on the Pi is a good idea.
