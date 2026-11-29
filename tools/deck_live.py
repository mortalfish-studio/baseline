#!/usr/bin/env python3
"""Live checks of the Deck's DJ mixes: plays real songs on the laptop and
watches what the Deck does. Not part of the unit tests (it needs Beatport
signed in, the Chrome add-on, and a few minutes a scenario), but it is how
most of the mixing faults were found.

    tools/deck_live.py                 every scenario
    tools/deck_live.py soak mixnow     only these
    tools/deck_live.py --list

It uses the Deck as it is (it replaces the set: save yours first), plays on
the laptop only, pauses when it's done, and stops everything if the shell's
memory runs away. Each scenario prints PASS or FAIL with what it saw; the
mix log's own lines for it follow.
"""
import importlib.machinery
import importlib.util
import json
import os
import signal
import subprocess
import sys
import threading
import time
import traceback
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
AL = str(REPO / "bin/afterlight")
_loader = importlib.machinery.SourceFileLoader("afterlight_live", str(REPO / "bin/afterlight.py"))
al = importlib.util.module_from_spec(importlib.util.spec_from_loader(_loader.name, _loader))
_loader.exec_module(al)

SHELL_LIMIT_MB = 2000


def song(n, title, artist, track, slug):
    return {"uid": f"live{n:04d}", "service": "beatport", "title": title, "artist": artist, "album": "", "thumb": "",
            "id": track, "slug": slug}


# House at 122-126, then a tempo step up, for the genre scenario.
SONGS = [song(1, "Movin' To The Sun (Extended Mix)", "Ultra Nate, Imael Angel, HUGEL", "29014720", "movin-to-the-sun"),
         song(2, "Cola (ARTBAT Extended Remix)", "CamelPhat, Elderbrook", "20790162", "cola"),
         song(3, "Losing It (Extended)", "FISHER", "10766349", "losing-it"),
         song(4, "Hypercolour (Extended Mix)", "CamelPhat", "13802708", "hypercolour"),
         song(5, "Finally (Original Extended Mix)", "Kings of Tomorrow", "4894818", "finally"),
         song(6, "At Night (Purple Disco Machine Extended Remix)", "Purple Disco Machine, Shakedown", "10591853", "at-night"),
         song(7, "Blue Monday (Extended Mix)", "Above & Beyond", "13033574", "blue-monday"),
         song(8, "Roar (Original Mix)", "Charlotte de Witte", "18829071", "roar")]

T0 = time.time()
done, peak, results = [], [0], []


def sh(*args):
    return subprocess.run(args, capture_output=True, text=True).stdout.strip()


def say(*parts):
    print(f"{time.time() - T0:5.0f}", *parts, flush=True)


def shell_mb():
    return int((sh("ps", "-o", "rss=", "-C", "quickshell").split() or ["0"])[0]) // 1024


def guard():
    while not done:
        mb = shell_mb()
        peak[0] = max(peak[0], mb)
        if mb > SHELL_LIMIT_MB:
            say("GUARD: the shell is at", mb, "MB: pausing and restarting it")
            sh(AL, "deck", "pause")
            sh("omarchy", "restart", "shell")
            os.kill(os.getpid(), signal.SIGTERM)
        time.sleep(1)


deck = al.deck_read


def mix():
    return deck().get("mixNow") or {}


def live():
    return deck().get("mixDeck") or "a"


def look(which=None):
    return al.mix_op(which or live(), {"type": "look"})


def sounding():
    """The decks making sound: playing, and not turned right down."""
    out = []
    for which in ("a", "b"):
        k = al.mix_op(which, {"type": "look"})
        if k.get("duration") and not k.get("paused") and ((k.get("eq") or {}).get("gain", 1) or 0) > 0.05:
            out.append(which)
    return out


def title(s):
    return (s or {}).get("title", "")[:30]


