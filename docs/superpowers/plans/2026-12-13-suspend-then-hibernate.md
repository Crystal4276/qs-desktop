# Suspend-then-hibernate Battery Card Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a native `systemd` `suspend-then-hibernate` backend (encrypted swapfile + UKI `resume` + polkit-authorized micro-helper) and a polished toggle + preset delay selector (`30m`, `1 h`, `2 h`, `4 h`, `8 h`) to `BatteryPanel.qml`, followed by live setup, bench screenshots, and iterative code review.

**Architecture:** `scripts/hibernate-setup.sh` provisions `/swapfile` (priority 10 under `zram0`), the `resume` mkinitcpio hook, `/etc/cmdline.d/60-qs-desktop-resume.conf`, UKI rebuild, and installs `/usr/local/lib/qs-desktop/sleep-mode` + `org.qs-desktop.sleep-mode.policy`. `services/SleepMode.qml` reads `logind.CanSuspendThenHibernate()` and the two drop-ins with zero daemon and invokes `pkexec /usr/local/lib/qs-desktop/sleep-mode set <mode> <delay>`; `BatteryPanel.qml` exposes the switch and 5 preset pills using strictly `Theme.qml` tokens.

**Tech Stack:** Bash (`scripts/sleep-mode.sh`, `scripts/hibernate-setup.sh`), Polkit XML, systemd (`logind.conf.d`, `sleep.conf.d`, `mkinitcpio`, UKI), Quickshell 0.3.2 / Qt 6 QML (`services/SleepMode.qml`, `services/Session.qml`, `modules/bar/BatteryPanel.qml`), Python 3 isolated + Sway headless bench tests.

**Spec:** [docs/superpowers/specs/2026-12-13-suspend-then-hibernate-design.md](../specs/2026-12-13-suspend-then-hibernate-design.md)

## Global Constraints

- `CLAUDE.md` rule 1: NEVER edit live QML directly for experiments; stage and test on a bench copy first, then copy in one go and verify `scripts/desktop.sh pid`.
- `CLAUDE.md` rule 2: ZERO invented colors, fonts, sizes, margins, radii, or icons — every visual value comes from `config/Theme.qml`.
- `CLAUDE.md` rule 3: NO `sudo` in tool calls; root operations on the laptop use `pkexec` announced in one line.
- `CLAUDE.md` rule 5: No machine-specific values hardcoded outside `hosts/` and `dotfiles/*/hosts/`.
- `CLAUDE.md` rule 6: Native `systemd` first, minimal code, zero permanent daemon.
- `CLAUDE.md` rule 7: NEVER perform any real NordVPN action (pass this rule to every subagent).
- Security: `/usr/local/lib/qs-desktop/sleep-mode` runs outside the user-writable repo (`root:root 755`) and strictly allowlists arguments (`set` + `suspend|suspend-then-hibernate` + `30min|1h|2h|4h|8h`).

## Review Focus

1. **Polkit argument injection / `--root` abuse:** `sleep-mode.sh` MUST reject any unexpected argument count, unknown mode/delay, or `--root` when running as root (`EUID == 0` / `PKEXEC_UID` set) so `pkexec` can never write outside `/etc/systemd/`.
2. **Pre-reboot state after `hibernate-setup.sh install`:** Before the user reboots into the rebuilt UKI with `resume=`, `logind.CanSuspendThenHibernate()` may still return `na` (or `yes` once `swapon` activates `/swapfile` — actually check: `logind` checks swap size vs RAM AND `/sys/power/resume`!). `SleepMode.qml` must distinguish "not configured" vs "restart required" vs "ready" cleanly instead of showing a confusing error.
3. **Concurrent clicks / rapid toggles in `BatteryPanel.qml`:** Clicking the switch and a delay pill in quick succession must serialize through `SleepMode` (disable/lock while `busy`, or keep latest state consistent without spawning overlapping `pkexec` calls).
4. **`BatteryPanel.qml` height and regression on `scripts/test-charging.py`:** Adding the *Sleep & hibernation* section must fit comfortably on a 1080p/1200p laptop screen, keep all existing `objectName`s and `Charging` behavior intact, and pass `scripts/test-charging.py` cleanly.
5. **Uninstall safety in `hibernate-setup.sh`:** Never delete a pre-existing swapfile or remove a pre-existing `resume` hook that `hibernate-setup.sh` did not create; track ownership in `/var/lib/qs-desktop/hibernate/state`.

---

