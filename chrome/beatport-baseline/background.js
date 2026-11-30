// The bridge between Baseline and Beatport. A small local helper
// (afterlight's native host, repo chrome/native) passes Baseline's requests
// in and the page's playlists out; the open port also keeps this worker awake.
// Every request carries an id, and its reply comes back with the same id.
const HOST = "com.mortalfish.baseline_beatport";
const BEATPORT = /^https:\/\/www\.beatport\.com\//;
let port = null;
// A line in Baseline's add-on log (~/.local/state/afterlight/addon.log); never tokens.
const log = (text) => { try { if (port) port.postMessage({ type: "log", text: String(text).slice(0, 300) }); } catch (error) { /* gone */ } };

function connect() {
  try {
    port = chrome.runtime.connectNative(HOST);
  } catch (error) {
    port = null;
    setTimeout(() => { if (!port) connect(); }, 10000);
    return;
  }
  port.onMessage.addListener((message) => {
    if (message && message.type !== "applemusic" && message.type !== "page") log("request " + message.type);
    if (message && (message.op || {}).action === "export" || (message.op || {}).type === "bp-export") log("export asked: " + message.type);
    handle(message)
      // The request's id last, so a reply's own "id" (a new playlist's, say) never hides it.
      .then((reply) => port && port.postMessage({ ...reply, id: message.id, type: "reply" }))
      .catch((error) => port && port.postMessage({ id: message.id, type: "reply", error: String(error) }));
  });
  port.onDisconnect.addListener(() => { port = null; setTimeout(() => { if (!port) connect(); }, 10000); });
  port.postMessage({ type: "hello" });
}

async function beatportTabs() {
  const tabs = await chrome.tabs.query({ url: "https://www.beatport.com/*" });
  const rank = async (t) => {
    let app = false;
    try { app = (await chrome.windows.get(t.windowId)).type === "app"; } catch (error) { /* window gone */ }
    // The player: the tab playing audio, then the Beatport app window.
    return (t.audible ? 2 : 0) + (app ? 1 : 0);
  };
  const scored = await Promise.all(tabs.map(async (t) => [await rank(t), t]));
  return scored.sort((a, b) => b[0] - a[0]).map(([, t]) => t);
}

const YTMUSIC = /^https:\/\/music\.youtube\.com\//;
async function ytmusicTab() {
  const tabs = (await chrome.tabs.query({ url: "https://music.youtube.com/*" })).filter((t) => t.id !== scratchId);
  const scored = await Promise.all(tabs.map(async (t) => {
    let app = false;
    try { app = (await chrome.windows.get(t.windowId)).type === "app"; } catch (error) { /* gone */ }
    return [(t.audible ? 2 : 0) + (app ? 1 : 0), t];
  }));
  return scored.sort((a, b) => b[0] - a[0]).map(([, t]) => t)[0] || null;
}

const APPLEMUSIC = /^https:\/\/music\.apple\.com\//;
async function appleMusicTab() {
  const tabs = await chrome.tabs.query({ url: "https://music.apple.com/*" });
  const scored = await Promise.all(tabs.map(async (t) => {
    let app = false;
    try { app = (await chrome.windows.get(t.windowId)).type === "app"; } catch (error) { /* gone */ }
    return [(t.audible ? 2 : 0) + (app ? 1 : 0), t];
  }));
  return scored.sort((a, b) => b[0] - a[0]).map(([, t]) => t)[0] || null;
}

