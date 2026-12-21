#!/bin/bash
# ReSpeaker 6-mic check, run on the Pi as the normal user (no sudo needed):
#   bash ~/src/test-mics.sh [cycles] [seconds]
# Records [cycles] times, prints the level of each of the 8 channels per take,
# and counts new kernel BUG/Oops lines logged while it ran.
set -u
CYCLES=${1:-5}
SECS=${2:-2}
WAV=/tmp/respeaker-test.wav

bugs() { journalctl -k -b --no-pager -o cat | grep -cE 'BUG:|Oops|sleeping function called|Unable to handle kernel'; }

before=$(bugs)
echo "kernel $(uname -r), card: $(grep -o 'seeed[^ ]*' /proc/asound/cards | head -1)"
echo "kernel BUG lines before: $before"

for i in $(seq 1 "$CYCLES"); do
  if ! arecord -q -Dac108 -f S32_LE -r 16000 -c 8 -d "$SECS" "$WAV" 2>/tmp/respeaker-test.err; then
    echo "take $i: arecord FAILED: $(tail -1 /tmp/respeaker-test.err)"
    continue
  fi
  python3 - "$WAV" "$i" <<'PY'
import array, math, sys, wave
w = wave.open(sys.argv[1]); n = w.getnchannels(); fr = w.getframerate()
a = array.array('i'); a.frombytes(w.readframes(w.getnframes()))
out = []
for c in range(n):
    ch = a[c::n][int(0.3 * fr):]          # skip 0.3 s of codec settling
    if not ch:
        out.append("  n/a"); continue
    m = sum(ch) / len(ch)
    rms = math.sqrt(sum((x - m) ** 2 for x in ch) / len(ch))
    out.append(f"{20 * math.log10(rms / 2**31):5.0f}" if rms else " -inf")
print(f"take {sys.argv[2]}: {w.getnframes() / fr:.1f}s  dBFS per channel 1-8: " + " ".join(out))
PY
done

after=$(bugs)
echo "kernel BUG lines after: $after (new: $((after - before)))"
[[ $after -eq $before ]]
