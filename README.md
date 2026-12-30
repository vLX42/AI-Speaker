# Jarvis

A home-made smart speaker that speaks Danish. Raspberry Pi 4, a ReSpeaker 6-mic array on top, a small
speaker firing down, all in a 3D printed case.

![Jarvis on a shelf, the ring going from idle to listening, thinking and speaking](case/renders/room.webp)

A render, not a photo, but this is how the printed one looks. Nothing moves but the light, and the colours come from the
same LED code that runs on the speaker ([pi/leds.py](pi/leds.py)): idle, listening, thinking, speaking, idle.

**Where it stands:** the software runs on the Pi every day, in the printed case with a 108 mm speaker. The pictures
on this page are renders of the model, not photos.

## How it looks

150 mm wide, 172 mm tall, black PLA with a clear ring over the 12 LEDs. The ring glows orange when
nobody is talking to it, and shows where it hears you from when you do. The button with the microphone on
top turns the mics off and on. While they are off, the ring slowly fades between purple and black.

| From above | Back | Below |
|---|---|---|
| ![From above](case/renders/top_4inch.jpg) | ![Back](case/renders/back_4inch.jpg) | ![From below](case/renders/under_4inch.jpg) |
| Six small holes in the lid, one over each mic. The round thing with the microphone is the button | Network, one HDMI and USB-C come out here. The round hole is the bass port | The speaker, screwed on from the outside |

### Inside

![Cut through the middle](case/renders/section_4inch.jpg)

Two rooms. The speaker sits at the bottom and fires down at a cone that spreads the sound out
between the four feet. Its back side is a closed 1.2 litre room with a tuned port in the back (bass reflex).
The Pi and the HAT sit in their own room above, with only a thin speaker wire going between the two.
The mic board hangs right under the lid, so each mic is a few millimetres from its hole.

![All the parts](case/renders/exploded_4inch.jpg)

### Print files

For the 108 mm speaker in the pictures: [`case/out_4inch/print/`](case/out_4inch/print/). There is also a smaller version, 121 mm tall,
for a 2 inch speaker: [`case/out/print/`](case/out/print/). Each part already lies the way it prints. No supports.

| File | Colour | What |
|---|---|---|
| [`fit_test.stl`](case/out_4inch/print/fit_test.stl) | any | Print this first: checks the speaker's screw holes in ten minutes |
| [`body_lower.stl`](case/out_4inch/print/body_lower.stl) | black | The speaker's room, with the bass port |
| [`body_upper.stl`](case/out_4inch/print/body_upper.stl) | black | The room for the Pi and the HAT |
| [`feet.stl`](case/out_4inch/print/feet.stl) | black | Four feet and the cone that spreads the sound |
| [`lid.stl`](case/out_4inch/print/lid.stl) | black | The top, with the mic holes |
| [`mic_bracket.stl`](case/out_4inch/print/mic_bracket.stl) | black | Holds the mic board up against the lid's O-rings |
| [`lock_ring.stl`](case/out_4inch/print/lock_ring.stl) | black | Twists in under the lid and holds the bracket, no screws |
| [`button.stl`](case/out_4inch/print/button.stl) | black | The mute button |
| [`light_ring.stl`](case/out_4inch/print/light_ring.stl) | clear | The ring over the LEDs |

For CAD there is a [STEP file](case/out_4inch/jarvis_case.step) with everything assembled. Sizes, print settings, screws and
assembly order: [case/README.md](case/README.md). Make it airtight: one round of electrical tape gave mine about 3 dB more bass, measured.

## What it does

- **Wake word on the Pi.** Only the listening for "Hey Jarvis" (or "Hej Jarvis") runs locally (openWakeWord). Nothing
  leaves the house until it hears that.
- **Then a live voice session in the cloud** (Gemini Live, the `gemini-live-1` model). Mic audio up, spoken Danish answers down.
  You can interrupt it. The session closes after a few seconds of silence.
- **Does what it is told and keeps quiet.** Ask for a song, a timer or more volume and it just does it, and the music comes
  straight back up. It only speaks when you asked something, when it is in doubt, or when something went wrong.
- **Uses all six mics**, or the ones that still work. It finds the direction of the voice, points a beam that way and lights the
  LED ring towards you. Echo cancelling runs against the HAT's own playback loopback.
- **Hears you over the music.** It gets a copy of what goes out over HDMI and subtracts that from what the mics hear.
  With the music louder than the voice it hears about 32 of 48 test calls (computer voices). Without it that was 11 of 24, and 1 of 9 over very loud music.
  When the sound was mostly music, two wake word models have to agree, so a song does not wake it so easily.