// Apple Music's web player is Apple's own MusicKit, which lives in the page's
// world, out of reach of a content script. This one fixed function runs
// there: it reads what's playing, queues a catalog album, playlist or songs
// by id, and plays, pauses, skips or seeks. Only checked ids and actions go in.
const AM_ID = /^(\d{1,15}|pl\.[A-Za-z0-9.-]{1,80})$/;
// A catalogue playlist (pl.…) or one of yours in your library (p.…).
const AM_PLAYLIST = /^(pl\.[A-Za-z0-9.-]{1,80}|p\.[A-Za-z0-9]{1,40})$/;
async function appleMusic(op, tab) {
  tab = tab || await appleMusicTab();
  if (!tab) return { ok: false, error: "no Apple Music tab" };
  const actions = ["now", "queue", "play", "pause", "toggle", "next", "previous", "seek", "playlists", "tracks", "volume", "export", "unplaylist", "prime"];
  if (!op || !actions.includes(op.action)) return { ok: false };
  const clean = { action: op.action };
  if (op.action === "queue") {
    if (!["song", "album", "playlist", "songs"].includes(op.kind)) return { ok: false };
    clean.kind = op.kind;
    if (op.kind === "songs") {
      clean.ids = (Array.isArray(op.ids) ? op.ids : []).filter((i) => AM_ID.test(String(i))).slice(0, 50).map(String);
      if (!clean.ids.length) return { ok: false };
    } else {
      if (!AM_ID.test(String(op.id))) return { ok: false };
      clean.id = String(op.id);
    }
    if (op.start !== undefined) {
      if (!AM_ID.test(String(op.start))) return { ok: false };
      clean.start = String(op.start);
    }
  }
  if (op.action === "prime") {
    if (!AM_ID.test(String(op.id))) return { ok: false };
    clean.id = String(op.id);
  }
  if (op.action === "playlists") {
    clean.term = String(op.term || "").slice(0, 100);
    if (!clean.term.trim()) return { ok: false };
  }
  if (op.action === "tracks") {
    if (!AM_PLAYLIST.test(String(op.id))) return { ok: false };
    clean.id = String(op.id);
  }
  if (op.action === "volume") {
    clean.level = op.level === undefined || op.level === null ? null : Number(op.level);
    if (clean.level !== null && (!Number.isFinite(clean.level) || clean.level < 0 || clean.level > 1)) return { ok: false };
  }
  if (op.action === "export") {
    // A new playlist in your library, with these catalogue songs. Only ever creates.
    clean.name = String(op.name || "").replace(/[\u0000-\u001f]/g, "").slice(0, 100);
    clean.ids = (Array.isArray(op.ids) ? op.ids : []).map(String).filter((i) => /^\d{1,15}$/.test(i)).slice(0, 300);
    if (!clean.name || !clean.ids.length) return { ok: false };
  }
  if (op.action === "unplaylist") {
    // Delete one playlist from your library, only one Baseline made itself.
    if (!/^p\.[A-Za-z0-9]{1,40}$/.test(String(op.id))) return { ok: false };
    clean.id = String(op.id);
  }
  if (op.action === "seek") {
    clean.seconds = Number(op.seconds);
    if (!Number.isFinite(clean.seconds) || clean.seconds < 0 || clean.seconds > 86400) return { ok: false };
  }
  const [result] = await chrome.scripting.executeScript({
    target: { tabId: tab.id },
    world: "MAIN",
    args: [clean],
    func: async (op) => {
      const kit = window.MusicKit && window.MusicKit.getInstance && window.MusicKit.getInstance();
      if (!kit) return { ok: false, error: "not ready" };
      const now = () => {
        const n = kit.nowPlayingItem;
        if (!n) return null;
        const a = n.attributes || {};
        return { id: String(n.id || ""), title: a.name || n.title || "", artist: a.artistName || n.artistName || "",
                 album: a.albumName || n.albumName || "",
                 container: n.container ? { type: String(n.container.type || ""), id: String(n.container.id || "") } : null };
      };
      const state = () => ({ ok: true, signedIn: !!kit.isAuthorized, playing: !!kit.isPlaying,
                             time: Math.floor(kit.currentPlaybackTime || 0),
                             duration: Math.floor(kit.currentPlaybackDuration || 0), item: now(),
                             storefront: /^[a-z]{2}$/.test(String(kit.storefrontId || "")) ? String(kit.storefrontId) : "" });
      if (op.action === "now") return state();
      if (op.action === "volume") {
        // MusicKit's own volume, or its audio element's when that isn't there.
        try {
          const media = [...document.querySelectorAll("audio, video")];
          const kitLevel = typeof kit.volume === "number" ? kit.volume : null;
          const was = kitLevel !== null ? kitLevel : (media[0] ? media[0].volume : null);
          if (typeof op.level === "number" && Number.isFinite(op.level)) {  // no level: only read it
            if (kitLevel !== null) kit.volume = op.level;
            for (const el of media) el.volume = op.level;
          }
          return { ok: was !== null, level: was };
        } catch (error) { return { ok: false, error: String(error).slice(0, 120) }; }
      }
      if (op.action === "export") {
        if (!kit.isAuthorized) return { ok: false, error: "signed out" };
        try {
          // The player's own tokens, for this worker to make the playlist
          // with (they never leave the add-on).
          return { ok: !!(kit.developerToken && kit.musicUserToken), dev: kit.developerToken, user: kit.musicUserToken };
        } catch (error) { return { ok: false, error: String(error).slice(0, 120) }; }
      }
      if (op.action === "unplaylist") {
        if (!kit.isAuthorized) return { ok: false, error: "signed out" };
        try {
          const found = ((await kit.api.music(`/v1/me/library/playlists/${op.id}`)) || {}).data || {};
          const attrs = ((found.data || [])[0] || {}).attributes || {};
          const about = String((attrs.description || {}).standard || "");
          if (about !== "Saved from Baseline's Deck") return { ok: false, error: "not one Baseline made" };
          // From the page, as Apple's web app deletes one.
          const gone = await fetch(`https://amp-api.music.apple.com/v1/me/library/playlists/${op.id}`, {
            method: "DELETE", headers: { "Authorization": `Bearer ${kit.developerToken}`, "Music-User-Token": kit.musicUserToken } });
          return { ok: gone.ok, name: String(attrs.name || ""), status: gone.status };
        } catch (error) { return { ok: false, error: String(error).slice(0, 120) }; }
      }
      // Reading only: playlists for a search (yours, then the catalogue's),
      // and a playlist's songs as catalogue songs (what Sonos can play).
      const art = (a) => (a && a.url ? String(a.url).replace("{w}", "300").replace("{h}", "300") : "");
      const api = async (path, query) => ((await kit.api.music(path, query)) || {}).data || {};
      const sf = kit.storefrontId || "us";
      if (op.action === "playlists") {
        const items = [];
        // "*": every playlist in your library, and nothing from the catalogue.
        const all = op.term.trim() === "*";
        const words = all ? [] : op.term.toLowerCase().split(/\s+/).filter(Boolean);
        if (kit.isAuthorized) {
          try {
            let next = "/v1/me/library/playlists", pages = 0;
            while (next && pages++ < 4) {
              const page = await api(next, next.includes("?") ? {} : { limit: 100 });
              for (const p of page.data || []) {
                const name = String((p.attributes || {}).name || "");
                if (words.every((w) => name.toLowerCase().includes(w)))
                  items.push({ id: p.id, name, curator: "Your playlist", art: art((p.attributes || {}).artwork), library: true });
              }
              next = page.next || "";
            }
          } catch (error) { /* library not available */ }
        }
        if (!all) try {
          const found = await api(`/v1/catalog/${sf}/search`, { term: op.term, types: "playlists", limit: 12 });
          for (const p of ((found.results || {}).playlists || {}).data || []) {
            const a = p.attributes || {};
            items.push({ id: p.id, name: a.name || "", curator: a.curatorName || "Apple Music", art: art(a.artwork), library: false });
          }
        } catch (error) { /* search failed */ }
        return { ok: true, items: items.slice(0, all ? 100 : 30) };
      }
      if (op.action === "tracks") {
        const mine = op.id.startsWith("p.");
        if (mine && !kit.isAuthorized) return { ok: false, error: "signed out" };
        const items = [];
        let next = mine ? `/v1/me/library/playlists/${op.id}/tracks` : `/v1/catalog/${sf}/playlists/${op.id}/tracks`;
        let pages = 0;
        try {
          while (next && pages++ < 4 && items.length < 300) {
            const page = await api(next, next.includes("?") ? {} : { limit: 100 });
            for (const t of page.data || []) {
              const a = t.attributes || {};
              const id = mine ? String((a.playParams || {}).catalogId || "") : String(t.id || "");
              if (/^\d{1,15}$/.test(id))
                items.push({ id, title: a.name || "", artist: a.artistName || "", album: a.albumName || "", art: art(a.artwork) });
            }
            next = page.next || "";
          }
        } catch (error) { if (!items.length) return { ok: false, error: String(error) }; }
        return { ok: true, items };
      }
      if (op.action === "queue") {
        if (!kit.isAuthorized) return { ok: false, error: "signed out" };
        const what = op.kind === "songs" ? { songs: op.ids } : { [op.kind]: op.id };
        await kit.setQueue({ ...what, startPlaying: false });
        const items = (kit.queue && kit.queue.items) || [];
        const at = op.start ? items.findIndex((i) => String(i.id) === op.start) : -1;
        if (at > 0) await kit.changeToMediaAtIndex(at); else await kit.play();
        return state();
      }
      if (op.action === "prime") {
        // The song after this one, put next in the player's own queue ahead of
        // time: the player has it loaded when its turn comes, so the change is
        // a skip (or the player running on), not a fresh load with a gap.
        if (!kit.isAuthorized) return { ok: false, error: "signed out" };
        await kit.playNext({ song: op.id });
        return state();
      }
      if (op.action === "play" || (op.action === "toggle" && !kit.isPlaying)) await kit.play();
      else if (op.action === "pause" || op.action === "toggle") await kit.pause();
      else if (op.action === "next") await kit.skipToNextItem();
      else if (op.action === "previous") await kit.skipToPreviousItem();
      else if (op.action === "seek") await kit.seekToTime(op.seconds);
      return state();
    },
  }).catch((error) => [{ result: { ok: false, error: String(error) } }]);
  const reply = (result && result.result) || { ok: false };
  if (op.action === "export") log("apple tokens: " + (reply.ok ? "yes" : "no " + (reply.error || "")));
  if (op.action === "export") return reply.ok ? await appleExport(clean, reply.dev, reply.user) : { ok: false, error: reply.error || "signed out" };
  if (op.action === "unplaylist") log(`apple unplaylist ${reply.status || ""} ${reply.error || ""}`);
  return reply;
}