def load(songs):
    """The set, fresh, on the laptop, with one deck."""
    sh(AL, "deck", "pause")
    time.sleep(2)
    al.beatport_bridge({"type": "deck-close"}, timeout=6)
    fresh = [{**s, "uid": os.urandom(4).hex()} for s in songs]
    al.deck_update(lambda d: d.update({"now": None, "set": fresh, "playing": False, "where": {"kind": "laptop"},
                                       "mixNow": None, "mixDeck": None, "mixPicks": {}, "crossfade": True}))
    sh(AL, "deck", "play")


def wait_playing(secs=90):
    """The Deck's song is playing, the whole of it: not the page of the song
    before still showing, nor Beatport's two-minute sample (which the Deck
    puts right itself, given a moment)."""
    for _ in range(secs):
        time.sleep(1)
        k = look()
        now = deck().get("now") or {}
        full = (al.deck_details_read().get(al.deck_song_key(now)) or {}).get("length") or 0
        if k.get("duration") and not k.get("paused") and (mix().get("stage") or "") not in ("cueing", "mixing", "out") \
                and (not full or abs(k["duration"] - full) <= 4):
            return k
    return {}


def jump(share):
    k = look()
    if k.get("duration"):
        al.mix_op(live(), {"type": "cue", "time": round(k["duration"] * share), "rate": 1})
        al.mix_op(live(), {"type": "play"})
        say(f"   jumped to {round(k['duration'] * share)}s of {round(k['duration'])}s")
    return k


def wait_mix(uid, until=("done", "failed", "stopped"), secs=430):
    seen, end = [], time.time() + secs
    while time.time() < end:
        m = mix()
        stage = m.get("stage") if m.get("from") == uid else None
        if stage == "stopped" and not seen:
            stage = None                    # left by a pause before this wait: not this mix's end
        if stage and stage not in seen:
            seen.append(stage)
            say("   stage", stage, m.get("style"), m.get("bars"), "rate", m.get("rate"))
        if stage in until:
            return seen, m
        if (deck().get("now") or {}).get("uid") != uid and not stage:
            return seen + ["moved on, no mix"], m
        time.sleep(1)
    return seen + ["TIMEOUT"], mix()


def into_a_mix():
    """Play to a third of the way through a mix, both songs sounding."""
    if not wait_playing():
        return None, "", ["nothing playing"]
    d = deck()
    uid = d["now"]["uid"]
    say("  ", title(d["now"]), "->", title(d["set"][0]) if d["set"] else None)
    jump(0.42)
    seen, m = wait_mix(uid, until=("mixing", "done", "failed", "stopped"))
    if seen[-1] != "mixing":
        return None, uid, seen
    while True:
        m = mix()
        if m.get("startMs") and (time.time() * 1000 - m["startMs"]) / (m["endMs"] - m["startMs"]) > 0.33:
            return m, uid, seen
        time.sleep(0.5)


def soak(count=5):
    """Mix after mix, as a set plays: each must finish and hand on."""
    load(SONGS)
    notes = []
    for n in range(count):
        if not wait_playing():
            return False, " ".join(notes) + " | nothing playing"
        d = deck()
        uid = d["now"]["uid"]
        say("  ", title(d["now"]), "->", title(d["set"][0]), "on deck", live())
        jump(0.42)
        seen, m = wait_mix(uid)
        notes.append(f"{m.get('style')}/{m.get('bars')}:{seen[-1]}")
        if seen[-1] != "done":
            return False, " ".join(notes)
        time.sleep(4)
    return len(sounding()) == 1, " ".join(notes) + f" | sounding {sounding()}"