### Task 1: Root helper (`scripts/sleep-mode.sh`), Polkit policy, and `scripts/hibernate-setup.sh` + isolated tests

**Files:**
- Create: `scripts/sleep-mode.sh`
- Create: `dotfiles/polkit/org.qs-desktop.sleep-mode.policy`
- Create: `scripts/hibernate-setup.sh`
- Create: `scripts/test-sleep-mode.py`

**Interfaces:**
- Produces:
  - `/usr/local/lib/qs-desktop/sleep-mode set <suspend|suspend-then-hibernate> <30min|1h|2h|4h|8h>` (exit 0 on success, non-zero + single-line stderr message on invalid args/error; writes `65-qs-desktop-sleep-mode.conf` and `60-qs-desktop-sleep.conf` atomically and sends `SIGHUP` to `systemd-logind.service`).
  - `scripts/hibernate-setup.sh [--dry-run] [--root DIR] [--swap-size SIZE] {install|uninstall}` (state tracked in `$root/var/lib/qs-desktop/hibernate/state`).

- [ ] **Step 1: Write isolated tests in `scripts/test-sleep-mode.py` (helper validation + security + setup/uninstall)**
  - Helper tests (using non-root `--root` staging dir):
    - Rejects missing/extra args, invalid verb, invalid mode (`hibernate`, `poweroff`, `../foo`), invalid delay (`5s`, `99h`, `2h;id`), and rejects `--root` when `PKEXEC_UID` is set in env.
    - Accepts `set suspend-then-hibernate 2h` and writes exact `65-qs-desktop-sleep-mode.conf` (`HandleLidSwitch=suspend-then-hibernate`) and `60-qs-desktop-sleep.conf` (`HibernateDelaySec=2h`, `HibernateOnACPower=no`), calling `systemctl kill -s HUP systemd-logind.service`.
    - Accepts `set suspend 4h` and updates `HandleLidSwitch=suspend` while preserving `HibernateDelaySec=4h`.
    - Idempotent re-run does not send redundant `SIGHUP` if `65-qs-desktop-sleep-mode.conf` is unchanged.
  - Polkit XML validation (`xmllint` or `xml.etree.ElementTree`): verifies `allow_any=no`, `allow_inactive=no`, `allow_active=yes`, `exec.path=/usr/local/lib/qs-desktop/sleep-mode`, `exec.argv1=set`.
  - `hibernate-setup.sh` tests (using `--root` + mocked `mkswap`, `swapon`, `swapoff`, `filefrag`, `mkinitcpio`, `systemctl`, `findmnt`):
    - `--dry-run install` writes zero files.
    - `install` creates `/swapfile`, adds `fstab` entry (`pri=10`), adds `resume` hook after `filesystems` in `mkinitcpio.conf`, writes `/etc/cmdline.d/60-qs-desktop-resume.conf` with exact `resume=/dev/mapper/root resume_offset=<N>`, runs `mkinitcpio -P`, installs helper + policy + default drop-ins (`suspend-then-hibernate`, `2h`), reloads `logind`.
    - Second `install` is idempotent (no duplicate `fstab`/`resume` entries, no redundant `mkinitcpio -P`, preserves user-changed drop-ins).
    - `uninstall` restores original `mkinitcpio.conf`, removes `fstab` line, swapfile, cmdline drop-in, helper, policy, sleep drop-ins, rebuilds UKI, reloads `logind`; preserves pre-existing `resume` hook if already present before install.

- [ ] **Step 2: Implement `scripts/sleep-mode.sh`, `dotfiles/polkit/org.qs-desktop.sleep-mode.policy`, and `scripts/hibernate-setup.sh`**
- [ ] **Step 3: Run `bash -n` and `python3 scripts/test-sleep-mode.py` (expect PASS)**
- [ ] **Step 4: Commit Task 1**

---

### Task 2: QML service `services/SleepMode.qml`, `services/Session.qml`, and UI `modules/bar/BatteryPanel.qml` (bench-first)

**Files:**
- Create: `services/SleepMode.qml`
- Modify: `services/Session.qml:43-46`
- Modify: `modules/bar/BatteryPanel.qml`
- Test: `scripts/test-sleep-mode.py` (add QML/Wayland bench section + `--shots`), `scripts/test-charging.py`

