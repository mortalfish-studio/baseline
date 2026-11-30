# The Chrome add-on: Beatport, YouTube Music and Apple Music

Baseline's Player tab and the mouse's media buttons drive music that plays in Chrome:
- **Beatport**: installed as a Chrome app, on workspace 6
- **YouTube Music**: a web app
- **Apple Music**: a web app (sign in with your Apple account)

A small add-on, **Baseline for Beatport**, lets Baseline work those pages. It can:
- switch Top 100 charts, playlists and artists in place, without a page reload
- start them playing
- list your Beatport playlists in the panel
- add tracks to your likes (♥)
- play Apple Music search results through Apple's own player in the page (MusicKit): a song within its album, an album, or an artist's top songs; and read what it's playing, where it is and how long it is (so the [Deck](../README.md#the-deck) knows when a song ends); find playlists (yours in your library, and Apple's), list all of yours, and read a playlist's songs, for the Deck. It only changes your library when you ask the Deck to *Save to Apple Music*, which makes one new playlist In a song's last half minute the Deck hands that player the song after it (`prime`: MusicKit's *play next*), so the change is a skip to a song already loaded, not a fresh load with a second or two of silence.
- for the Deck's *Save to*, make a new private playlist of a set's songs in your YouTube Music or Beatport account (Beatport's own sign-in is used inside its page and never leaves it); only when you press it
- turn a page's volume down and back up, so the Deck can fade one app into the next
- keep only one thing playing at a time

None of this is required. Without the add-on, Baseline still opens these pages and the media keys still work. You just lose playing them in place and the playlist list.

## Install it

1. **Get the music apps** (if you use them):
   - **Beatport**: open [beatport.com](https://www.beatport.com) in Chrome, then choose **⋮ → Cast, save and share → Install page as app**. Sign in.
   - **YouTube Music**: run `omarchy webapp install "YouTube Music" https://music.youtube.com/ <icon-url>`, or install it from Chrome the same way as Beatport.
   - **Apple Music**: run `omarchy webapp install "Apple Music" https://music.apple.com/ <icon-url>`, then sign in there.
2. **Load the add-on**:
   - Open `chrome://extensions` and turn on **Developer mode** (top right).
   - Choose **Load unpacked** and pick the `chrome/beatport-baseline` folder in your Baseline checkout (for example `~/Projects/baseline/chrome/beatport-baseline`).
3. **Register its bridge**: run `afterlight repair`. The installer already does this.
   - It writes `~/.config/google-chrome/NativeMessagingHosts/com.mortalfish.baseline_beatport.json`, which points Chrome at `chrome/native/beatport-host.py`.
   - Chrome gives an unpacked add-on an ID that depends on its folder's path, so repair works the ID out for your checkout. If you move the checkout, run repair again, then in `chrome://extensions` remove the old add-on and **Load unpacked** from the new folder.
4. **Reload the Beatport, YouTube Music and Apple Music pages** once.

If the panel says *"Beatport add-on isn't running"*, reload the add-on in `chrome://extensions` and check that `afterlight check` shows **Chrome add-on bridge registered**.

## Keeping it up to date

From 1.12.2 the add-on reloads itself when Baseline asks: `afterlight update` does it after a pull, `afterlight addon reload` does it by hand, `afterlight addon version` shows what's running against the repo, and `afterlight check` notices when they differ. Older versions need the reload by hand, once:

Chrome never updates an unpacked add-on by itself. After you pull Baseline (`afterlight update`, or **Update** on the Status tab), open `chrome://extensions` and press the add-on's **↻ reload** button. The version number in its card should match `chrome/beatport-baseline/manifest.json`.

## How it fits together

```
Baseline panel / mouse ──► afterlight beatport … ──► socket ($XDG_RUNTIME_DIR/afterlight-beatport.sock)
                                                         │
                                  chrome/native/beatport-host.py (started by Chrome)
                                                         │  native messaging
                                  background.js (the add-on's worker) ──► the open Beatport / YouTube Music tab
                                                                           (bridge.js, autoplay.js, report.js, cover.js, mixer.js)
```

| File | Job |
|---|---|
| `manifest.json` | permissions: native messaging, tabs, scripting, cookies (only to see whether you're signed in), storage (which windows are the Deck's, across the worker sleeping or the add-on reloading), debugger (only to press Beatport's sign-in button as a person would, so Chrome hands over the login it saved); only `beatport.com` (with `account.beatport.com`, its sign-in), `youtube.com`, `music.youtube.com`, `music.apple.com` |
| `background.js` | makes a Beatport playlist (`bp-export`, with the Beatport app's own session, in the worker), removes the playlists Baseline's own tests left in your library (`bp-tidy-tests`: only ones named exactly *Baseline test - delete me*, and only when asked), writes a short log of what it did to `~/.local/state/afterlight/addon.log` through the native host (never tokens), connects to the native host and handles each request: `open`, `check`, `page`, `fetch`, `scratch`, `media`, `tabs`, `version`, `reload` (reloads the add-on, so a pulled update takes), and for the Deck's mixes `deck` (deck *a* is the Beatport app window, zoomed out per tab while it's narrow so Beatport keeps its full layout with a Play on each track, the zoom put back on each page it loads, deck *b* a window of the add-on's own, opened unfocused at 1280×900; loads a track page in one and passes a request to its page), `deck-close` and `mixing` (for that many seconds two songs may play at once, so the one-at-a-time rule waits), `deck-reset` (closes the Deck's own Beatport windows, any it lost track of included; the Beatport app window stays), `accounts` (signed in to Beatport, YouTube and Apple Music? read from each one's sign-in cookie, by name and expiry only, never its value, plus any Beatport window stuck on a sign-in page) and `signin` (Beatport only: each window on a sign-in page, or the Beatport window, goes to Beatport's own sign-in and its *Sign in with Beatport* is pressed; Beatport's account keeps you signed in far longer than the shop does, so that's usually all it takes. If the account asks for its password, *Continue* is pressed once as a real click through Chrome's debugger, for a moment, so Chrome submits the login it has saved and filled in; nothing is ever typed or read. Still signed out after that, it says so and you sign in yourself); passes playlists back |
| `bridge.js` | runs inside the page: finds and clicks things (`click`, with `first` for the page's own button rather than a recommendation's; `steps`), browses YouTube Music (`ytm-browse`), and quiets that page's audio and video (`pause-media`; `dry` only says whether it could, and how many players it found: Beatport's player isn't on the page, so the Deck presses its bar's Pause instead), so the Deck can start the next song before it stops the last |
| `background.js` → `appleMusic()` | one fixed function run in the Apple Music page's own world (Apple's player lives there): `now` (with your account's two-letter storefront, so searches use your country's catalogue), `queue` (checked catalogue ids only), `play`, `pause`, `toggle`, `next`, `previous`, `seek`, `volume` (the Deck's fade; without a level it only reads), `export` (the page hands the player's own sign-in tokens to the add-on's worker, which makes the new playlist in your library through Apple's API, 20 seconds at most; the tokens never leave the add-on), `unplaylist` (deletes one playlist from your library, from inside the page as Apple's web app does, and only one whose description is *Saved from Baseline's Deck*, so only playlists Baseline made; anything else is refused), and, reading only, `playlists` (a search of your library playlists and Apple's, or with `*` every playlist in your library) and `tracks` (a checked playlist id's songs) |
| `autoplay.js` | presses a Beatport page's own Play button when Baseline opens it with `#baseline-play` |
| `mixer.js` | runs in the music pages' own world from the start (Beatport's player is an `<audio>` never put on the page), for the Deck's mixes. Asked over a DOM event by `bridge.js` (`mixer` ops), it: arms a channel strip on the player with Web Audio (low, mid and high EQ, high-pass and low-pass with resonance, level, and an echo send that rings on in time; Chrome mixes all its tabs into one sound, so shaping has to happen in the page); finds the beat (`grid`, which also says how much the voice's band, 300 Hz to 3.4 kHz, moves off the beat: `voice`, 0 to 1, for the Deck's vocal guard; kick-band energy timed by the audio clock, with the song's loudness alongside so two can be evened out, the tempo searched within 6% of the catalogue's, the beats folded onto it, and onto each tempo the Deck asks about too (`tempos`: the whole numbers around the catalogue's), each with how far apart the two halves of the hearing put the beats, which is how the Deck tells a song's real tempo from one a beat a minute out); cues, starts on a shared clock and keeps in time (`cue`, `go`, `lock`: small keylocked tempo nudges); runs each control's schedule (`automate`); listens again mid-mix (`envelope`: the kick's rises on the shared clock, and alongside them the hits' attack, the rises above 1.5 kHz, which place a beat to a few milliseconds where the kick's thump only manages about 20, so the Deck can compare both decks' beats) and moves the lock by a few milliseconds when they've drifted (`shift`, which can also put the tempo itself right when the beats keep drifting the same way; the Deck checks every 4 bars through a mix); and `reset`, `look`, `state`, `seek`, `play`, `pause`. A page opened with `#baseline-quiet` is silent from its first note. It also stops the page asking *Leave app? Changes you made may not be saved* when the Deck loads the next song in the same window (YouTube Music asks once you've touched it; the prompt held up the next song and pulled you to its workspace). It only shapes sound and reads the player; it runs nothing it's sent |
| `report.js` | reads your playlists from Beatport's sidebar |
| `cover.js` | runs in the Beatport page's own world: Beatport tells Chrome the playing track's name but not its cover, so the desktop's media popup showed Chrome's logo; this adds the player bar's cover to the page's media details every 1.5 s if it's missing (it only reads the page and sends nothing). On install or reload the worker puts it into Beatport tabs already open, so the music doesn't stop |
| `../native/beatport-host.py` | Chrome starts it; it saves playlists to `~/.local/state/afterlight/beatport.json` and relays requests from the socket |