// A new playlist in your Apple Music library, made here with the player's
// tokens (Apple's API, as its web app does), 20 seconds at most.
async function appleExport(op, dev, user) {
  try {
    const made = await fetch("https://api.music.apple.com/v1/me/library/playlists", {
      method: "POST", signal: AbortSignal.timeout(20000),
      headers: { "Content-Type": "application/json", "Authorization": `Bearer ${dev}`, "Music-User-Token": user,
                 "Origin": "https://music.apple.com" },
      body: JSON.stringify({ attributes: { name: op.name, description: "Saved from Baseline's Deck" },
                             relationships: { tracks: { data: op.ids.map((id) => ({ id, type: "songs" })) } } }) });
    const text = await made.text();
    log("apple export status " + made.status);
    let body = {};
    try { body = JSON.parse(text || "{}"); } catch (error) { /* not JSON */ }
    const first = (body.data || [])[0];
    return { ok: made.ok && !!first, playlist: first ? String(first.id) : "", status: made.status, error: first ? "" : text.slice(0, 120) };
  } catch (error) { log("apple export error " + error); return { ok: false, error: String(error).slice(0, 120) }; }
}

// A new private playlist in your Beatport account, made here with the
// Beatport app's own sign-in (its session), 25 seconds at most.
async function beatportExport(op) {
  const name = String(op.name || "").replace(/[\u0000-\u001f]/g, "").slice(0, 100);
  const ids = (Array.isArray(op.ids) ? op.ids : []).map(Number).filter((n) => Number.isInteger(n) && n > 0 && n < 1e12).slice(0, 300);
  if (!name || !ids.length) return { ok: false };
  let step = "session";
  try {
    const session = await (await fetch("https://www.beatport.com/api/auth/session", { credentials: "include", signal: AbortSignal.timeout(10000) })).json();
    const token = session && session.token && !session.token.anon ? session.token.accessToken : "";
    if (!token) return { ok: false, error: "signed out" };
    const api = (path, body) => fetch(`https://api.beatport.com/v4/my/playlists/${path}`, {
      method: "POST", signal: AbortSignal.timeout(15000),
      headers: { "Content-Type": "application/json", "Authorization": `Bearer ${token}` }, body: JSON.stringify(body) });
    step = "create";
    log("beatport export: signed in, creating");
    const made = await api("", { name });
    const playlist = await made.json().catch(() => ({}));
    if (!made.ok || !playlist.id) return { ok: false, status: made.status, error: "create" };
    step = "add tracks";
    const added = await api(`${playlist.id}/tracks/bulk/`, { track_ids: ids });
    return { ok: added.ok, status: added.status, playlist: String(playlist.id) };
  } catch (error) { log("beatport export " + step + " " + error); return { ok: false, error: step + ": " + String(error).slice(0, 120) }; }
}

