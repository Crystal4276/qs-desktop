# Suspend-then-hibernate depuis la carte batterie — Design

Date : 2026-12-13 · Validé avec l'utilisateur.

## Intention & pourquoi

Sur un laptop limité à `s2idle` (sans S3 matériel), la veille en RAM consomme ~0,3–0,8 W. Pour éviter une décharge excessive lors d'absences prolongées (week-end, voyage), l'utilisateur veut pouvoir activer/désactiver **`suspend-then-hibernate`** et ajuster le délai avant hibernation directement depuis la carte batterie (`BatteryPanel.qml`), sans mot de passe à chaque bascule et avec une intégration cosmétique soignée dans la charte Catppuccin Mocha (`Theme.qml`).

## Objectifs / Hors périmètre / Anti-objectifs

- **Objectifs** :
  - Préparation système propre et réversible de l'hibernation sur disque (`/swapfile` sur `/` chiffré LUKS, priorité inférieure à `zram0`, hook `resume` dans `mkinitcpio.conf`, drop-in UKI `/etc/cmdline.d/60-qs-desktop-resume.conf`, reconstruction UKI).
  - Micro-helper root (`/usr/local/lib/qs-desktop/sleep-mode`) + règle polkit (`allow_active=yes`) pilotant les drop-ins natifs `systemd` :
    - `/etc/systemd/logind.conf.d/65-qs-desktop-sleep-mode.conf` (`HandleLidSwitch=suspend-then-hibernate` | `suspend`, relu par `SIGHUP` à `systemd-logind`) ;
    - `/etc/systemd/sleep.conf.d/60-qs-desktop-sleep.conf` (`HibernateDelaySec=<palier>`, `HibernateOnACPower=no`).
  - Service QML `services/SleepMode.qml` sans démon permanent : lit `logind.CanSuspendThenHibernate()` + les deux drop-ins + présence du helper, expose `enabled`, `delay`, `supported`, `configured`, `busy`, `error`, et `set(enabled, delay)` via `pkexec /usr/local/lib/qs-desktop/sleep-mode set <mode> <delay>`.
  - `services/Session.qml` : `suspend()` appelle `systemctl suspend-then-hibernate` quand `SleepMode.active` (`supported && enabled`), sinon `systemctl suspend`.
  - Section *Sleep & hibernation* dans `modules/bar/BatteryPanel.qml` : interrupteur `PanelSwitch` + 5 paliers rapides (`30 min`, `1 h`, `2 h`, `4 h`, `8 h`, défaut `2 h`) strictement sur les jetons de `Theme.qml`.
- **Hors périmètre** :
  - Partition swap dédiée, btrfs, ou mise en place automatique sur un desktop sans batterie.
  - Saisie libre de délai (les 5 paliers fixes suffisent).
  - Changement de `60-qs-desktop-lid.conf` (`HandleLidSwitchExternalPower=ignore` reste intact).
- **Anti-objectifs** :
  - Aucun démon permanent, aucun mot de passe à chaque bascule, aucun changement sur le bureau réel sans test préalable sur banc isolé, aucune valeur graphique hors `Theme.qml`.

## Contraintes

- `CLAUDE.md` : natif d'abord et code minimal (règle 6), charte stricte `Theme.qml` (règle 2), aucune hypothèse matérielle en dur hors `hosts/` (règle 5), pas de `sudo` dans les appels d'outils (`pkexec` annoncé en une ligne, règle 3), zéro action réelle NordVPN (règle 7), mise à jour `deps/`, `docs/ARCHITECTURE.md`, `PROGRESS.md`.
- Compatibilité avec `scripts/plymouth-setup.sh` (UKI via `/etc/cmdline.d/*.conf`, `HOOKS` dans `/etc/mkinitcpio.conf`) et `scripts/test-charging.py`.
- Helper installé hors du dépôt (`/usr/local/lib/qs-desktop/sleep-mode`, `root:root 755`) avec validation stricte des arguments (liste blanche exacte).

## Approches envisagées

1. **Natif `systemd` + micro-helper root autorisé par polkit *(retenue)*** : `scripts/hibernate-setup.sh` prépare l'hibernation (swapfile + `resume` + UKI) et installe le helper + policy polkit (`allow_active=yes`, même architecture que `openconnect-setup.sh`). Un clic dans la carte écrit les deux drop-ins `systemd` sans mot de passe.
2. **`pkexec` interactif sans policy polkit *(écartée)*** : demanderait le mot de passe à chaque bascule dans la carte batterie.

## Design retenu

