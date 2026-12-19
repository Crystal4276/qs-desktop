#!/usr/bin/env python3
"""Unit tests for modules/overview/OverviewLayout.js and Compositor.boundsFor()
under the real Qt 6 / Quickshell JS engine (QT_QPA_PLATFORM=offscreen, no compositor).
"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

REPO = Path(__file__).resolve().parents[1]
if str(REPO / "scripts") not in sys.path:
    sys.path.insert(0, str(REPO / "scripts"))
from tests.bench import assert_clean_log, stop_proc_group, unmount_portal_doc


HARNESS = r'''import QtQuick
import Quickshell
import Quickshell.Io
import qs.config
import qs.services
import "modules/overview/OverviewLayout.js" as OverviewLayout

ShellRoot {
    id: root

    // Minimal reactive probe mirroring OverviewWindow's binding graph for query independence
    // and placementKey stability.
    property string query: ""
    property var mockOutputs: [
        { name: "DP-1", x: 0, y: 0, width: 2560, height: 1440, scale: 1.5 },
        { name: "DP-2", x: 2560, y: 0, width: 3440, height: 1440, scale: 1.0 },
        { name: "DP-3", x: 6000, y: 0, width: 2560, height: 1440, scale: 1.5 }
    ]
    property var mockBlocks: ({ "DP-2": [1, 2, 3], "DP-1": [4, 5, 6], "DP-3": [7, 8, 9] })
    property var mockWorkspaces: [
        { number: 1, output: "DP-2", focused: true, visible: true },
        { number: 4, output: "DP-1", focused: false, visible: true },
        { number: 7, output: "DP-3", focused: false, visible: true }
    ]
    property var mockWindows: [
        { id: "w1", title: "Alpha", workspace: 1, x: 0, y: 65, width: 1720, height: 1375, floating: false, hidden: false, fullscreen: false, area: { x: 0, y: 65, width: 3440, height: 1375 } },
        { id: "w2", title: "Beta", workspace: 1, x: 1720, y: 65, width: 1720, height: 1375, floating: false, hidden: false, fullscreen: false, area: { x: 0, y: 65, width: 3440, height: 1375 } }
    ]

    readonly property var evalCounters: ({ layout: 0, scene: 0 })

    readonly property var sortedOutputs: OverviewLayout.sortOutputs(mockOutputs)
    readonly property string placementKey: OverviewLayout.placementKey(mockBlocks, mockWorkspaces, sortedOutputs)
    readonly property var placed: OverviewLayout.parsePlacement(placementKey)
    readonly property var probeLayout: {
        evalCounters.layout++;
        return OverviewLayout.computeLayout(sortedOutputs, placed, { width: 3440, height: 1440 }, metrics());
    }
    readonly property var probeScene: {
        evalCounters.scene++;
        return OverviewLayout.computeScene(probeLayout, mockWindows);
    }

    function metrics(): var {
        return {
            margin: Theme.overview.margin,
            searchHeight: Theme.overview.searchHeight,
            columnGap: Theme.overview.columnGap,
            workspaceGap: Theme.overview.workspaceGap,
            iconSize: Theme.overview.iconSize,
            iconPadding: Theme.overview.iconPadding,
            captionGap: Theme.overview.captionGap,
            pillPaddingV: Theme.overview.pillPaddingV,
            headerHeight: 17,
            captionHeight: 26,
            barExclusiveZone: Theme.bar.exclusiveZone,
            left: Theme.overview.left,
            center: Theme.overview.center,
            right: Theme.overview.right
        };
    }

    function assertEq(actual, expected, msg): void {
        const a = JSON.stringify(actual);
        const e = JSON.stringify(expected);
        if (a !== e)
            throw new Error(msg + ": expected " + e + ", got " + a);
    }

    function assertTrue(cond, msg): void {
        if (!cond)
            throw new Error("Assertion failed: " + msg);
    }

    IpcHandler {
        target: "overview-unit"

        function runAll(): string {
            const M = root.metrics();

            // 1. canonicalGrids
            root.assertEq(OverviewLayout.canonicalGrids(0), [], "canonicalGrids(0)");
            root.assertEq(OverviewLayout.canonicalGrids(-2), [], "canonicalGrids(-2)");
            root.assertEq(OverviewLayout.canonicalGrids(1), [{ cols: 1, rows: 1 }], "canonicalGrids(1)");
            root.assertEq(OverviewLayout.canonicalGrids(3), [{ cols: 1, rows: 3 }], "canonicalGrids(3)");
            root.assertEq(OverviewLayout.canonicalGrids(4), [{ cols: 1, rows: 4 }, { cols: 2, rows: 2 }, { cols: 4, rows: 1 }], "canonicalGrids(4)");
            root.assertEq(OverviewLayout.canonicalGrids(6), [{ cols: 1, rows: 6 }, { cols: 2, rows: 3 }, { cols: 3, rows: 2 }, { cols: 6, rows: 1 }], "canonicalGrids(6)");
            root.assertEq(OverviewLayout.canonicalGrids(9), [{ cols: 1, rows: 9 }, { cols: 2, rows: 5 }, { cols: 3, rows: 3 }, { cols: 5, rows: 2 }, { cols: 9, rows: 1 }], "canonicalGrids(9)");

            // 2. sortOutputs (non-mutating) & outputLabels (1/2/3/4 row, stacked, L-shaped)
            const unsorted = [
                { name: "C", x: 6000, y: 0, width: 2560, height: 1440, scale: 1.5 },
                { name: "A", x: 0, y: 100, width: 2560, height: 1440, scale: 1.5 },
                { name: "B", x: 2560, y: 0, width: 3440, height: 1440, scale: 1.0 }
            ];
            const sorted = OverviewLayout.sortOutputs(unsorted);
            root.assertEq(sorted.map(o => o.name), ["A", "B", "C"], "sortOutputs order");
            root.assertEq(unsorted.map(o => o.name), ["C", "A", "B"], "sortOutputs must not mutate input");
            root.assertEq(OverviewLayout.outputLabels([sorted[0]], M), [""], "labels 1 screen");
            root.assertEq(OverviewLayout.outputLabels([sorted[0], sorted[1]], M), ["Left", "Right"], "labels 2 screens");
            root.assertEq(OverviewLayout.outputLabels(sorted, M), ["Left", "Center", "Right"], "labels 3 screens");
            const fourRow = [
                { name: "O1", x: 0, y: 0, width: 1920, height: 1080, scale: 1 },
                { name: "O2", x: 1920, y: 0, width: 1920, height: 1080, scale: 1 },
                { name: "O3", x: 3840, y: 0, width: 1920, height: 1080, scale: 1 },
                { name: "O4", x: 5760, y: 0, width: 1920, height: 1080, scale: 1 }
            ];
            root.assertEq(OverviewLayout.outputLabels(fourRow, M), ["Left", "Center 1", "Center 2", "Right"], "labels 4 screens");
            const stacked = [
                { name: "Top", x: 0, y: 0, width: 1920, height: 1080, scale: 1 },
                { name: "Bot", x: 0, y: 1080, width: 1920, height: 1080, scale: 1 }
            ];
            root.assertEq(OverviewLayout.outputLabels(stacked, M), ["", ""], "labels stacked");

            // 3. placementKey & parsePlacement (stability + manual move + disconnected fallback)
            const keyBase = OverviewLayout.placementKey(
                { "DP-2": [1, 2, 3], "DP-1": [4, 5, 6], "DP-3": [7, 8, 9] },
                [{ number: 1, output: "DP-2", focused: true }, { number: 4, output: "DP-1", focused: false }],
                sorted.map((o, i) => ({ name: ["DP-1", "DP-2", "DP-3"][i], x: o.x, y: o.y, width: o.width, height: o.height }))
            );
            const keyFocusOnly = OverviewLayout.placementKey(
                { "DP-2": [1, 2, 3], "DP-1": [4, 5, 6], "DP-3": [7, 8, 9] },
                [{ number: 1, output: "DP-2", focused: false }, { number: 4, output: "DP-1", focused: true }],
                sorted.map((o, i) => ({ name: ["DP-1", "DP-2", "DP-3"][i], x: o.x, y: o.y, width: o.width, height: o.height }))
            );
            root.assertEq(keyFocusOnly, keyBase, "placementKey stable on focus change");
            const keyMoved = OverviewLayout.placementKey(
                { "DP-2": [1, 2, 3], "DP-1": [4, 5, 6], "DP-3": [7, 8, 9] },
                [{ number: 4, output: "DP-2" }, { number: 7, output: "GONE-1" }],
                [{ name: "DP-1" }, { name: "DP-2" }, { name: "DP-3" }]
            );
            const parsedMoved = OverviewLayout.parsePlacement(keyMoved);
            root.assertEq(parsedMoved["DP-2"], [1, 2, 3, 4], "manual move follows active output");
            root.assertEq(parsedMoved["DP-1"], [5, 6], "manual move leaves source block");
            root.assertEq(parsedMoved["DP-3"], [7, 8, 9], "disconnected output falls back to block");
            root.assertEq(OverviewLayout.parsePlacement(""), {}, "empty placementKey");

            // 4. computeLayout on 1, 2, 3, 4 screens at scales 1 and 1.5
            for (const scale of [1.0, 1.5]) {
                // 1 screen (9 workspaces -> 3x3 column-major, no header)
                const out1 = [{ name: "M1", x: 0, y: 0, width: 1920, height: 1200, scale: scale }];
                const l1 = OverviewLayout.computeLayout(out1, { M1: [1, 2, 3, 4, 5, 6, 7, 8, 9] }, { width: 1920, height: 1200 }, M);
                root.assertEq(l1.columns.length, 1, "1scr cols@" + scale);
                root.assertEq(l1.columns[0].label, "", "1scr empty label@" + scale);
                const ws1 = l1.columns[0].workspaces;
                root.assertEq(ws1.map(w => w.number), [1, 2, 3, 4, 5, 6, 7, 8, 9], "1scr ws numbers@" + scale);
                root.assertTrue(ws1[0].x === ws1[1].x && ws1[1].x === ws1[2].x, "1scr col0 aligned@" + scale);
                root.assertEq(ws1[3].x, ws1[0].x + ws1[0].width + M.workspaceGap, "1scr col1 gap@" + scale);
                root.assertEq(ws1[6].x, ws1[3].x + ws1[0].width + M.workspaceGap, "1scr col2 gap@" + scale);
                root.assertEq(ws1[1].y, ws1[0].y + ws1[0].height + M.workspaceGap, "1scr row1 gap@" + scale);
                root.assertEq(ws1[0].output.scale, scale, "1scr preserves output scale@" + scale);

                // 2 screens (5/4 split: 2560x1440 + 1920x1200)
                const out2 = [
                    { name: "M1", x: 0, y: 0, width: 2560, height: 1440, scale: scale },
                    { name: "M2", x: 2560, y: 0, width: 1920, height: 1200, scale: scale }
                ];
                const l2 = OverviewLayout.computeLayout(out2, { M1: [1, 2, 3, 4, 5], M2: [6, 7, 8, 9] }, { width: 2560, height: 1440 }, M);
                root.assertEq(l2.columns.map(c => c.label), ["Left", "Right"], "2scr labels@" + scale);
                root.assertEq(l2.columns[1].x, l2.columns[0].x + l2.columns[0].width + M.columnGap, "2scr columnGap@" + scale);
                root.assertTrue(l2.top < l2.columns[0].workspaces[0].y, "2scr header above workspaces@" + scale);
                root.assertEq(l2.columns[0].workspaces.length + l2.columns[1].workspaces.length, 9, "2scr all 9 ws@" + scale);

                // 3 screens (3/3/3 split: 1 column per screen)
                const out3 = [
                    { name: "L", x: 0, y: 0, width: 2560, height: 1440, scale: scale },
                    { name: "C", x: 2560, y: 0, width: 3440, height: 1440, scale: 1.0 },
                    { name: "R", x: 6000, y: 0, width: 2560, height: 1440, scale: scale }
                ];
                const l3 = OverviewLayout.computeLayout(out3, { C: [1, 2, 3], L: [4, 5, 6], R: [7, 8, 9] }, { width: 3440, height: 1440 }, M);
                root.assertEq(l3.columns.map(c => c.label), ["Left", "Center", "Right"], "3scr labels@" + scale);
                root.assertEq(l3.columns.map(c => c.workspaces.map(w => w.number)), [[4, 5, 6], [1, 2, 3], [7, 8, 9]], "3scr physical order@" + scale);
                root.assertEq(l3.columns[1].x, l3.columns[0].x + l3.columns[0].width + M.columnGap, "3scr gap 0-1@" + scale);
                root.assertEq(l3.columns[2].x, l3.columns[1].x + l3.columns[1].width + M.columnGap, "3scr gap 1-2@" + scale);

                // 4 screens (3/2/2/2 split)
                const out4 = fourRow.map(o => Object.assign({}, o, { scale: scale }));
                const l4 = OverviewLayout.computeLayout(out4, { O1: [1, 2, 3], O2: [4, 5], O3: [6, 7], O4: [8, 9] }, { width: 1920, height: 1080 }, M);
                root.assertEq(l4.columns.map(c => c.label), ["Left", "Center 1", "Center 2", "Right"], "4scr labels@" + scale);
                root.assertEq(l4.columns.reduce((acc, c) => acc + c.workspaces.length, 0), 9, "4scr all 9 ws@" + scale);
                for (let ci = 1; ci < 4; ci++)
                    root.assertEq(l4.columns[ci].x, l4.columns[ci - 1].x + l4.columns[ci - 1].width + M.columnGap, "4scr gap " + ci);
            }

            // Secondary output with 0 workspaces: omitted, no phantom column
            const lZero = OverviewLayout.computeLayout(
                [{ name: "A", x: 0, y: 0, width: 2560, height: 1440, scale: 1 }, { name: "B", x: 2560, y: 0, width: 1920, height: 1200, scale: 1 }],
                { A: [1, 2, 3, 4, 5, 6, 7, 8, 9], B: [] },
                { width: 2560, height: 1440 },
                M
            );
            root.assertEq(lZero.columns.length, 1, "0-ws secondary output dropped");
            root.assertEq(lZero.columns[0].workspaces.length, 9, "0-ws primary keeps all 9");

            // 4+ screens each having >= 4 workspaces (exercises multiCount > 3 cap)
            const out3MixRef = [
                { name: "L", x: 0, y: 0, width: 2560, height: 1440, scale: 1.5 },
                { name: "C", x: 2560, y: 0, width: 3440, height: 1440, scale: 1.0 },
                { name: "R", x: 6000, y: 0, width: 2560, height: 1440, scale: 1.5 }
            ];
            const lMany = OverviewLayout.computeLayout(
                fourRow,
                { O1: [1, 2, 3, 4], O2: [5, 6, 7, 8], O3: [9, 10, 11, 12], O4: [13, 14, 15, 16] },
                { width: 1920, height: 1080 },
                M
            );
            root.assertTrue(lMany.scale > 0 && lMany.columns.length === 4, "multiCount > 3 fallback layout");

            // Degenerate computeLayout inputs & small-output workH fallback
            root.assertEq(OverviewLayout.computeLayout([], {}, { width: 1920, height: 1080 }, M), { scale: 0, top: 0, columns: [] }, "empty outputs");
            root.assertEq(OverviewLayout.computeLayout(fourRow, { O1: [1] }, { width: 0, height: 1080 }, M), { scale: 0, top: 0, columns: [] }, "zero width");
            root.assertEq(OverviewLayout.computeLayout(fourRow, {}, { width: 1920, height: 1080 }, M), { scale: 0, top: 0, columns: [] }, "empty placed");
            const tinyOut = [{ name: "T", x: 0, y: 0, width: 200, height: 50, scale: 1 }];
            const lTiny = OverviewLayout.computeLayout(tinyOut, { T: [1] }, { width: 800, height: 600 }, M);
            root.assertTrue(lTiny.scale > 0 && lTiny.columns[0].workspaces[0].height > 0, "workH fallback when height <= barExclusiveZone");
            // Unsorted outputs produce the exact same layout as sorted outputs
            const lUnsorted = OverviewLayout.computeLayout([out3MixRef[2], out3MixRef[0], out3MixRef[1]], { C: [1, 2, 3], L: [4, 5, 6], R: [7, 8, 9] }, { width: 3440, height: 1440 }, M);
            const lSorted = OverviewLayout.computeLayout(out3MixRef, { C: [1, 2, 3], L: [4, 5, 6], R: [7, 8, 9] }, { width: 3440, height: 1440 }, M);
            root.assertEq(lUnsorted, lSorted, "computeLayout invariant to output input order");

            // 5. computeScene: single-pass grouping, Tab order, tiled vs pseudo-tiled vs fullscreen boxes, clipping
            const out3Mix = out3MixRef;
            const layMix = OverviewLayout.computeLayout(out3Mix, { C: [1, 2, 3], L: [4, 5, 6], R: [7, 8, 9] }, { width: 3440, height: 1440 }, M);
            const readCounts = {};
            function makeWin(id, ws, x, y, w, h, extra) {
                readCounts[id] = 0;
                const obj = Object.assign({
                    id: id, title: id, x: x, y: y, width: w, height: h,
                    floating: false, hidden: false, fullscreen: false,
                    area: { x: 0, y: 65, width: ws <= 3 ? 3440 : 2560, height: 1375 }
                }, extra || {});
                Object.defineProperty(obj, "workspace", {
                    enumerable: true,
                    get: function() { readCounts[id]++; return ws; }
                });
                return obj;
            }
            const wins = [
                // Out-of-order across workspaces and coordinates to test grouping + sorting
                makeWin("r_bot", 7, 0, 700, 2560, 740),
                makeWin("c_right", 1, 1720, 65, 1720, 1375),
                makeWin("l_pseudo", 4, 1000, 500, 400, 300),        // < 85% area: must keep validArea (not stretch!)
                makeWin("c_left", 1, 0, 65, 1720, 1375),
                makeWin("r_top_r", 7, 1280, 65, 1280, 635),
                makeWin("r_top_l", 7, 0, 65, 1280, 635),
                makeWin("l_full", 5, 0, 0, 2560, 1440, { fullscreen: true, floating: true }), // fullscreen floating -> fullArea
                makeWin("offscreen", 2, -500, -500, 100, 100, { floating: true }),
                makeWin("ignored_ws", 99, 0, 65, 1000, 1000)
            ];
            let iterPasses = 0;
            const trackedWins = new Proxy(wins, {
                get: function(target, prop, receiver) {
                    if (prop === Symbol.iterator)
                        iterPasses++;
                    return Reflect.get(target, prop, receiver);
                }
            });
            const sc = OverviewLayout.computeScene(layMix, trackedWins);
            // Single-pass proof: `windows` is iterated exactly once (not once per workspace = 9x),
            // and `.workspace` is read in that single grouping pass (QV4 IC transition may read index 0 twice).
            root.assertEq(iterPasses, 1, "single-pass iteration over windows");
            let totalWsReads = 0;
            for (let wi = 0; wi < wins.length; wi++) {
                const id = wins[wi].id;
                totalWsReads += readCounts[id];
                if (wi > 0)
                    root.assertEq(readCounts[id], 1, "single-pass workspace read count for " + id);
            }
            root.assertTrue(totalWsReads <= wins.length + 1, "total workspace reads bounded to single pass (" + totalWsReads + ")");

            // Navigation order: L(4,5,6) -> C(1,2,3) -> R(7,8,9), within each ws: y asc then x asc
            root.assertEq(sc.entries.map(e => e.key), ["l_pseudo", "l_full", "c_left", "c_right", "r_top_l", "r_top_r", "r_bot"], "Tab navigation order");
            // Empty workspace still gets fullArea box
            root.assertEq(sc.boxes[9], { x: 0, y: 0, width: 2560, height: 1440 }, "empty ws box");
            // Pseudo-tiled window is NOT stretched to full workspace thumbnail
            const pseudoEntry = sc.entries.find(e => e.key === "l_pseudo");
            const ws4 = layMix.columns[0].workspaces[0];
            root.assertEq(sc.boxes[4], { x: 0, y: 65, width: 2560, height: 1375 }, "pseudo-tiled keeps validArea");
            root.assertTrue(pseudoEntry.width < ws4.width * 0.25 && pseudoEntry.height < ws4.height * 0.3, "pseudo-tiled not stretched");
            // Tiled workspace (ws 1) fits tiles tightly (y starts at 65, mapped to 0 inside thumb)
            const cLeft = sc.entries.find(e => e.key === "c_left");
            root.assertEq(sc.boxes[1], { x: 0, y: 65, width: 3440, height: 1375 }, "tiled box");
            root.assertTrue(Math.abs(cLeft.x) < 1e-6 && Math.abs(cLeft.y) < 1e-6, "tiled top-left at thumb origin");
            root.assertEq(cLeft.wsScale, 1.0, "center wsScale 1.0");
            root.assertEq(pseudoEntry.wsScale, 1.5, "left wsScale 1.5");
            // Fullscreen floating window uses fullArea
            root.assertEq(sc.boxes[5], { x: 0, y: 0, width: 2560, height: 1440 }, "fullscreen box");
            // Input windows array order is not mutated by computeScene
            root.assertEq(wins.map(w => w.id), ["r_bot", "c_right", "l_pseudo", "c_left", "r_top_r", "r_top_l", "l_full", "offscreen", "ignored_ws"], "computeScene must not mutate input windows");
            // Clipping of a floating window extending outside box & empty scene cases
            const clipSc = OverviewLayout.computeScene(layMix, [
                { id: "clip", title: "clip", workspace: 6, x: -100, y: 0, width: 500, height: 400, floating: true, hidden: false, fullscreen: false, area: { x: 0, y: 65, width: 2560, height: 1375 } }
            ]);
            const clipEntry = clipSc.entries[0];
            root.assertTrue(clipEntry && Math.abs(clipEntry.x) < 1e-6 && Math.abs(clipEntry.y) < 1e-6 && clipEntry.width > 0 && clipEntry.height > 0, "partially out-of-box window clipped cleanly");
            root.assertEq(OverviewLayout.computeScene({ scale: 0, top: 0, columns: [] }, wins), { boxes: {}, entries: [] }, "empty layout scene");
            root.assertEq(OverviewLayout.computeScene(layMix, null).entries, [], "null windows scene");

            // 6. Reactive independence from search `query` & placementKey focus stability
            const _touchLayout = root.probeLayout;
            const _touchScene = root.probeScene;
            const lBefore = root.evalCounters.layout, sBefore = root.evalCounters.scene;
            root.query = "alpha";
            root.query = "beta -gamma";
            root.query = "";
            root.assertEq(root.evalCounters.layout, lBefore, "query must not recompute layout");
            root.assertEq(root.evalCounters.scene, sBefore, "query must not recompute scene");
            // Changing focus only in mockWorkspaces keeps placementKey identical -> no layout/scene recomputation!
            root.mockWorkspaces = [
                { number: 1, output: "DP-2", focused: false, visible: true },
                { number: 4, output: "DP-1", focused: true, visible: true },
                { number: 7, output: "DP-3", focused: false, visible: true }
            ];
            const _touchAgain = root.probeLayout;
            const _touchSceneAgain = root.probeScene;
            root.assertEq(root.evalCounters.layout, lBefore, "focus-only workspace change must not recompute layout");
            root.assertEq(root.evalCounters.scene, sBefore, "focus-only workspace change must not recompute scene");

            // 7. Compositor.boundsFor(outputs) — real Compositor singleton!
            const zero = { x: 0, y: 0, width: 0, height: 0 };
            root.assertEq(Compositor.boundsFor([]), zero, "boundsFor([])");
            root.assertEq(Compositor.boundsFor(null), zero, "boundsFor(null)");
            root.assertEq(Compositor.boundsFor(undefined), zero, "boundsFor(undefined)");
            root.assertEq(Compositor.boundsFor(42), zero, "boundsFor(42)");
            root.assertEq(Compositor.boundsFor([null, { x: NaN, y: 0, width: 100, height: 100 }, { x: 0, y: 0, width: 0, height: 100 }, { x: null, y: 0, width: 100, height: 100 }]), zero, "boundsFor invalid entries");
            root.assertEq(Compositor.boundsFor([{ name: "DP-1", x: 500, y: -200, width: 2560, height: 1440 }]), { x: 500, y: -200, width: 2560, height: 1440 }, "boundsFor single offset output");
            const negPos = [
                { name: "L", x: -2560, y: -360, width: 2560, height: 1440 },
                { name: "C", x: 0, y: 0, width: 3440, height: 1440 },
                { name: "R", x: 3440, y: 200, width: 2560, height: 1440 }
            ];
            root.assertEq(Compositor.boundsFor(negPos), { x: -2560, y: -360, width: 8560, height: 2000 }, "boundsFor negative+positive multi-screen");
            // Filtered subset (e.g. ScreenshotTool or single-screen WorkspaceThumb)
            root.assertEq(Compositor.boundsFor(negPos.filter(o => o.name !== "L")), { x: 0, y: 0, width: 6000, height: 1640 }, "boundsFor filtered subset");
            // Mixed valid + invalid entries: skips invalid and bounds valid ones
            root.assertEq(Compositor.boundsFor([null, { x: 10, y: 20, width: -5, height: 100 }, { x: 100, y: 50, width: 300, height: 200 }]), { x: 100, y: 50, width: 300, height: 200 }, "boundsFor mixed valid/invalid");

            return "PASS";
        }
    }
}
'''


def wait_for(fn, desc, timeout=10, proc=None):
    end = time.monotonic() + timeout
    last = None
    while time.monotonic() < end:
        if proc is not None and proc.poll() is not None:
            raise RuntimeError(f"Process exited early ({proc.returncode}) while waiting for {desc}")
        try:
            v = fn()
            if v:
                return v
        except Exception as exc:
            last = exc
        time.sleep(0.05)
    raise AssertionError(f"Timed out waiting for {desc}: {last}")


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="qs-ov-unit-", dir="/tmp") as tmp:
        work = Path(tmp)
        root = work / "shell"
        for sub in ("config", "services", "modules/overview"):
            (root / sub).mkdir(parents=True, exist_ok=True)
        shutil.copy2(REPO / "config/Theme.qml", root / "config/Theme.qml")
        shutil.copy2(REPO / "services/Compositor.qml", root / "services/Compositor.qml")
        shutil.copy2(REPO / "modules/overview/OverviewLayout.js", root / "modules/overview/OverviewLayout.js")
        (root / "assets").symlink_to(REPO / "assets")
        (root / "shell.qml").write_text(HARNESS)

        rt = work / "r"
        rt.mkdir(mode=0o700)
        env = dict(
            os.environ,
            QT_QPA_PLATFORM="offscreen",
            XDG_RUNTIME_DIR=str(rt),
            XDG_STATE_HOME=str(work / "state"),
            XDG_CACHE_HOME=str(work / "cache"),
            QS_TEST="1",
            NO_COLOR="1",
            NO_AT_BRIDGE="1",
            GIO_USE_VFS="local",
            GVFS_DISABLE_FUSE="1",
        )
        for k in ("SWAYSOCK", "I3SOCK", "HYPRLAND_INSTANCE_SIGNATURE", "WAYLAND_DISPLAY", "DISPLAY", "DBUS_SESSION_BUS_ADDRESS"):
            env.pop(k, None)

        log_path = work / "qs.log"
        proc = None
        try:
            with log_path.open("w") as lf:
                proc = subprocess.Popen(
                    ["dbus-run-session", "--", "qs", "-p", str(root)],
                    env=env,
                    stdin=subprocess.DEVNULL,
                    stdout=lf,
                    stderr=subprocess.STDOUT,
                    start_new_session=True,
                )
            pid = wait_for(
                lambda: subprocess.check_output(["pgrep", "-P", str(proc.pid), "-x", "qs"], text=True).strip(),
                "qs child pid",
                proc=proc,
            )
            wait_for(
                lambda: "target overview-unit" in subprocess.check_output(["qs", "ipc", "--pid", pid, "show"], env=env, text=True),
                "overview-unit IPC",
                proc=proc,
            )
            result = subprocess.check_output(
                ["qs", "ipc", "--pid", pid, "call", "overview-unit", "runAll"],
                env=env,
                text=True,
                timeout=10,
            ).strip()
            assert result == "PASS", f"Unexpected result: {result}\n{log_path.read_text()}"
            assert_clean_log(log_path)
            print(
                "PASS OverviewLayout.js + Compositor.boundsFor: canonicalGrids, sortOutputs/labels, "
                "placementKey stability, 1/2/3/4 screens @1.0 & @1.5, single-pass grouping, Tab order, "
                "query independence, boundsFor edge cases, 0 warnings"
            )
        except Exception:
            if log_path.exists():
                print(log_path.read_text(), file=sys.stderr)
            raise
        finally:
            stop_proc_group(proc)
            unmount_portal_doc(rt)


if __name__ == "__main__":
    main()
