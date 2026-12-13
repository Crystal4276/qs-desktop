//@ pragma ShellId greeter
//@ pragma NativeTextRendering

// Point d'entrée de l'écran de connexion (greetd, ARCHITECTURE § 9) : lancé par dotfiles/greetd/sway.conf sous l'utilisateur
// `greeter`, depuis la copie système du dépôt (scripts/greeter-setup.sh). Mêmes config, services et modules que le bureau
// (shell.qml), seuls l'écran de connexion et les services qu'il lit sont créés.

import Quickshell
import qs.modules.greeter
import qs.services

ShellRoot {
    // SleepMode chargé dès l'ouverture pour que le bouton Veille (Session.suspend) utilise suspend-then-hibernate si actif.
    readonly property var background: [SleepMode]

    GreeterScreen {}
}