### Back-end (`scripts/sleep-mode.sh`, `dotfiles/polkit/org.qs-desktop.sleep-mode.policy`, `scripts/hibernate-setup.sh`)
- `scripts/sleep-mode.sh` (installé en `/usr/local/lib/qs-desktop/sleep-mode`) :
  - `set <suspend|suspend-then-hibernate> <30min|1h|2h|4h|8h>` : écrit atomiquement (via `mktemp` + `chmod 644` + `mv`) `/etc/systemd/logind.conf.d/65-qs-desktop-sleep-mode.conf` et `/etc/systemd/sleep.conf.d/60-qs-desktop-sleep.conf`, puis envoie `systemctl kill -s HUP systemd-logind.service`. Supporte `--root DIR` (hors polkit, uniquement en test non-root ou refusé en root via `PKEXEC_UID` pour éviter toute écriture arbitraire).
- `dotfiles/polkit/org.qs-desktop.sleep-mode.policy` :
  - `action id="org.qs-desktop.sleep-mode.set"`, `allow_any=no`, `allow_inactive=no`, `allow_active=yes`, `exec.path=/usr/local/lib/qs-desktop/sleep-mode`, `exec.argv1=set`.
- `scripts/hibernate-setup.sh [--dry-run] [--root DIR] [--swap-size 32G] {install|uninstall}` :
  - Prépare l'hibernation sur système `ext4` + UKI (`/etc/kernel/cmdline` ou `/etc/cmdline.d/`), calcule l'offset physique via `filefrag -v`, ajoute `/swapfile` dans `/etc/fstab` (`none swap defaults,pri=10 0 0`), active `swapon`, ajoute le hook `resume` après `filesystems` dans `/etc/mkinitcpio.conf`, crée `/etc/cmdline.d/60-qs-desktop-resume.conf`, reconstruit les UKI (`mkinitcpio -P`), installe le helper et la policy polkit, ainsi que la config initiale (`suspend-then-hibernate`, `2h`) si absente.
  - `uninstall` : retire policy, helper, drop-ins `65-qs-desktop-sleep-mode.conf` / `60-qs-desktop-sleep.conf` / `60-qs-desktop-resume.conf`, retire `resume` de `mkinitcpio.conf` si ajouté par nous, reconstruit les UKI, désactive et supprime `/swapfile` + sa ligne `/etc/fstab`, recharge `logind`.

### Service & UI (`services/SleepMode.qml`, `services/Session.qml`, `modules/bar/BatteryPanel.qml`)
- `services/SleepMode.qml` (`pragma Singleton`, `CliRunner`) :
  - Lit `CanSuspendThenHibernate` via `gdbus`, vérifie la présence du helper `/usr/local/lib/qs-desktop/sleep-mode`, et lit `/etc/systemd/logind.conf.d/65-qs-desktop-sleep-mode.conf` + `/etc/systemd/sleep.conf.d/60-qs-desktop-sleep.conf` (valeurs par défaut si absents : `enabled=false`, `delay="2h"`).
  - Expose `presets` (`30min`, `1h`, `2h`, `4h`, `8h`), `supported`, `configured`, `enabled`, `active` (`supported && enabled`), `delay`, `busy`, `error`, `set(enabled, delay)`, `refresh()`, et un `IpcHandler` (`target: "sleepMode"`).
- `services/Session.qml` :
  - `suspend()` lance `systemctl suspend-then-hibernate` si `SleepMode.active`, sinon `systemctl suspend`.
- `modules/bar/BatteryPanel.qml` :
  - Nouvelle section `PanelSection { text: "Sleep & hibernation" }` entre *Charging mode* et la carte *DetailsGrid*, dans une `PanelCard` :
    - ligne supérieure : titre `"Hibernate after sleep"` + `PanelSwitch` (`checked: SleepMode.enabled`, `locked: !SleepMode.readyToToggle || SleepMode.busy`) ;
    - rangée de 5 paliers (`30m`, `1 h`, `2 h`, `4 h`, `8 h`) alignés en largeur égale (`Layout.fillWidth: true`, `Layout.preferredWidth: 1`), style `QuickToggle`/`PanelButton` (`Theme.quickSettings.checked` / `Theme.quickSettings.checkedText` actif, `Theme.panel.button` / `Theme.panel.buttonHover` inactif, rayon `Theme.panel.rowRadius`, estompés à `Theme.panel.disabledOpacity` et désactivés quand le switch est OFF ou indisponible) ;
    - texte explicatif court sous la carte (état actuel, ou message clair si redémarrage requis / hibernation non configurée) ;
    - erreur éventuelle affichée proprement avec bouton *Retry* (mutualisé ou dédié).
  - Sur une machine sans batterie : `BatteryPanel` n'est pas affiché. Sur un laptop sans hibernation prête : la section reste informative et désactivée (ex. *"Hibernation is not configured on this computer."* ou *"Restart required to activate hibernation."* si `/etc/cmdline.d/60-qs-desktop-resume.conf` existe déjà mais `CanSuspendThenHibernate` vaut encore `na`).
