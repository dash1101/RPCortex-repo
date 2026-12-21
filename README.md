# RPCortex Package Repository

[RPCortex](https://github.com/dash1101/RPCortex), the OS ·
[RPCortex Studio](https://github.com/dash1101/rpcortex-studio), the computer's side ·
**RPCortex-repo**, the packages ·
[rpc.phylaxlabs.app](https://rpc.phylaxlabs.app)

Every package hosted for RPCortex, and the index devices read to find them. A
board fetches straight from this repository's `main` branch, so what is merged
here is what every board is offered next.

There are two independent lines. They share nothing but the word "package": a
v1 package is a MicroPython archive, a v2 package is a compiled relocatable
object, and neither device can read the other's index.

| | OS | Index | Packages |
|---|---|---|---|
| **v2, Vela II** | [RPCortex](https://github.com/dash1101/RPCortex), C++ | `repo-v2/index.json` | `repo-v2/packages/*.app` (and `armv8m/`, `*.wasm`) |
| **v1, Vela** | [RPCortex-OS](https://github.com/dash1101/RPCortex-OS), MicroPython | `repo/index.json` | `repo/packages/*.pkg` |

All of them can be browsed, and installed from a browser over USB, at
[rpc.phylaxlabs.app/packages](https://rpc.phylaxlabs.app/packages).

## v2: Vela II

`repo-v2/index.json` is the default repository, compiled into the firmware, so
nothing has to be added:

```
pkg update
pkg search
sudo pkg install <name>
```

A board downloads only the build it runs best: the armv8m build on a Pico 2 or
Pico 2 W, the portable armv6m one on a Pico or Pico W, and a WebAssembly app
anywhere the `wasm` package runs. [repo-v2/README.md](repo-v2/README.md) covers
the format, how the index is generated and what it takes to add a package.
Package sources live in the OS repository, under `os/apps/`, and writing one is
in its [PACKAGES.md](https://github.com/dash1101/RPCortex/blob/main/PACKAGES.md).

## v1: Vela

From the RPCortex shell, with Wi-Fi up:

```
pkg repo add https://raw.githubusercontent.com/dash1101/RPCortex-repo/main/repo/index.json
pkg update
pkg available
```

Each package's source is beside its `.pkg` in `repo/packages/`, and
`repo/make_pkg.py` builds the archive. A new version changes `pkg.ver` in the
package's `package.cfg` and its entry in `repo/index.json` together, or no board
is offered it. The package format is documented at
[rpc.phylaxlabs.app/PackageDev](https://rpc.phylaxlabs.app/PackageDev).

## Problems and contributions

A package that will not install, fails its checksum or misbehaves goes in
[the issues](https://github.com/dash1101/RPCortex-repo/issues/new/choose);
security problems go by email ([SECURITY.md](SECURITY.md)), and questions to
[Discord](https://discord.gg/hcEWwSNDBa). [CONTRIBUTING.md](CONTRIBUTING.md)
covers adding or updating a package.

---
*RPCortex by [dash1101](https://github.com/dash1101). Proprietary and
source-available, © 2026, all rights reserved. See [LICENSE](LICENSE).*
