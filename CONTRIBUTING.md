# Contributing to the RPCortex package repository

This repository holds the packages and the indexes every RPCortex board reads.
Boards fetch from `main` directly, so a merge here is a release: every board is
offered what is merged the next time it runs `pkg update`. Pull requests are
welcome, and are reviewed with that in mind.

## The licence first

The repository is source-available, not open source ([LICENSE](LICENSE)).
Contributions are accepted under its section 5: whoever submits one gives the
author a permanent, royalty-free right to use, change and distribute it as part
of RPCortex, and confirms it is theirs to give. Code copied from elsewhere needs
a licence that allows that, and a note saying where it came from.

## Where things go

| What | Where |
|---|---|
| A package that will not install, fails its checksum or misbehaves | [Issues](https://github.com/dash1101/RPCortex-repo/issues/new/choose), the package form |
| An idea for a package | Issues, the package idea form |
| A question | [Discord](https://discord.gg/hcEWwSNDBa) |
| A security problem | Email, never an issue: [SECURITY.md](SECURITY.md) |
| The source of a v2 package (`os/apps/`), or the OS | [RPCortex](https://github.com/dash1101/RPCortex) |

## Adding or updating a v2 package

[repo-v2/README.md](repo-v2/README.md) has the details. In short:

1. Build it with the OS repository's `tools/pkgbuild.py <app directory>`, which
   makes the armv6m and armv8m builds with the same checks the index makes.
2. Put the armv6m `.app` in `repo-v2/packages/` and the armv8m one in
   `repo-v2/packages/armv8m/`.
3. A new package gets its description and author in `repo-v2/meta.json`.
4. Run `repo-v2/make_index.py`. It runs every package through the OS's
   `tools/pkgcheck.py` (from a checkout named `RPCortex-v2` beside this one, or
   `--pkgcheck <path>`) and refuses to write an index while one is refused.
   `--check` verifies without writing.
5. Commit the `.app` files and the regenerated `index.json` together.

The version is read from the package itself, so an update must carry a higher
version than the one in the index, or no board is offered it. A package that
needs newer firmware says which in the commit message (`firmware 2.0.971+`).

## Adding or updating a v1 package

1. Change the source in `repo/packages/<name>/`, and raise `pkg.ver` in its
   `package.cfg`.
2. Rebuild the archive: `python3 repo/make_pkg.py repo/packages/<name> -o repo/packages`
   (needs `mpy-cross`: `pip install mpy-cross`).
3. Raise the same version in the package's entry in `repo/index.json`. Both must
   move, or no board is offered the update.
4. For Phylax D1, `python3 repo/tests/phylaxd1/run_all.py` runs its host tests.

## Pull requests

- One package, or one change, per pull request.
- Say which boards it was tried on, and anything that only a board can show and
  was not tried.
- Commit messages name the package and its new version, and what changed
  (`htop 1.4: a Swp meter`).

## Conduct

[CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md) applies in issues, pull requests and the
Discord.