- **Mute button.** Muted, the sound is thrown away before anything on the Pi hears it, and a running conversation ends. It is done in
  software, the mics keep their power. It listens after every start; `--muted` starts it with the mics off. Alarms still ring, and the button stops them.
- **Only listens to the room it is in.** A wake word much quieter than a real call (`--min-level`, -52 dBFS) is talk from further away and
  is ignored. It was -45, until that shut out quiet calls in the evening.
- **Music.** The Pi is also a Spotify speaker (go-librespot) with HDMI out to a receiver. Jarvis
  finds playlists, albums, artists and songs, starts them, skips, pauses and sets the volume.
  It can also play on its own speaker, with an equaliser measured with its own mics.
  Works with more than one Spotify account in the house. Ask for a mood ("noget glad musik") and he picks a popular public playlist,
  not a song with that name. Ask for a song and he picks the version most people know, not a demo or a remix, unless your own version is among
  your most played on Spotify. The last 5000 songs played on the speaker are remembered too. The list stays on the Pi (`~/jarvis/spotify_history.json`). Connect each person's Spotify account on the settings page (`/spotify`, official login,
  read only) and what they play on their phone counts too: their last 50 songs every half hour, and their most played songs once a day. After a restart the account that was connected last is logged in again.
- **Guesses who is talking** from the pitch of the voice, and picks that person's playlists.
- **Asks before it takes over the receiver.** If music starts while the receiver is off or on the TV
  input, it asks if it should switch, and then if the TV should be turned off.
- **Learns what each of us plays** and when, so "put some music on" picks something that fits.
- **Listens for your own names.** It gives the voice model a list of your artists and playlists, so an odd name
  is heard right. In a test with a computer voice that took it from 7 to 12 right out of 12.
- **Radio.** DR's channels (P1 to P8 Jazz) on the same speakers. Silent while you talk to it.
- **News briefing** from DR's headlines, and technology news from Ingeniøren (ing.dk).
- **New films and series** on the home Jellyfin server.
- **Timers and alarms**, kept on the Pi so they survive a restart. "A timer for a soft-boiled egg" works too.
- **Looks things up instead of guessing.** Wikipedia, MedlinePlus for health questions,
  a calculator on the Pi and the ECB's exchange rates.
- **Weather** from Open-Meteo, **Google search** for current things. The search is a tool of its own: with Google's
  built-in one switched on, the voice model googled the weather and the news instead of using the tools above.
