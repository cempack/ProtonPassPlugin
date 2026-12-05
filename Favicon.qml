import QtQuick
import qs.Commons
import qs.Commons as Commons
import "Model.js" as Model

// Site icon for an item, falling back through favicon sources and then to the
// item type glyph on a tinted tile. Loads only while `active` is true so closed
// panels never make network requests at shell startup.
Rectangle {
  id: root

  property var item: null
  property bool active: true
  property color foreground: Commons.Color.foreground
  property string fontFamily: Style.font.family
  property int size: Style.space(30)

  property var _sources: []
  property int _index: 0
  readonly property string _source: active && _index >= 0 && _index < _sources.length ? String(_sources[_index]) : ""

  implicitWidth: size
  implicitHeight: size
  radius: Style.cornerRadius
  color: Qt.rgba(foreground.r, foreground.g, foreground.b, 0.06)
  clip: true

  function reload() {
    var next = active && item ? Model.faviconUrls(item) : []
    if (next.length === _sources.length) {
      var same = true
      for (var i = 0; i < next.length; i++) {
        if (next[i] !== _sources[i]) {
          same = false
          break
        }
      }
      if (same) return
    }
    _index = 0
    _sources = next
  }

  onItemChanged: reload()
  onActiveChanged: reload()
  Component.onCompleted: reload()

  Image {
    id: image
    anchors.fill: parent
    anchors.margins: Math.round(root.size * 0.18)
    source: root._source
    sourceSize.width: 64
    sourceSize.height: 64
    fillMode: Image.PreserveAspectFit
    asynchronous: true
    cache: true
    smooth: true
    visible: root._source !== "" && status === Image.Ready
    onStatusChanged: {
      if (status === Image.Error) root._index = Model.nextFaviconIndex(root._sources.length, root._index, true)
    }
  }

  Text {
    anchors.centerIn: parent
    visible: !image.visible
    text: root.item ? Model.itemTypeGlyph(root.item) : "󰌆"
    textFormat: Text.PlainText
    color: root.foreground
    opacity: 0.78
    font.family: root.fontFamily
    font.pixelSize: Math.round(root.size * 0.48)
  }
}
