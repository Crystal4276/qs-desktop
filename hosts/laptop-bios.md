# Réglages BIOS du laptop actuel

Ces réglages résident uniquement dans le BIOS du laptop actuel. Ils sont conservés indépendamment de l'installation du bureau
et ne sont appliqués par aucun script à d'autres machines.

## Rétroéclairage du clavier

Réglages appliqués le 2026-11-09, rétablis et relus le 2026-11-13 après l'incident de démarrage :

| Option du BIOS | Valeur |
|---|---|
| Keyboard Backlight Timeout on AC | Never |
| Keyboard Backlight Timeout on Battery | 30s |

Extinction après 30 secondes sans activité sur batterie ; toujours allumé sur secteur, **sauf écrans en veille** : le bureau
l'éteint alors et remet son niveau à la reprise (`services/Idle.qml`, 2026-11-12).
Le délai de **30s sur batterie est volontaire** ; une frappe rallume le clavier.

Après le redémarrage du 2026-11-13 sur le noyau standard, les deux valeurs du tableau sont toujours enregistrées et le BIOS
ne demande plus de redémarrage (`pending_reboot=0`). Reste à vérifier le comportement physique : clavier allumé sur secteur
plus de 30 secondes, extinction après 30 secondes sans activité sur batterie et rallumage à la frappe.
La veille des écrans reste une exception à ces délais.

Une [réinitialisation RTC Dell](https://www.dell.com/support/kbdoc/en-us/000125880/) peut restaurer les réglages BIOS par défaut,
dont les délais observés à **10s** après l'incident. Recontrôler alors séparément les valeurs secteur et batterie du tableau.
Pour revenir aux délais d'origine observés sur cette machine, remettre les deux à **10s**. Aucun service ni paquet ajouté
pour ces réglages BIOS.

## Contournement UCSI (`ucsi_acpi`)

Appliqué le 2026-12-13 dans `/etc/modprobe.d/60-dell-ucsi-acpi.conf` (`blacklist ucsi_acpi`, propre à cette machine, hors `install.sh`) :

- **Symptôme** : au démarrage avec le dock Dell SD25TB4 sur le port USB-C 2, le noyau journalise un bug firmware Dell
  (`ucsi_acpi USBC000:00: con2: Firmware bug: duplicate partner altmode`, `VDO mismatch`, `GET_CURRENT_CAM command failed`).
  Après débranchement du dock, `/sys/class/power_supply/ucsi-source-psy-USBC000:002/online` reste figé à `1` alors qu'`AC` passe
  à `0` et `BAT0` à `Discharging`. `systemd-logind` croit donc le laptop toujours sur secteur (`HandleLidSwitchExternalPower=ignore`)
  et ne le met plus en veille capot fermé.
- **Effet** : sans `ucsi_acpi`, `AC` et `BAT0` (ACPI), la charge USB-C, l'USB et l'affichage DisplayPort/Thunderbolt fonctionnent
  normalement, et le débranchement du dock capot fermé déclenche immédiatement la veille `s2idle` (`S0i2.1` vérifié à ~94 % de résidence).
- **Retour arrière / retest** : après une future mise à jour BIOS Dell (> 1.19.0) ou noyau, tester `modprobe ucsi_acpi` (ou retirer
  `/etc/modprobe.d/60-dell-ucsi-acpi.conf`) et vérifier que `ucsi-source-psy-USBC000:002/online` repasse bien à `0` au débranchement.