**Interfaces:**
- Consumes: `/usr/local/lib/qs-desktop/sleep-mode set <mode> <delay>` via `pkexec`, `gdbus call ... CanSuspendThenHibernate`, drop-in files `/etc/systemd/logind.conf.d/65-qs-desktop-sleep-mode.conf`, `/etc/systemd/sleep.conf.d/60-qs-desktop-sleep.conf`, `/etc/cmdline.d/60-qs-desktop-resume.conf`.
- Produces:
  - `SleepMode` singleton: `presets` (`[{ value: "30min", label: "30 min" }, { value: "1h", label: "1 h" }, { value: "2h", label: "2 h" }, { value: "4h", label: "4 h" }, { value: "8h", label: "8 h" }]`), `supported: bool`, `configured: bool`, `restartRequired: bool`, `readyToToggle: bool`, `enabled: bool`, `active: bool`, `delay: string`, `delayLabel: string`, `busy: bool`, `error: string`, `panelOpen: bool`, `set(enabled: bool, delay: string)`, `refresh()`, `retry()`, IPC `sleepMode` (`state`, `set`, `refresh`).
  - `Session.suspend()` uses `systemctl suspend-then-hibernate` when `SleepMode.active`, else `systemctl suspend`.
  - `BatteryPanel.qml` *Sleep & hibernation* section (`objectName: "battery-hibernate-switch"`, `"battery-delay-30min"`..`"battery-delay-8h"`).

- [ ] **Step 1: Prepare changes on a scratchpad copy of the repo (per `CLAUDE.md` rule 1) and extend `scripts/test-sleep-mode.py` with an isolated Sway headless bench test + screenshots (`--shots`)**
  - Test states on the isolated bench (fake `gdbus` + fake `pkexec` + temp `/etc` overrides via `QS_SLEEP_ROOT` env var for testing only — wait: check whether `QS_TEST` env override is cleaner!):
    - Configured + supported: toggle OFF → ON, change delay `2h` → `4h` → `30min`, verify `pkexec` calls, state refresh, error + retry path, concurrent-click guard while busy.
    - Not configured / restart required: switch & presets locked/dimmed, clear explanatory text.
    - `Session.suspend()` dispatches `suspend-then-hibernate` when active, `suspend` when off.
    - Capture PNG screenshots of `BatteryPanel` (ON at 2h, OFF, and unconfigured) in `.shots/` for visual inspection!

- [ ] **Step 2: Visually inspect the bench screenshots (`read_file` on PNGs) to verify typography, alignment, spacing, colors, radii, and height against `Theme.qml`**
- [ ] **Step 3: Copy verified files in one go to the real repo, run `scripts/test-charging.py` and `scripts/test-sleep-mode.py`, check live desktop (`scripts/desktop.sh pid`, `qs log`)**
- [ ] **Step 4: Commit Task 2**

---

### Task 3: Provision hibernation on the real laptop + documentation (`deps/`, `docs/ARCHITECTURE.md`, `README.md`, `BACKLOG.md`, `PROGRESS.md`)

**Files:**
- Modify: `deps/README.md`, `deps/arch-pacman.txt`, `docs/ARCHITECTURE.md`, `README.md`, `BACKLOG.md`, `PROGRESS.md`

- [ ] **Step 1: Run `scripts/hibernate-setup.sh --dry-run install` to verify exact planned commands on this laptop**
- [ ] **Step 2: Apply on the laptop via `pkexec bash scripts/hibernate-setup.sh install` (announced in 1 line)**
- [ ] **Step 3: Verify `/swapfile` (`swapon --show`), `/etc/cmdline.d/60-qs-desktop-resume.conf`, `/etc/mkinitcpio.conf`, UKI rebuild, polkit policy, helper permissions, `SleepMode` live state (`scripts/ipc.sh sleepMode state`), and live screenshot of `BatteryPanel`**
- [ ] **Step 4: Update `deps/README.md`, `deps/arch-pacman.txt`, `docs/ARCHITECTURE.md`, `README.md`, `BACKLOG.md`, `PROGRESS.md` and run `scripts/test-install.py`**
- [ ] **Step 5: Commit Task 3**

---

### Task 4: Iterative code review (`code-reviewer` subagent loop until only negligible findings remain)

- [ ] **Step 1: Run fresh `code-reviewer` subagent pass on full diff (`68dd071..HEAD`)**
- [ ] **Step 2: Fix every Critical and Important finding, re-run all tests + live verification, commit**
- [ ] **Step 3: Repeat fresh `code-reviewer` pass until Verdict is APPROVE (0 Critical, 0 Important, only negligible items)**
- [ ] **Step 4: Update `PROGRESS.md` with review summary and final verification, commit, and report to user (noting reboot needed to activate UKI `resume=` for real hibernation)**