- **TickTick** for the shopping list and to-dos, through TickTick's own MCP server.
- **Groceries at nemlig.com.** "Put milk in nemlig" adds the milk you usually buy, from your past orders, and tells you
  about offers, a changed price or a clearly cheaper one. It only fills the basket. It can't order or pay, you do that
  yourself. Uses [handle-mcp](https://github.com/NJohansen/handle-mcp), which is unofficial, so it can break if nemlig
  changes their site.
- **Presents himself.** Say "præsenter dig selv" and he plays a recording of himself reading `intro.txt`. Change the
  text and run `make_intro.py` to record it again. The button stops it. To film it, start
  it with `kill -USR2 $(cat /tmp/leds.pid)` on the Pi.
- **Memory.** A plain local file of short notes it writes itself when it learns something lasting.
- **Learns from its mistakes.** Once a night, or at the first quiet moment after a night it was off, it reads the day's conversations again and
  notes what to do differently. First real one: asked for something "munter" (cheerful) it had played the album "Mutter" by Rammstein. The
  idea is from [Hermes Agent](https://github.com/NousResearch/hermes-agent). A lesson has to quote something you said, there is room for
  25, and it never changes your own notes or its code. Ask "hvad har du lært?" or say "glem det". `--no-learning` turns it off. What a note
  can't fix ends up in `~/jarvis/improve.md`. It sends the text of the day's conversations to Google's text model, about 17,000 tokens for a busy day.

## Hardware

- Raspberry Pi 4 on a network cable, 15 W USB-C supply
- [ReSpeaker 6-Mic Circular Array kit](https://wiki.seeedstudio.com/ReSpeaker_6-Mic_Circular_Array_kit_for_Raspberry_Pi/) (HAT + mic board with 12 LEDs)
- A speaker on the HAT's speaker output: a 2 inch 4 ohm one, or a 108 mm 8 ohm one in the taller version of the case
- The printed case, about 270 g of black PLA and a little clear

## What is in here

| Folder | What |
|---|---|
| [`pi/`](pi/) | Everything that runs on the Pi. `assistant.py` is the main program |
| [`pi/player/`](pi/player/) | The Spotify player setup and the three systemd services |
| [`case/`](case/) | The case as a FreeCAD script, the print files (`case/out/print/*.stl`, and `case/out_4inch/print/*.stl` for the 108 mm speaker), a STEP file and the renders |
| [`led-preview.html`](led-preview.html) | The LED animations in a browser, made from the same code that drives the ring |

## Running it yourself

1. Raspberry Pi OS Lite 64-bit. The mic driver does not build on new kernels as Seeed ships it,
   so I made a fork that works on 6.18: [vLX42/seeed-voicecard, branch v6.18](https://github.com/vLX42/seeed-voicecard/tree/v6.18).
2. Copy `pi/` to `~/jarvis` on the Pi and make a venv there with `numpy`, `soxr`, `livekit`,
   `pyopen-wakeword`, `google-genai` and `spidev`.
3. Put your Gemini API key in `~/jarvis/.env` as `GEMINI_API_KEY=...`, or use the settings page below. That costs money per
   conversation. For me it was about 2.70 DKK for a day with 22 requests,
   on the voice model before this one. `gemini-live-1` needs a paid key. A conversation on it is about 0.11 DKK, and more than half of that is his own
   instructions and tool descriptions, sent again for every answer. So keep those short if you add something.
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

- **Just "Jarvis" as the wake word.** The built-in model wants the "Hey". Put `jarvis_v1.tflite` and `jarvis_v2.tflite` from
  the [community collection](https://github.com/fwartner/home-assistant-wakewords-collection/tree/main/en/jarvis) in
  `~/jarvis/wake/` (their licence is unclear, so they are not in here). The service file goes on without them if they are
  missing. There they only back up "Hey Jarvis", because the TV set off plain "Jarvis" now and then. To answer to that too, put `jarvis_v1`
  at 0.98 and `jarvis_v2` at 0.5. Said in Danish by 12 computer voices, plain "Jarvis" went from 60 to 77 % heard, with no
  false wakes in 35 minutes of Danish radio.
- **Music on the HAT's own speaker** instead of HDMI: build `~/jarvis/player/eq/jarvis_eq.c` (the command is at the top of it),
  copy `eq/asoundrc` to `~/.asoundrc`, set `audio_device: "speaker"` and `external_volume: false` in `player/config.yml`, and
  add `--output speaker` to `jarvis.service`. `eq/eq.txt` is for my speaker. For yours, stop Jarvis and the music, run
  `eq/sweep.py out.npz speaker` (it plays loud tones) and then `eq/response.py out.npz`.
- **Settings page:** put `pi/player/jarvis-setup.service` in `~/.config/systemd/user/`, run
  `systemctl --user enable --now jarvis-setup` and open `http://<pi>:8080`. You choose a password the first time. It sets
  everything in `.env`, has test buttons for Spotify, Jellyfin and the voice, and never shows a saved key again. You also log in to nemlig.com
  and TickTick there.
  `/record` on the same address needs no password. Press your name, walk around saying "Hey Jarvis" about 40 times with a short pause after
  each, press Stop. The Pi's own mics record it to `~/jarvis/training`. Do a quarter of an hour of "TV and talk" as well.
- **Teaching it your voices.** `venv/bin/python train_wake.py --save` trains a small check on those recordings (4 minutes on the Pi) that decides
  together with the general wake word model. It first tests itself on calls it has not seen and prints how many it hears. Here, two people
  saying "Hej Jarvis" went from 13 of 26 and 26 of 36 calls to 21 of 26 and 33 of 36, with no false wakes in 17 minutes of TV and talk. The
  general model has to be at least 30% sure by itself. The check once only knew the TV, not our own chatting, and he woke up from that. So
  record some normal talk under "TV and talk" too. The
  recordings and the result (`wake/house.npz`) stay on the Pi. Delete that file to go back.
- **A second opinion on the wake word.** With the check above in place, LiveKit's own model can have the last word. Put
  `hey_jarvis.onnx` from [livekit-wakeword v2.2.0](https://github.com/livekit/livekit-wakeword/releases/tag/v2.2.0) in `~/jarvis/livekit`
  and run `venv/bin/pip install --no-deps --target ~/jarvis/livekit/lib livekit-wakeword onnxruntime`. In our recordings it cost one of
  the 49 calls he heard before, and with everything set far too eager it cut 12 false wakes to 1. It takes 11 ms of every 80. Delete the folder to go back.
- **Stricter when the TV is on.** A film with a Jarvis in it woke him twice in one evening. The receiver tells when the TV is on, and then LiveKit's
  model has to be surer. That stopped both film clips and kept 19 of 20 other wake-ups from the same day. Needs the receiver and the second opinion above.
- **Time to think.** You can pause for a second and a half in the middle of a sentence before he answers (`--pause`, 1.6 s). Shorter makes him
  quicker and ruder: at Google's own setting he answers 0.9 s sooner. He never hangs up while somebody is talking, for up to 45 s (`--max-talk`).
- **Earlier conversations.** Every conversation starts from nothing in the cloud, so he keeps his own short copy in `~/jarvis/conversations.jsonl`
  on the Pi: when, who it sounded like, what was said and done. He looks things up there when you ask what you talked about or what he put in
  the basket, and for 15 minutes he knows the last conversation by himself, so "add milk too" works. What he read from your lists is left
  out, and so is any line with a password in it. The newest 1000 are kept. `--skip history` turns it off.
  With both voices named, everybody only gets their own conversations: ask what somebody else talked with him about, and he says you have to ask
  them. He tells voices apart by pitch, so that is a courtesy and not a lock.
- **What woke him.** Every time he wakes up, the 4 seconds before it are kept in `~/jarvis/training/wakes`, with `_talk` in the name when
  somebody then talked with him and `_empty` when nobody did. The empty ones show what fools him. Nothing of the conversation itself is
  kept there, the files stay on the Pi, and only the newest 300 are kept.
- **Hearing you over HDMI music:** build `~/jarvis/player/tap/jarvis_tap.c` (the command is at the top of it), add
  `tap/asoundrc` to `~/.asoundrc` and set `audio_device: "music"` in `player/config.yml`. It does not help against the TV's sound.
- **A bouncing logo on the TV:** the Pi's HDMI picture is a login text that never moves, which is bad for an OLED.
  `sudo bash ~/jarvis/black-screen.sh` takes it away. Put `pi/player/jarvis-screen.service` in `~/.config/systemd/user/`, run
  `systemctl --user enable --now jarvis-screen`, and a Jarvis logo bounces round like on an old DVD player.
- **A broken mic:** `--without-mics 6` leaves mic 6 out.
- Radio needs a player program on the Pi: `sudo apt install ffmpeg` (or mpv).
- nemlig.com needs a helper on the Pi: `bash ~/jarvis/nemlig_login.sh --install-only`. Then log in on the settings page. Your password is not
  saved, only the login cookie. Without it the nemlig tools are just not there.
- TickTick: press Connect on the settings page and approve it. Without the page there is `ticktick_login.py`.
- New films and series need two more lines in `~/jarvis/.env`: `JELLYFIN_URL=http://<server>:8096` and
  `JELLYFIN_API_KEY=...` (made in Jellyfin under Dashboard, API Keys).
- The receiver part reads the address from `~/jarvis/player/receiver-volume.env`, the same file the volume bridge uses.
  `START` there is the volume a new Spotify session begins at and `MAX` is the loudest it can go (94 and 124 are -35 and -20 dB on mine).
- `--output voice` gives Jarvis's voice its own tuning, `pi/player/eq/voice/`: 7 dB louder here than with the music tuning, together
  with the amplifier at 31. Put a copy of `jarvis_eq.so` in that folder too.
- Turning an LG TV on and off, and opening apps on it: run `~/jarvis/venv/bin/python ~/jarvis/tv.py pair` once and say yes on the TV. It is found by its own id,
  so it may change address. Turning it on needs "Turn on via Wi-Fi" in the TV's settings. The TV takes the receiver down with it,
  so if that was on the music input it is turned back on. Other TVs get the receiver's HDMI command, which my Pioneer ignores.
- Leave parts out with `--skip`, for example `--skip radio receiver`.

## What is tried for real, and what isn't

Works here:

- Asking out loud for music, playlists, radio, volume, news, weather and TickTick tasks.
- Turning the LG TV on and off and opening apps, and switching the receiver.
- nemlig.com with a real account: it read all 25 past orders, looks up products and prices, and sees the basket.
- What is new on a real Jellyfin server.
- The case for the 108 mm speaker, with the lid and its lock ring. Sound measured, see [case/README.md](case/README.md).

Not yet:

- Putting something in a real nemlig basket. That part is only tested against a stand-in shop.
- The taller upper body and its silicone seal. Not printed yet.

Good to know:

- It is built for my living room: one Pi, Danish, a Pioneer receiver. Expect to change things.
- In the closed case my Pi ran at 74 to 76 C and slowed itself down from the heat. Running it at 1000 MHz made it only 4
  degrees cooler and clearly harder to talk to. `sudo bash ~/jarvis/cool-cpu.sh` limits it to 1400 MHz instead of 1500: 72 C after eight hours.
- The speaker's sizes were read off photos with a ruler in them, good to about a millimetre. Print `fit_test.stl` first, it takes ten
  minutes.
- The play and skip buttons on the receiver's remote do not control Spotify. The receiver tells the network nothing about them, and
  nothing came over HDMI either, with its HDMI CEC setting on.
- Known misses: it sometimes sets the same timer twice or answers a command with a short "it's done" anyway, it sometimes shortens a long playlist name and picks the wrong one, and it can answer what something
  costs without looking it up.
