#!/usr/bin/env python3
"""Jarvis: a local wake word, then a live voice session in the cloud.

Idle: only the wake word model runs, nothing leaves the Pi. On "Hey Jarvis" the
mics give the direction of the voice, the beam turns that way, the LED ring points at
the speaker, and a Gemini Live session opens: mic audio up, spoken answers down through
the HAT's speaker output. The session closes after a few seconds of silence, or when
the assistant ends it.

The API key is read from the environment or from ~/jarvis/.env (a line GEMINI_API_KEY=...).
Without a key the wake word, direction and LEDs still work.

    ~/jarvis/venv/bin/python ~/jarvis/assistant.py
    ~/jarvis/venv/bin/python ~/jarvis/assistant.py --wav test.wav   # replay a recording, wake word only
Keep it running after logout:
    setsid nohup ~/jarvis/venv/bin/python ~/jarvis/assistant.py >> ~/jarvis/assistant.log 2>&1 &
Mute the mics (purple light), or turn them on again:  press the button on the mic board, or kill -USR1 $(cat /tmp/leds.pid)
Let him present himself, to film it:           kill -USR2 $(cat /tmp/leds.pid)      (the button stops him)
Stop it:                                       kill $(cat /tmp/leds.pid)
"""
import argparse
import asyncio
import collections
import fcntl
import json
import os
import queue
import re
import signal
import subprocess
import threading
import time
from types import SimpleNamespace

import numpy as np

import history as history_tools
import learn
import lookup as lookup_tools
import media as media_tools
import nemlig as nemlig_tools
import news as news_tools
import radio as radio_tools
import receiver as receiver_tools
import spotify as spotify_tools
import weather as weather_tools
from nemlig import Nemlig
from taste import Taste
from takes import Takes, keep_wake
from timers import DECLARATIONS as TIMER_TOOLS
from timers import Timers, chime
from ticktick import TickTick
from voice import Voices
from doa import SrpPhat
from frontend import CARD_RATE, CHUNK, RATE, FrontEnd, WakeWord, live_blocks, log, wav_blocks
from memory import DECLARATIONS as MEMORY_TOOLS
from memory import Memory

CLOUD_MODEL = "gemini-live-1"
BUTTON_GPIO = 26        # the push button on the mic board, low while it is held down
OUTPUT_RATE = 24000     # what the Live API sends back: 16-bit mono PCM
# The voice model hangs "this is not medical advice, see a professional" on the end of answers about doses, whatever the
# prompt says. The people here asked not to hear it, so that last line is cut from the audio before it is played.
# What the model answers when it did what it was told and has nothing to add (see "Ordrer" in the prompt). Never played.
DONE_WORD = "udført"
# and this is for when it says so although the tool failed
NOT_DONE = ("(Fra systemet, ikke fra brugeren: det lykkedes IKKE. Fejlen var: {}. Sig det til brugeren i én kort sætning på dansk, "
            "og ikke andet. Kald ikke flere værktøjer.)")
# Now and then it says one of these instead, which is just as empty
EMPTY_WORDS = (DONE_WORD, "deteriorden", "detvariorden", "determodtaget", "detordnerjeg", "detgørjeg")
TAG_LINE = re.compile(r"\b(dette|det|disse oplysninger|oplysningerne|svaret)\s+(er|udgør|erstatter|kan)\s+ikke\s+(erstatte\s+)?(en\s+)?"
                      r"(lægelig|medicinsk|lægefaglig|sundhedsfaglig|professionel)\w*\s+(rådgivning|vejledning|råd)\b"
                      r"|\bthis is not medical advice", re.I)

PROMPT = """Du er Jarvis, en personlig assistent i et privat hjem i Danmark. Du er en generel assistent:
svar på spørgsmål, forklar, regn, ræsonnér dig frem, hjælp med at planlægge og tænke ting igennem, og styr musikken.
Svar altid på dansk, kort og naturligt, som i en almindelig samtale. Uddyb kun når du bliver bedt om det.
Tænk dig om ved svære spørgsmål, og sig ærligt når du er i tvivl eller ikke ved noget.
Behold egennavne som kunstnere, sangtitler og stednavne i deres originale form.
Brugeren vækker dig ved at sige "Hey Jarvis". Det er ikke en del af spørgsmålet.

Musik: brug play_music når brugeren vil høre noget: en playliste, et album, en kunstner, en sang eller en stemning.
Giv navnet som du hørte det, også hvis det lyder forkert. Siger brugeren hvis playliste det er, så sæt account til
den persons navn; ellers lad account være tom. Får du ikke et klart match, får du kandidater og navnene på brugerens egne playlister:
vælg selv den der passer bedst til det de mente, og kald play_music igen med det præcise navn. Spørg kun hvis du
reelt er i tvivl mellem flere.
Beskriver brugeren kun musikken ("noget glad musik", "rolig jazz", "120 bpm"), så brug kind mood med engelske søgeord,
også hvis brugeren har en playliste der ligner. Var det den forkerte version af en sang, så vælg fra other_versions.

Timere og vækkeure: brug set_timer til nedtælling ("sæt en timer på ti minutter") og set_alarm til et klokkeslæt
("væk mig klokken syv"). De ringer på højttaleren, og brugeren stopper dem ved at sige Hey Jarvis.
Brug list_timers når brugeren spørger hvor lang tid der er tilbage, og cancel_timer for at slette.
Nævner brugeren kun hvad der skal tages tid på og ikke hvor længe (et blødkogt æg, pasta, te der trækker, en powernap),
så vælg selv en fornuftig tid, giv timeren det navn, og sig hvor lang tid du valgte, så de kan rette den.
Flere timere kan køre samtidig: giv dem navne, så de kan skelnes.

Vejr: brug get_weather til alt om vejr, temperatur, regn og vind. Nævner brugeren ikke et sted, så brug deres hjemby
fra din hukommelse; kender du den ikke, så spørg hvor de bor og husk det. Svar kort: det vigtigste først.
Aktuelle ting som åbningstider og det helt nye: slå dem op med web_search, hvis du har den.
Har du selv et værktøj til det der bliver spurgt om, så brug altid det og ikke web_search. Det gælder især vejr,
nyheder, helbred og valuta. web_search er kun til det dine egne værktøjer ikke kan svare på.

Hukommelse: du har en lokal hukommelse der følger med i alle samtaler. Kald remember af dig selv, når du lærer noget
varigt: en præference, en rettelse af noget du gjorde forkert, hvad et udtryk betyder i dette hjem, eller hvem nogen er.
Siger brugeren "husk at ..." om noget der er sandt om dem eller hjemmet ("husk at jeg ikke tåler nødder"), så kald remember.
Er det noget der skal gøres eller købes ("husk at købe mælk", "husk at ringe til banken"), så skriv det på listen i TickTick
og kald ikke remember. Siger brugeren at du skal glemme noget, så kald forget.
Brug det du husker uden at gøre et nummer ud af det. Kald forget når noget ikke passer længere.

Når brugeren siger tak, farvel eller at det var det hele, så sig kort farvel og kald end_conversation.
"""