// Clear away the playlists Baseline's own tests made in your Beatport
// library (named exactly "Baseline test - delete me", or with an en dash),
// and nothing else.
const TEST_PLAYLIST = /^Baseline test [-–] delete me$/;
async function beatportTidyTests() {
  try {
    const session = await (await fetch("https://www.beatport.com/api/auth/session", { credentials: "include", signal: AbortSignal.timeout(10000) })).json();
    const token = session && session.token && !session.token.anon ? session.token.accessToken : "";
    if (!token) return { ok: false, error: "signed out" };
    const headers = { "Authorization": `Bearer ${token}` };
    const found = [];
    for (let page = 1; page <= 10; page += 1) {
      const reply = await fetch(`https://api.beatport.com/v4/my/playlists/?per_page=100&page=${page}`, { headers, signal: AbortSignal.timeout(15000) });
      const body = await reply.json().catch(() => ({}));
      for (const p of body.results || []) if (TEST_PLAYLIST.test(String(p.name || ""))) found.push(p.id);
      if (!body.next) break;
    }
    let gone = 0;
    for (const id of found) {
      const reply = await fetch(`https://api.beatport.com/v4/my/playlists/${Number(id)}/`, { method: "DELETE", headers, signal: AbortSignal.timeout(15000) });
      if (reply.ok) gone += 1;
    }
    log(`beatport tidy: ${gone} of ${found.length} test playlists removed`);
    return { ok: true, found: found.length, removed: gone };
  } catch (error) { return { ok: false, error: String(error).slice(0, 120) }; }
}

async function beatportTab() {
  return (await beatportTabs())[0] || null;
}

// Ask the page's bridge.js; if the page was open before the extension
// loaded, put bridge.js in first, so the page never needs a reload.
async function askPage(tab, op) {
  try {
    return await chrome.tabs.sendMessage(tab.id, op);
  } catch (error) {
    await chrome.scripting.executeScript({ target: { tabId: tab.id }, files: ["bridge.js"] });
    return await chrome.tabs.sendMessage(tab.id, op);
  }
}

// ---- Background tab for jobs that mustn't touch the player.
let scratchId = null;

function loaded(tabId, timeout = 20000) {
  return new Promise((resolve) => {
    const done = (ok) => { chrome.tabs.onUpdated.removeListener(listen); clearTimeout(timer); resolve(ok); };
    const listen = (id, info) => { if (id === tabId && info.status === "complete") done(true); };
    const timer = setTimeout(() => done(false), timeout);
    chrome.tabs.onUpdated.addListener(listen);
    chrome.tabs.get(tabId).then((t) => { if (t.status === "complete" && !t.pendingUrl) done(true); }, () => done(false));
  });
}

