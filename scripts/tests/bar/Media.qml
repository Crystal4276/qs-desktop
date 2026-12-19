pragma Singleton

import QtQuick

// Configurable Media service mock for bar geometry sizing tests.
QtObject {
    property var player: ({
        trackArtist: "Run The Jewels",
        trackTitle: "ooh la la (feat. extremely long title for sizing)",
        isPlaying: false,
        canTogglePlaying: true,
        canGoPrevious: true,
        canGoNext: true
    })
    readonly property var players: player ? [player] : []
    readonly property var playing: player && !paused ? [player] : []
    property int extraIcons: 0
    property string selected: ""
    readonly property string preferred: ""
    property string recent: ""
    readonly property string playingName: player && !paused ? (player?.dbusName ?? "") : ""
    property string playerName: "spotify"
    property bool paused: true
    readonly property bool canTogglePlaying: player?.canTogglePlaying ?? false
    readonly property bool canGoPrevious: player?.canGoPrevious ?? false
    readonly property bool canGoNext: player?.canGoNext ?? false
    readonly property real length: player?.lengthSupported ? (player?.length ?? 0) : 0

    function togglePlaying(): void {}
    function previous(): void {}
    function next(): void {}
    function shift(up: bool): void {}
    function refreshPosition(): void {}
    function seek(fraction: real): void {}
    function step(seconds: real): void {}
}
