pragma Singleton

import QtQuick
import Quickshell
import Quickshell.Services.UPower

// Batterie du laptop (module Waybar `battery`, défini dans Waybar mais placé dans aucune barre).
// Présente seulement si UPower voit une batterie d'ordinateur portable (une alimentation USB-C ou une souris ne comptent pas).
Singleton {
    id: root

    readonly property bool available: UPower.devices.values.some(d => d.isLaptopBattery)
    readonly property UPowerDevice device: UPower.displayDevice
    readonly property bool ready: available && (device?.ready ?? false)   // pourcentage chargé (0 avant)
    readonly property int percent: Math.round((device?.percentage ?? 0) * 100)   // percentage : fraction 0–1
    readonly property bool charging: device?.state === UPowerDeviceState.Charging   // charge en cours, pas seulement le secteur
    readonly property bool plugged: available && !UPower.onBattery   // sur secteur, même sans charge : prise dans l'icône
    // En décharge, sur batterie ou sur un chargeur trop faible (UPower : OnBattery = décharge sans secteur). Seul cas d'alerte et de rouge.
    readonly property bool discharging: device?.state === UPowerDeviceState.Discharging
    // Seuils de la config Waybar : warning 30 %, critical 15 %.
    readonly property int warningLevel: 30
    readonly property int criticalLevel: 15
    // Alerte réarmée quand la batterie remonte au-dessus de warningLevel + 10, soit 40 % (ton choix du 2026-10-27 pour les appareils
    // Bluetooth, sans état de charge : absorbe les paliers de 10 % des casques ; pour le laptop : recharge non vue, en veille).
    readonly property int rearmMargin: 10
    readonly property bool warning: discharging && percent <= warningLevel

    // Alerte (ajout du 2026-10-16) : une notification par seuil franchi pendant la décharge, réarmée par une vraie charge ou un niveau
    // remonté (pas par un état passager d'UPower, qui oscille sur un chargeur trop faible).
    property int alerted: 101   // plus bas seuil déjà signalé pendant cette décharge
    onReadyChanged: check()
    onPercentChanged: check()
    onChargingChanged: check()
    onDischargingChanged: check()

    function check(): void {
        if (!ready)
            return;
        if (charging || percent > warningLevel + rearmMargin)
            alerted = 101;
        // `charging` d'abord : dans onChargingChanged, `discharging` peut encore valoir l'état précédent.
        if (charging || !discharging)
            return;
        const level = levelOf(percent);
        if (level >= alerted || level === 101)
            return;
        alerted = level;
        notifyLow("", percent, level);
    }

    // Seuil atteint par `percent` : `criticalLevel`, `warningLevel`, ou 101 (aucun). Aussi pour les appareils Bluetooth (Bluez.qml).
    function levelOf(percent: int): int {
        return percent <= criticalLevel ? criticalLevel : percent <= warningLevel ? warningLevel : 101;
    }

    // Alerte de batterie faible : celle du laptop (`device` vide) ou d'un appareil Bluetooth (son nom).
    function notifyLow(device: string, percent: int, level: int): void {
        const critical = level === criticalLevel;
        const state = critical ? "critically low" : "low";
        Quickshell.execDetached(["notify-send", `--app-name=${device === "" ? "Battery" : "Bluetooth"}`, `--urgency=${critical ? "critical" : "normal"}`,
            `--icon=${critical ? "battery-caution" : "battery-low"}`, "--", device === "" ? `Battery ${state}` : `${device}: battery ${state}`,
            `${percent} % remaining`]);
    }
}