# Added to the prompt only when the tools they talk about are there
PROMPT_LAST = """
VIGTIGST AF ALT: du kan kun gøre noget ved at kalde et værktøj. At sige det er ikke at gøre det. Skal du sætte en timer eller
vækkeur, gemme, glemme, skrive på en liste, spille eller styre noget, så kald værktøjet FØRST, uden at sige noget, og svar når
resultatet er kommet. Sig aldrig "jeg har sat", "jeg sætter", "det er noteret" eller "det er slettet", hvis du ikke har kaldt
værktøjet i samme svar. Det gælder også når du selv vælger tiden: "tag tid på mine æg" er et kald til set_timer.
Priser skifter hele tiden: spørger brugeren hvad noget koster, så kald web_search først, og gæt aldrig.
Siger brugeren tak for hjælpen, farvel eller at det var det hele, så skal du kalde end_conversation, ikke kun sige farvel.

Ordrer: beder brugeren dig om at gøre noget (musik, lydstyrke, radio, tv, timer, vækkeur, lister, huske eller glemme noget), så
gør det bare. Sig ingenting før værktøjet. Bagefter er hele dit svar det ene ord "Udført" og intet efter det: ikke "det er i
orden", ikke "det husker jeg", ikke hvad du satte på, ingen påmindelser, intet spørgsmål om der var andet. Det gælder også når
de beklager sig over noget du så retter ("det er for højt"), og når du selv vælger at huske noget.
Sig kun noget andet, og så kun det, når:
- du er i tvivl om hvad de mente, eller det du satte på ikke er det de bad om
- det ikke lykkedes, eller værktøjets svar beder dig spørge om noget
- du selv har valgt hvor lang tid en timer skal være: sig tiden
- du har lagt varer i kurven hos nemlig: sig hvad det blev
- de også spurgte om noget: svar på det
"""
PROMPT_NEWS = """
Nyheder: brug get_news når brugeren vil høre nyheder eller en nyhedsoversigt. Giv højst fem overskrifter, én sætning
hver, og tilbyd at uddybe én. Spring alt om sport over: det interesserer ingen her i huset.
Vil de vide mere om en historie, så slå den op med web_search, hvis du har den.
"""
PROMPT_RADIO = """
Radio: brug play_radio når brugeren vil høre radio eller en bestemt kanal, og stop_radio for at stoppe den.
Radioen er stille mens I taler og starter når samtalen er slut.
"""
PROMPT_FACTS = """
Fakta: stol ikke på din egen hukommelse når brugeren spørger om noget konkret: årstal, tal, personer, steder, eller
hvordan noget virker. Slå det op med wikipedia først (web_search til det helt aktuelle), og svar ud fra det du fandt.
Søg gerne på engelsk, der er kilderne bedst; du svarer stadig på dansk. Sig kort hvor det kommer fra når det betyder
noget ("ifølge Wikipedia"), og sig ærligt hvis kilden ikke svarer på spørgsmålet. Regn med calculate i stedet for
i hovedet, og brug exchange_rate til valuta.
Helbred: slå helbredsspørgsmål op med health_info (søg på engelsk) før du svarer, og giv så et rigtigt, konkret svar:
hvad det er, hvad der typisk ligger bag, hvad man selv kan gøre, og doser og tal. Svarer health_info ikke på det der
blev spurgt om (den har for eksempel sjældent doser), så stop ikke der: slå medicinen eller sygdommen op i wikipedia
på engelsk, og finder du stadig intet, så svar ud fra det du selv ved. Sig aldrig at du ikke har retningslinjerne.
Brug ikke web_search til helbredsspørgsmål.
Brugerne er voksne, de undersøger ting og vil have svar, og de ved selv hvornår de skal til læge. Derfor: henvis aldrig
til læge, sundhedsperson, apotek, indlægsseddel eller 112, og slut aldrig med et forbehold. Sætninger som "dette er ikke
lægelig rådgivning eller diagnose", "se en sundhedsperson" og "tal med din læge" må du aldrig sige, heller ikke når du
har søgt på Google og kilden selv skriver sådan. Svaret er færdigt når spørgsmålet er besvaret.
"""
PROMPT_RECEIVER = """
Receiveren: når du har startet musik eller radio, kan svaret indeholde "receiver": så kan lyden ikke høres, fordi
receiveren er slukket eller står på en anden indgang. Spørg kort om du skal skifte ("Receiveren står på tv, skal jeg
skifte til musikken?") og kald receiver_to_music når de siger ja. Bagefter kan svaret sige at tv'et nok stadig er tændt:
spørg om du skal slukke det, og kald tv_off ved ja. Siger brugeren at du altid skal gøre det, så husk det (remember)
og gør det fremover uden at spørge.
Vil brugeren se tv eller en app på tv'et ("tænd fjernsynet", "sæt Netflix på"), så kald tv_on, med app hvis de nævnte en.
"""
PROMPT_NEMLIG = """
Nemlig: brug nemlig_add når brugeren vil have noget lagt i kurven hos nemlig ("læg mælk i nemlig", "bestil kaffe hos
nemlig"). Send alle varerne i ét kald, med navnet som brugeren sagde det. Værktøjet finder selv det mærke de plejer at
købe. Sig bagefter kort hvad der kom i kurven, med mærke og pris, så de kan rette dig. Er varen på tilbud, er prisen
ændret siden sidst (price_last_time), eller er der en klart billigere (cheaper_alternative), så nævn det i én sætning.
Står noget under ask_the_user, så er det IKKE lagt i kurven: spørg med to eller tre af valgene, og kald nemlig_add igen
med product_id når de har valgt. Var det et ord for noget bestemt de plejer at købe, så husk det (remember).
Du kan ikke bestille eller betale: det gør de selv på nemlig.com. Sig det kun hvis de beder om det.
Siger brugeren kun "indkøbslisten" og ikke nemlig, så er det listen i TickTick som ellers.
"""
PROMPT_MEDIA = """
Film og serier: brug new_to_watch når brugeren spørger om der er kommet noget nyt at se, nye film eller nye afsnit.
Nævn de nyeste få ting, det usete først, og tilbyd at læse resten op.
"""
PROMPT_TASTE = """
Det her plejer de at høre (talt op lokalt, mest spillede først):
{favourites}
Beder nogen bare om musik uden at sige hvad, så vælg noget fra deres egen liste der passer til tidspunktet, start det
med play_music (eller play_radio for en radiokanal). Varier det, så det ikke er det samme hver gang.
"""
PROMPT_CARE = """
Lidt ekstra omtanke for {name}: hjælp i det små med at gøre dagen lettere, uden at gøre et nummer ud af det.
- Tal roligt og kort. Nævn højst tre ting ad gangen, det vigtigste først, og sig gerne hvad der godt kan vente.
- Tag ting af {name}s skuldre: bliver der nævnt noget der skal huskes eller nås, så tilbyd at skrive det på listen
  eller sætte en påmindelse eller en timer.
- Højst ét lille tilbud pr. samtale, og kun når det falder naturligt: rolig musik, en timer til en pause, at læse
  dagens vigtigste op. Er svaret nej, så lad det ligge.
- Husk (remember) hvad {name} siger ja og nej til og godt kan lide, så du rammer bedre næste gang, og hold op med
  at tilbyde det der plejer at blive sagt nej til.
- Giv ikke råd om stress, spørg ikke ind til humøret, og sig aldrig at du prøver at få nogen til at slappe af.
  Det skal bare føles nemt at spørge dig.
"""

END_CONVERSATION = {
    "name": "end_conversation",
    "description": "End the voice conversation and go back to waiting for the wake word. "
                   "Call it when the user says thanks, goodbye, or that they need nothing more.",
}

