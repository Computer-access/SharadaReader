# Sharada Reader (ಶಾರದಾ ರೀಡರ್)

**An accessible document reader for blind, low-vision and sighted readers**, with OCR for
Indian languages and braille output. Version 4.0.0. Formerly "Odu Reader" and "Pathaka".

Sharada Reader opens PDF, Word, RTF, text, Markdown, HTML and image files and shows their text
page by page in a native Windows text control that NVDA, JAWS and Narrator read well. Scanned
pages and photos are read with OCR, including Sanskrit, Hindi, Kannada, Telugu, Tamil, Malayalam
and other Indian scripts. Documents can be saved as Word, RTF, HTML, text, Markdown or braille
(BRF for Duxbury DBT and embossers).

## Highlights

- **One editor for every document**: Word, RTF, HTML, Markdown, text, PDF and image files open in a
  Windows rich edit box that NVDA reads as ordinary text, with headings, lists, tables and bold or
  italic words; editing with formatting.
- **Footnotes** of Word, HTML, Markdown and PDF files: announced, read with F8, next with
  Ctrl+Alt+F, all in a list with Ctrl+F8, kept when saving (real Word footnotes).
- **Reading**: page by page, headings, lists and tables recovered; move by heading, table, list,
  paragraph or bookmark; page turns announced ("Page 5 of 20"); arrow keys and the mouse wheel
  continue to the next page; read aloud; themes, zoom and a toolbar for sighted users.
- **OCR engines**: Tesseract (offline, downloaded on demand), Chrome OCR (Chrome's own offline
  OCR), Google Gemini, Sarvam AI and Google Cloud Vision (online, your own API key).
- **Indian languages first**: automatic script detection, script models, C purification of the
  text, page numbers and running headers left out, old non-Unicode fonts detected. On the test
  pages the character error rate fell from 5.6 % to 0.1 %.
- **Accuracy and comfort**: a Recommended accuracy mode that reads difficult pages twice, the
  next page recognised in advance, OCR at a priority that keeps the screen reader smooth, Stop
  buttons everywhere, OCR training from your own corrections.
- **Braille**: liblouis translation (Bharati braille, UEB and about 250 tables), braille page
  layout, BRF files and Quick braille.
- **Audio and DAISY talking books** (MP3 or WAV) with the free Windows voices or eSpeak NG, or with
  online voices (IBM Watson, Google Gemini, Google Cloud, Microsoft Azure, Sarvam AI, ElevenLabs;
  your own API key).
- **Convert files** with pandoc (Word, text, RTF, LaTeX, HTML, Markdown, EPUB and more), also from
  the File Explorer right-click menu, and **transliterate** text between Indian scripts and Roman
  schemes (IAST, Harvard-Kyoto, ITRANS and others).
- **Interface** in English, Kannada and Hindi.

## Converting documents to braille (BRF)

Sharada Reader turns any document it can open into a **Braille Ready File (.brf)**, ready for
Duxbury DBT, braille embossers, braille notetakers and braille displays. This works for Indian
languages too, including printed books that are first read with OCR:

1. Open the document: PDF, Word, RTF, text, Markdown, HTML, or a scanned page or photo
   (read with OCR).
2. Choose **File, Braille, Braille options and save** (or **Quick braille** to use the last
   options at once).
3. Choose the braille table and the page layout, then save the `.brf` file.

What it does:

- **Translation with liblouis**, the braille translator also used by NVDA and JAWS, with about
  250 tables. The **Automatic** table chooses the code for every part of the text: Kannada text
  gets Kannada **Bharati braille**, Devanagari gets Sanskrit, Hindi or Marathi braille, English
  gets **Unified English Braille** grade 2, and so on. A mixed Kannada-English page is therefore
  brailled correctly without changing tables.
- **Braille page layout** following the usual braille formats: headings by the braille standard
  (level 1 centred, level 2 in cell 5), the braille page number at the bottom right (or top
  right, or none, from any start number), the print page number at the top right of every
  braille page, footnotes collected in a "Footnotes" section at the end.
- **BRF output**: American Braille ASCII, a form feed after every page (needed by Duxbury and
  embossers), upper- or lower-case braille ASCII. Instead of BRF it can also write Unicode
  braille text (.txt) that shows the dots.
