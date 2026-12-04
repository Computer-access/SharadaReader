# Code signing

A signed `SharadaReader.exe` and setup avoid the Windows SmartScreen warning ("Windows
protected your PC") and show the publisher name. `installer.cmd` signs both files through
`sign.cmd` when a certificate is configured; without one the files stay unsigned and the build
still succeeds.

## Free signing for open-source projects: SignPath Foundation

[SignPath Foundation](https://signpath.org) signs releases of open-source projects for free
with its own certificate (the publisher shown is "SignPath Foundation", the product name is
yours). Requirements, in short:

1. The source code is public (for example on GitHub) under an OSI-approved open-source licence,
   and the project is actively maintained.
2. Releases are built from that repository by a CI system (GitHub Actions), not on a personal
   computer, so SignPath can verify that the signed file comes from the published sources.
3. Apply at https://signpath.org/apply with the repository address.

After approval: add the SignPath GitHub Action to the release workflow (a step after
`installer.cmd` that submits `dist\SharadaReader\SharadaReader.exe` and the setup for signing),
following the SignPath documentation for GitHub Actions. The repository's
`.github/workflows/build.yml` already builds and tests on every push and is the starting point.

## Signing with your own certificate

Buy an Authenticode code signing certificate (OV or EV) from a certificate authority, then
before running `installer.cmd` set ONE of:

```
set SHARADA_SIGN_PFX=C:\keys\sharada.pfx
set SHARADA_SIGN_PASSWORD=...
```

or, for a certificate in the Windows certificate store or on a hardware token:

```
set SHARADA_SIGN_THUMBPRINT=<SHA-1 thumbprint>
```

Optional: `SHARADA_SIGN_TIMESTAMP` (default `http://timestamp.digicert.com`). `sign.cmd` needs
`signtool.exe` from the Windows SDK. Never put the certificate or its password into the
repository.