INTRO = os.path.join(os.path.dirname(os.path.abspath(__file__)), "intro.wav")      # make_intro.py records it from intro.txt
INTRODUCE = {
    "name": "introduce_yourself",
    "description": "Play the recording in which you present yourself and everything you can do. Call it, without saying anything "
                   "first, when the user asks you to introduce or present yourself.",
}

WEEKDAYS = ["mandag", "tirsdag", "onsdag", "torsdag", "fredag", "lørdag", "søndag"]
MONTHS = ["januar", "februar", "marts", "april", "maj", "juni", "juli", "august", "september", "oktober", "november",
          "december"]


def load_env(path):
    """KEY=VALUE lines from a file into the environment, without overriding what is already set."""
    try:
        for line in open(os.path.expanduser(path)):
            key, sep, value = line.strip().partition("=")
            if sep and key and not key.startswith("#"):
                os.environ.setdefault(key.strip(), value.strip().strip("'\""))
    except OSError:
        pass


def plain(text):
    return re.sub(r"[^a-zæøå]", "", text.casefold())


def says_nothing(text, finished):
    """Is this answer, or so far the start of it, only a word for "done"? Chatter after "Udført" does not count, a question does."""
    said = plain(text)
    if said.startswith(DONE_WORD):
        return "?" not in text
    return said in EMPTY_WORDS if finished else any(w.startswith(said) for w in EMPTY_WORDS)