- In Duxbury DBT open the file with File, Open, file type **"Braille Ready Format"**.
- The options are remembered; File, Save as also offers "Braille Ready File (*.brf)".

liblouis is installed with Sharada Reader (setup part "braille translator").

## Getting Sharada Reader

Run `SharadaReader-4.0.0-setup.exe` and choose "all users" (Program Files) or "only for me". The
user manual is in the Start menu and opens with F1.

To build it yourself, see **[BUILDING.md](BUILDING.md)**: in short, install Python and GCC, then
double-click `build_test_run.cmd`; `installer.cmd` makes the setup.

## Documentation

- [User manual](docs/user_manual.html) - how to use every feature (F1 in the program)
- [BUILDING.md](BUILDING.md) - building, testing, translations, layout of the code
- [CHANGELOG.md](CHANGELOG.md) - what changed in every version
- [docs/CODE_SIGNING.md](docs/CODE_SIGNING.md) - signing the program and the setup

## Code signing policy

Free code signing provided by [SignPath.io](https://about.signpath.io), certificate by
[SignPath Foundation](https://signpath.org).

- Committers and reviewers: [members of Computer-access](https://github.com/orgs/Computer-access/people)
- Approvers: [owners of Computer-access](https://github.com/orgs/Computer-access/people?query=role%3Aowner)

Only setup files built by GitHub Actions from the source code in this repository are signed. Every signing
request is approved by hand by an approver. The Microsoft Store version (MSIX) is signed by Microsoft.
Details: [docs/CODE_SIGNING.md](docs/CODE_SIGNING.md).

## Privacy policy

This program will not transfer any information to other networked systems unless specifically requested by
the user or the person installing or operating it. Documents, recognised text and camera photos stay on your
computer; online OCR, downloads and web searches happen only when you choose them. See
[PRIVACY.md](PRIVACY.md).

## Licence

Copyright (C) 2026 the Sharada Reader contributors.

Sharada Reader is free software: you can redistribute it and/or modify it under the terms of the
GNU General Public License as published by the Free Software Foundation, either version 3 of the
License, or (at your option) any later version. It is distributed in the hope that it will be
useful, but WITHOUT ANY WARRANTY; see [LICENSE](LICENSE) for details.

## Third-party components

wxPython, PyMuPDF (AGPL-3.0, compatible with the GPL-3.0), python-docx, Pillow and pywin32 (Python packages); Tesseract OCR and its
language data (Apache 2.0, downloaded on demand); liblouis and its tables (LGPL 2.1+); the NVDA
controller client (LGPL 2.1); pandoc (GPL 2.0 or later), a separate program that is bundled
when the build finds it or downloaded on demand; Chrome's Screen AI library is used from the user's Chrome
installation and is never shipped.

## ಕನ್ನಡದಲ್ಲಿ

ಶಾರದಾ ರೀಡರ್ PDF, Word, ಪಠ್ಯ ಮತ್ತು ಚಿತ್ರಗಳನ್ನು ಪುಟ ಪುಟವಾಗಿ ಓದಲು ನೆರವಾಗುವ ಸುಲಭಲಭ್ಯ ತಂತ್ರಾಂಶ.
ಸಂಸ್ಕೃತ, ಕನ್ನಡ, ಹಿಂದಿ ಸೇರಿದಂತೆ ಭಾರತೀಯ ಭಾಷೆಗಳ OCR ಮತ್ತು ಬ್ರೈಲ್ (BRF) ಸೌಲಭ್ಯಗಳಿವೆ. ಇಂಟರ್ಫೇಸ್
ಕನ್ನಡದಲ್ಲೂ ಲಭ್ಯ: Tools → Preferences → General → Interface language. pandoc ಬಳಸಿ ಕಡತಗಳನ್ನು
ಬೇರೆ ವಿನ್ಯಾಸಕ್ಕೆ ಪರಿವರ್ತಿಸುವ (ಬಲ-ಕ್ಲಿಕ್ ಮೆನುವಿನಿಂದಲೂ) ಮತ್ತು ಪಠ್ಯವನ್ನು ಬೇರೆ ಲಿಪಿಗೆ ಲಿಪ್ಯಂತರಿಸುವ
ಸೌಲಭ್ಯಗಳೂ ಇವೆ.
