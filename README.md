# Jarvis

A home-made smart speaker that speaks Danish. Raspberry Pi 4, a ReSpeaker 6-mic array on top, a small
speaker firing down, all in a 3D printed case.

![Jarvis on a shelf, the ring going from idle to listening, thinking and speaking](case/renders/room.webp)

A render, not a photo: the case is not printed yet. Nothing moves but the light, and the colours come from the
same LED code that runs on the speaker ([pi/leds.py](pi/leds.py)): idle, listening, thinking, speaking, idle.

**Where it stands:** the software runs on the Pi every day. The case is designed and the print files
are here, but nothing is printed yet. Every picture on this page is a render of the model, not a photo.

## How it is going to look

150 mm wide, 117 mm tall, black PLA with a clear ring over the 12 LEDs. The ring glows orange when
nobody is talking to it, and shows where it hears you from when you do. The button with the microphone on
top is press to talk, for when you do not feel like saying its name.

| From above | Back | Below |
|---|---|---|
| ![From above](case/renders/top.jpg) | ![Back](case/renders/back.jpg) | ![From below](case/renders/under.jpg) |
| Six small holes in the lid, one over each mic. The round thing with the microphone is the button | Network, one HDMI and USB-C come out here | The speaker, screwed on from the outside, and the bass port |

### Inside

![Cut through the middle](case/renders/section.jpg)

Two rooms. The speaker sits at the bottom and fires down at a cone that spreads the sound out
between the four feet. Its back side is a closed 0.59 litre room with a tuned port (bass reflex).
The Pi and the HAT sit in their own room above, with only a thin speaker wire going between the two.
The mic board hangs right under the lid, so each mic is a few millimetres from its hole.

![All the parts](case/renders/exploded.jpg)

### Print files

All in [`case/out/print/`](case/out/print/), each already lying the way it prints. No supports.

| File | Colour | What |
|---|---|---|
| [`fit_test.stl`](case/out/print/fit_test.stl) | any | Print this first: checks the speaker's screw holes in ten minutes |
| [`body_lower.stl`](case/out/print/body_lower.stl) | black | The speaker's room, with the bass port |
| [`body_upper.stl`](case/out/print/body_upper.stl) | black | The room for the Pi and the HAT |
| [`feet.stl`](case/out/print/feet.stl) | black | Four feet and the cone that spreads the sound |
| [`lid.stl`](case/out/print/lid.stl) | black | The top, with the mic holes |
| [`mic_bracket.stl`](case/out/print/mic_bracket.stl) | black | Holds the mic board up against the lid's O-rings |
| [`button.stl`](case/out/print/button.stl) | black | The press to talk button |
| [`light_ring.stl`](case/out/print/light_ring.stl) | clear | The ring over the LEDs |

For CAD there is a [STEP file](case/out/jarvis_case.step) with everything assembled. Sizes, print settings, screws and
assembly order: [case/README.md](case/README.md).

## What it does

- **Wake word on the Pi.** Only "Hey Jarvis" detection runs locally (openWakeWord). Nothing leaves
  the house until it hears that.
- **Then a live voice session in the cloud** (Gemini Live, the `gemini-live-1` model). Mic audio up, spoken Danish answers down.
  You can interrupt it. The session closes after a few seconds of silence.
- **Uses all six mics.** It finds the direction of the voice, points a beam that way and lights the
  LED ring towards you. Echo cancelling runs against the HAT's own playback loopback.
- **Music.** The Pi is also a Spotify speaker (go-librespot) with HDMI out to a receiver. Jarvis
  finds playlists, albums, artists and songs, starts them, skips, pauses and sets the volume.
  Works with more than one Spotify account in the house.
- **Guesses who is talking** from the pitch of the voice, and picks that person's playlists.
- **Asks before it takes over the receiver.** If music starts while the receiver is off or on the TV
  input, it asks if it should switch, and then if the TV should be turned off.
- **Learns what each of us plays** and when, so "put some music on" picks something that fits.
- **Listens for your own names.** It gives the voice model a list of your artists and playlists, so an odd name
  is heard right. In a test with a computer voice that took it from 7 to 12 right out of 12.
