import QtQuick
import qs.Commons
import qs.Commons as Commons

// One lane, two songs, mirrored about its middle line, always moving. The
// song playing is the top half: a smooth ribbon of its loudness growing up
// from the line, about a minute of it at a time, scrolling past a needle
// that stays put (what's played lit, what's coming faint). The next song is
// the bottom half, hanging down from the line, lined up so the two meet
// where the mix will happen: it comes in from the right as that nears. Each
// half is two bands: the bass, solid, against the line, and the melody,
// lighter, outside it.
//
// For the mix the view tightens, so you watch it happen: each band scaled by
// what the mix lets through (the old song's bass draining as the new one's
// fills), the beats each was heard to have ticking either side of the line
// (one line when they're in time). When it's done the old song fades away,
// the new one turns up over the line to become the top half, taking its
// colour, the view widens again and scrolls on. A hairline along the bottom
// is the whole song: how far through, and where the mix falls.
//
// It runs off the song's clock between mixes, and through one off the wall
// clock and the mix's own plan (deck.mixNow).
Canvas {
  id: view
  // The song playing.
  property var env: []                  // its loudness, 0-1, evenly over it
  property real len: 1                  // seconds
  property real time: 0                 // where it is
  property real litFrom: 0              // brought in part way through: lit from there
  // The next song, waiting: where on this song's clock the mix runs, and its takeover.
  property var nextEnv: []
  property real nextLen: 1
  property real planStart: -1
  property real planSeconds: 0
  property real planSwap: 0
  // A mix under way (or just over): deck.mixNow and its two songs.
  property var mix: null
  property var mixEnvA: []
  property real mixLenA: 1
  property var mixEnvB: []
  property real mixLenB: 1
  property bool playing: false          // moving: the lane scrolls
  property real zoom: 0                 // 0: the usual stretch of song; 1: close up, for a mix
  property real wide: 60                // seconds across, usually
  property real span: 24                // seconds across, close up
  property real needleAt: 0.35          // where now sits across the lane (more of what's coming than what's gone)
  // The song's clock runs on between the reports of where it is (one a second),
  // so the lane scrolls smoothly; a report that's well off it puts it right.
  property real base: 0
  property real baseAt: 0
  function clockNow() { return playing ? base + Math.min(3, (Date.now() - baseAt) / 1000) : base }
  function mark() {
    // A report close to where the clock already is carries it on from there
    // (leaning a little towards the report), so it never stops and jumps; one
    // well off it (a seek, a new song) puts it right at once.
    const at = Date.now(), run = base + (at - baseAt) / 1000
    if (playing && baseAt > 0 && Math.abs(time - run) < 1.2) { base = run + (time - run) * 0.08; baseAt = at; return }
    base = time; baseAt = at
  }
  onPlayingChanged: { base = playing ? time : clockNow(); baseAt = Date.now(); requestPaint() }
  Component.onCompleted: mark()
  onVisibleChanged: if (visible) requestPaint()
  property color outColor: Commons.Color.accent
  property color inColor: Commons.Color.foreground
  property color ink: Commons.Color.popups.text

  readonly property bool mixing: !!mix && (mix.startMs || 0) > 0 && (mix.endMs || 0) > mix.startMs
  renderStrategy: Canvas.Cooperative
  FrameAnimation { running: view.visible && view.mixing; onTriggered: view.requestPaint() }
  onEnvChanged: requestPaint()
  onLenChanged: requestPaint()
  onTimeChanged: { mark(); if (!mixing) requestPaint() }
  onLitFromChanged: requestPaint()
  onNextEnvChanged: requestPaint()
  onPlanStartChanged: requestPaint()
  onPlanSecondsChanged: requestPaint()
  onMixChanged: requestPaint()
  onZoomChanged: requestPaint()
  onWidthChanged: requestPaint()
  onHeightChanged: requestPaint()
  onOutColorChanged: requestPaint()
  onInColorChanged: requestPaint()

  onPaint: {
    const g = getContext("2d")
    g.reset()
    const W = width, H = height
    if (W < 8 || H < 8) return
    const lerp = (a, b, t) => a + (b - a) * t
    const clamp01 = x => Math.max(0, Math.min(1, x))
    const rgba = (c, a) => Qt.rgba(c.r, c.g, c.b, a)
    const mid = Math.round((H - 7) / 2), reach = mid - 1
    const z = view.zoom
    // A song's loudness at t seconds into it, eased between the points kept.
    const loud = (e, l, t) => {
      if (!e || e.length < 2 || t < 0 || t > l) return 0
      const f = t / l * (e.length - 1), i = Math.floor(f), k = f - i
      const w = (1 - Math.cos(k * Math.PI)) / 2
      return e[i] + (e[Math.min(i + 1, e.length - 1)] - e[i]) * w
    }

    // ---- What's in the lane. Everything is laid out on the top song's own
    // clock (`w`, its seconds): the top song, and under it the next one, lined
    // up so the two meet where the mix happens. The lane is the top song's
    // length: the next one runs off its right edge.
    const m = view.mixing ? view.mix : null
    let seconds = 0, from = -1, enter = 0, entry = 0, rate = 1, u = 0, gone = 0, turn = 0, afterA = false
    let top, under = null, now, total
    if (m) {
      seconds = m.seconds || (m.endMs - m.startMs) / 1000
      rate = m.rate || 1; entry = m.entry || 0; enter = m.enter || 0; from = m.fromAt || 0
      u = (Date.now() - m.startMs) / 1000
      // Done: the old song fades from the top half, then the new one turns up into it.
      gone = clamp01((u - seconds) / 0.8)
      const t = clamp01((u - seconds - 0.5) / 1.3)
      turn = t * t * (3 - 2 * t)
      afterA = gone >= 1
    }
    const dirB = lerp(1, -1, turn)
    const colorB = Qt.rgba(lerp(view.inColor.r, view.outColor.r, turn), lerp(view.inColor.g, view.outColor.g, turn),
                           lerp(view.inColor.b, view.outColor.b, turn), 1)
    // How much of each song the mix lets through (declared below), by its own time.
    let level
    const waiting = () => view.planStart >= 0 && view.nextEnv && view.nextEnv.length > 1
      ? { env: view.nextEnv, len: Math.max(1, view.nextLen), tOf: w => w - view.planStart, start: view.planStart,
          levelOf: (lane, t) => 1, dir: 1, color: view.inColor, litAt: 0, litTo: 0, strength: 0.8 } : null
    if (m && !afterA) {
      // The mix: the old song on top, the new one under it on the same clock.
      const lenA = Math.max(1, view.mixLenA), lenB = Math.max(1, view.mixLenB)
      const startB = from + enter - entry / rate            // where the new song's own start falls on this clock
      now = from + u
      top = { env: view.mixEnvA, len: lenA, tOf: w => w, levelOf: (lane, t) => level("a", lane, t - from),
              dir: -1, color: view.outColor, litAt: -1e9, litTo: now, strength: 1 - gone }
      under = { env: view.mixEnvB, len: lenB, tOf: w => entry + (w - from - enter) * rate, start: startB,
                levelOf: (lane, t) => t < entry ? 1 : level("b", lane, (t - entry) / rate + enter),
                dir: dirB, color: colorB, litAt: from + enter, litTo: now, strength: 1 }
      total = lenA
    } else if (m) {
      // Over: the lane is the new song's now (its own clock), turning up into
      // the top half, with the song after it coming in underneath.
      const lenB = Math.max(1, view.mixLenB)
      now = entry + (u - enter) * rate
      top = { env: view.mixEnvB, len: lenB, tOf: w => w, levelOf: (lane, t) => 1,
              dir: dirB, color: colorB, litAt: entry, litTo: now, strength: 1 }
      under = waiting()
      if (under) under.strength = 0.8 * turn * turn
      total = lenB
    } else {
      const len = Math.max(1, view.len)
      now = view.clockNow()
      top = { env: view.env, len: len, tOf: w => w, levelOf: (lane, t) => 1,
              dir: -1, color: view.outColor, litAt: view.litFrom, litTo: now, strength: 1 }
      under = waiting()
      from = view.planStart; seconds = view.planSeconds
      total = len
    }
    // The window: a stretch of the song around now, always moving; tighter for a mix.
    const scale = afterA ? rate : 1
    const across = Math.exp(lerp(Math.log(view.wide), Math.log(view.span), z)) * scale
    const w0 = now - across * view.needleAt
    const xOf = w => (w - w0) / across * W

    // How much of each song the mix lets through, v seconds into it.
    const curves = m ? m.curves : null
    level = (deck, lane, v) => {
      if (!m) return 1
      if (v < 0) return deck === "a" ? 1 : 0
      if (v > seconds) return deck === "a" ? 0 : 1
      const arr = curves && curves[deck] ? curves[deck][lane] : null
      if (!arr || arr.length < 2) return deck === "a" ? 1 - v / seconds : v / seconds
      const f = v / seconds * (arr.length - 1), i = Math.floor(f), k = f - i
      return arr[i] + (arr[Math.min(i + 1, arr.length - 1)] - arr[i]) * k
    }
    // ---- One song as a half: `dir` -1 up from the line, +1 down (between,
    // as it turns over). Bass against the line, melody outside it; lit
    // between litAt and litTo (the lane's clock), faint elsewhere.
    const halfOf = (h) => {
      if (!h || !h.env || h.env.length < 2 || h.strength <= 0.005 || Math.abs(h.dir) < 0.01) return
      // Each song fills its half at its loudest, whatever it was mastered to.
      let peak = 0.2
      for (let i = 0; i < h.env.length; i += 1) if (h.env[i] > peak) peak = h.env[i]
      const gain = 1 / peak
      const inner = [], outer = [], line = []
      for (let x = 0; x <= W + 2; x += 2) {
        const t = h.tOf(w0 + x / W * across)
        const amp = t >= 0 && t <= h.len ? Math.min(1, loud(h.env, h.len, t) * gain) : 0
        const bass = amp * h.levelOf("bass", t) * 0.5, melody = amp * h.levelOf("top", t) * 0.5
        inner.push([x, mid + h.dir * bass * reach])
        outer.push([x, mid + h.dir * (bass + melody) * reach])
        line.push([x, mid])
      }
      const band = (edge, base) => {
        g.beginPath()
        g.moveTo(edge[0][0], edge[0][1])
        for (let i = 1; i < edge.length; i += 1) g.lineTo(edge[i][0], edge[i][1])
        for (let i = base.length - 1; i >= 0; i -= 1) g.lineTo(base[i][0], base[i][1])
        g.closePath()
      }
      const a0 = Math.max(0, Math.min(W, xOf(h.litAt))), a1 = Math.max(a0, Math.min(W, xOf(h.litTo)))
      for (const [x0, x1, lit] of [[0, a0, false], [a0, a1, true], [a1, W, false]]) {
        if (x1 - x0 < 0.5) continue
        g.save()
        g.beginPath(); g.rect(x0, 0, x1 - x0, H); g.clip()
        band(outer, inner); g.fillStyle = rgba(h.color, (lit ? 0.5 : 0.16) * h.strength); g.fill()
        band(inner, line); g.fillStyle = rgba(h.color, (lit ? 0.95 : 0.3) * h.strength); g.fill()
        g.restore()
      }
    }
    halfOf(top)
    halfOf(under)

    // The line between them.
    g.fillStyle = rgba(view.ink, 0.14)
    g.fillRect(0, mid - 0.5, W, 1)

    // Where the mix runs, along the line, from the old song's colour to the
    // new one's, with a tick at the takeover.
    if (seconds > 0 && from >= 0 && !afterA) {
      const fade = 1 - gone, strength = (m ? 0.85 : 0.6) * fade
      const x0 = xOf(from), x1 = xOf(from + seconds)
      const band = g.createLinearGradient(x0, 0, Math.max(x0 + 1, x1), 0)
      band.addColorStop(0, rgba(view.outColor, strength))
      band.addColorStop(1, rgba(view.inColor, strength))
      g.fillStyle = band
      g.fillRect(x0, mid - 1.5, Math.max(2, x1 - x0), 3)
      const swap = m ? (m.takeover ? (m.takeover * 1000 - m.startMs) / 1000 : (m.swap || 0)) : view.planSwap
      if (swap > 0) {
        g.fillStyle = rgba(view.ink, 0.85 * fade)
        g.fillRect(xOf(from + swap) - 1, mid - 5, 2, 10)
      }
    }

    // The beats each song was heard to have, close up: ticks out from the
    // line on its own side (bars longer). In time, they're one line through it.
    const grids = m ? (m.grids || {}) : {}
    const near = clamp01((z - 0.4) / 0.4)
    const ticks = (grid, toLane, fromLane, dir, color, alpha, on) => {
      if (!grid || !(grid[1] > 0) || near * alpha <= 0.01 || Math.abs(dir) < 0.2) return
      const first = grid[0], period = grid[1]
      const t0 = fromLane(w0), t1 = fromLane(w0 + across)
      for (let k = Math.ceil((Math.min(t0, t1) - first) / period); first + k * period <= Math.max(t0, t1); k += 1) {
        const t = first + k * period
        if (t < 0 || !on(t)) continue
        const bar = ((k % 4) + 4) % 4 === 0
        const long = (bar ? reach * 0.9 : reach * 0.4) * Math.abs(dir)
        g.fillStyle = rgba(bar ? view.ink : color, (bar ? 0.5 : 0.3) * near * alpha)
        g.fillRect(xOf(toLane(t)) - 0.5, dir < 0 ? mid - long : mid, 1, long)
      }
    }
    if (m && !afterA) {
      ticks(grids.a, t => t, w => w, -1, view.outColor, 1 - gone, t => t - from <= seconds)
      ticks(grids.b, t => from + enter + (t - entry) / rate, w => entry + (w - from - enter) * rate, dirB, colorB, 1, t => t >= entry)
    } else if (m) {
      ticks(grids.b, t => t, w => w, dirB, colorB, 1, t => true)
    }

    // Along the bottom, the whole of the top song as a hairline: how far through
    // it is, and where its mix falls (the lane itself only ever shows a stretch).
    {
      const y = H - 3, share = clamp01(now / Math.max(1, total))
      g.fillStyle = rgba(view.ink, 0.1)
      g.fillRect(0, y, W, 2)
      g.fillStyle = rgba(top.color, 0.85)
      g.fillRect(0, y, W * share, 2)
      if (seconds > 0 && from >= 0 && !afterA) {
        const a = clamp01(from / total) * W, b = clamp01((from + seconds) / total) * W
        g.fillStyle = rgba(view.inColor, 0.8)
        g.fillRect(a, y, Math.max(2, b - a), 2)
      }
      g.fillStyle = rgba(view.ink, 0.9)
      g.fillRect(W * share - 1, y - 2, 2, 6)
    }

    // Now: one needle, through the top song, and through the one under it once it plays.
    const x = xOf(now)
    const playingUnder = m && !afterA && u >= enter
    const y0 = 0, y1 = playingUnder ? mid * 2 : mid
    g.fillStyle = rgba(view.ink, 0.08)
    g.fillRect(x - 3, y0, 6, y1 - y0)
    g.fillStyle = rgba(view.ink, 0.9)
    g.fillRect(x - 0.75, y0, 1.5, y1 - y0)
  }
}