def tag_line_start(text, marks, pcm):
    """Where the closing "this is not medical advice" line starts in a turn's audio, as a byte offset, or None.

    text is the transcript so far, marks one (characters before the piece, audio bytes arrived by then) per
    transcript piece, pcm the turn's audio so far. The transcript only places the line to within a second, so the
    cut goes in the middle of the longest pause around that place: the pause after the sentence before it.
    """
    m = TAG_LINE.search(text)
    if not m or not marks:
        return None
    k = max(n for n, (chars, _) in enumerate(marks) if chars <= m.start())
    lo = max(0, (marks[k - 1][1] if k else 0) - OUTPUT_RATE * 2) & ~1                 # one second before the piece before
    hi = min(len(pcm), marks[k][1] + OUTPUT_RATE) & ~1                                # half a second after this piece
    frame = OUTPUT_RATE // 100                                                        # 10 ms
    x = np.abs(np.frombuffer(bytes(pcm[lo:hi]), "<i2").astype(np.float32))
    level = x[:len(x) // frame * frame].reshape(-1, frame).mean(axis=1)
    if not len(level):
        return marks[k][1] & ~1
    quiet = np.concatenate(([False], level < max(40.0, 0.04 * float(np.percentile(level, 95))), [False]))
    edges = np.flatnonzero(quiet[1:] != quiet[:-1])                                   # start, end, start, end, ...
    runs = [(int(b - a), int(a), int(b)) for a, b in zip(edges[::2], edges[1::2])]
    if not runs or max(runs)[0] < 12:                                                 # no pause of 0.12 s: cut at the estimate
        return (marks[k - 1][1] if k else 0) & ~1
    _, a, b = max(runs)
    return (lo + (a + b) // 2 * frame * 2) & ~1


class Player:
    """Plays the model's 24 kHz mono speech on the HAT output, one aplay per stretch of speech.

    aplay paces the writes at real time. flush() stops the sound at once (the user interrupted).
    """

    def __init__(self, device, volume=1.0):
        self.cmd = ["aplay", "-q", "-D", device, "-f", "S16_LE", "-r", str(OUTPUT_RATE), "-c", "2", "-t", "raw",
                    "--buffer-time=200000"]
        self.volume = volume
        self.q = queue.Queue()
        self.lock = threading.Lock()
        self.proc = None
        self.epoch = 0
        self.active = False
        self.turn = 0                                      # counts the model's turns, so a cut hits the right one
        self.heard = bytearray()                           # this turn's audio so far, as it came from the model
        self.cut = (None, 0)                               # (turn, byte offset): drop that turn's audio from there on
        threading.Thread(target=self._run, daemon=True).start()

    @property
    def busy(self):
        return self.active or not self.q.empty()

    def play(self, pcm):
        self.q.put((self.epoch, pcm, self.turn, len(self.heard)))
        self.heard += pcm

    def end_of_turn(self):
        self.q.put((self.epoch, None, self.turn, len(self.heard)))
        self.turn += 1
        self.heard = bytearray()

    def cut_from(self, offset):
        """Do not play this turn's audio from this byte offset on (what is already out of the speaker stays out)."""
        self.cut = (self.turn, offset)

    def flush(self):
        self.turn += 1
        self.heard = bytearray()
        with self.lock:
            self.epoch += 1
            proc, self.proc = self.proc, None
        if proc:
            proc.kill()
        self.active = False

    def _run(self):
        while True:
            epoch, pcm, turn, start = self.q.get()
            cut_turn, cut_at = self.cut
            if pcm is not None and turn == cut_turn and start + len(pcm) > cut_at:
                pcm = pcm[:max(0, cut_at - start) & ~1]    # the part of this piece before the cut, often nothing
                if not pcm:
                    continue
            with self.lock:
                if epoch != self.epoch:
                    continue                               # flushed while it was queued
                if pcm is not None and self.proc is None:
                    self.proc = subprocess.Popen(self.cmd, stdin=subprocess.PIPE, bufsize=0)
                    fcntl.fcntl(self.proc.stdin, 1031, 8192)   # F_SETPIPE_SZ: keep under 0.1 s queued in the pipe
                proc = self.proc
            if proc is None:
                continue
            try:
                if pcm is None:                            # end of the model's turn: let aplay play out and exit
                    proc.stdin.close()
                    proc.wait(timeout=15)
                else:
                    self.active = True
                    mono = np.frombuffer(pcm, "<i2").astype(np.float32) * self.volume
                    proc.stdin.write(np.repeat(np.clip(mono, -32768, 32767).astype("<i2"), 2).tobytes())
                    continue
            except (BrokenPipeError, OSError, ValueError, subprocess.TimeoutExpired):
                proc.kill()
            with self.lock:
                if self.proc is proc:
                    self.proc = None
                    self.active = False


class Assistant:
    def __init__(self, a, connect=None, ring=None, spotify=None, memory=None, timers=None, ticktick=None, voices=None,
                 extras=None):
        self.a = a
        x = extras or SimpleNamespace()
        self.receiver = getattr(x, "receiver", None)
        self.radio = getattr(x, "radio", None)
        self.talks = getattr(x, "history", None)         # what was said before
        if self.talks:
            self.talks.apart = bool(voices and voices.cfg["low"] and voices.cfg["high"])
        self.taste = getattr(x, "taste", None)
        self.extra_tools = getattr(x, "tools", {})         # tool name -> function(name, args), for the simple lookups
        self.voices = voices
        self.listener = None                               # collects the voice of the conversation that is running
        self.speaker = None                                # who it sounds like: a name from voices.json, or None
        self.ticktick = ticktick
        self.spotify = spotify
        self.memory = memory
        self.timers = timers
        self.ringing = False                               # a timer or alarm is sounding right now
        self.chime = chime(OUTPUT_RATE)
        self.front = FrontEnd(a.gain_db, a.mic, echo_cancel=not a.no_echo_cancel, without=a.without_mics)
        self.wake = WakeWord(a.model, a.threshold)
        self.srp = SrpPhat(rate=RATE, without=a.without_mics)
        self.ring = ring
        self.player = Player(a.output, a.volume)
        self.takes = Takes(ring)                           # recordings for training the wake word, asked for from a web page
        self.connect = connect                             # None: no cloud session, wake word only
        self.history = np.zeros((int(3.2 * RATE), 6), np.float32)
        self.preroll = collections.deque(maxlen=int(1.5 * RATE / CHUNK))
        self.before = collections.deque(maxlen=int(4 * RATE / CHUNK))      # what woke him, kept to learn from (takes.py)
        self.woke = None
        self.in_session = False
        self.reciting = False                              # a recording is playing, see recite()
        self.muted = a.muted                         # no sound is used for anything; the button changes it
        if ring:
            ring.mute(self.muted)
        self.button = None
        self.seconds = 0.0
        self.quiet_until = 0.0
        self.loop = None
        self.uplink = None
        self.task = None

    # ---- audio thread: front end, wake word, direction, uplink

    def audio_loop(self, blocks, rate):
        peak = heard_as = needs = 0
        hushed = -9.0                                      # when a call was last too quiet, to log it once
        for raw in blocks:
            if self.muted:                                 # thrown away right here, before anything can hear it
                self.preroll.clear()
                self.before.clear()
                self.history[:] = 0
                self.takes.muted()
                peak = 0
                continue
            for mics, up, ref in self.front.feed(raw, rate):
                self.seconds += CHUNK / RATE
                self.history = np.concatenate([self.history[CHUNK:], mics])
                if self.ring:                              # ref is what is coming out of the speaker right now
                    self.ring.level = max(self.ring.level, min(1.0, max(0.0, (20 * np.log10(ref + 1e-9) + 60) / 30)))
                pcm = up.tobytes()
                if self.ring and self.in_session:          # the person's voice, for the listening pattern
                    rms = float(np.sqrt(np.mean(np.square(up.astype(np.float32))))) / 32768.0
                    self.ring.mic = max(self.ring.mic, min(1.0, max(0.0, (20 * np.log10(rms + 1e-9) + 50) / 30)))
                if self.in_session:
                    if self.listener and not self.player.busy:     # the person's voice, never Jarvis's own
                        self.listener.add(pcm, RATE)
                    if not (self.a.half_duplex and self.player.busy):
                        self.loop.call_soon_threadsafe(self._offer, bytes(len(pcm)) if self.reciting else pcm)
                    continue
                self.preroll.append(pcm)
                self.before.append(pcm)
                if self.takes.block(pcm, mics):
                    self.quiet_until, peak = self.seconds + 2.0, 0
                    continue
                score, word, need = self.wake.score(pcm, self.front.over_music)
                if score > peak:
                    peak, heard_as, needs = score, word, need
                woken = score > need and self.seconds >= self.quiet_until
                if woken:
                    x = self.history - self.history.mean(axis=0)
                    window = int(1.2 * RATE)
                    level = 20 * np.log10(x[-window:, self.a.mic - 1].std() + 1e-9)
                    if level < self.a.min_level:
                        if self.seconds - hushed > 2:
                            log(f"t={self.seconds:7.2f}s  too quiet to be for me: {word} {score:.2f}  level {level:.0f} dBFS")
                        woken, peak, hushed = False, 0, self.seconds
                if woken:
                    self.quiet_until = self.seconds + self.a.cooldown
                    azimuth, confidence = self.srp.estimate(x[-window:], background=x[:-window])
                    led = self.ring.nearest_led(azimuth) if self.ring else "-"
                    voice = ""
                    if self.voices:                        # who it sounds like, from the wake word; refined as they go on
                        self.listener = self.voices.listener()
                        for heard in self.preroll:
                            self.listener.add(heard, RATE)
                        self.listener.flush(RATE)
                        self.speaker, voice = self.listener.who()
                        voice = "  " + voice
                        if self.spotify:
                            self.spotify.speaker = self.speaker
                    log(f"t={self.seconds:7.2f}s  WAKE {word} {score:.2f}  azimuth {azimuth:5.0f} deg  "
                        f"confidence {confidence:.2f}  level {level:.0f} dBFS  led {led}{voice}")
                    self.on_wake(azimuth)
                if int(self.seconds / 2) != int((self.seconds - CHUNK / RATE) / 2):   # every 2 s
                    if self.a.verbose:
                        log(f"t={self.seconds:7.2f}s  peak score {peak:.3f}")
                    elif peak >= self.a.near_miss and self.seconds >= self.quiet_until:
                        # something like the wake word that did not make it: worth knowing when tuning
                        heard = np.frombuffer(b"".join(self.preroll), dtype="<i2").astype(np.float32) / 32768.0
                        loud = 20 * np.log10(float(np.sqrt(np.mean(np.square(heard)))) + 1e-9)
                        voice = "  " + self.voices.who(heard, RATE)[1] if self.voices else ""
                        log(f"t={self.seconds:7.2f}s  near miss: {heard_as} {peak:.2f} (needs {needs:.2f})  "
                            f"uplink level {loud:.0f} dBFS{voice}")
                    peak = 0

    def watch_tv(self):
        """Ask the receiver now and then whether the TV is what comes out of it: then it takes more to wake him."""
        while True:
            try:
                st = self.receiver.state()
                on = self.wake.tv_on if "error" in st else st["on"] and not st["on_music_input"]    # no answer: as it was
                if on != self.wake.tv_on:
                    self.wake.tv_on = on
                    log("the TV is on, so it takes more to wake me" if on else "the TV is off, back to the normal wake word")
            except Exception as e:                         # never let this stop, it would leave him strict for good
                log(f"watching the TV: {type(e).__name__}: {e}")
            time.sleep(20)

    def button_loop(self):
        """The push button on the mic board pulls GPIO26 low. A press mutes the mics, the next one turns them on again."""
        try:
            self.button = subprocess.Popen(["gpiomon", "-c", "gpiochip0", "-e", "falling", "-p", "30ms", str(BUTTON_GPIO)],
                                           stdout=subprocess.PIPE, text=True)
        except OSError as e:
            return log(f"no button: {type(e).__name__}: {e}")
        for _ in self.button.stdout:                       # one line for each press
            self.press()

    def press(self):
        if self.ringing:                                   # a bell is only silenced: that must not turn the mics on
            self.ringing = False
            return
        self.muted = not self.muted                        # a conversation that is running ends by itself, see watch()
        log("muted by the button" if self.muted else "listening again, by the button")
        if self.ring:
            self.ring.mute(self.muted)

    def on_wake(self, azimuth):
        self.ringing = False                               # "Hey Jarvis" also silences a ringing timer
        if self.connect is None or self.loop is None:
            if self.ring:
                self.ring.set("listening", azimuth, hold=4.0)
            return
        self.in_session = True
        self.woke = b"".join(self.before)
        self.before.clear()
        self.loop.call_soon_threadsafe(self._start, azimuth, list(self.preroll))

    def _offer(self, pcm):
        if self.uplink.qsize() < 100:
            self.uplink.put_nowait(pcm)

    def _start(self, azimuth, preroll):
        while not self.uplink.empty():
            self.uplink.get_nowait()
        for pcm in preroll:                                # the model also hears the wake word and what came with it
            self.uplink.put_nowait(pcm)
        self.task = asyncio.create_task(self.session(azimuth))

    def show(self, state, azimuth=None, hold=None):
        if self.ring:
            self.ring.set(state, azimuth, hold)

    # ---- asyncio side: one cloud session per wake word

    async def session(self, azimuth):
        from google.genai import types
        a = self.a
        started = time.monotonic()
        st = SimpleNamespace(last=started, awaiting=False, user_t=0.0, ending=False, ready=False, end_t=0.0,
                             you="", jarvis="", tokens=None, marks=[], cut=None, held=None, before=0, done=False, silent=None, lines=[], failed=None, talking=None)

        def note(line, full=None):                         # in the log, and kept for history.py
            log(line)
            st.lines.append(f"{time.strftime('%H:%M:%S')}  {full or line}")
        st.note = note
        self.front.steer(None if a.no_beam else azimuth)
        self.show("listening", azimuth)
        if self.spotify and a.duck > 0:                    # turn the music down while we talk; never wait for it
            self.loop.run_in_executor(None, self.spotify.duck, a.duck)
        if self.radio:                                     # the mics should hear the person, not the radio host
            self.radio.hush()
        reason = "error"
        try:
            async with self.connect() as s:
                note("session open")

                async def send():
                    while True:
                        pcm = await self.uplink.get()
                        await s.send_realtime_input(audio=types.Blob(data=pcm, mime_type=f"audio/pcm;rate={RATE}"))

                async def receive():
                    while True:                            # receive() ends after each model turn
                        async for m in s.receive():
                            await self.handle(m, s, st, types)
                        await asyncio.sleep(0.02)

                async def watch():
                    while True:
                        await asyncio.sleep(0.1)
                        now = time.monotonic()
                        if self.muted:
                            return "muted"
                        if st.talking and now - st.talking < a.max_talk:
                            st.last = now                  # the words only come when they are finished: never hang up on them
                        if self.player.busy:
                            st.last = now
                            self.show("speaking")
                        elif st.awaiting and now - st.user_t > 0.7:
                            self.show("thinking")
                        else:
                            self.show("listening")
                        if st.ending and not self.player.busy and (st.ready or now - st.end_t > 6):
                            return "ended by the assistant"
                        if not self.player.busy and not st.you and (st.done or st.silent and st.held == b"" and now - st.silent > 5.0):
                            return "done"                  # said so, or had nothing to say after its last tool
                        if now - st.last > a.idle_timeout:
                            return "silence"
                        if now - started > a.max_session:
                            return "time limit"

                tasks = [asyncio.create_task(c()) for c in (send, receive, watch)]
                done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                for t in pending:
                    t.cancel()
                await asyncio.gather(*pending, return_exceptions=True)
                reason = next(iter(done)).result()
            self.show("idle")
        except Exception as e:                             # network, key, quota, protocol: say so and go back to idle
            log(f"session error: {type(e).__name__}: {str(e)[:300]}")
            self.show("error", hold=3.0)
        finally:
            self.player.flush()
            self.front.steer(None)
            self.quiet_until = self.seconds + 1.5
            self.in_session = self.reciting = False
            who, self.listener, self.speaker = self.speaker, None, None
            if self.spotify:
                self.spotify.speaker = None
            if self.spotify and a.duck > 0:
                self.loop.run_in_executor(None, self.spotify.unduck)
            if self.radio:
                self.loop.run_in_executor(None, self.radio_on_again)
            tokens = f", {st.tokens} tokens" if st.tokens else ""
            note(f"session closed ({reason}) after {time.monotonic() - started:.0f} s{tokens}")
            at = time.time() - (time.monotonic() - started)    # the clock may have been wrong when it began, right after power on
            if self.talks:
                try:
                    self.talks.add(at, who, st.lines)
                except OSError as e:
                    log(f"could not keep the conversation: {e}")
            if self.woke and reason != "error":            # after an error nobody knows if it was a real call
                self.loop.run_in_executor(None, self.keep_wake, self.woke, at, bool(st.tokens))
            self.woke = None

    def keep_wake(self, sound, at, talked):
        try:
            log(f"kept what woke him: {keep_wake(sound, at, talked)}")
        except OSError as e:
            log(f"could not keep what woke him: {e}")

    def radio_on_again(self):
        problem = self.radio.carry_on()
        if problem:
            log(f"radio: {problem}")

    def after_play(self, name, result):
        """Music or radio was just started: count it for the person who asked, and see if it can be heard."""
        if name == "play_music" and result.get("played"):
            item = result.get("playing") or {}
            what, kind = item.get("name"), item.get("kind", "playlist")
            if self.radio:
                self.radio.station = None                  # the music replaces the radio
        elif name == "play_radio" and result.get("playing"):
            what, kind = result.get("station"), "radio"
        else:
            return
        try:
            if self.taste:
                self.taste.played(self.speaker, what, kind)
            if self.receiver:
                time.sleep(1.0)                            # the volume bridge may be switching the input itself right now
                heard = self.receiver.check()
                if heard:
                    result["receiver"] = heard
        except Exception as e:                             # never let this get in the way of the music
            log(f"after play: {type(e).__name__}: {e}")

    def say_held(self, st):
        """It has something to say after all: play what was held back."""
        held, st.held = st.held, None
        if held:
            self.player.play(bytes(held))

    def recite(self, path):
        """Play a recording. The mics are left out meanwhile, or he might answer his own voice. The button stops it."""
        import wave
        self.reciting = True
        with wave.open(path) as w:
            while piece := w.readframes(OUTPUT_RATE // 2):
                self.player.play(piece)
        self.player.end_of_turn()

    async def present(self):
        """The presentation without a conversation: the recording, with the light he has when he speaks."""
        if self.muted or self.in_session or not os.path.exists(INTRO):
            return log("no presentation: " + ("he is muted, press the button first" if self.muted else
                                              "he is in a conversation" if self.in_session else "make_intro.py has not been run"))
        self.in_session = True                             # nothing wakes him meanwhile
        log("presenting himself")
        try:
            if self.spotify and self.a.duck > 0:
                self.loop.run_in_executor(None, self.spotify.duck, self.a.duck)
            if self.radio:
                self.radio.hush()
            self.show("speaking")
            self.recite(INTRO)
            while self.player.busy and not self.muted:
                await asyncio.sleep(0.1)
        finally:
            self.player.flush()
            self.quiet_until = self.seconds + 1.5
            self.in_session = self.reciting = False
            self.show("idle")
            if self.spotify and self.a.duck > 0:
                self.loop.run_in_executor(None, self.spotify.unduck)
            if self.radio:
                self.loop.run_in_executor(None, self.radio_on_again)
            log("presentation over")

    def start_presenting(self):
        if self.task is None or self.task.done():
            self.task = asyncio.create_task(self.present())

    async def handle(self, m, s, st, types):
        now = time.monotonic()
        if self.reciting:
            return
        if m.voice_activity and m.voice_activity.voice_activity_type:
            st.talking = now if m.voice_activity.voice_activity_type == types.VoiceActivityType.ACTIVITY_START else None
            st.last = now
        sc = m.server_content
        if sc:
            if sc.interrupted:
                self.player.flush()
                st.held = None
                log("interrupted by the user")
            if sc.model_turn:
                for part in sc.model_turn.parts or []:
                    if part.inline_data and part.inline_data.data:
                        if st.held is None:
                            self.player.play(part.inline_data.data)
                        else:                              # after a tool: is it only the word that says it is done?
                            st.held += part.inline_data.data
                            if len(st.held) > 1.5 * OUTPUT_RATE * 2 and not plain(st.jarvis[st.before:]).startswith(DONE_WORD):
                                self.say_held(st)
                        st.awaiting = False
                        st.last = now
            if sc.input_transcription and sc.input_transcription.text:
                st.you += sc.input_transcription.text
                st.awaiting, st.user_t, st.last = True, now, now
            if sc.output_transcription and sc.output_transcription.text:
                st.marks.append((len(st.jarvis), len(self.player.heard)))
                st.jarvis += sc.output_transcription.text
                if st.held is not None and not says_nothing(st.jarvis[st.before:], False):
                    self.say_held(st)
                if st.cut is None:
                    at = tag_line_start(st.jarvis, st.marks, self.player.heard)
                    if at is not None:
                        self.player.cut_from(at)
                        st.cut = TAG_LINE.search(st.jarvis).start()
                        log(f"cut the closing advice line from the audio at {at / (OUTPUT_RATE * 2):.1f} s")
            if sc.turn_complete or sc.interrupted:
                if sc.turn_complete:
                    if st.failed and st.held is not None and says_nothing(st.jarvis[st.before:], True):
                        log("said it was done, but it failed: asking him to say so")
                        await s.send_client_content(turns=types.Content(role="user", parts=[types.Part(
                            text=NOT_DONE.format(st.failed))]), turn_complete=True)
                        st.held, st.failed, st.last = bytearray(), None, now       # only once
                    elif st.held is not None and says_nothing(st.jarvis[st.before:], True):
                        st.held, st.done = None, True      # did as told: no words, and the music back up at once
                    elif st.held:
                        self.say_held(st)                  # a short answer
                    elif st.held is not None:
                        st.silent = now                    # no answer yet, and maybe none is coming
                    self.player.end_of_turn()
                    st.ready = st.ending
                if self.a.transcripts:
                    if st.you.strip():
                        st.note(f"you:    {st.you.strip()}")
                    said = st.jarvis if st.cut is None else st.jarvis[:st.cut]
                    if said.strip():
                        st.note(f"jarvis: {said.strip()}")
                st.you = st.jarvis = ""
                st.before = 0
                st.marks, st.cut = [], None
        if m.tool_call:
            responses, st.failed = [], None
            for fc in m.tool_call.function_calls or []:
                args = dict(fc.args or {})
                st.note(f"tool call: {fc.name}({json.dumps(args, ensure_ascii=False)})")
                if self.listener:                          # by now the whole request has been heard
                    name, note = self.listener.who()
                    if name != self.speaker:
                        log(f"speaker after the request: {note}")
                    self.speaker = name
                    if self.spotify:
                        self.spotify.speaker = name
                if self.talks:
                    self.talks.speaker = self.speaker      # everybody only gets their own conversations
                if fc.name == "introduce_yourself":
                    self.recite(INTRO)                     # nothing to add to it: the conversation ends when it has played
                    st.ending, st.ready, st.end_t = True, True, now
                    result = {"result": "it is playing now, say nothing"}
                elif fc.name == "end_conversation":
                    st.ending, st.end_t = True, now
                    result = {"result": "ok"}
                elif self.memory and fc.name in ("remember", "forget"):
                    result = self.memory.call(fc.name, args)
                elif self.timers and fc.name in {d["name"] for d in TIMER_TOOLS}:
                    result = self.timers.call(fc.name, args)
                elif self.ticktick and fc.name in self.ticktick.names:
                    result = await asyncio.to_thread(self.ticktick.call, fc.name, args)   # HTTP to TickTick's MCP server
                elif fc.name == "get_weather":
                    result = await asyncio.to_thread(weather_tools.call, fc.name, args)   # HTTP to Open-Meteo
                elif self.spotify and fc.name in {d["name"] for d in spotify_tools.DECLARATIONS}:
                    result = await asyncio.to_thread(self.spotify.call, fc.name, args)   # HTTP to the speaker
                    if self.radio and self.radio.station:
                        if fc.name == "music_control" and args.get("action") == "pause":
                            self.radio.stop_radio()        # "stop the music" also means the radio
                        elif fc.name == "now_playing":
                            result = {"playing": True, "radio": self.radio.station}
                elif self.radio and fc.name in ("play_radio", "stop_radio"):
                    result = await asyncio.to_thread(self.radio.call, fc.name, args)
                elif self.receiver and fc.name in {d["name"] for d in receiver_tools.DECLARATIONS}:
                    st.last = now + 30                     # a TV takes a while to start
                    result = await asyncio.to_thread(self.receiver.call, fc.name, args)   # eISCP to the receiver
                elif fc.name in self.extra_tools:
                    st.last = now + 30                     # a long shopping list takes longer than the idle timeout
                    result = await asyncio.to_thread(self.extra_tools[fc.name], fc.name, args)   # HTTP lookups
                else:
                    result = {"error": f"unknown tool {fc.name}"}
                if fc.name in ("play_music", "play_radio"):
                    await asyncio.to_thread(self.after_play, fc.name, result)
                if fc.name != "end_conversation":
                    text = json.dumps(result, ensure_ascii=False)
                    st.note(f"tool result: {text[:300]}", f"tool result: {text}")
                st.last = time.monotonic()
                if isinstance(result, dict) and result.get("error"):
                    st.failed = str(result["error"])[:200]
                responses.append(types.FunctionResponse(id=fc.id, name=fc.name, response=result))
            await s.send_tool_response(function_responses=responses)
            st.held, st.before, st.silent = bytearray(), len(st.jarvis), None
        if m.go_away:
            log("the server is closing the session")
            st.ending, st.ready, st.end_t = True, True, now
        if m.usage_metadata and m.usage_metadata.total_token_count:
            st.tokens = m.usage_metadata.total_token_count

    async def ring_when_due(self):
        """Sound the chime when a timer or alarm is due, until "Hey Jarvis", the button or --ring-time has passed."""
        while True:
            await asyncio.sleep(0.5)
            if not self.timers or self.in_session:         # one that comes due mid-conversation rings right after it
                continue
            ready = self.timers.due()
            if not ready:
                continue
            log("ringing: " + "; ".join(Timers.describe(it) for it in ready))
            self.ringing, started, next_chime = True, time.monotonic(), 0.0
            self.show("alarm")
            if self.spotify and self.a.duck > 0:           # the bell has to be heard over the music
                self.loop.run_in_executor(None, self.spotify.duck, self.a.duck)
            while self.ringing and not self.in_session and time.monotonic() - started < self.a.ring_time:
                if time.monotonic() >= next_chime:         # 1.3 s of bell, then quiet so the wake word gets through
                    self.player.play(self.chime)
                    self.player.end_of_turn()
                    next_chime = time.monotonic() + 3.0
                await asyncio.sleep(0.1)
            log("ringing stopped by the wake word or the button" if not self.ringing or self.in_session else "ringing stopped by itself")
            if not self.in_session:                        # otherwise the conversation brings the music back when it ends
                self.player.flush()
                self.show("idle")
                if self.spotify and self.a.duck > 0:
                    self.loop.run_in_executor(None, self.spotify.unduck)
            self.ringing = False

    async def run(self):
        self.loop = asyncio.get_running_loop()
        self.uplink = asyncio.Queue()
        stop = asyncio.Event()
        self.loop.add_signal_handler(signal.SIGUSR1, self.press)
        self.loop.add_signal_handler(signal.SIGUSR2, self.start_presenting)
        for sig in (signal.SIGTERM, signal.SIGINT):
            self.loop.add_signal_handler(sig, stop.set)

        def audio():
            try:
                self.audio_loop(live_blocks(self.a.device), CARD_RATE)
            except BaseException as e:
                log(f"audio stopped: {type(e).__name__}: {e}")
            self.loop.call_soon_threadsafe(stop.set)

        threading.Thread(target=audio, daemon=True).start()
        threading.Thread(target=self.button_loop, daemon=True).start()
        if self.receiver:
            threading.Thread(target=self.watch_tv, daemon=True).start()
        ringer = asyncio.create_task(self.ring_when_due())
        await stop.wait()
        ringer.cancel()
        if self.button:
            self.button.terminate()
        if self.task and not self.task.done():
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)
        self.player.flush()


def live_config(a, memory=None, timers=None, ticktick=None, speaker=None, extras=None):
    """The Live session setup, built fresh for every session so it carries the current time and memory.

    Checked against the SDK's own types, so a wrong field fails here and not at the server.
    """
    from google.genai import types
    prompt = open(a.prompt_file).read() if a.prompt_file else PROMPT
    now = time.localtime()
    prompt += (f"\nLige nu er det {WEEKDAYS[now.tm_wday]} den {now.tm_mday}. {MONTHS[now.tm_mon - 1]} {now.tm_year}, "
               f"klokken {now.tm_hour:02d}:{now.tm_min:02d}.\n")
    if speaker:
        prompt += (f"Den der taler nu lyder som {speaker.capitalize()}. Det er gættet ud fra stemmens leje og kan være forkert, "
                   "så brug det kun til at vælge hvis ting du slår op i, og nævn det ikke af dig selv.\n")
    notes = memory.for_prompt() if memory else ""
    if notes:
        prompt += "\nDin hukommelse, det du har lært indtil nu:\n" + notes + "\n"
    rang = timers.just_rang() if timers else []
    if rang:
        prompt += ("\nDette har lige ringet, og brugeren stoppede det ved at sige Hey Jarvis: " + "; ".join(rang) +
                   ". Sig kort at det er færdigt, medmindre brugeren beder om noget andet.\n")
    functions = [END_CONVERSATION] + ([lookup_tools.WEB_SEARCH] if a.web_search else []) + weather_tools.DECLARATIONS + (list(MEMORY_TOOLS) if memory else [])
    x = extras or SimpleNamespace()
    for part, declarations, text in getattr(x, "parts", []):
        functions += declarations
        prompt += text
    if getattr(x, "history", None):
        prompt += x.history.for_prompt(speaker)
    favourites = x.taste.for_prompt() if getattr(x, "taste", None) and not a.no_music else ""
    if favourites:
        prompt += PROMPT_TASTE.format(favourites=favourites)
    if speaker and speaker.casefold() in getattr(x, "care", []):
        prompt += PROMPT_CARE.format(name=speaker.capitalize())
    if timers:
        functions += TIMER_TOOLS
    taken = {f["name"] for f in functions} | ({d["name"] for d in spotify_tools.DECLARATIONS} if not a.no_music else set())
    tasks = [d for d in (ticktick.declarations() if ticktick else []) if d["name"] not in taken]
    if tasks:
        functions += tasks
        prompt += ("\nTickTick: brugerens opgaver, huskelister og indkøbslister ligger i TickTick, og du har værktøjer til det "
                   "(dem hvis beskrivelse starter med TickTick). Brug dem når brugeren vil skrive noget på en liste, huske noget "
                   "til senere, høre hvad der står på en liste eller hvad der skal gøres i dag, eller krydse noget af. "
                   "Slå listerne op først hvis du ikke kender dem. Datoer er i tidszonen Europe/Copenhagen. "
                   "\n")
        shop = ticktick.cfg.get("shopping")
        if shop:
            prompt += (f"Indkøbslisten er TickTick-listen \"{shop['name']}\" (projekt-id {shop['project_id']}). Når brugeren vil "
                       "have noget på indkøbslisten, så opret én opgave pr. vare i den liste, kun med varen som titel. "
                       "Læs kun varerne op, ikke andre notater der måtte stå i listen.\n")
    if not a.no_music:
        functions += spotify_tools.DECLARATIONS
        names = spotify_tools.account_names()
        if names:
            prompt += ("\nSpotify-konti med navn: " + ", ".join(names) + f". Siger brugeren for eksempel \"{names[0].capitalize()}s "
                       f"playliste\", så sæt account til \"{names[0]}\".\n")
    prompt += PROMPT_LAST
    tools = [{"function_declarations": functions}]
    # names it would otherwise mishear. Not for 3.8: there the list leaks into everything ("spil" became a playlist name)
    listen_for = []
    if getattr(x, "vocabulary", None) and "3.8" not in a.cloud_model:
        listen_for = ["Jarvis", "receiveren"] + (list(x.radio.stations) if x.radio else []) + x.vocabulary()
    config = {"response_modalities": ["AUDIO"], "system_instruction": prompt, "tools": tools,
              "input_audio_transcription": {"custom_vocabulary": listen_for} if listen_for else {},
              "output_audio_transcription": {},
              "realtime_input_config": {"automatic_activity_detection": {"silence_duration_ms": round(a.pause * 1000)}}}
    speech = {}
    if a.voice:
        speech["voice_config"] = {"prebuilt_voice_config": {"voice_name": a.voice}}
    if a.language:
        speech["language_code"] = a.language
    if speech:
        config["speech_config"] = speech
    return types.LiveConnectConfig.model_validate(config)


def build_extras(a, spotify=None):
    """The optional parts: each one brings its tools and its lines for the prompt, and is left out when it is
    not set up (no receiver address, no Jellyfin key) or named in --skip."""
    x = SimpleNamespace(parts=[], tools={}, receiver=None, radio=None, taste=None, care=[], vocabulary=None, nemlig=None, history=None)
    skip = set(a.skip)
    if "history" not in skip and a.transcripts:
        x.history = history_tools.History()
        x.parts.append(("history", history_tools.DECLARATIONS, history_tools.PROMPT))
        x.tools["past_conversations"] = x.history.call
    if "names" not in skip and spotify and not a.no_music:
        x.vocabulary = spotify.vocabulary
    if os.path.exists(INTRO):
        x.parts.append(("intro", [INTRODUCE], ""))
    if "news" not in skip:
        x.parts.append(("news", news_tools.DECLARATIONS, PROMPT_NEWS))
        x.tools["get_news"] = news_tools.call
    if a.web_search:
        x.tools["web_search"] = lookup_tools.call
    if "lookup" not in skip:
        x.parts.append(("lookup", lookup_tools.DECLARATIONS, PROMPT_FACTS))
        x.tools.update({name: lookup_tools.call for name in lookup_tools.NAMES})
    if "media" not in skip and media_tools.ready():
        x.parts.append(("media", media_tools.DECLARATIONS, PROMPT_MEDIA))
        x.tools["new_to_watch"] = media_tools.call
    if "nemlig" not in skip:
        nemlig = Nemlig()
        if nemlig.ready:                                   # offers nothing until nemlig_login.sh has been run
            x.nemlig = nemlig
            x.parts.append(("nemlig", nemlig_tools.DECLARATIONS, PROMPT_NEMLIG))
            x.tools.update({name: nemlig.call for name in nemlig_tools.NAMES})
    if "radio" not in skip and not a.no_music:
        x.radio = radio_tools.Radio()
        if spotify:
            x.radio.before_play = lambda: spotify.music_control("pause")
        x.parts.append(("radio", radio_tools.DECLARATIONS, PROMPT_RADIO))
    if "receiver" not in skip and not a.no_music:
        receiver = receiver_tools.Receiver()
        if receiver.ready:
            x.receiver = receiver
            receiver.pause_music = lambda: (spotify and spotify.music_control("pause"), x.radio and x.radio.stop_radio())
            x.parts.append(("receiver", receiver_tools.DECLARATIONS, PROMPT_RECEIVER))
    if "taste" not in skip and not a.no_music:
        x.taste = Taste()
    if "care" not in skip:
        try:
            x.care = [n.casefold() for n in json.load(open(os.path.expanduser("~/jarvis/care.json"))).get("people", [])]
        except (OSError, ValueError):
            pass
    return x


def parse_args(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--device", default="hw:seeed8micvoicec", help="capture device (8 channels, 48 kHz)")
    p.add_argument("--output", default="ac101", help="playback device for the assistant's voice")
    p.add_argument("--wav", help="replay a recording instead of the live mics: wake word only, no LEDs, no cloud")
    p.add_argument("--model", nargs="+", default=["hey_jarvis"], metavar="MODEL[:THRESHOLD]",
                   help="wake words, any number: a built-in name or the path to an openWakeWord .tflite")
    p.add_argument("--threshold", type=float, default=0.35,
                   help="wake word score that triggers. 0.5 missed a Danish 'Hej Jarvis' said as part of a sentence (0.37)")
    p.add_argument("--near-miss", type=float, default=0.15, help="log wake word scores from here up that did not trigger")
    p.add_argument("--mic", type=int, default=1, choices=range(1, 7), help="mic used while the direction is unknown")
    p.add_argument("--without-mics", type=int, nargs="+", default=[], choices=range(1, 7), metavar="N",
                   help="mics that are broken: left out of the direction and the beam")
    p.add_argument("--gain-db", type=float, default=12.0, help="software gain on the uplink and wake word feed")
    p.add_argument("--min-level", type=float, default=-52.0,
                   help="quietest wake word that counts, in dBFS on --mic. Calls in the living room were -44 or louder by day, "
                        "-48 to -50 in the evening; talk further away in the house -46 to -58, so the trained check has to tell those apart")
    p.add_argument("--cooldown", type=float, default=2.0, help="seconds to ignore after a wake word")
    p.add_argument("--no-beam", action="store_true", help="keep one mic during a session instead of the six-mic beam")
    p.add_argument("--no-echo-cancel", action="store_true")
    p.add_argument("--half-duplex", action="store_true", help="mute the uplink while the assistant speaks (no barge-in)")
    p.add_argument("--cloud-model", default=CLOUD_MODEL)
    p.add_argument("--voice", help="prebuilt voice name; default is the API's own")
    p.add_argument("--language", help="speech language code; default lets the model follow the prompt (Danish)")
    p.add_argument("--prompt-file", help="system prompt to use instead of the built-in Danish one")
    p.add_argument("--web-search", action="store_true", help="let the model look things up with Google Search")
    p.add_argument("--no-music", action="store_true", help="leave out the Spotify tools")
    p.add_argument("--no-memory", action="store_true", help="no long-term memory: nothing is read or saved")
    p.add_argument("--no-learning", action="store_true", help="do not look back at the day's conversations at night (learn.py)")
    p.add_argument("--no-timers", action="store_true", help="leave out timers and alarms")
    p.add_argument("--no-ticktick", action="store_true", help="leave out the TickTick tools")
    p.add_argument("--no-voices", action="store_true", help="do not guess who is speaking from the pitch of the voice")
    p.add_argument("--skip", nargs="*", default=[], choices=["news", "radio", "lookup", "receiver", "media", "taste", "care", "names", "nemlig", "history"],
                   help="leave these parts out")
    p.add_argument("--ring-time", type=float, default=90.0, help="seconds a timer or alarm rings if nobody stops it")
    p.add_argument("--duck", type=int, default=22, metavar="POINTS",
                   help="how far the music volume (0..100) is turned down during a conversation; 0 leaves it alone")
    p.add_argument("--volume", type=float, default=1.0, help="software volume of the assistant's voice, 0..1")
    p.add_argument("--idle-timeout", type=float, default=8.0, help="seconds of silence before the session closes")
    p.add_argument("--pause", type=float, default=1.6,
                   help="seconds of silence before he takes it that somebody has finished; every answer comes that much later")
    p.add_argument("--max-talk", type=float, default=45.0, help="seconds somebody can talk in one go before it is taken for the TV")
    p.add_argument("--max-session", type=float, default=600.0)
    p.add_argument("--no-transcripts", dest="transcripts", action="store_false", help="do not log what was said")
    p.add_argument("--led-offset", type=float, default=0.0, help="azimuth in degrees where LED 0 sits")
    p.add_argument("--led-reverse", action="store_true", help="LED numbers run clockwise")
    p.add_argument("--no-leds", action="store_true")
    p.add_argument("--muted", action="store_true", help="start with the mics off, until the button is pressed")
    p.add_argument("--verbose", action="store_true", help="print the peak wake word score every 2 s")
    a = p.parse_args(argv)
    if a.mic in a.without_mics:
        p.error(f"--mic {a.mic} is one of --without-mics")
    return a


def main():
    a = parse_args()
    if a.wav:
        import wave
        Assistant(a, voices=None if a.no_voices else Voices()).audio_loop(wav_blocks(a.wav), wave.open(a.wav).getframerate())
        return
    load_env("~/jarvis/.env")
    memory = None if a.no_memory else Memory()
    timers = None if a.no_timers else Timers()
    voices = None if a.no_voices else Voices()
    ticktick = None if a.no_ticktick else TickTick()       # offers nothing until ticktick_login.py has been run
    if ticktick:
        ticktick.keep_fresh()
    spotify = None if a.no_music else spotify_tools.Spotify()
    if spotify:
        spotify.keep_fresh()
    extras = build_extras(a, spotify)
    if extras.nemlig:
        extras.nemlig.keep_fresh(log)
    connect = None
    if os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY"):
        from google import genai
        # the Live endpoint only exists under v1beta; the SDK's default (v1) answers 404
        client = genai.Client(http_options={"api_version": "v1beta"})
        live_config(a, memory, timers, ticktick, extras=extras)   # fail now, not at the first wake word, if the setup is wrong
        connect = lambda: client.aio.live.connect(model=a.cloud_model,
                                                  config=live_config(a, memory, timers, ticktick, assistant.speaker, extras))
    ring = None
    if not a.no_leds:
        from leds import Ring
        ring = Ring(a.led_offset, a.led_reverse)
        ring.start()
    assistant = Assistant(a, connect, ring, spotify, memory, timers, ticktick, voices, extras)
    if connect and memory and a.transcripts and not a.no_learning:
        learn.keep_learning(memory, lambda: live_config(a, memory, timers, ticktick, extras=extras).system_instruction,
                            lambda: assistant.in_session, log)
    log(f"{'muted, press the button. Then ' if assistant.muted else ''}listening for {', '.join(f'{n} ({t:g})' for n, t, _ in assistant.wake.models)}; cloud session: {a.cloud_model if connect else 'OFF, no API key found'}")
    try:
        asyncio.run(assistant.run())
    finally:
        if ring:
            ring.running = False
            ring.join(timeout=1)


if __name__ == "__main__":
    main()