- **Radio.** DR's channels (P1 to P8 Jazz) on the same speakers. Silent while you talk to it.
- **News briefing** from DR's headlines.
- **New films and series** on the home Jellyfin server.
- **Timers and alarms**, kept on the Pi so they survive a restart. "A timer for a soft-boiled egg" works too.
- **Looks things up instead of guessing.** Wikipedia, MedlinePlus for health questions,
  a calculator on the Pi and the ECB's exchange rates.
- **Weather** from Open-Meteo, **Google search** for current things. The search is a tool of its own: with Google's
  built-in one switched on, the voice model googled the weather and the news instead of using the tools above.
- **TickTick** for the shopping list and to-dos, through TickTick's own MCP server.
- **Memory.** A plain local file of short notes it writes itself when it learns something lasting.

## Hardware

- Raspberry Pi 4 on a network cable, 15 W USB-C supply
- [ReSpeaker 6-Mic Circular Array kit](https://wiki.seeedstudio.com/ReSpeaker_6-Mic_Circular_Array_kit_for_Raspberry_Pi/) (HAT + mic board with 12 LEDs)
- A 2 inch, 4 ohm speaker on the HAT's speaker output
- The printed case, about 270 g of black PLA and a little clear

## What is in here

| Folder | What |
|---|---|
| [`pi/`](pi/) | Everything that runs on the Pi. `assistant.py` is the main program |
| [`pi/player/`](pi/player/) | The Spotify player setup and the three systemd services |
| [`case/`](case/) | The case as a FreeCAD script, the print files (`case/out/print/*.stl`), a STEP file and the renders |
| [`led-preview.html`](led-preview.html) | The LED animations in a browser, made from the same code that drives the ring |

## Running it yourself

1. Raspberry Pi OS Lite 64-bit. The mic driver does not build on new kernels as Seeed ships it,
   so I made a fork that works on 6.18: [vLX42/seeed-voicecard, branch v6.18](https://github.com/vLX42/seeed-voicecard/tree/v6.18).
2. Copy `pi/` to `~/jarvis` on the Pi and make a venv there with `numpy`, `soxr`, `livekit`,
   `pyopen-wakeword`, `google-genai` and `spidev`.
3. Put your Gemini API key in `~/jarvis/.env` as `GEMINI_API_KEY=...`. That costs money per
   conversation. For me it was about 2.70 DKK for a day with 22 requests,
   on the voice model before this one. `gemini-live-1` needs a paid key.
4. Start it: `~/jarvis/venv/bin/python ~/jarvis/assistant.py --voice Charon --language da-DK --web-search`

The built-in instructions are in Danish. Pass `--prompt-file` to use your own.

Things about your own home go in small JSON files next to the code, not in the code. All are optional:

| File | For |
|---|---|
| `~/jarvis/spotify.json` | names for the Spotify accounts, for "play Anna's playlist" |
| `~/jarvis/voices.json` | which name has the low voice and which the high one |
| `~/jarvis/ticktick.json` | which TickTick list is the shopping list |
| `~/jarvis/radio.json` | which regional P4, and your own extra stations |
| `~/jarvis/care.json` | `{"people": ["anna"]}`: who it is a little extra gentle with (short answers, small offers, never nagging) |

The format of each is at the top of `spotify.py`, `voice.py`, `ticktick.py` and `radio.py`.

Optional extras:

- Radio needs a player program on the Pi: `sudo apt install ffmpeg` (or mpv).
- New films and series need two more lines in `~/jarvis/.env`: `JELLYFIN_URL=http://<server>:8096` and
  `JELLYFIN_API_KEY=...` (made in Jellyfin under Dashboard, API Keys).
- The receiver part reads the address from `~/jarvis/player/receiver-volume.env`, the same file the volume bridge uses.
- Leave parts out with `--skip`, for example `--skip radio receiver`.

## Not verified

- The case is not printed. Fit, sound, how well the mics hear through the lid, and heat are all untested.
  The speaker's sizes were read off photos with a ruler in them, good to about a millimetre.
  Print `fit_test.stl` first, it takes ten minutes.
- It is built for my living room: one Pi, Danish, a Pioneer receiver. Expect to change things.
- Everything runs on the Pi with the real voice model, but the newest parts were tested with typed questions and a
  computer voice, with the sound going to a file. Not tried yet: radio out loud, switching the real receiver, and a
  real Jellyfin server. Whether the TV obeys the receiver's off command is unknown.
- Known misses: it sometimes shortens a long playlist name and picks the wrong one, and it can answer what something
  costs without looking it up.
