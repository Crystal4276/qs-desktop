pragma Singleton

import QtQuick
import Quickshell
import Quickshell.Io
import "CpuUsage.js" as CpuUsage
import Quickshell.Hyprland

// Statistiques système détaillées (ARCHITECTURE § 7.16 « moniteur système », panneau modules/monitor/) : relevées seulement tant que
// le panneau est ouvert (`users`) : processeur et mémoire chaque seconde, processus et GPU toutes les 2,6 s (`update_ms` de ton btop : une liste plus
// rapide saute trop pour qu'on y choisisse une ligne). Processeur (total, par cœur, température), mémoire et swap, GPU (comme nvtop :
// charge, mémoire vidéo, température, consommation, ventilateur, fréquence ; processus qui l'utilisent), disques, processus (charge
// instantanée comme top : temps CPU écoulé depuis le relevé précédent, en % d'un cœur).
Singleton {
    id: root

    property int users: 0
    readonly property bool active: users > 0
    // Ouvrir ou fermer le panneau : modules/monitor/SystemMonitor.qml écoute. `from` : rangée de modules de la pilule cliquée (null : raccourci).
    signal toggleRequested(Item from)

    function toggle(from: Item): void {
        toggleRequested(from);
    }

    // --- Processeur ---
    property int cpuTotal: 0
    property var cores: []             // % par cœur
    property int cpuTemperature: -1    // °C (capteur coretemp, k10temp ou zenpower)
    property var previousCores: []

    // --- Mémoire (octets) ---
    property real memTotal: 0
    property real memUsed: 0
    property real swapTotal: 0
    property real swapUsed: 0

    // --- GPU ---
    property var gpu: null             // { name, load, memUsed, memTotal (Mio), temperature, power (W), fan (%), clock (MHz) }
    property var intelProcessMemory: ({}) // current Intel frame, bound to PID + start time
    property real lastIntelSample: 0
    property var gpuProcesses: ({})    // pid → mémoire vidéo NVIDIA (Mio)

    // --- Disques ---
    property var disks: []             // [{ mount, size, used }] (octets)

    // --- Processus ---
    property var processes: []         // [{ pid, name, user, cpu (%), memory (octets), gpu (Mio) }]
    property var applicationGroups: []
    property var membership: ({})
    property bool windowsVerified: true
    property string stopError: ""
    property var stopRequest: null
    property string gpuQueryKind: ""
    readonly property var catalog: DesktopEntries.applications.values.map(e => ({ id: e.id, name: e.name, startupClass: e.startupClass, command: Array.from(e.command) }))
    // Indexé par clé `PID:démarrage` à chaque relevé pour éviter un parcours O(A × P) dans `applications`.
    readonly property var processByKey: {
        const index = new Map();
        for (const p of processes)
            if (p?.key)
                index.set(p.key, p);
        return index;
    }
    function gpuMemory(members): real {
        const clients = {};
        for (const p of members)
            Object.assign(clients, p.gpuClients ?? {});
        return Object.keys(clients).length ? Object.values(clients).reduce((n, v) => n + v, 0)
            : members.reduce((n, p) => n + p.gpu, 0);
    }
    readonly property var applications: {
        const index = processByKey;
        const result = [];
        for (const g of applicationGroups) {
            const members = [];
            const seen = new Set();
            let cpu = 0, memory = 0;
            for (const key of g.members) {
                if (seen.has(key))
                    continue;
                seen.add(key);
                const p = index.get(key);
                if (!p)
                    continue;
                members.push(p);
                cpu += p.cpu;
                memory += p.memory;
            }
            if (members.length === 0)
                continue;
            result.push({
                key: g.id, id: g.id, name: g.name, count: members.length, user: me,
                cpu: cpu, memory: memory, gpu: gpuMemory(members),
                members: g.members, roots: g.roots,
                blocked: Boolean(g.blocked),
                sharingUnverified: Boolean(g.sharingUnverified)
            });
        }
        return result;
    }
    property var previousTimes: ({})   // PID + start time → CPU ticks
    property real previousTotal: 0     // tics de tous les cœurs
    readonly property string me: Quickshell.env("USER") ?? ""

    // Arrêt d'un de tes processus : SIGTERM (`force` : SIGKILL). Pas d'élévation de droits. Relevé peu après : le processus quitte
    // la liste s'il est vraiment parti ; s'il survit (SIGTERM ignoré), il reste choisi, prêt à être forcé.
    function requestData(): var {
        if (Compositor.isHyprland) {
            const toplevels = Hyprland.toplevels.values;
            const incomplete = toplevels.some(t => !t?.lastIpcObject || t.lastIpcObject.pid === undefined);
            return {
                entries: catalog,
                previous: membership,
                windows: incomplete ? null : toplevels.map(t => ({
                    pid: t.lastIpcObject.pid ?? -1,
                    appId: t.wayland?.appId || t.lastIpcObject.class || ""
                })).filter(w => w.pid > 0 && w.appId !== "")
            };
        }
        return { entries: catalog, previous: membership, windows: Compositor.isSway ? [] : null };
    }

    function stop(pid: int, force: bool): void {
        const p = processes.find(p => p.pid === pid);
        if (p) stopProcess(p.key, force);
    }

    function stopProcess(key: string, force: bool): void {
        const p = processByKey.get(key);
        if (!p || p.user !== me)
            return;
        executeStop({ members: [key], roots: [key], force: force });
    }

    function stopApplication(id: string, force: bool, confirmed: var): void {
        if (confirmed?.id !== id)
            return;
        executeStop({ application: id, members: confirmed.members, roots: confirmed.roots, force: force });
    }

    function executeStop(request: var): void {
        if (stopper.busy)
            return;
        stopError = "";
        stopRequest = Object.assign(requestData(), request, { action: "stop" });
        stopper.runWithInput(["python", Quickshell.shellPath("scripts/monitor-processes.py")], JSON.stringify(stopRequest));
    }

    CliRunner {
        id: stopper
        program: "python"
        probe: false
        onFinished: {
            if (!succeeded) {
                root.stopError = "Unable to stop the selected application or process";
            } else {
                try {
                    const reply = JSON.parse(output);
                    root.stopError = Array.isArray(reply?.errors)
                        ? reply.errors.join("; ")
                        : "Unable to stop the selected application or process";
                } catch (e) {
                    root.stopError = "Unable to stop the selected application or process";
                }
            }
            if (root.active)
                secondSample.restart();
        }
    }

    // Panneau fermé : relevés précédents oubliés, sinon le premier % CPU à la réouverture serait une moyenne sur toute la fermeture.
    onActiveChanged: {
        if (!active) {
            secondSample.stop();
            cpuTemp.cancel();
            processList.cancel();
            gpuProcessList.cancel();
            gpuQuery.cancel();
            diskList.cancel();
            previousCores = [];
            previousTimes = {};
            previousTotal = 0;
            windowsVerified = true;
            gpu = null;
            intelProcessMemory = {};
            lastIntelSample = 0;
            gpuProcesses = {};
            processes = processes.map(p => Object.assign({}, p, {gpu: 0, gpuClients: {}}));
        }
    }

    Timer {
        id: fastTimer
        interval: 1000
        running: root.active
        repeat: true
        triggeredOnStart: true
        onTriggered: {
            cpu.reload();
            mem.reload();
            if (Gpu.vendor === "intel" && !Gpu.intelStats) intelClock.reload();
        }
    }

    Timer {
        id: processTimer
        interval: 2600
        running: root.active
        repeat: true
        triggeredOnStart: true
        onTriggered: {
            if (!processList.busy) {
                if (Compositor.isHyprland) Hyprland.refreshToplevels();
                processList.runWithInput(["python", Quickshell.shellPath("scripts/monitor-processes.py")], JSON.stringify(root.requestData()));
            }
        }
    }

    // One cheap native sysfs read per second; memory scans keep their slower cadence.
    FileView {
        id: intelClock
        path: Gpu.vendor === "intel" && Gpu.cardPath !== "" ? Gpu.cardPath + "/gt_act_freq_mhz" : ""
        printErrors: false
        function updateClock(value: real): void {
            if (root.active && Gpu.vendor === "intel" && !Gpu.intelStats && root.gpu && root.gpu.clock !== value)
                root.gpu = Object.assign({}, root.gpu, {clock: value});
        }
        onLoaded: {
            const raw = text().trim();
            const value = Number(raw);
            updateClock(raw !== "" && isFinite(value) && value >= 0 ? value : -1);
        }
        onLoadFailed: updateClock(-1)
    }

    function applyIntel(): void {
        if (!active || !Gpu.intelStats) return;
        gpu = Object.assign({}, Gpu.intelStats.gpu, {temperature: Gpu.temperature});
        processes = processes.map(p => {
            const clients = intelProcessMemory[p.key] ?? {};
            return Object.assign({}, p, {gpuClients: clients, gpu: Object.values(clients).reduce((a, b) => a + b, 0)});
        });
    }

    Connections {
        target: Gpu
        function onIntelStatsChanged(): void {
            if (!root.active || Gpu.vendor !== "intel") return;
            if (Gpu.intelStats) {
                const memory = {};
                for (const p of root.processes) {
                    const clients = Gpu.intelStats.clients[p.pid];
                    if (clients) memory[p.key] = clients;
                }
                root.intelProcessMemory = memory;
                root.applyIntel();
            }
            else {
                root.gpu = null;
                root.intelProcessMemory = {};
                root.lastIntelSample = 0;
                root.processes = root.processes.map(p => Object.assign({}, p, {gpu: 0, gpuClients: {}}));
                root.sampleGpu();
            }
        }
    }

    // GPU au rythme de la liste des processus, juste après elle : ces commandes n'y figurent pas.
    function sampleGpu(): void {
        if (!active)
            return;
        if (Gpu.vendor === "intel" && Gpu.intelStats) { applyIntel(); return; }
        if (!gpuQuery.busy && (Gpu.useSmi || Gpu.cardPath !== "")) {
            // Intel exposes frequency/memory here: avoid rescanning descriptors every 2.6 s.
            const now = Date.now();
            const elapsed = now - lastIntelSample;
            if (Gpu.vendor !== "intel" || lastIntelSample === 0 || elapsed < 0 || elapsed >= 10000) {
                lastIntelSample = now;
                if (Gpu.vendor === "nvidia" && Gpu.useSmi) {
                    gpuQueryKind = "nvidia";
                    gpuQuery.runCommand(["nvidia-smi", "--query-gpu=name,utilization.gpu,memory.used,memory.total,temperature.gpu,power.draw,fan.speed,clocks.gr", "--format=csv,noheader,nounits"]);
                } else {
                    gpuQueryKind = "script";
                    gpuQuery.runWithInput(["python", Quickshell.shellPath("scripts/gpu-stats.py"), Gpu.cardPath, Gpu.vendor],
                        JSON.stringify({ processes: root.processes.map(p => ({ pid: p.pid, key: p.key })) }));
                }
            }
        }
        if (!gpuProcessList.busy && Gpu.vendor === "nvidia" && Gpu.useSmi)
            gpuProcessList.run(["pmon", "-c", "1", "-s", "m"]);
    }

    Timer {
        interval: 5000
        running: root.active
        repeat: true
        triggeredOnStart: true
        onTriggered: {
            if (!diskList.busy)
                diskList.run(["-B1", "-l", "--output=target,size,used", "-x", "tmpfs", "-x", "devtmpfs", "-x", "efivarfs", "-x", "overlay",
                    "-x", "squashfs"]);
        }
    }

    // Une charge se mesure entre deux relevés : second relevé peu après le premier, pour ne pas montrer des 0 % à l'ouverture
    // jusqu'au prochain tour des minuteries. Minuteries repartant de ce relevé (un redémarrage relève aussitôt) : le suivant ne
    // peut pas tomber quelques millisecondes après, sur une durée trop courte pour mesurer une charge.
    Timer {
        id: secondSample
        interval: 300
        onTriggered: {
            if (!root.active)
                return;
            fastTimer.restart();
            processTimer.restart();
        }
    }

    // Lignes cpuN de /proc/stat : charge de chaque cœur depuis le relevé précédent, tronquée comme SystemStats (Waybar), pour que
    // la barre et le panneau donnent la même valeur au même relevé.
    FileView {
        id: cpu
        path: "/proc/stat"
        onLoaded: {
            if (!root.active)   // relevé fini après la fermeture : ignoré (relevés précédents remis à zéro)
                return;
            const rows = CpuUsage.parse(text());
            if (!rows.length || rows[0].id !== "cpu") return;
            const previous = {};
            for (const row of root.previousCores) previous[row.id] = row;
            const usage = rows.map(row => CpuUsage.usage(row, previous[row.id]));
            root.previousCores = rows;
            root.cpuTotal = usage[0] ?? 0;
            root.cores = usage.slice(1);
        }
    }

    FileView {
        id: mem
        path: "/proc/meminfo"
        onLoaded: {
            if (!root.active)
                return;
            const kib = {};
            for (const line of text().split("\n")) {
                const m = line.match(/^(\w+):\s+(\d+)/);
                if (m)
                    kib[m[1]] = Number(m[2]) * 1024;
            }
            root.memTotal = kib.MemTotal ?? 0;
            root.memUsed = (kib.MemTotal ?? 0) - (kib.MemAvailable ?? 0);
            root.swapTotal = kib.SwapTotal ?? 0;
            root.swapUsed = (kib.SwapTotal ?? 0) - (kib.SwapFree ?? 0);
        }
    }

    // Température du processeur : premier capteur coretemp / k10temp / zenpower (temp1 : boîtier ou Tctl), toutes les 5 s.
    Timer {
        interval: 5000
        running: root.active
        repeat: true
        triggeredOnStart: true
        onTriggered: cpuTemp.runCommand(["sh", "-c", 'for h in /sys/class/hwmon/hwmon*; do case "$(cat "$h/name" 2>/dev/null)" in coretemp|k10temp|zenpower) cat "$h/temp1_input"; exit 0;; esac; done; exit 0'])
    }

    CliRunner {
        id: cpuTemp
        program: "sh"
        probe: false
        onFinished: {
            if (!root.active || !succeeded)
                return;
            root.cpuTemperature = output.trim() !== "" ? Math.round(Number(output) / 1000) : -1;
        }
    }

    // One snapshot supplies raw CPU times and stable application membership.
    CliRunner {
        id: processList
        program: "python"
        probe: false
        onFinished: {
            if (!root.active || !succeeded)
                return;
            let data;
            try { data = JSON.parse(output); }
            catch (e) { console.warn("Monitor: invalid process snapshot", e); return; }
            if (!data || typeof data.total !== "number" || !Array.isArray(data.processes) || !Array.isArray(data.applications)) {
                console.warn("Monitor: invalid process snapshot");
                return;
            }
            const elapsed = data.total - root.previousTotal;
            const count = Math.max(1, root.cores.length);
            const times = {}, membership = {};
            const previousIndex = root.processByKey;
            const list = data.processes.map(p => {
                const before = root.previousTimes[p.key];
                const old = previousIndex.get(p.key);
                times[p.key] = p.ticks;
                return Object.assign(p, {
                    cpu: before !== undefined && elapsed > 0
                        ? Math.max(0, Math.round(1000 * (p.ticks - before) / (elapsed / count)) / 10) : 0,
                    gpu: old?.gpu ?? root.gpuProcesses[p.pid] ?? 0,
                    gpuClients: old?.gpuClients ?? {}
                });
            });
            for (const g of data.applications)
                for (const key of g.members)
                    membership[key] = { id: g.id, name: g.name };
            const first = root.previousTotal === 0;
            root.previousTimes = times;
            root.previousTotal = data.total;
            root.windowsVerified = data.windowsVerified !== false;
            root.membership = membership;
            root.processes = list;
            root.applicationGroups = data.applications;
            root.sampleGpu();
            if (first)
                secondSample.start();
        }
    }

    // Mémoire vidéo par processus (nvidia-smi). Relevée après la liste des processus : mise à jour ici, seulement si une valeur a changé.
    CliRunner {
        id: gpuProcessList
        program: "nvidia-smi"
        probe: false
        onFinished: {
            if (!root.active || !succeeded)
                return;
            const procs = {};
            for (const line of output.split("\n")) {
                if (line.startsWith("#"))
                    continue;
                const c = line.trim().split(/\s+/);
                if (c.length >= 4 && /^\d+$/.test(c[1]))
                    procs[c[1]] = Number(c[3]) || 0;   // colonne fb (Mio)
            }
            if (JSON.stringify(procs) === JSON.stringify(root.gpuProcesses))
                return;
            root.gpuProcesses = procs;
            root.processes = root.processes.map(p => Object.assign({}, p, { gpu: procs[p.pid] ?? 0 }));
        }
    }

    // GPU : NVIDIA conserve nvidia-smi ; autres cartes : mesures sysfs et mémoire DRM déclarée.
    CliRunner {
        id: gpuQuery
        program: "python"
        probe: false
        onFinished: {
            if (!root.active)
                return;
            if (Gpu.vendor === "intel" && Gpu.intelStats) { root.applyIntel(); return; }
            if (root.gpuQueryKind === "nvidia") {
                if (!succeeded) {
                    root.gpu = null;
                    return;
                }
                const f = output.split("\n")[0].split(",").map(s => s.trim());
                if (f.length < 8) {   // nvidia-smi en échec : message d'erreur à la place des valeurs
                    root.gpu = null;
                    return;
                }
                const num = s => isNaN(Number(s)) ? -1 : Number(s);
                root.gpu = { name: f[0] ?? "", load: num(f[1]), memUsed: num(f[2]), memTotal: num(f[3]), temperature: num(f[4]),
                    power: num(f[5]), fan: num(f[6]), clock: num(f[7]) };
            } else {
                if (!succeeded)
                    return;
                try {
                    const data = JSON.parse(output);
                    if (!data || typeof data !== "object" || !data.clients || typeof data.clients !== "object")
                        throw new Error("missing clients");
                    root.gpu = data.gpu;
                    root.gpuProcesses = {};
                    root.processes = root.processes.map(p => {
                        const clients = data.clients[p.key] ?? {};
                        return Object.assign({}, p, { gpuClients: clients,
                            gpu: Object.values(clients).reduce((n, v) => n + v, 0) });
                    });
                } catch (error) {
                    console.warn("Monitor: invalid GPU snapshot", error);
                }
            }
        }
    }

    CliRunner {
        id: diskList
        program: "df"
        probe: false
        onFinished: {
            if (!root.active || !succeeded)
                return;
            root.disks = output.split("\n").slice(1).map(l => l.trim().split(/\s+/)).filter(c => c.length === 3)
                .map(c => ({ mount: c[0], size: Number(c[1]), used: Number(c[2]) }));
        }
    }

    // `qs ipc call monitor toggle` (raccourci, phase 10) : panneau modules/monitor/MonitorPanel.qml.
    IpcHandler {
        target: "monitor"

        function toggle(): void {
            root.toggle(null);
        }
    }
}
