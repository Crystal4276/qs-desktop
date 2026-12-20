import QtQuick
import Quickshell
import Quickshell.Io

// Commande ponctuelle d'un service en ligne de commande : présence du programme cherchée une fois (`command -v`),
// une commande à la fois (`busy`), code de sortie, succès strict (`succeeded` : sortie normale 0 + flux complets +
// demande courante), sorties standard/erreur et message d'erreur gardés (`code`, `output`, `stderrOutput`, `error`),
// `finished` à la fin seulement après fin du processus ET réception complète de stdout/stderr.
Scope {
    id: root

    required property string program
    property bool probe: true          // chercher le programme (faux : un autre lanceur le fait déjà)
    property bool available: false
    property bool busy: false
    property string error: ""
    property int code: 0          // code de sortie de la dernière commande (-1 : pas démarrée ou crash sans code)
    property bool normalExit: false   // vrai seulement après fin normale (status 0) et flux stdout/stderr complets
    property bool succeeded: false   // vrai seulement après sortie normale (status 0), code 0 et flux complets
    property string output: ""    // sa sortie standard
    property string stderrOutput: ""   // sa sortie d'erreur
    property int requestId: 0     // jeton monotone de la demande courante (incrémenté à chaque lancement ou annulation)
    property bool lastLineError: false   // message : dernière ligne de la sortie (nordvpn : sa progression précède l'erreur)
    property bool killedIsTimeout: false   // SIGKILL compté comme 124 (commandes lancées par `timeout -k`)
    property int streamGraceMs: 300   // délai borné laissé aux collecteurs stdout/stderr après `exited`
    property string noAnswer: `${program}: no answer (sign-in needed?)`   // arrêtée par `timeout` (124)
    signal finished

    property var _activeProc: null

    // Renvoie faux si une autre commande est en cours (rien n'est lancé).
    function run(args: var): bool {
        return runWithInput([program, ...args], "");
    }

    // Commande complète (ex. bornée par `timeout`).
    function runCommand(cmd: var): bool {
        return runWithInput(cmd, "");
    }

    // Commande complète avec entrée standard optionnelle (fermée dès l'écriture).
    function runWithInput(cmd: var, input: string): bool {
        if (busy)
            return false;
        const token = ++requestId;
        error = "";
        code = -1;
        normalExit = false;
        succeeded = false;
        output = "";
        stderrOutput = "";
        busy = true;
        const proc = commandComponent.createObject(root, {
            token: token,
            command: cmd,
            inputText: input,
            stdinEnabled: input !== ""
        });
        if (!proc) {
            busy = false;
            error = `${program}: could not start`;
            finished();
            return false;
        }
        _activeProc = proc;
        proc.running = true;
        return true;
    }

    Process {
        running: root.probe
        command: ["sh", "-c", 'command -v "$1"', "sh", root.program]
        onExited: code => root.available = code === 0
    }

    // Arrêt de la commande en cours par SIGINT (Ctrl+C : annulation propre, nordvpn ; `timeout` le transmet) : `finished`
    // suit, avec son code de sortie.
    function interrupt(): void {
        if (_activeProc)
            _activeProc.signal(2);
    }

    // Arrêt forcé (SIGTERM) : SIGINT, relayé par `timeout`, est ignoré par la commande si Quickshell a été lancé en
    // arrière-plan (`qs … &` : SIGINT ignoré, hérité à chaque exec). `finished` suit avec le code de sortie.
    function stop(): void {
        if (_activeProc)
            _activeProc.running = false;
    }

    // Annule la demande courante : toute sortie ou fin tardive de l'ancien processus est ignorée (pas de `finished`),
    // et le lanceur redevient immédiatement libre pour une nouvelle commande.
    function cancel(): void {
        ++requestId;
        const old = _activeProc;
        _activeProc = null;
        busy = false;
        if (old) {
            old.streamGrace.stop();
            old.inputText = "";
            old.stdinEnabled = false;
            if (old.running)
                old.running = false;
            else
                old.destroy();
        }
    }

    Component.onDestruction: cancel()

    Component {
        id: commandComponent

        Process {
            id: proc

            required property int token
            property string inputText: ""
            property bool stdoutDone: false
            property bool stderrDone: false
            property bool exited: false
            property int exitCode: -1
            property int exitStatus: -1
            property string stdoutText: ""
            property string stderrText: ""
            property bool settled: false

            onStarted: {
                if (token !== root.requestId) {
                    inputText = "";
                    stdinEnabled = false;
                    return;
                }
                if (inputText !== "") {
                    const payload = inputText;
                    inputText = "";
                    write(payload);
                    stdinEnabled = false;
                }
            }

            stdout: StdioCollector {
                onStreamFinished: {
                    proc.stdoutText = text;
                    proc.stdoutDone = true;
                    proc.trySettle();
                }
            }

            stderr: StdioCollector {
                onStreamFinished: {
                    proc.stderrText = text;
                    proc.stderrDone = true;
                    proc.trySettle();
                }
            }

            readonly property Timer streamGrace: Timer {
                interval: Math.max(10, root.streamGraceMs)
                repeat: false
                onTriggered: {
                    if (!proc.settled && !proc.running && proc.exited)
                        proc.complete(proc.exitCode, proc.exitStatus, proc.stdoutText, proc.stderrText,
                            false, !proc.stdoutDone || !proc.stderrDone);
                }
            }

            onExited: (rawCode, rawStatus) => {
                proc.exited = true;
                proc.exitCode = rawCode;
                proc.exitStatus = rawStatus;
                proc.trySettle();
                if (!proc.settled && !proc.running && !streamGrace.running)
                    streamGrace.start();
            }

            // Commande qui ne démarre pas (programme retiré pendant une mise à jour) : Quickshell n'émet pas `exited`,
            // seulement `running` faux ; sans ce rattrapage, `busy` resterait vrai pour la session.
            onRunningChanged: {
                if (!running) {
                    inputText = "";
                    Qt.callLater(proc.settleIfStopped);
                }
            }

            function trySettle(): void {
                if (settled || !exited || !stdoutDone || !stderrDone)
                    return;
                complete(exitCode, exitStatus, stdoutText, stderrText, false, false);
            }

            function settleIfStopped(): void {
                if (settled || running)
                    return;
                if (!exited) {
                    complete(-1, -1, "", "", true, false);
                    return;
                }
                if (stdoutDone && stderrDone)
                    complete(exitCode, exitStatus, stdoutText, stderrText, false, false);
                else if (!streamGrace.running)
                    streamGrace.start();
            }

            // Tuée par SIGKILL (`timeout -k` : commande qui ignorait SIGTERM ; `timeout` est tué avec elle, statut 1 : CrashExit) :
            // comme 124, pas de réponse (`killedIsTimeout`).
            function complete(rawCode: int, rawStatus: int, outText: string, errText: string, startFailed: bool, incomplete: bool): void {
                if (settled)
                    return;
                settled = true;
                streamGrace.stop();
                const current = token === root.requestId && root._activeProc === proc;
                if (root._activeProc === proc)
                    root._activeProc = null;
                if (current) {
                    root.busy = false;
                    const timedOut = !startFailed && ((root.killedIsTimeout && rawStatus === 1 && rawCode === 9)
                        || (rawStatus === 0 && rawCode === 124));
                    if (startFailed) {
                        root.code = -1;
                        root.normalExit = false;
                        root.succeeded = false;
                        root.output = "";
                        root.stderrOutput = "";
                        root.error = `${root.program}: could not start`;
                    } else if (timedOut) {
                        root.code = 124;
                        root.normalExit = false;
                        root.succeeded = false;
                        root.output = incomplete ? "" : outText;
                        root.stderrOutput = incomplete ? "" : errText;
                        root.error = root.noAnswer;
                    } else if (incomplete) {
                        root.code = -1;
                        root.normalExit = false;
                        root.succeeded = false;
                        root.output = "";
                        root.stderrOutput = "";
                        root.error = `${root.program}: incomplete output`;
                    } else {
                        const effectiveCode = rawStatus === 0 ? rawCode : (rawCode !== 0 ? rawCode : -1);
                        root.code = effectiveCode;
                        root.normalExit = rawStatus === 0;
                        root.succeeded = root.normalExit && effectiveCode === 0;
                        root.output = outText;
                        root.stderrOutput = errText;
                        if (!root.succeeded) {
                            // Retours chariot de l'indicateur de progression (« \r-\r\\\r ») : segments séparés, ceux du seul indicateur ôtés ;
                            // stderr d'abord, s'il reste quelque chose.
                            const clean = t => t.split(/[\r\n]+/).map(l => l.trim()).filter(l => l !== "" && !/^[-\\|\/]+$/.test(l));
                            const errLines = clean(errText);
                            const lines = errLines.length > 0 ? errLines : clean(outText);
                            root.error = (root.lastLineError ? lines[lines.length - 1] : lines[0])
                                ?? (rawStatus !== 0
                                    ? `${root.program}: terminated abnormally`
                                    : `${root.program}: exit code ${effectiveCode}`);
                        } else {
                            root.error = "";
                        }
                    }
                    root.finished();
                }
                proc.destroy();
            }
        }
    }
}
