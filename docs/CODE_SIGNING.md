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

Already prepared in this repository:
- the README has the **Code signing policy** section (attribution line, team roles) and the privacy
  policy (also `PRIVACY.md`);
- the setup and `SharadaReader.exe` carry the same product name (`Sharada Reader`) and version, both
  from `sharadareader/config.py` (`APP_NAME`, `APP_VERSION`);
- `.github/workflows/build.yml` sends the setup to SignPath on a version tag, and releases the signed
  setup. The step is skipped until the repository variable `SIGNPATH_ORGANIZATION_ID` exists.

Conditions for the team: two-factor sign-in (MFA) for everyone with write access and every SignPath
user, and every release signing request approved by hand in SignPath by an approver (an owner of
Computer-access).

After approval, once:
1. In the SignPath web app: a project with the slug `sharada-reader`; a signing policy `release-signing`;
   an artifact configuration `setup` with the content of `.signpath/setup-artifact-configuration.xml`;
   link the project to this GitHub repository (Trusted Build System: GitHub.com).
2. On GitHub, Settings, Secrets and variables, Actions: secret `SIGNPATH_API_TOKEN` (API token of a
   SignPath CI user) and variable `SIGNPATH_ORGANIZATION_ID`.
3. Make a release with a version tag (for example v3.1.0). Approve the signing request in SignPath.

The Microsoft Store package (MSIX) is not signed here: Microsoft signs it when it is published.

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