async function scratchTab(url) {
  if (typeof url !== "string" || !(BEATPORT.test(url) || YTMUSIC.test(url))) return null;
  let tab = null;
  if (scratchId !== null) tab = await chrome.tabs.get(scratchId).catch(() => null);
  if (tab && tab.url.split("#")[0] !== url.split("#")[0]) {
    tab = await chrome.tabs.update(tab.id, { url });
  } else if (!tab) {
    const normal = (await chrome.windows.getAll({ windowTypes: ["normal"] }))[0];
    if (normal) {
      tab = await chrome.tabs.create({ windowId: normal.id, url, active: false });
    } else {
      const win = await chrome.windows.create({ url, focused: false, state: "minimized" });
      tab = win.tabs[0];
    }
    scratchId = tab.id;
    keep();
    // Never let it make a sound.
    await chrome.tabs.update(tab.id, { muted: true }).catch(() => {});
  }
  await loaded(tab.id);
  await new Promise((r) => setTimeout(r, 1500));   // Beatport fills the page in after load
  return tab;
}

// ---- Two decks, for mixing one song into the next: deck a is the Beatport
// app window, deck b a small window of its own (a background tab doesn't
// get the frames Beatport's player needs to load). Baseline says which deck
// gets which song, so the one playing is never replaced.
let deckBId = null;
let mixingUntil = 0;
// The worker sleeps and wakes with its memory wiped, and the add-on may be
// reloaded mid-set: which windows are the Deck's own is kept where either
// can find it (a tab that's gone is simply not found), so none is left behind.
const keep = () => chrome.storage.local.set({ deckBId, scratchId }).catch(() => {});
const kept = chrome.storage.local.get(["deckBId", "scratchId"]).then((k) => {
  if (deckBId === null && Number.isInteger(k.deckBId)) deckBId = k.deckBId;
  if (scratchId === null && Number.isInteger(k.scratchId)) scratchId = k.scratchId;
}).catch(() => {});           // while a mix runs, two songs may play at once

// Beatport hides a track page's own Play in its narrow layout (a window
// under about 1100 pixels wide, as when it's tiled beside others), so the
// Deck's window is zoomed out, that tab alone, until the page is wide.
const WIDE = 1100;
async function keepWide(tab) {
  try {
    const win = await chrome.windows.get(tab.windowId);
    const want = win.width && win.width < WIDE ? Math.max(0.5, Math.floor(win.width / WIDE * 100) / 100) : 1;
    if (Math.abs((await chrome.tabs.getZoom(tab.id)) - want) < 0.01) return;
    await chrome.tabs.setZoomSettings(tab.id, { scope: "per-tab" });
    await chrome.tabs.setZoom(tab.id, want);
    log(`beatport window ${win.width} wide: zoom ${want}`);
  } catch (error) { log("zoom: " + String(error).slice(0, 120)); }
}

