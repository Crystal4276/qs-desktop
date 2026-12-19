pragma Singleton

import QtQuick

// Minimal Media service mock shared by notification and reminder UI benches.
QtObject {
    property var player: null
    readonly property var players: player ? [player] : []
    readonly property var playing: player?.isPlaying ? [player] : []
    property string selected: ""
    readonly property string preferred: ""
    property string recent: ""
    readonly property string playingName: player?.isPlaying ? (player?.dbusName ?? "") : ""
    readonly property string playerName: (player?.dbusName ?? "").replace("org.mpris.MediaPlayer2.", "").split(".")[0]
    readonly property bool paused: player != null && (player?.paused ?? !(player?.isPlaying ?? false))
    readonly property bool canTogglePlaying: player?.canTogglePlaying ?? false
    readonly property bool canGoPrevious: player?.canGoPrevious ?? false
    readonly property bool canGoNext: player?.canGoNext ?? false
    readonly property real length: player?.lengthSupported ? (player?.length ?? 0) : 0

    function togglePlaying(): void {}
    function previous(): void {}
    function next(): void {}
    function seek(fraction: real): void {}
    function step(seconds: real): void {}
    function refreshPosition(): void {}
    function shift(up: bool): void {}
}
