# RPCortex v2 package repository

Packages for the C++ RPCortex ([RPCortex](https://github.com/dash1101/RPCortex)).
Separate from `repo/`, which serves the MicroPython line and keeps working
unchanged — the two formats have nothing in common beyond the word "package".

## What a v2 package is

One file: a relocatable ELF object with a `.app` extension. The OS loads it at
runtime, relocates it into RAM, resolves its calls against the firmware symbol
table, and runs it. It registers shell commands, which go live immediately and
are swept when it unloads.

There is no archive, no directory layout and no `package.cfg`. The name, the
version and the ABI it was built against travel inside the binary, in an
`RpcAppHeader`, so there is no second place for them to disagree.

## Architecture

Every package is built from one source for two processors (the firmware tree's
`tools/pkgbuild.py` does both at once):

| Build | Where it is | Runs on |
|---|---|---|
| armv6m (Cortex-M0+) | `packages/<name>.app` | every board: ARMv8-M runs ARMv6-M code |
| armv8m (Cortex-M33) | `packages/armv8m/<name>.app` | the RP2350 boards, faster (Thumb-2, hardware divide, the FPU) |
| wasm (WebAssembly) | `packages/wasm/<name>.wasm` | boards that run no ARM code (the ESP32-S3), through the `wasm` runtime; optional, built by the firmware tree's `tools/pkgwasm.py` |

A package is still ONE entry in the index. Its `url`, `sha256` and `size` are the
armv6m build, which is what firmware from before per-target builds installs, so
nothing changes for it. The others are listed in a `builds` string,
`"armv8m:<sha256>:<size>"`, each at `<directory of url>/<target>/<file name>`, and
a board running firmware that reads it downloads only the build it runs best: an
RP2350 the armv8m one, an RP2040 the armv6m one, an ESP32-S3 the wasm one. A plain string rather than nested
objects on purpose: older firmware reads every key and value inside an entry as
the entry's own, nested ones included, so a nested `url` or `sha256` would
replace the real one there.

An armv8m build is stamped with package API 1.34 or later and is refused by
older firmware, and an RP2040 refuses one from its header. `make_index.py`
checks each: the same name and version as the portable build, code that is
ARMv8-M Mainline, and a header that says armv8m. The portable build must be
ARMv6-M, as before; an unreadable architecture is refused (failing closed is the
only safe default when the cost of being wrong is a fault on someone's device).

The `arch` field is a separate question from what a binary contains: it is
which boards the package is **offered** to. It defaults to `armv6m` (a portable
binary runs on every board), and a package narrows it in `meta.json` when it
should not be offered everywhere. Phylax D1 is the case that needs it: it is
position-independent and loads from a flash slot only the RP2350 has, so it is
published as `armv8m` and kept off the RP2040 boards.

The index is written one package per line rather than indented: older firmware
reads at most 16383 bytes of it, and `make_index.py` refuses to write one over
15000.

## Layout

```
index.json      generated — the package list devices fetch
meta.json       hand-written — descriptions and authors, keyed by package name
packages/       the .app files (armv6m), and the .wasm apps
packages/armv8m the same packages built for the RP2350
packages/wasm   the same packages built as WebAssembly, where one exists
make_index.py   rebuilds index.json from packages/
```

## Adding a package

1. Build it with the firmware tree's `tools/pkgbuild.py <app dir>` (or add it
   there via `rpc_add_app`), which makes both builds.
2. Copy the armv6m `.app` into `packages/` and the armv8m one into
   `packages/armv8m/`.
3. Add its description to `meta.json` — and, for a package that only runs on the
   RP2350 (position-independent, loaded from a flash slot), an `"arch": "armv8m"`
   there too, so it is not offered to the RP2040 boards. `minos` and `needs` go
   there as well (below).
4. Run `./make_index.py`.
5. Commit both the `.app` and the regenerated `index.json`.

`./make_index.py --check` verifies the index matches the packages without
writing anything, and exits non-zero if it does not — suitable for CI.

## Index format

```json
{
  "name": "RPCortex Package Repository",
  "format": 3,
  "maintainer": "dash1101",
  "packages": [
    {
      "name":   "greet",
      "ver":    "1.0",
      "desc":   "…",
      "author": "dash1101",
      "abi":    "1.2",
      "arch":   "armv6m",
      "size":   1732,
      "sha256": "…",
      "url":    "https://raw.githubusercontent.com/…/greet.app"
    }
  ]
}
```

`format` distinguishes this from the v1 index at `repo/index.json`. Format 3
adds `builds`, a build per processor (`target:sha256:size`, comma-separated).
Firmware from the v2.0 stable release on reads the number and says so at `pkg update` when a
list is newer than it understands; older firmware ignores it.

`abi` is the API major.minor the package was built against. The OS refuses a
package whose major differs from its own, and refuses a newer minor — that one
may want a symbol the running firmware does not export. `sha256` is over the
whole file, so a truncated download is caught before anything is installed.

### What a package needs of the firmware

Two optional keys say what a package needs beyond a processor it runs on. They
come from `meta.json` and are written only when set:

| Key | Example | Meaning |
|---|---|---|
| `minos` | `"2.0.1130"` | The oldest RPCortex it runs on: MAJOR.MINOR or MAJOR.MINOR.BUILD, as `ver` shows it without the `v` and the label. |
| `needs` | `"tunnel"` | Firmware features it cannot work without, by the names `features` uses, comma-separated (at most 39 characters). `wifi` is refused: a board without Wi-Fi still reaches the network through the bridge. |

Firmware from the v2.0 stable release on checks both, and `abi` too, before downloading:
`pkg install` says what is missing and how to get it, `pkg upgrade` leaves a
newer version it cannot run where it is, and `pkg search` and `pkg info` show the
requirement. Every v2 firmware skips a key it does not know, so an older board
still reads the entry and installs it as before; that is why both are plain
strings. A requirement too long for the board to hold hides the entry rather
than being ignored.

Raise `minos` when a package starts to depend on a fix or a behaviour of a later
build that the package API does not show (a new call is already covered by
`abi`).