// Zoom resets as a tab loads a page, so it's put back each time the Beatport
// app window finishes loading one.
chrome.tabs.onUpdated.addListener((id, info, tab) => {
  if (info.status !== "complete" || !/^https:\/\/www\.beatport\.com\//.test(tab.url || "")) return;
  chrome.windows.get(tab.windowId).then((win) => { if (win.type === "app") keepWide(tab); }).catch(() => {});
});

async function deckTab(which, url) {
  let tab = null;
  if (which === "a") {
    for (const t of await chrome.tabs.query({ url: "https://www.beatport.com/*" })) {
      if (t.id === deckBId || t.id === scratchId) continue;
      const win = await chrome.windows.get(t.windowId).catch(() => null);
      if (win && win.type === "app") { tab = t; break; }
    }
    if (tab) await keepWide(tab);
    if (tab && url) tab = await chrome.tabs.update(tab.id, { url });
  } else {
    if (deckBId !== null) tab = await chrome.tabs.get(deckBId).catch(() => null);
    if (tab && url && tab.url.split("#")[0] !== url.split("#")[0]) tab = await chrome.tabs.update(tab.id, { url });
    else if (!tab && url) {
      const win = await chrome.windows.create({ url, type: "popup", focused: false, width: 1280, height: 900 });
      tab = win.tabs[0];
      deckBId = tab.id;
      keep();
      // Any older deck window (one a sleeping worker lost track of) goes.
      for (const w of await ourPopups()) if (w.id !== win.id) await chrome.windows.remove(w.id).catch(() => {});
    }
  }
  if (tab && url) {
    await loaded(tab.id);
    await new Promise((r) => setTimeout(r, 1500));
  }
  return tab;
}

// ---- Signed in? Each service's own sign-in cookie says, read by name and
// expiry only (never its value), plus any Beatport window left on a sign-in
// page. Beatport signs itself back in: its account keeps you signed in far
// longer than the shop does, so its own "Sign in with Beatport" is pressed
// and you're back without a password. When the account wants one, Chrome's
// saved login is used if it has filled it in; otherwise you're asked.
const SIGNIN_PAGE = /^https:\/\/(account\.beatport\.com\/|www\.beatport\.com\/api\/auth\/)/;
async function cookieUntil(url, name) {
  const c = await chrome.cookies.get({ url, name }).catch(() => null);
  if (!c) return 0;
  return c.session || !c.expirationDate ? -1 : Math.round(c.expirationDate);
}
async function accounts() {
  const now = Date.now() / 1000;
  const live = (until) => until === -1 || until > now;
  const bp = await cookieUntil("https://www.beatport.com/", "__Secure-next-auth.session-token");
  const yt = await cookieUntil("https://www.youtube.com/", "SAPISID");
  const am = await cookieUntil("https://music.apple.com/", "media-user-token");
  const stuck = (await chrome.tabs.query({})).filter((t) => SIGNIN_PAGE.test(t.url || "")).map((t) => t.id);
  return {
    ok: true,
    beatport: { signedIn: live(bp) && !stuck.length, until: bp, stuck },
    youtube: { signedIn: live(yt), until: yt },
    applemusic: { signedIn: live(am), until: am },
  };
}

// What a page shows: a sign-in form, Beatport's own "Sign in with Beatport",
// or neither. (Whether a box has text in it, never what.)
async function signInPage(tabId) {
  const [r] = await chrome.scripting.executeScript({ target: { tabId }, func: () => {
    const shown = (el) => el && el.getBoundingClientRect().width > 0;
    const button = [...document.querySelectorAll("button, input[type=submit]")]
      .find((b) => shown(b) && /^(sign in with beatport|continue|log ?in|sign ?in)$/i.test((b.innerText || b.value || "").trim()));
    const r = button ? button.getBoundingClientRect() : null;
    return { url: location.href, beatport: !!button && /beatport/i.test(button.innerText || ""),
             password: shown(document.querySelector("input[type=password]")),
             at: r ? { x: r.x + r.width / 2, y: r.y + r.height / 2 } : null };
  } }).catch(() => [null]);
  return (r && r.result) || { url: "", password: false, beatport: false, at: null };
}

// A real press (as a person's): Chrome only hands a page the login it has
// filled in once someone has touched the page.
async function realPress(tabId, at) {
  const target = { tabId };
  try {
    await chrome.debugger.attach(target, "1.3");
    for (const type of ["mousePressed", "mouseReleased"]) {
      await chrome.debugger.sendCommand(target, "Input.dispatchMouseEvent", { type, x: at.x, y: at.y, button: "left", clickCount: 1 });
    }
  } catch (error) { log("sign-in press: " + String(error).slice(0, 120)); return false; }
  finally { await chrome.debugger.detach(target).catch(() => {}); }
  return true;
}

const settle = (ms) => new Promise((r) => setTimeout(r, ms));
async function afterNav(tabId) { await settle(800); await loaded(tabId, 20000); await settle(1500); }

async function beatportSignIn() {
  const tabs = (await chrome.tabs.query({})).filter((t) => SIGNIN_PAGE.test(t.url || ""));
  if (!tabs.length) {
    if ((await accounts()).beatport.signedIn) return { ok: true, already: true };
    // Signed out with nothing showing it: sign in in the Beatport window,
    // and come back to the page it was on.
    const [player] = await beatportTabs();
    if (!player) return { ok: false, error: "no Beatport tab" };
    tabs.push(player);
  }
  let need = null;
  for (const tab of tabs) {
    const back = BEATPORT.test(tab.url || "") && !SIGNIN_PAGE.test(tab.url) ? tab.url.split("#")[0] : "https://www.beatport.com/";
    // A sign-in page left open goes stale (its one-off key is spent), so
    // each starts afresh from Beatport's own sign-in.
    await chrome.tabs.update(tab.id, { url: "https://www.beatport.com/api/auth/signin?callbackUrl=" + encodeURIComponent(back) });
    await afterNav(tab.id);
    for (let step = 0; step < 3; step++) {
      const page = await signInPage(tab.id);
      if (!SIGNIN_PAGE.test(page.url)) break;                  // back on Beatport: signed in
      if (!page.at) { need = tab.id; break; }
      if (page.beatport) {
        await chrome.scripting.executeScript({ target: { tabId: tab.id }, func: () => {
          const b = [...document.querySelectorAll("button")].find((x) => /^sign in with beatport$/i.test(x.innerText.trim()));
          if (b) b.click();
        } }).catch(() => {});
      } else if (page.password && step < 2) {
        // The account wants its password: Chrome's saved one, if it filled it.
        log("beatport sign-in: using Chrome's saved login");
        if (!(await realPress(tab.id, page.at))) { need = tab.id; break; }
      } else { need = tab.id; break; }
      await afterNav(tab.id);
    }
    const end = await chrome.tabs.get(tab.id).catch(() => null);
    if (end && SIGNIN_PAGE.test(end.url || "")) need = tab.id;
  }
  const state = await accounts();
  log("beatport sign-in: " + (state.beatport.signedIn ? "signed in" : "needs you"));
  return { ok: state.beatport.signedIn, needs: state.beatport.signedIn ? null : need };
}

// The Deck's own Beatport windows (deck b, left behind or stuck), closed;
// the player window itself stays.
async function ourPopups() {
  const out = [];
  for (const w of await chrome.windows.getAll({ populate: true, windowTypes: ["popup"] })) {
    if ((w.tabs || []).some((t) => /^https:\/\/(www|account)\.beatport\.com\//.test(t.url || t.pendingUrl || ""))) out.push(w);
  }
  return out;
}
async function deckReset() {
  let closed = 0;
  for (const w of await ourPopups()) { await chrome.windows.remove(w.id).catch(() => {}); closed++; }
  if (scratchId !== null) await chrome.tabs.remove(scratchId).catch(() => {});
  deckBId = null; scratchId = null; mixingUntil = 0;
  keep();
  return { ok: true, closed };
}

// ---- One thing playing at a time: when a Beatport or YouTube tab starts
// making sound, pause the others.
const MEDIA = /^https:\/\/(www\.beatport\.com|www\.youtube\.com|music\.youtube\.com|music\.apple\.com)\//;
function pauseIn(tab) {
  if (APPLEMUSIC.test(tab.url)) return appleMusic({ action: "pause" }, tab);
  const beatport = /beatport\.com/.test(tab.url);
  return chrome.scripting.executeScript({
    target: { tabId: tab.id },
    args: [beatport],
    func: (isBeatport) => {
      if (isBeatport) {
        // Beatport's own Pause in the player bar keeps its UI in step.
        const bar = [...document.querySelectorAll("button[aria-label=Pause]")]
          .filter((b) => b.getBoundingClientRect().top > window.innerHeight - 160);
        if (bar[0]) { bar[0].click(); return "bar"; }
      }
      document.querySelectorAll("video, audio").forEach((m) => { if (!m.paused) m.pause(); });
      return "media";
    },
  }).catch(() => {});
}
let lastAudible = null;
async function mediaAction(action) {
  const tabs = (await chrome.tabs.query({})).filter((t) => MEDIA.test(t.url || "") && t.id !== scratchId);
  const tab = tabs.find((t) => t.audible) || tabs.find((t) => t.id === lastAudible) || tabs[0];
  if (!tab || !["play", "pause", "toggle", "next", "previous"].includes(action)) return { ok: false };
  if (APPLEMUSIC.test(tab.url)) {
    const reply = await appleMusic({ action }, tab);
    return { ok: !!reply.ok, site: reply.ok ? "applemusic" : "", title: tab.title };
  }
  const [result] = await chrome.scripting.executeScript({
    target: { tabId: tab.id },
    args: [action],
    func: (act) => {
      const host = location.hostname;
      const press = (selectors) => {
        for (const s of selectors) {
          const el = document.querySelector(s);
          if (el && el.getBoundingClientRect().width > 0) { el.click(); return true; }
        }
        return false;
      };
      if (host === "www.beatport.com") {
        const label = { play: "Play", pause: "Pause", next: "Next track", previous: "Previous track" }[act];
        const bar = [...document.querySelectorAll("button[aria-label]")].filter((b) =>
          b.getBoundingClientRect().top > window.innerHeight - 160
          && (act === "toggle" ? /^(Play|Pause)$/.test(b.getAttribute("aria-label")) : b.getAttribute("aria-label") === label));
        if (bar[0]) { bar[0].click(); return "beatport"; }
        return "";
      }
      if (host === "music.youtube.com") {
        const ok = { next: () => press(["tp-yt-paper-icon-button.next-button", ".next-button"]),
                     previous: () => press(["tp-yt-paper-icon-button.previous-button", ".previous-button"]) }[act];
        if (ok) return ok() ? "ytmusic" : "";
      }
      if (act === "next" && press([".ytp-next-button"])) return "youtube";
      if (act === "previous") { history.back(); return "youtube"; }
      const media = [...document.querySelectorAll("video, audio")].find((m) => m.currentSrc) ;
      if (!media) return "";
      if (act === "play" || (act === "toggle" && media.paused)) media.play(); else media.pause();
      return "media";
    },
  });
  return { ok: !!(result && result.result), site: result && result.result, title: tab.title };
}

chrome.tabs.onUpdated.addListener(async (tabId, info, tab) => {
  if (info.audible === true && MEDIA.test(tab.url || "")) {
    lastAudible = tabId;
    // Tell Baseline where the music is coming from.
    const site = /beatport\.com/.test(tab.url) ? "beatport" : /music\.youtube\.com/.test(tab.url) ? "ytmusic"
      : APPLEMUSIC.test(tab.url) ? "applemusic" : "youtube";
    if (tabId !== scratchId && port) port.postMessage({ type: "source", site });
  }
  if (info.audible !== true || !MEDIA.test(tab.url || "") || tabId === scratchId || Date.now() < mixingUntil) return;
  const others = await chrome.tabs.query({ audible: true });
  for (const other of others) {
    if (other.id !== tabId && MEDIA.test(other.url || "")) pauseIn(other);
  }
});

async function handle(message) {
  if (!message || typeof message !== "object") return { ok: false };
  await kept;
  if (message.type === "version") return { ok: true, version: chrome.runtime.getManifest().version };
  if (message.type === "reload") {
    // Baseline asks after an update, so a new version takes without a trip to chrome://extensions.
    setTimeout(() => chrome.runtime.reload(), 300);
    return { ok: true, version: chrome.runtime.getManifest().version };
  }
  if (message.type === "open") {
    if (typeof message.url !== "string" || !(BEATPORT.test(message.url) || YTMUSIC.test(message.url))) return { ok: false };
    const tab = YTMUSIC.test(message.url) ? await ytmusicTab() : await beatportTab();
    if (!tab) return { inPlace: false };
    if (!YTMUSIC.test(message.url)) await keepWide(tab);
    const url = message.url.split("#")[0] + (message.play ? "#baseline-play" : "");
    await chrome.tabs.update(tab.id, { url });
    return { inPlace: true };
  }
  if (message.type === "check") {
    // Fetch pages without showing them: does each link exist, and what's it called?
    const urls = (Array.isArray(message.urls) ? message.urls : []).filter((u) => BEATPORT.test(u)).slice(0, 40);
    const results = [];
    for (const url of urls) {
      try {
        const response = await fetch(url, { credentials: "include", redirect: "follow" });
        const html = await response.text();
        const title = (html.match(/<title[^>]*>([^<]*)<\/title>/i) || [, ""])[1].trim();
        results.push({ url, status: response.status, finalUrl: response.url, title: title.slice(0, 120) });
      } catch (error) {
        results.push({ url, status: 0, error: String(error) });
      }
    }
    return { results };
  }
  if (message.type === "page") {
    // Read or press something on the open Beatport (or, with site
    // "ytmusic", YouTube Music) page (see bridge.js).
    if ((message.op || {}).type === "bp-export") return await beatportExport(message.op);
    if ((message.op || {}).type === "bp-tidy-tests") return await beatportTidyTests();
    const tab = message.site === "ytmusic" ? await ytmusicTab() : await beatportTab();
    if (!tab) return { ok: false, error: "no Beatport tab" };
    return await askPage(tab, message.op || {});
  }
  if (message.type === "fetch") {
    // A Beatport page's HTML (search results, say), fetched without showing it.
    if (typeof message.url !== "string" || !BEATPORT.test(message.url)) return { ok: false };
    const response = await fetch(message.url, { credentials: "include" });
    const text = await response.text();
    return { ok: response.ok, status: response.status, text: text.slice(0, 3000000) };
  }
  if (message.type === "scratch") {
    // Do something on a Beatport page in a background tab, leaving the
    // player alone: open (or reuse) the tab at url, then run op there.
    const tab = await scratchTab(message.url);
    if (!tab) return { ok: false, error: "couldn't open a background tab" };
    return message.op ? await askPage(tab, message.op) : { ok: true };
  }
  if (message.type === "deck") {
    // A deck (a or b) loads a Beatport song and/or runs op on its page.
    const which = message.deck === "b" ? "b" : "a";
    if (message.url !== undefined && (typeof message.url !== "string" || !BEATPORT.test(message.url))) return { ok: false };
    const tab = await deckTab(which, message.url);
    if (!tab) return { ok: false, error: "no deck " + which };
    return message.op ? { ...(await askPage(tab, message.op)), tab: tab.id } : { ok: true, tab: tab.id };
  }
  if (message.type === "deck-close") {
    if (deckBId !== null) {
      const tab = await chrome.tabs.get(deckBId).catch(() => null);
      if (tab) await chrome.windows.remove(tab.windowId).catch(() => {});
    }
    deckBId = null;
    keep();
    return { ok: true };
  }
  if (message.type === "mixing") {
    mixingUntil = Date.now() + Math.max(0, Math.min(600, Number(message.seconds) || 0)) * 1000;
    return { ok: true };
  }
  if (message.type === "scratch-close") {
    if (scratchId !== null) await chrome.tabs.remove(scratchId).catch(() => {});
    scratchId = null;
    keep();
    return { ok: true };
  }
  if (message.type === "media") {
    // Play, pause or skip in whichever Beatport / YouTube / YouTube Music tab
    // is playing (or was last), for when the system's media controls miss it.
    return await mediaAction(String(message.action || ""));
  }
  if (message.type === "applemusic") {
    // Apple Music's own player: what's playing, or queue and play by id.
    return await appleMusic(message.op || {});
  }
  if (message.type === "accounts") return await accounts();
  if (message.type === "signin") {
    if (message.service !== "beatport") return { ok: false, error: "only Beatport signs in by itself" };
    return await beatportSignIn();
  }
  if (message.type === "deck-reset") return await deckReset();
  if (message.type === "tabs") {
    return { tabs: (await beatportTabs()).map((t) => ({ id: t.id, url: t.url, audible: !!t.audible, title: t.title })) };
  }
  return { ok: false };
}

chrome.runtime.onMessage.addListener((message) => {
  // Any Beatport page saying hello wakes this worker; make sure the bridge is up.
  if (!port) connect();
  if (message && message.type === "playlists" && port) port.postMessage(message);
});

// Wake with Chrome (after a reboot nothing else would), and after an update.
chrome.runtime.onStartup.addListener(() => { if (!port) connect(); });
chrome.runtime.onInstalled.addListener(() => {
  if (!port) connect();
  // Beatport tabs already open get the cover helper now, without a reload
  // (which would stop the music).
  chrome.tabs.query({ url: "https://www.beatport.com/*" }).then((tabs) => {
    for (const tab of tabs) {
      chrome.scripting.executeScript({ target: { tabId: tab.id }, files: ["cover.js"], world: "MAIN" }).catch(() => {});
    }
  });
});

connect();