## Tweaking it

Sites change their pages, and you may want other music sites.

- **A Beatport track page** has two Plays: the track's own at the top and one for its Recommendations, which plays something else. The Deck waits for the track's own part to be drawn before pressing, then checks the player bar's track link is that track, and presses the track's own Play again if not.
- **Mixing** needs Chrome to let a window start playing without a click: the installer adds a policy for that (`/etc/opt/chrome/policies/managed/baseline-autoplay.json`). The second deck's page is opened quiet, and the Deck presses the track's own Play and checks the song's length, so a recommendation never sneaks in.
- **Beatport's player bar** is found as the controls pinned along the bottom of the window. When the Beatport window shares its workspace and is short, the page keeps a minimum height and the bar sits just below what shows; it still counts, so Baseline can still tell Beatport is playing (before, it pressed Play again, pausing the song, and said Beatport needed a click).
- **A button stopped working** (Beatport or YouTube changed their page): the selectors are in `bridge.js` and `autoplay.js`. Open the page and inspect the element in Chrome's DevTools (F12), update the match, then reload the add-on.
  - To test a single page action without the panel, run `afterlight beatport page '<json op>'`, e.g. `'{"type":"probe"}'`.
- **Another site**:
  1. Add it to `host_permissions` and to a `content_scripts` entry in `manifest.json`.
  2. Handle it in `bridge.js`, following the `music.youtube.com` branch.
  3. Add a command for it in `bin/afterlight` (see `beatport_bridge` and `media_command`).
- **After any change**: bump `version` in `manifest.json`, then reload the add-on.

The add-on can only reach the three music sites listed in its manifest, and the native host only accepts requests through a socket in your own runtime folder.
