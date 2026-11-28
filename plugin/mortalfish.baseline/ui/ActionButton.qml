import QtQuick
import QtQuick.Layouts
import qs.Commons
import qs.Commons as Commons

// An outlined action in the theme: amber edge and text, filling faintly on hover
// (`solid`: filled from the start, for the one main action of a row).
Rectangle {
  id: action
  property string icon: ""
  property string text: ""
  property color tone: Commons.Color.accent
  property bool enabled: true
  property bool solid: false            // the main action of its row: filled, so it's found at a glance
  property real minWidth: 0             // room kept for its longest label, so its neighbours never shift
  property bool quiet: false            // no box, no capitals: a sign and a word, its edge shown only on hover
  property bool caps: true              // its word in spaced capitals (the panels' way); false: as written (the Deck's)
  signal clicked()
  implicitWidth: Math.max(minWidth, row.implicitWidth + Style.space(16))
  implicitHeight: row.implicitHeight + Style.space(9)
  radius: Style.cornerRadius > 0 ? Style.space(3) : 0
  color: solid ? Qt.rgba(tone.r, tone.g, tone.b, hover.hovered && enabled ? 0.34 : 0.22)
       : hover.hovered && enabled ? Qt.rgba(tone.r, tone.g, tone.b, 0.14) : "transparent"
  border.width: 1
  border.color: quiet ? Qt.rgba(tone.r, tone.g, tone.b, hover.hovered && enabled ? 0.35 : 0) : Qt.rgba(tone.r, tone.g, tone.b, enabled ? 0.7 : 0.25)
  Behavior on border.color { ColorAnimation { duration: Style.duration(140) } }
  opacity: enabled ? 1 : 0.5
  Behavior on color { ColorAnimation { duration: Style.duration(140) } }

  RowLayout {
    id: row
    anchors.centerIn: parent
    spacing: Style.space(6)
    Label { visible: action.icon !== ""; text: action.icon; color: action.tone; font.family: "Iosevka Nerd Font Propo" }
    Label {
      visible: action.text !== ""
      readonly property bool plain: action.quiet || !action.caps
      text: plain ? action.text : action.text.toUpperCase()
      color: action.tone
      font.pixelSize: plain ? Style.font.caption + 1 : Style.font.caption
      font.letterSpacing: plain ? 0 : Style.space(1)
      font.bold: action.solid
    }
  }
  HoverHandler { id: hover; cursorShape: action.enabled ? Qt.PointingHandCursor : Qt.ArrowCursor }
  TapHandler { enabled: action.enabled; onTapped: action.clicked() }
}
