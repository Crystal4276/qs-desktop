pragma Singleton

import QtQuick

// Inert Idle mock for bar tests: avoids spawning systemd-inhibit or gdbus against host logind.
QtObject {}
