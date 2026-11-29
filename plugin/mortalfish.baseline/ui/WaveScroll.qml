import QtQuick
import qs.Commons
import qs.Commons as Commons

// The deck's lane between mixes (DeckWave draws it through one, and says what
// it shows): the song playing as the top half, scrolling past a needle that
// stays put, and the next song as the bottom half, coming in from the right
// to where the two will mix.
//
// Scrolling a drawing by redrawing it costs half a processor, so each song's
// ribbon is painted once, the whole of it, into a long strip, and the strip
// is slid along (which costs next to nothing): once dimly for the whole lane,
// and once at full strength, clipped to what's been played.
Item {
  id: lane
  property var env: []                  // the song playing: its loudness, 0-1, evenly over it
  property real len: 1
  property real time: 0
  property bool playing: false
  property real litFrom: 0              // brought in part way through: lit from there
  property var nextEnv: []              // the next song
  property real nextLen: 1
  property real nextStart: -1           // where its own start falls on this song's clock (< 0: nothing waiting)
  property real nextRate: 1
  property real bandFrom: -1            // the mix planned, on this song's clock, and its takeover
  property real bandSeconds: 0
  property real bandSwap: 0
  property string hint: ""              // nothing to draw yet: why, said quietly in its place
  property string nextName: ""          // the next song, for the note in the empty half below
  property real wide: 60                // seconds across
  property real needleAt: 0.35
  property color outColor: Commons.Color.accent
  property color inColor: Commons.Color.foreground
  property color ink: Commons.Color.popups.text
  clip: true

  // Lengths as given can be nonsense (a player that hasn't loaded its song says
  // trillions of seconds): never sized from, only from these.
  readonly property real safeLen: len > 0 && len < 86400 ? len : 210
  readonly property real safeNextLen: nextLen > 0 && nextLen < 86400 ? nextLen : 210
  readonly property real mid: Math.round((height - 7) / 2)
  readonly property real pps: width / Math.max(1, wide)          // pixels a second
  readonly property real squeeze: 3                              // the strips are painted this much narrower, and stretched
  // The song's clock runs on between the reports of where it is (one a second).
  property real base: 0
  property real baseAt: 0
  property real now: 0
  function clockNow() { return playing ? base + Math.min(3, (Date.now() - baseAt) / 1000) : base }
  function mark() {
    // A report close to where the clock already is carries it on from there
    // (leaning a little towards the report), so it never stops and jumps; one
    // well off it (a seek, a new song) puts it right at once.
    const at = Date.now(), run = base + (at - baseAt) / 1000
    if (playing && baseAt > 0 && Math.abs(time - run) < 1.2) { base = run + (time - run) * 0.08; baseAt = at; return }
    base = time; baseAt = at; now = clockNow()
  }
  onTimeChanged: mark()
  onPlayingChanged: { base = playing ? time : clockNow(); baseAt = Date.now(); now = base }
  Component.onCompleted: mark()
  FrameAnimation { running: lane.visible && lane.playing; onTriggered: lane.now = lane.clockNow() }
  onVisibleChanged: if (visible) { mark(); now = clockNow() }
  function xOf(t) { return (t - now) * pps + width * needleAt }

  // One song's half, the whole of it, painted once: bass against the line,
  // melody outside it, at full (lit) strength.
  component Strip: Canvas {
    id: strip
    property var env: []
    property real len: 1
    property real dir: -1               // -1: up from the line; 1: down
    property color tone: "white"
    property real px: 1                 // pixels a second, as painted
    // Never wider than a few screens, whatever the song's length: a drawing this
    // is painted into costs memory by its size.
    width: Math.max(1, Math.min(4096, Math.ceil(len * px)))
    height: lane.height
    // Out of the lane's sight (it clips), not hidden: a hidden Canvas never paints.
    y: lane.height + 8
    renderStrategy: Canvas.Cooperative
    onEnvChanged: requestPaint()
    onLenChanged: requestPaint()
    onToneChanged: requestPaint()
    onWidthChanged: requestPaint()
    onHeightChanged: requestPaint()
    onPainted: shown.scheduleUpdate()
    property var shown: null
    onPaint: {
      const g = getContext("2d")
      g.reset()
      const e = env, W = width, mid = lane.mid, reach = mid - 1
      if (!e || e.length < 2 || W < 2) return
      let peak = 0.2
      for (let i = 0; i < e.length; i += 1) if (e[i] > peak) peak = e[i]
      const inner = [], outer = []
      for (let x = 0; x <= W; x += 1) {
        const f = x / W * (e.length - 1), i = Math.floor(f), k = f - i
        const w = (1 - Math.cos(k * Math.PI)) / 2
        const amp = Math.min(1, (e[i] + (e[Math.min(i + 1, e.length - 1)] - e[i]) * w) / peak)
        inner.push(mid + dir * amp * 0.5 * reach)
        outer.push(mid + dir * amp * reach)
      }
      const band = (edge, base, alpha) => {
        g.beginPath()
        g.moveTo(0, edge[0])
        for (let x = 1; x <= W; x += 1) g.lineTo(x, edge[x])
        for (let x = W; x >= 0; x -= 1) g.lineTo(x, base ? base[x] : mid)
        g.closePath()
        g.fillStyle = Qt.rgba(tone.r, tone.g, tone.b, alpha); g.fill()
      }
      band(outer, inner, 0.5)
      band(inner, null, 0.95)
    }
  }

  Strip { id: topStrip; env: lane.env; len: lane.safeLen; dir: -1; tone: lane.outColor; px: lane.pps / lane.squeeze; shown: topFaint }
  Strip { id: underStrip; env: lane.nextEnv; len: lane.safeNextLen; dir: 1; tone: lane.inColor; px: lane.pps / lane.squeeze / Math.max(0.5, lane.nextRate); shown: underFaint }

  // The top song: all of it faint, and what's played at full strength over it.
  ShaderEffectSource {
    id: topFaint
    sourceItem: topStrip; live: false
    x: lane.xOf(0); width: lane.safeLen * lane.pps; height: lane.height
    opacity: 0.32
    onScheduledUpdateCompleted: topLit.scheduleUpdate()
  }
  Item {
    x: Math.max(0, lane.xOf(lane.litFrom)); width: Math.max(0, lane.width * lane.needleAt - x); height: lane.height
    clip: true
    ShaderEffectSource {
      id: topLit
      sourceItem: topStrip; live: false
      x: lane.xOf(0) - parent.x; width: lane.safeLen * lane.pps; height: lane.height
    }
  }
  // The next song, waiting: faint, from where it will come in.
  ShaderEffectSource {
    id: underFaint
    visible: lane.nextStart >= 0 && (lane.nextEnv || []).length > 1
    sourceItem: underStrip; live: false
    x: lane.xOf(lane.nextStart); width: lane.safeNextLen / Math.max(0.5, lane.nextRate) * lane.pps; height: lane.height
    opacity: 0.26
  }

  // The line between them; the mix along it, with its takeover.
  Rectangle { y: lane.mid - 0.5; width: parent.width; height: 1; color: lane.ink; opacity: 0.14 }
  Rectangle {
    visible: lane.bandFrom >= 0 && lane.bandSeconds > 0
    x: lane.xOf(lane.bandFrom); y: lane.mid - 1.5
    width: Math.max(2, lane.bandSeconds * lane.pps); height: 3
    opacity: 0.6
    gradient: Gradient {
      orientation: Gradient.Horizontal
      GradientStop { position: 0; color: lane.outColor }
      GradientStop { position: 1; color: lane.inColor }
    }
  }
  Rectangle {
    visible: lane.bandFrom >= 0 && lane.bandSwap > 0
    x: lane.xOf(lane.bandFrom + lane.bandSwap) - 1; y: lane.mid - 5
    width: 2; height: 10; color: lane.ink; opacity: 0.85
  }

  // Along the bottom, the whole song as a hairline: how far through, and where its mix falls.
  Rectangle { y: lane.height - 3; width: parent.width; height: 2; color: lane.ink; opacity: 0.1 }
  Rectangle { y: lane.height - 3; width: parent.width * Math.max(0, Math.min(1, lane.now / lane.safeLen)); height: 2; color: lane.outColor; opacity: 0.85 }
  Rectangle {
    visible: lane.bandFrom >= 0 && lane.bandSeconds > 0
    x: parent.width * Math.max(0, Math.min(1, lane.bandFrom / lane.safeLen)); y: lane.height - 3
    width: Math.max(2, parent.width * lane.bandSeconds / lane.safeLen); height: 2
    color: lane.inColor; opacity: 0.8
  }
  Rectangle { x: parent.width * Math.max(0, Math.min(1, lane.now / lane.safeLen)) - 1; y: lane.height - 5; width: 2; height: 6; color: lane.ink; opacity: 0.9 }

  // The lower half is the next song's, and empty until it nears: it says what's
  // coming and how long until it comes in, at the right, where it will appear.
  Text {
    readonly property real away: lane.nextStart - lane.now
    visible: lane.nextStart >= 0 && lane.nextName !== "" && lane.xOf(lane.nextStart) > lane.width - 8 && away > 0
    textFormat: Text.PlainText
    anchors.right: parent.right; anchors.rightMargin: 2
    y: lane.mid + 5
    width: Math.min(implicitWidth, lane.width * 0.6)
    elide: Text.ElideLeft
    text: lane.nextName + "  ·  " + Math.floor(away / 60) + ":" + String(Math.floor(away % 60)).padStart(2, "0")
    color: lane.inColor; opacity: 0.6
    font.family: Style.font.family
    font.pixelSize: Style.font.caption
  }
  // Now (not over nothing: with no ribbon and nothing moving, the words stand in).
  Rectangle { visible: lane.hint === "" || lane.playing; x: lane.width * lane.needleAt - 3; width: 6; height: lane.mid; color: lane.ink; opacity: 0.08 }
  Rectangle { visible: lane.hint === "" || lane.playing; x: lane.width * lane.needleAt - 0.75; width: 1.5; height: lane.mid; color: lane.ink; opacity: 0.9 }
  Text {
    visible: lane.hint !== ""
    textFormat: Text.PlainText
    anchors.horizontalCenter: parent.horizontalCenter
    y: Math.max(0, lane.mid - height - 8)
    text: lane.hint
    color: lane.ink; opacity: 0.38
    font.family: Style.font.family
    font.pixelSize: Style.font.caption
  }
}
