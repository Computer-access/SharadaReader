# Building Sharada Reader

This guide is for developers. The user manual is in `docs/user_manual.html` (F1 in the app).

Sharada Reader is a wxPython application with a C core (`native/`, compiled with GCC into
`build/sharada_native.dll`). Everything is driven by command files in the project folder; each
can be double-clicked or run from a command prompt.

## Requirements

| What | Version | Where |
|---|---|---|
| Windows | 10 or 11, 64-bit | |
| Python | 3.10 or newer, 64-bit | https://www.python.org |
| GCC (MinGW-w64) | any recent | MSYS2: `pacman -S mingw-w64-x86_64-gcc` |
| NSIS 3 (installer only) | 3.x | `winget install NSIS.NSIS` |

`build.cmd` finds GCC on the PATH or in `C:\msys64\mingw64`, `C:\msys64\ucrt64`,
`C:\msys64\clang64`, `C:\mingw64`, `C:\w64devkit`, `C:\TDM-GCC-64` or `C:\Strawberry\c`.

## Command files

| File | What it does |
|---|---|
| `build.cmd` | Creates `.venv` (with the system site packages), installs `requirements.txt`, compiles `build\sharada_native.dll` and `build\test_native.exe`, downloads liblouis (the official 64-bit release, checked with SHA-256) to `data\liblouis` and the NVDA controller client to `lib\`. `build.cmd native` compiles only the C code. |
| `test.cmd` | Builds when needed, runs the C tests (`build\test_native.exe`) and the Python tests (`tests\test_python.py`). |
| `run.cmd` | Starts Sharada Reader from the sources (drop a document on it to open it). |
| `build_test_run.cmd` | Build, test and run in one go. |
| `installer.cmd` | Build, test, `SharadaReader.exe` with PyInstaller (`installer\sharadareader.spec`), optional code signing (`sign.cmd`), then `dist\SharadaReader-<version>-setup.exe` with NSIS (`installer\sharadareader.nsi`). `installer.cmd notest` skips the tests. |
| `sign.cmd` | Signs files with signtool when a certificate is configured (see `docs\CODE_SIGNING.md`). |
| `clean.cmd` | Deletes `build` and `dist` (`clean.cmd all` also deletes `.venv`). |

Set `SHARADA_NOPAUSE=1` to stop the command files from waiting for a key at the end.

## What is not in the repository

These are fetched or copied by the build, or downloaded by the app itself:

- `data\liblouis\` - liblouis 64-bit DLL and braille tables (LGPL). `build.cmd` downloads the
  release named in it (`LIBLOUIS_VERSION`, checked with `LIBLOUIS_SHA256`) with
  `tools\get_liblouis.ps1`, and replaces an older copy or one taken from NVDA. Sharada Reader never
  uses NVDA's liblouis. Without it braille export is disabled and `installer.cmd` stops.
- `lib\nvdaControllerClient64.dll` - NVDA controller client (LGPL), copied from the
  `accessible_output2` Python package by `build.cmd`.
- `data\Tesseract-OCR\`, `data\tessdata\` - the Tesseract engine and language data. The app downloads
  them on demand (OCR menu, OCR settings, Tesseract). Developers can also use an installed Tesseract.
- Chrome OCR uses the Screen AI library that Google Chrome downloads into
  `%LOCALAPPDATA%\Google\Chrome\User Data\screen_ai`; it is never copied or shipped.

## Layout

```
native/include/sharada_native.h   public C API of the core
native/src/*.c                     C core: export, RTF import, structure analysis, search,
                                   Indian-script clean-up, image preparation, DPAPI, braille
native/tests/test_native.c         C unit tests
sharadareader/                     Python application
  app.py                           main window, menus, toolbar, OCR jobs
  editor.py                        page view (rich edit control)
  dialogs.py                       all dialogs
  importers.py, exporters.py       open and save documents
  braille.py                       liblouis translation and BRF files
  i18n.py, locale/*.json           interface languages (English, Kannada, Hindi)
  speech.py                        NVDA, JAWS and SAPI output
  ocr/                             OCR engines: tesseract.py, chrome_ocr.py + screenai.py,
                                   cloud.py (Gemini, Sarvam AI), google_vision.py,
                                   training.py (Tesseract fine-tuning), base.py
tests/                             Python tests and Indian-language test pages
tools/                             benchmark, translation helpers
installer/                         PyInstaller spec, NSIS script, icon/version generator
docs/                              user manual, code signing guide
```

## Tests

`test.cmd` runs everything. Single Python tests:

```
.venv\Scripts\python -m unittest tests.test_python.BrailleTests -v
```

Environment variables: `SHARADA_SKIP_GUI=1` skips the GUI test, `SHARADA_GOOGLE_KEY=<key>` also
tests Google Vision. Tests that need Tesseract, liblouis or Chrome OCR are skipped when those are
missing.

## Translations

The interface texts are English in the code and are translated at run time by
`sharadareader/i18n.py` from `sharadareader/locale/<lang>.json`. To add or correct translations,
edit the table in `tools/make_locales.py` and run it. `tools/collect_texts.py` lists every
interface text. A new language needs an entry in `i18n.LANGUAGES` and a `<lang>.json`.

## Versions

The version is `APP_VERSION` in `sharadareader/config.py`; `installer\prepare.py` puts it into the
exe, and `SHARADA_VERSION` (from `build\version.cmd`) into the setup. Keep `SHARADA_VERSION` in
`native/src/sharada_common.c` (`SHARADA_VERSION` define) the same. Record changes in `CHANGELOG.md`.

To raise it, run `bump_version.cmd` on main (or `bump_version.cmd 4.6.0`). It asks for the new
number, writes it into `config.py`, `sharada_common.c` and the top heading of `CHANGELOG.md`
(`tools/bump_version.py`), then commits and pushes. Then make a GitHub release with the tag
`v4.6.0`: the build checks that the tag and `APP_VERSION` agree and attaches the setup.