def mixnow():
    """Mix now: into the next song at the next phrase, twice running."""
    load(SONGS[1:4])
    if not wait_playing():
        return False, "nothing playing"
    uid = deck()["now"]["uid"]
    jump(0.15)
    time.sleep(14)
    t = time.time()
    say("  ", sh(AL, "deck", "mixes", "now")[:80])
    seen, m = wait_mix(uid, secs=220)
    first = f"{m.get('style')}/{m.get('bars')} {seen[-1]} after {time.time() - t:.0f}s"
    if seen[-1] != "done":
        return False, first
    # And again straight after, out of the song just mixed in: its beats are
    # often too faint to hear a minute in, but were heard clearly as it came
    # in, so this one is still a blend, not a cut.
    if not wait_playing(40):
        return False, first + "; then nothing playing"
    uid = deck()["now"]["uid"]
    time.sleep(20)
    t = time.time()
    say("  ", sh(AL, "deck", "mixes", "now")[:80])
    seen, m = wait_mix(uid, secs=220)
    return seen[-1] == "done" and m.get("style") != "cut", \
        first + f"; then {m.get('style')}/{m.get('bars')} {seen[-1]} after {time.time() - t:.0f}s"


def pause_mid_mix():
    """Pause in a mix silences both decks; Play resumes one, where it was; the next song still follows."""
    load(SONGS[2:5])
    m, uid, seen = into_a_mix()
    if not m:
        return False, f"no mix to pause: {seen}"
    before = sounding()
    sh(AL, "deck", "pause")
    time.sleep(3)
    paused = sounding()
    sh(AL, "deck", "play")
    if not wait_playing(40):
        return False, f"didn't resume (before {before}, paused {paused})"
    after = sounding()
    held = len(before) == 2 and not paused and len(after) == 1
    k = look()
    left = (k.get("duration") or 0) - (k.get("time") or 0)
    if left < 90:
        # Paused in a mix at the song's end, there's no room left to cue another
        # (that takes most of a minute): the song plays out and the next one
        # starts the plain way. It must start, and alone.
        coming = (deck().get("set") or [{}])[0].get("uid")
        end = time.time() + left + 90
        while time.time() < end and (deck().get("now") or {}).get("uid") != coming:
            time.sleep(1)
        on = (deck().get("now") or {}).get("uid") == coming and bool(wait_playing(60))
        how = mix()
        mixed = how.get("stage") in ("out", "done") and how.get("style")
        return held and on and len(sounding()) == 1, \
            f"before {before} paused {paused} resumed {after} with {left:.0f}s left; then the next song " \
            f"{'started' if on else 'never started'} " \
            f"({'mixed in, ' + str(how.get('style')) + '/' + str(how.get('bars')) if mixed else 'the plain way'}), " \
            f"sounding {sounding()}"
    seen2, m2 = wait_mix(uid, secs=320)
    return held and seen2[-1] == "done", \
        f"before {before} paused {paused} resumed {after}; then {seen2[-1]} {m2.get('style')}/{m2.get('bars')}"


def next_mid_mix():
    """Next in a mix lands on the incoming song, one deck sounding."""
    load(SONGS[3:6])
    m, uid, seen = into_a_mix()
    if not m:
        return False, f"no mix to skip: {seen}"
    coming = m.get("to")
    before = sounding()
    sh(AL, "deck", "next")
    time.sleep(6)
    ok = bool(wait_playing(40))
    return len(before) == 2 and ok and len(sounding()) == 1 and (deck().get("now") or {}).get("uid") == coming, \
        f"before {before} after {sounding()} now {title(deck().get('now'))}"


def edit_mid_mix():
    """A song added next and a shuffle, mid-mix, leave the incoming song first."""
    load(SONGS[:5])
    m, uid, seen = into_a_mix()
    if not m:
        return False, f"no mix to edit in: {seen}"
    coming = m.get("to")
    first = lambda: (deck()["set"][0]["uid"] if deck()["set"] else None)
    item = next(x for x in json.loads(sh(AL, "deck", "search", "beatport", "roar charlotte de witte")) if not x.get("preview"))
    sh(AL, "deck", "add", "beatport", json.dumps(item), "--next")
    time.sleep(2)
    added = first() == coming
    sh(AL, "deck", "shuffle")
    time.sleep(2)
    shuffled = first() == coming
    seen2, m2 = wait_mix(uid, secs=140)
    time.sleep(5)
    landed = (deck().get("now") or {}).get("uid") == coming and len(sounding()) == 1
    return added and shuffled and seen2[-1] == "done" and landed, \
        f"incoming still first after add: {added}, after shuffle: {shuffled}; mix {seen2[-1]}; now {title(deck().get('now'))}, sounding {sounding()}"


