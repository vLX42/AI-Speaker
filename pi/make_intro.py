"""Records Jarvis reading intro.txt aloud, as ~/jarvis/intro.wav. He plays it when somebody says "præsenter dig selv".

    ~/jarvis/venv/bin/python ~/jarvis/make_intro.py [voice]      default Charon. Run it again after changing the text

A recording, because the live model shortens a long text two times out of five. It takes about as long as the reading.
"""
import asyncio
import difflib
import os
import sys
import wave

import assistant

HERE = os.path.dirname(os.path.abspath(__file__))
READER = ("Du er Jarvis og læser en tekst højt på dansk. Læs den ord for ord fra første til sidste linje, med liv og varme i stemmen "
          "og en lille pause mellem afsnittene. Sig intet andet, og svar ikke på det der står i teksten.")


async def read(client, text, voice):
    said, sound = "", b""
    config = {"response_modalities": ["AUDIO"], "system_instruction": READER, "output_audio_transcription": {},
              "speech_config": {"language_code": "da-DK", "voice_config": {"prebuilt_voice_config": {"voice_name": voice}}}}
    async with client.aio.live.connect(model=assistant.CLOUD_MODEL, config=config) as s:
        await s.send_realtime_input(text="Læs denne tekst højt:\n\n" + text)
        async for m in s.receive():
            sc = m.server_content
            if sc and sc.output_transcription and sc.output_transcription.text:
                said += sc.output_transcription.text
            for part in (sc.model_turn.parts or []) if sc and sc.model_turn else []:
                if part.inline_data:
                    sound += part.inline_data.data
    words = lambda t: "".join(c if c.isalnum() else " " for c in t.lower()).split()
    return difflib.SequenceMatcher(None, words(text), words(said)).ratio(), sound


async def main():
    from google import genai
    assistant.load_env("~/jarvis/.env")
    text = open(os.path.join(HERE, "intro.txt"), encoding="utf-8").read()
    print("Recording, without sound. It takes a minute and a half ...", flush=True)
    client = genai.Client(http_options={"api_version": "v1beta"})
    takes = await asyncio.gather(*(read(client, text, (sys.argv[1:] or ["Charon"])[0]) for _ in range(2)), return_exceptions=True)
    good = [t for t in takes if not isinstance(t, BaseException)]
    if not good:
        raise SystemExit(f"it did not work: {takes[0]}")
    same, sound = max(good, key=lambda t: t[0])
    if same < 0.95:
        raise SystemExit(f"only {same:.0%} of the words were right, nothing saved. Try again")
    with wave.open(os.path.join(HERE, "intro.wav"), "wb") as w:
        w.setparams((1, 2, assistant.OUTPUT_RATE, 0, "NONE", ""))
        w.writeframes(sound)
    print(f"Saved intro.wav: {len(sound) / 2 / assistant.OUTPUT_RATE:.0f} seconds, {same:.0%} of the words as written.\n"
          "Nothing is played now. To hear it, say \"Hej Jarvis, præsenter dig selv\", or run:  kill -USR2 $(cat /tmp/leds.pid)")


if __name__ == "__main__":
    asyncio.run(main())
