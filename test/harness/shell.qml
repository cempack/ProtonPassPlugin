import QtQuick
import Quickshell
import Quickshell.Io
import qs.Commons

// UI harness: loads the plugin's entry points on a headless compositor so a
// script can drive them with `./run.sh js '<code>'` and look at the result
// with `./run.sh shot <name>`. `root.load("AutofillService.qml")` returns the
// object; `host` is an Item to parent a BarWidget to.
ShellRoot {
  id: root
  readonly property string plugin: "file://" + Quickshell.env("PP_PLUGIN_DIR") + "/"
  property var service: null
  property var overlay: null
  property var widget: null

  function load(name, parent, props) {
    var component = Qt.createComponent(plugin + name)
    if (component.status !== Component.Ready) {
      console.log("HARNESS_ERROR " + name + " " + component.errorString())
      return null
    }
    var object = component.createObject(parent || null, props || {})
    if (!object) console.log("HARNESS_ERROR create " + name + " " + component.errorString())
    return object
  }

  // First object under `object` that has a function called `name`.
  function findWith(object, name, seen) {
    seen = seen || []
    if (!object || seen.indexOf(object) >= 0) return null
    seen.push(object)
    if (typeof object[name] === "function") return object
    var lists = [object.children, object.data, object.resources]
    if (object.item) lists.push([object.item])
    if (object.contentItem) lists.push([object.contentItem])
    for (var l = 0; l < lists.length; l++) {
      var kids = lists[l] || []
      for (var i = 0; i < kids.length; i++) {
        var hit = findWith(kids[i], name, seen)
        if (hit) return hit
      }
    }
    return null
  }

  FloatingWindow {
    implicitWidth: 300
    implicitHeight: 60
    color: "transparent"
    Item { id: host; anchors.fill: parent }
  }

  IpcHandler {
    target: "harness"
    function run(code: string): string {
      try {
        var out = (new Function("root", "host", code))(root, host)
        return out === undefined ? "ok" : String(out)
      } catch (e) {
        return "THROW " + e
      }
    }
  }

  Component.onCompleted: console.log("HARNESS_READY")
}