def late():
    """A song already past where it would mix out still gets a mix (a shorter one, at the next phrase)."""
    load(SONGS[4:6])
    k = wait_playing()
    if not k:
        return False, "nothing playing"
    uid = deck()["now"]["uid"]
    jump(0.72)
    seen, m = wait_mix(uid, secs=260)
    return seen[-1] == "done", f"{m.get('style')}/{m.get('bars')} from {m.get('fromAt')} of {k.get('duration')}: {seen[-1]}"


def genres():
    """Tempo steps: house to trance to techno. Each is mixed or cut, none stalls."""
    load(SONGS[5:8])
    notes = []
    for n in range(2):
        if not wait_playing(120):
            return False, " | ".join(notes) + " | nothing playing"
        for _ in range(60):                         # their tempo and shape arrive as the set lands
            d = al.deck_with_details(deck())
            if (d.get("now") or {}).get("bpm") and d["set"] and d["set"][0].get("bpm"):
                break
            time.sleep(2)
        d = al.deck_with_details(deck())
        uid = d["now"]["uid"]
        say("  ", title(d["now"]), d["now"].get("bpm"), "->", title(d["set"][0]), d["set"][0].get("bpm"))
        jump(0.42)
        seen, m = wait_mix(uid)
        notes.append(f"{d['now'].get('bpm')}>{d['set'][0].get('bpm')} {m.get('style')}/{m.get('bars')}:{seen[-1]}")
        if seen[-1] != "done":
            return False, " | ".join(notes)
        time.sleep(4)
    return True, " | ".join(notes)


SCENARIOS = {"soak": soak, "mixnow": mixnow, "pause": pause_mid_mix, "next": next_mid_mix, "edit": edit_mid_mix,
             "late": late, "genres": genres}


def run(name):
    say("=====", name, "-", (SCENARIOS[name].__doc__ or "").strip())
    log = al.MIX_LOG
    mark = log.stat().st_size if log.exists() else 0
    try:
        ok, note = SCENARIOS[name]()
    except SystemExit:
        raise
    except Exception as error:      # one scenario's fault doesn't stop the rest
        ok, note = False, "error: " + repr(error)[:140]
        traceback.print_exc()
    for line in (log.read_text()[mark:].splitlines() if log.exists() else []):
        if any(k in line for k in (" sync", "too late", "couldn't", "stopped", "next phrase", "too short", "sample", "preview")):
            say("   log:", line[9:190])
    results.append((name, ok, note))
    say("  ->", "PASS" if ok else "FAIL", "|", note, "| shell", shell_mb(), "MB")


def main(argv):
    if "--list" in argv or "-h" in argv or "--help" in argv:
        print(__doc__)
        for name, fn in SCENARIOS.items():
            print(f"  {name:8} {(fn.__doc__ or '').strip()}")
        return 0
    names = [a for a in argv if a in SCENARIOS] or list(SCENARIOS)
    unknown = [a for a in argv if a not in SCENARIOS]
    if unknown:
        print("No such scenario:", ", ".join(unknown), "(--list shows them)")
        return 2

    def stop(*_):
        raise SystemExit("stopped")
    for sig in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
        signal.signal(sig, stop)
    threading.Thread(target=guard, daemon=True).start()
    try:
        for name in names:
            run(name)
    finally:
        done.append(1)
        sh(AL, "deck", "pause")
        for which in ("a", "b"):
            al.mix_op(which, {"type": "pause"})
        say("===== summary; shell peak", peak[0], "MB, now", shell_mb(), "MB")
        for name, ok, note in results:
            say("PASS" if ok else "FAIL", name, "|", note)
    return 0 if results and all(ok for _, ok, _ in results) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
