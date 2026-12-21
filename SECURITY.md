# Security

## Reporting a problem

Report it privately on GitHub with **Report a vulnerability** under this repository's Security tab (https://github.com/dash1101/RPCortex-repo/security/advisories/new), or email **support@phylaxlabs.app** with "security" in the subject. Please don't open
a public issue for it. A useful report names the package and its version, the
board and its `ver`, what an attacker needs and what they get, and the steps.

Reports are read by the maintainer, who replies to confirm and keeps the
reporter told how the fix is going. Since boards fetch from `main`, a fixed or
withdrawn package reaches them at their next `pkg update`; the reporter is
credited in the commit unless they would rather not be.

## What counts

- **A package that does what it should not**: reads files it has no business
  reading, sends data somewhere unexpected, or (on a Pico 2 or Pico 2 W) gets out
  of the sandbox.
- **The index and the files disagreeing.** On v2 each download is checked
  against the SHA-256 the index lists for it, and a board refuses a mismatch. A
  way to make a board install something other than what the index names is a
  security problem.
- **A package that passes `pkgcheck` with instructions it refuses**, such as
  direct coprocessor access.

Known and by design:

- The v2 index is trusted because it is fetched over HTTPS, with the certificate
  checked, from this repository. It is not signed; the OS's own system packages
  are, through the signed release lists.
- On a Pico or Pico W a package runs with the OS's own privileges, so installing
  one there means trusting it.
- v1 packages are MicroPython code with the run of the board, as any MicroPython
  program has.

Problems in the OS or in RPCortex Studio go to the same address; their own
SECURITY.md files say what they cover.
