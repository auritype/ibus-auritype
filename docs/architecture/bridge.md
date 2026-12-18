---
metadata-version: "1"
title: AuriType IMEs for iBus Framework on Linux
kind: architecture
authority: informative
status: active
owner: platform
traces-to:
  - docs/architecture/ui-native-panel.md
---

# AuriType IMEs for iBus Framework on Linux




## Components

The AuriType IMEs consists of three architectural components:

### 1. IBus Framework

The Linux input method framework that provides the platform-level IME integration environment.

### 2. AuriType IBus Bridge

The platform-specific bridge between IBus and the AuriType Runtime Library.

It translates IBus events and platform state into the AuriType Runtime ABI, and translates runtime outputs into IBus-compatible actions and presentation.

The bridge contains no input-method semantics and does not make runtime state-transition decisions.

### 3. AuriType Runtime Library


The platform-independent runtime library that implements AuriType's input semantics, state management, inference pipeline, lexical processing, candidate intelligence, and lifecycle behavior.

It is exposed to platform bridges through a stable foreign-function interface (C-ABI).

## Architectural Relationship

```text
┌───────────────────────────────┐
│        IBus Framework         │
│      Linux Input Platform     │
└───────────────┬───────────────┘
                │
                │ Platform Events / State
                ▼
┌───────────────────────────────┐
│     AuriType IBus Bridge      │
│      Platform Adapter         │
│                               │
│  IBus ↔ AuriType Runtime ABI  │
└───────────────┬───────────────┘
                │
                │ C-ABI
                ▼
┌───────────────────────────────┐
│   AuriType Runtime Library    │
│                               │
│  Kernel / State / Policy      │
│  Input / Decoder / Lexical    │
│  Ranking / Memory / AI        │
│  Render / Lifecycle           │
└───────────────────────────────┘
```

## Architectural Boundary

The architectural boundary is:

> **Platform-specific integration belongs to the Bridge; platform-independent IME semantics belong to the Runtime Library.**

The Bridge adapts the platform.

The Runtime interprets the input-method semantics.

The IBus Framework remains the platform's host environment.

## Java on Wayland

GNOME Wayland does not start `ibus-x11`. JetBrains IDEs on XWayland speak XIM (`XMODIFIERS=@im=ibus`) and block in `XFilterEvent` until `ProcessKeyEvent` returns, which requires `IBUS_ENABLE_SYNC_MODE=1` inside the `ibus-x11` process. The user unit `auritype-xim.service` probes the `@server=ibus` selection (the name in `XMODIFIERS=@im=ibus`) with libxcb and starts `/usr/libexec/ibus-x11` when that selection has no owner. It does not pass `--kill-daemon` (that flag stops `ibus-daemon` when the bridge exits). `environment.d` publishes `XMODIFIERS`, `GTK_IM_MODULE`, `QT_IM_MODULE` and `IBUS_ENABLE_SYNC_MODE`. The bridge process sets the sync variable as well. Candidate presentation does not probe window geometry on the key-return path. `auri-doctor --repair-xim` enables the unit. `--enable-jbr-wayland` is a separate, explicit edit of JetBrains `idea64.vmoptions`.

## Candidate Presentation

Candidates are presented exclusively by the self-drawn candidate panel process `auritype-panel`, connected to the Bridge over the [Panel Protocol](../specs/protocols/panel-protocol.md). The Bridge MUST NOT call IBus `update_lookup_table`, `show_lookup_table`, `hide_lookup_table` or `update_auxiliary_text`. Anchoring, font configuration and the fault model are specified in [`ui-native-panel.md`](ui-native-panel.md); decision records are [ADR-0001](../governance/adr/0001-native-candidate-panel.md), [ADR-0002](../governance/adr/0002-wayland-relative-caret.md) (relative caret is not a root coordinate) and [ADR-0003](../governance/adr/0003-session-anchor-lock.md) (session anchor lock and HUD).



## Commit Delivery

The Bridge owns how a Runtime `Commit` reaches the host. Three rules follow from measured
behaviour of terminal clients (VS Code integrated terminal, `xterm.js`):

1. **One commit per key, delivered unchanged.** The Bridge MUST NOT split `你好：` into
   `你好` + `：`, and MUST NOT defer any part of it to a later event-loop turn. `xterm.js`
   writes an IME commit into a hidden `textarea` value and reads it back from a
   `setTimeout(0)` callback in `CompositionHelper._finalizeComposition`. A second write
   before that callback runs replaces the first, so the earlier fragment is lost (`你好：`
   collapsed to `：` in the field).
2. **Nothing touches the host preedit around the commit.** The preedit surface is
   suppressed for the whole composition (the panel is the only presentation), so by the
   time a commit is delivered there is no host preedit to clear. Emitting
   `update_preedit_text("")` or `hide_preedit_text` right after `commit_text` clears the
   `textarea` before the client reads it; the commit itself already ends the composition.
3. **Shift belongs to the IME while a composition is active.** If the host receives the
   `Shift` key-down that precedes `Shift+;`, the commit issued right after it is dropped
   entirely (`nihao：` produced nothing, while `nihao，` — same commit path, no Shift —
   worked). The Bridge therefore consumes `Shift_L`/`Shift_R` press *and* its matching
   release while the engine reports a non-empty preedit. The events still reach the
   Runtime unchanged, so Shift-tap mode switching and `shift_pressed_alone` are untouched;
   only the "consumed by IBus" return value changes.

Clause commits that leave a residual composition (`remaining` preedit) still clear the
host preedit *before* committing, because that mirrors "the old composition is gone".

Diagnostics: `commit delivered chars=N` records each delivered commit by length only
(never by text); `key trace keyval=… disp=… mode=… preedit_in=N preedit_out=M` (DEBUG, `AURI_DEBUG=1`)
records one line per key press so a lost composition can be located to the exact keystroke.
