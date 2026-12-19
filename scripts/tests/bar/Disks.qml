pragma Singleton

import QtQuick

// Configurable Disks mock for bar tests: isolates host UDisks2 removable drives.
QtObject {
    property bool loaded: false
    property var drives: []
    property var volumes: []
    property var pending: []
    property var busy: []

    function driveBusy(drive: var): bool { return false; }
    function browse(volume: var): void {}
    function choose(volume: var): void {}
    function mount(volume: var): void {}
    function unmount(volume: var): void {}
    function unlock(target: var, passphrase: string, cb: var): void {}
    function lock(volume: var): void {}
    function eject(drive: var): void {}
    function dismissPrompt(target: var): void {}
    function dismissPrompts(): void {}
}
