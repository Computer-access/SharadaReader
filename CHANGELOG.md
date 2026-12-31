# Changelog

All notable changes to Sharada Reader (formerly Odu Reader and Pathaka).
Versions follow [semantic versioning](https://semver.org); dates are release builds.

## 5.4.0 - 2027-01-01

### Added
- **Configure API key** (Voice tab of Save text to audio and Save as DAISY book, one Tab after the
  Synthesizer list): the key, region or address and model of an online voice in a window of its own.
  OK tests the key with the service, loads its voices and saves the key encrypted, also when the audio
  dialog is cancelled afterwards.
- A service without a key says so in the Synthesizer list itself ("ElevenLabs (online), API key not
  configured"), so every screen reader reads it as soon as the focus comes to it. OK and Listen to a
  sample offer to configure the key.
- **IBM Watson Text to Speech** voices (free Lite plan, 10,000 characters a month, with an API key;
  English and other languages, no Indian language).
- **The Applications key (and Shift+F10 or a right click) opens a full menu in the document text**:
  undo, cut, copy, paste, search the web, define, translate, transliterate, read aloud, footnote,
  bookmark, where am I, page image, recognise, correct, and the Format and Navigate commands, with
  their shortcut keys. On a page without text it offers to recognise it; with nothing open, to open
  or scan. The menu opens at the cursor.
- The lists have such a menu too: find results, bookmarks, footnotes and the elements list (go to,
  delete, copy the line or all lines), the files to convert, the lists of boxes to tick, the lists to
  choose from, the text windows and the page image.

### Changed
- **Files open faster.** Measured on the same computer, before and after:
  - a text file of 3.4 MB without blank lines: 36 seconds, now 0.2;
  - a Markdown list of 15,000 items: 19 seconds, now 0.4;
  - a web page with only line breaks (3,000 lines): 9 seconds, now 0.2;
  - a PDF page whose letters are drawn as outlines: 6 seconds, now 0.1; a map: 3.7, now 0.1;
  - a Word file: about a third less.

  A paragraph or a list longer than some pages is shown in pages of the usual size and saved as the one
  paragraph it is. PDF pages with thousands of drawings no longer hold up the search for tables.
- **PDF files and images are read in the background too**, like Word files: the window keeps answering
  the keyboard and the screen reader, and after a second a window with a Stop button shows the
  progress. The next page is read in advance in the background as well.
- **Opening another document or closing one no longer waits for OCR**: while the next page of a
  scanned book was being recognised, the window could stand still for up to half a minute.
- A protected PDF says so when the password was not right.
- **The free voices that need no API key come first** in the Synthesizer list: Microsoft Windows
  voices (OneCore and SAPI 5) and eSpeak NG; then the online services, those with a free allowance
  first. Keys and choices made in 5.2.0 stay as they are.
- The voices of an online service are remembered; they need not be loaded again every time.

### Fixed
- **Find, Find all, next heading, list or table and next footnote** went to the wrong place on another
  page when that page had blank lines or a numbered list: the wrong words were selected.
- **Changing a page** lost the blank lines before its first line when the file was saved. The last list
  item of a page became an ordinary line ("4. text"), and the last line lost its alignment. Two tables
  one below the other became one.
- **Zoom, Font and Preferences** with unsaved changes on the page turned bold lines into headings, or
  small headings into bold lines. A new colour theme counted as a change to save.
- **Markdown**: a short line or one in capitals was taken for a heading and got "##" in the file when it
  was saved; lists inside lists became flat; a line across the page (---), the facts at the top of a
  file and headings underlined with === or --- were lost. Bold text over two lines is bold.
- **RTF**: numbered lists became bullets when the file was opened and saved.
- **Numbered lists keep their numbers.** In a Word file, web page, Markdown or RTF file a list that goes
  on after a paragraph (question 3 after an instruction) or starts with another number began at 1 again;
  in a saved Word file separate lists became one long list. Lists inside lists stay so.
- **Braille, audio, DAISY and plain text**: the numbers of numbered lists from Word, web and Markdown files
  were left out; now they are written and read ("3. ..."). A web page's list items made of paragraphs, as
  Google Docs saves them, are list items.
- Replace all in a scanned book is kept with its recognised pages, like other corrections.
- Replace all in the document view of a long document could take minutes.
- **Convert file into LaTeX**: a text in an Indian script now names a font that has its letters
  (Nirmala UI, or the font for Indian scripts in Preferences); XeLaTeX left those words out before.
- **Transliterate**: the old Kannada letter ೞ, the Kannada jihvamuliya and upadhmaniya signs and the
  Malayalam dot reph were left in their own script. In ISO 15919 two vowels side by side are written
  with a colon as the standard says (प्रउग, pra:uga) and read back as they were.
- **Transliterate from Roman**: ಳ before a consonant or at the end of a word (IAST haḷḷi, tāḷme, bāḷ,
  ITRANS haLLi) was read as the vowel ಌ. Three rare Devanagari letters disappeared; they are kept.
- **Read aloud (F5)** keeps to the language of every page: a voice was chosen for the first page only,
  and an English page after a Kannada one stayed with the Kannada voice. A scanned page whose text is
  still being recognised is waited for; reading ran past it, often to the end of the book.
- **Preferences** fixed the first voice of the computer when OK was pressed, whatever was changed, so
  Read aloud no longer chose a voice for the language. The Voice list now has *Automatic*, and that is
  what stays chosen. If you had pressed OK there before, choose *Automatic* once.
- **Word files**: text in content controls (a table of contents, form fields), in fields (the number
  of a figure), in tracked insertions and in text boxes was missing. Tracked deletions no longer count
  as text, "body text" with an outline level is no heading, and a paragraph taken out of its list is
  no list item.
- **Web pages**: the ends of the lines in the file were shown as line breaks; a link without its end
  swallowed the rest of the page; a table in a table lost text; cells and rows without an end tag, and
  the caption of a table, are read too.
- **Markdown**: a table cell with \| was cut in two, and a # comment in a ``` block became a heading.
- **Save as Word** failed when the text held control characters, as some PDF files do, or when the
  title was longer than 255 characters.
- **Save as plain text** in Windows-1252 wrote a question mark for every Kannada letter; a text that
  does not fit in the chosen encoding is saved as UTF-8.
- **Online voices and online OCR** ask again when the connection is cut off in the middle, and say it
  in plain words if it stays so; one short break stopped the whole book before.
- Replace with a regular expression: a wrong group in the replacement (\\3) showed a program error, and
  Replace all could use the text it had already replaced.
- OCR settings, Chrome, Test named Windows OCR when Chrome's own OCR had read the test image.
- The Applications key and Shift+F10 in the document text opened only the small menu of the text box
  (copy, paste); the menu of Sharada Reader came with the mouse alone.
- **An online voice that stopped half way lost everything it had read** (no internet, or the free
  requests of the day used up), so a long DAISY book could never be finished on a free tier. What was
  read is now kept for 7 days, and the next try goes on from there.
- Listen to a sample froze the window while an online voice answered; it now runs in the background
  and can be stopped.
- A paragraph with only signs ("* * *") stopped the whole book with online voices; it is now a short
  silence.
- An empty folder, or a hidden temporary one, stayed behind when the voice could not be started.
- Fields without a spoken name on the Voice and Files tabs now have one.
- The Kannada and Hindi texts of the online voices were missing from `tools/make_locales.py`, so the
  next run would have deleted them; a test now checks this.
- README, privacy policy and Store texts describe the program as it is now.

## 5.2.0 - 2026-12-22

5.0.0 and 5.1.0 were not released on their own; their changes are part of this release
(5.0.0 is listed below).

### Added
- **Google Gemini voices (Google AI Studio)** for Save text to audio and Save as DAISY book: 30
  voices that find the language of the text by themselves (Kannada, Hindi, Tamil ...). They need a
  Gemini API key from Google AI Studio (the key of Gemini OCR is used when none is typed); on the
  Gemini API free tier they cost nothing, with limits on requests a minute and a day.
- Online voices wait as long as a busy service asks (for example "retry in 20 s" on the Gemini free
  tier) and stop asking when the limit for the day is used up; Stop also ends such a wait.
- **Online voices for Save text to audio and Save as DAISY book:** ElevenLabs, Google Cloud
  Text-to-Speech, Microsoft Azure Speech and Sarvam AI Bulbul, each with your own API key (typed on
  the Voice tab, stored encrypted; Sarvam AI also takes the key of Sarvam AI OCR). *Load the voices of
  this key* lists the voices the key may use; with Automatic, each paragraph is read in its own
  language (Kannada, Hindi, Tamil ...). The offline synthesizers work as before.
- **The page image beside the text** (View, Page image beside the text, Ctrl+Alt+I, or the Page
  image button on the toolbar): the page of a PDF or image file is shown on the left and its text on
  the right, so a sighted user who corrects what OCR read can look at the page and fix the text right
  there. The picture follows the page turns, + and - change its size, 0 fits it to the width, Ctrl
  and the mouse wheel zoom, and Escape goes back to the text. It can be hidden and shown again at
  any time with the same command, and Sharada Reader remembers the choice. The picture is made in
  the background, so a page turn never waits for it; the screen reader stays in the text.
- **Continue button on the toolbar** for OCR that was stopped (OCR, Continue recognition,
  Ctrl+Alt+Shift+O), next to the Stop button.
- **Correct beside the page** (OCR, Correct beside the page, Ctrl+Alt+K): the page image is shown
  beside the text and scrolls along with the cursor, so the printed line is near the line being
  corrected. Ctrl+Alt+Enter marks a page as corrected and opens the next one (recognising it when it
  has no text yet); the page header says whether the page is corrected.
- **Stop correcting and go on later:** Ctrl+Alt+K again stops at any moment. The page reached, the
  pages marked as corrected and the corrections themselves are kept with the book's recognised
  pages, also when the book is not saved as a file. When the book is opened again Sharada Reader
  says where correcting stopped, and Ctrl+Alt+K goes on there.

### Changed
- Corrections to a page read with OCR are kept with its recognised text on the computer (before,
  closing the book without saving brought back the uncorrected OCR text next time).

## 5.0.0 - 2026-12-22

### Changed
- **One editor for every document.** The document view (Edge WebView2) is gone: Word, RTF, HTML,
  Markdown, text, PDF and image files all open in the same editor, a Windows rich edit box like
  WordPad that every screen reader reads as ordinary text, page by page (Ctrl+Page Down /
  Ctrl+Page Up). Ctrl+Shift+E and the setting "Open Word, RTF, HTML and Markdown files in the
  document view" are gone with it.
- **A new look:** the page is a sheet in the middle of the window, with the document's name and
  "Page N of M" above it, a little more space between the lines, and list items indented.

### Added
- **Bold, italic and underlined words** inside a paragraph are shown in the editor and kept when
  the page is edited and saved (before, a page edited in the page view lost them).
- **Numbered lists in the editor** (Format, Numbered list, Ctrl+Alt+N); Enter continues the
  numbering, Enter on an empty item ends the list.
- **Table navigation in the editor:** Ctrl+Alt+Right / Left go to the next and previous cell of the
  row and say the column's header with the text; Ctrl+Alt+Down / Up go to the cell below and above.
- **Braille: "No space before a danda (। and ॥)"** (Braille options, Layout; on at first): the space
  before a danda or double danda is left out, so "रामः । सीता ॥ १ ॥" becomes "रामः। सीता॥ १॥".
- **Convert files with pandoc** (File, Convert files, Ctrl+Shift+M): Word, OpenDocument, RTF, plain
  text, Markdown, HTML, LaTeX, EPUB, reStructuredText, Org, Typst, CSV and more into Word, plain text,
  RTF, OpenDocument, HTML, Markdown, LaTeX, EPUB, reStructuredText, Org, AsciiDoc, Typst, DocBook or
  MediaWiki, one file or many at once, next to the originals or into a folder. PDF files are read by
  Sharada Reader itself. The text can be transliterated into another script on the way. When pandoc
  is not on the computer, Sharada Reader offers to download the official build from GitHub (checked
  with its SHA-256); a pandoc.exe of your own can be chosen too. The setup can bundle pandoc when
  `build.cmd` finds it. RTF files with text in an Indian script use the font for Indian scripts
  (Nirmala UI), and a converted text file gets no title made from its file name.
- **Convert with Sharada Reader in the File Explorer right-click menu** (a setup option): convert a
  file straight into Word, plain text, RTF, HTML, Markdown, OpenDocument, LaTeX or EPUB, or choose
  the format and options. From the command line: `SharadaReader.exe --convert-to docx FILE` and
  `SharadaReader.exe --convert FILE`.
- **Transliterate** (Tools, Ctrl+Shift+Y): the selected text, the page, the whole document or typed
  text in Devanagari, Kannada, Telugu, Tamil, Malayalam, Bengali, Gujarati, Gurmukhi, Odia, IAST, ISO
  15919, Harvard-Kyoto, ITRANS or SLP1, with a live preview; copy it, replace the text in the document
  (bold, italic, headings, lists and tables kept) or save it as a new file.

### Fixed
- **Sharada Reader brings its own liblouis** (the braille translator): `build.cmd` downloads the
  official 64-bit release 3.40.0 (checked with SHA-256) into `data\liblouis`, the setup always
  installs it, and the liblouis inside NVDA is never used, so braille no longer changes with NVDA's
  version.
- **Lines, paragraphs, section breaks and page breaks can be told apart in braille.** Every new line
  of the text starts a new braille line: in a text with one paragraph per line each line is a
  paragraph (cell 3, runover cell 1), short lines together are a verse (cell 1, runover cell 3).
  More blank lines than usual and Word section breaks give a blank braille line, and a line such as
  "* * *" is centred. A form feed in a text file is a page break, Word "next page" sections start a
  new page, and the parts a long text is cut into no longer get print page change lines. A new
  braille page at every print page can be chosen (Braille options, Page numbers).
- **Kannada braille with vowel signs typed in two parts.** Text where ಕೇ, ಕೊ, ಕೋ, ಕೈ or ಕೀ is
  typed as the short vowel sign plus a length mark (as some keyboards and converters write it) gave
  wrong braille; the text is now put into its usual Unicode form (NFC) first. Telugu, Malayalam,
  Tamil, Bengali and Odia gain the same.
- **Braille keeps the spaces between words.** With a braille table that has no rule for a space,
  every word of a BRF ran into the next. Such text is now translated word by word with a blank
  cell between words, and tabs, no-break spaces and other Unicode spaces count as spaces. Braille
  with "no braille pages" (page height 0) no longer overruns a buffer while writing a line.
- **Windows of Sharada Reader and of the programs it opens stay usable** when another program is
  opened: the document view no longer stops drawing itself while another window covers it, the window
  is laid out again and gets the focus back after being minimised and restored, and a program Sharada
  Reader opens (a browser, Word, File Explorer, the e-mail program) comes to the front instead of
  opening behind it.
- A translated message that holds a file name with "&" in it keeps the "&".
- **The window no longer locks up after you switch to other programs.** Two causes are fixed:
  - A message Sharada Reader showed by itself (a new version, an OCR problem, a document view that
    could not open) while another program was in front never got the keyboard. It still blocked the
    main window, so the window took no keys and could not be closed. Such messages now wait until
    you come back. A dialog that is already waiting is brought to the front when you return with
    Alt+Tab or the taskbar.
  - In the document view, a command that arrived while the page was still answering an earlier one
    waited forever, and the whole window froze. It now runs right after that answer, and no wait for
    the page lasts more than a minute.
  - Closing works even when the document view stops answering: Sharada Reader asks whether to close
    anyway.
  - If the window ever stops answering for more than 10 seconds, the log says where it was stuck
    (Help, Save log).

## 4.5.0 - 2026-12-11

### Added
- **bump_version.cmd** raises the version number: it asks for the new number, writes it into
  `config.py`, the C core and this changelog, then commits and pushes to main.
- **Save text to audio** (File menu, in place of Save as audio): a dialog with three tabs. Read the
  whole document, this page, pages from and to, or the selected text. Split into files at chapters, at
  headings up to a level, at every page, every few pages or paragraphs, every few minutes, by file size
  in megabytes, or where a paragraph starts with a text you type; pauses after paragraphs and headings;
  "Page 12" said where a page starts if you like. File names from a pattern (`{book} {n} {total}
  {title} {page} {date}`) with a live preview, digits and first number, a folder of their own, keep or
  replace files that exist, an M3U8 playlist and MP3 tags (title, book, author, track). When stopped,
  the finished files are kept.
- **Voice pitch, eSpeak NG voice variants and Listen to a sample** in the audio and DAISY dialogs.
- **DAISY book details**: title, author, publisher, language, ISBN; the heading level of the
  sections; print page numbers on or off; the folder chosen in the dialog; also a ZIP file.
- **MP3 audio** for Save as audio and Save as DAISY book, with a choice of bit rate (32 to 128 kbit/s;
  64 kbit/s is clear speech at about half a megabyte a minute). WAV is still there.
- **How a DAISY book is split**: by chapters, by headings (as before), by headings of every level, or
  page by page (every print page its own section and audio file, headings kept in the navigation).
  Save as audio can also make one file per chapter or section.
- **Choose the synthesizer and voice** for audio and DAISY books: Windows voices (SAPI 5), Windows
  OneCore voices (the voices of Narrator) or eSpeak NG when it is installed; one voice for the whole book
  or a voice for each paragraph's language; its own speech rate and volume. The choices are remembered.
- **Stop OCR and continue later**: every page OCR reads is kept on disk (a few kilobytes a page). When
  recognition is stopped (Escape, the Stop button, or closing the book), the pages left are remembered;
  OCR, Continue recognition (Ctrl+Alt+Shift+O) reads them, also after the book was closed and opened
  again. A scanned book opened again has its recognised pages at once.
- **Check for updates** (Help menu): asks GitHub for the latest release and, when it is newer, shows
  what's new with Download and install (the setup is checked against GitHub's SHA-256, then started
  after Sharada Reader closes), Open the release page and Skip this version. Preferences, General,
  "Check for updates when Sharada Reader starts" does it by itself, at most once a day; it is off
  until you turn it on. The Microsoft Store version is updated by the Store.

### Changed
- With the voice on Automatic, English text after a paragraph in an Indian script is read with the
  chosen voice again, not with the voice of the Indian language.
- **A smaller download**: PyMuPDF stays below version 2 (about 20 MB; version 2 is 63 MB and adds
  nothing Sharada Reader uses), and Claude OCR calls Anthropic's API directly over HTTPS, like Gemini and
  Sarvam AI, so the anthropic package and its dependencies (about 7 MB) are no longer needed.

### Fixed
- **Blank lines and line breaks** in Word, RTF, text, PDF and other documents: a line break inside a
  paragraph is a real line (screen readers no longer say "vertical tab"), and blank lines (empty
  paragraphs in Word, empty lines in RTF and text files) are shown as empty lines in the page view and
  the document view. Editing keeps each paragraph and its lines; saving a Word document as Word keeps
  its empty paragraphs. A vertical tab or form feed inside a text file is a line break.
- **Large Word files** open several times faster (a file of 30,000 paragraphs in seconds, not about a
  minute) and no longer freeze Sharada Reader: the file is read in the background, and when it takes
  more than a second a window says how far it has got (in per cent) and has a Stop button. The
  document view of a large file is given the time it needs to get ready instead of failing.
- **Document view and page view keep your place**: switching with Ctrl+Shift+E goes to the page the
  cursor is on (no longer back to page 1), the document view opens at the page you were reading, and
  a document closed in the document view opens again at that page.
- **Coming back to Sharada Reader** with Alt+Tab or the taskbar after using another program puts the
  keyboard focus back in the document, also in the document view, so the window no longer seems locked.

## 4.0.0 - unreleased

A major version: many new features since 3.0.0 (the v3.1.0 tag was a release of unchanged 3.0.0 files).

### Added
- **Chrome OCR in one step**: Get Chrome OCR downloads Chrome's OCR library straight from Google's
  update server (checked with its SHA-256) and unpacks it for Sharada Reader. Chrome does not have to
  be opened or installed. Choosing Chrome OCR without it offers the download.
- **More OCR services**: Claude (Anthropic) and Microsoft Azure AI Vision (Read), each with your own key
  (stored encrypted), on their own pages of OCR settings.
- **Better scanning of photos and difficult pages**: uneven light and shadows are evened out, small
  text is enlarged to the size OCR reads best, and a white margin keeps text at the edge. Measured on a
  shaded photo with small text: 41 of 42 words read instead of none; clean pages read as before.
- **Document view, page by page**: a "Page N" line where every page starts (not part of the text).
- **Save as audio (WAV)**: the document read aloud with a Windows voice into one file, one file per
  page, or only this page; with the voice on Automatic, each script gets a voice of its language.
- **Save as DAISY book**: a DAISY 2.02 talking book (full text and full audio) with navigation by
  headings and print pages, for DAISY players such as AMIS, Victor Reader and EasyReader.
- Code signing policy (SignPath Foundation) and privacy policy in the README; the release build sends
  the setup for free signing once the project is approved.
- **Scan with camera** (File menu, Ctrl+Shift+K): photos of pages with a webcam, document camera or a
  phone used as a webcam, through the camera system of Windows (nothing to install). The pages are kept
  in one TIFF file in Documents\Sharada Reader\Camera scans and read with OCR like any image.
- **Is the page in the picture?** Check the page (F5) says whether the whole page is visible, or that
  it is cut off at the left, right, top or bottom, small, too dark, too bright, blurred, or has no
  text. Guide me keeps telling you while you move the page and, when it is in place, captures by itself.
  Every captured photo is checked too.
- Preferences, Images: the camera for scanning, the wait before each photo, and the folder for scans.

### Changed
- **OCR settings, simplest first**: the engines are listed Chrome OCR, Tesseract, then the online
  services (Azure last); the tabs are General, Chrome, Tesseract, Performance, then the services; on
  the General page the resolution and image preparation (used only with Custom) come last.
- **Accurate by default**: the OCR engine is Chrome OCR (Tesseract where its library is missing), with
  the recommended accuracy and the best language models. Older settings are moved over once.

### Fixed
- Text and RTF files: blank lines are shown as real empty lines and line breaks as real lines (screen
  readers said "vertical tab" before); saving the file back keeps them.
- No more surprise "Sharada Reader Error" windows from wxWidgets' own messages (for example "SetFocus
  failed"): they go into the log file. This window also kept the program from closing now and then.
- Release builds on GitHub: the Microsoft Store package failed (a file of python-docx has a name the
  package keeps for itself), which also stopped the release. That file is left out now, the setup is
  released first, and a tag that does not match the version stops the build with a clear message.

## 3.0.0 - 2026-12-01

### Added
- **OCR in the background**: "Recognise in the background (keep reading)" in the Recognise
  pages dialog (on by default; also for the toolbar's OCR all) and "Continue in the background"
  in the progress window. Pages are recognised while you read; a page you go to that is still
  waiting is recognised next; Where am I tells the progress; Escape stops; the end is announced
  without interrupting.
- **Go to page in the document view**: the document's pages are marked, so Go to page
  (Ctrl+Shift+G), next / previous / first / last page work there and the status bar and Where am
  I tell the page. A Go to page button on the toolbar.
- **Footnotes**, so that blind readers know they are there and can read them:
  - Read from Word files (footnotes and endnotes), HTML (note links and footnote sections),
    Markdown (`[^1]` and its definition) and PDF files (small raised numbers or symbols in the
    text and the small notes at the foot of the page; a note is taken only when its reference
    is on the same page).
  - In the text a reference reads as "[1]" (endnotes "[i]"). Opening a document says how many
    footnotes it has; a page turn says "2 footnotes" when the page has some.
  - Navigate menu: **Next footnote** (Ctrl+Alt+F, add Shift for previous) goes to the reference
    and reads the note, **Read footnote** (F8) reads the note of the reference at the cursor,
    **List of footnotes** (Ctrl+F8) lists them all and goes to one. Without a screen reader
    the note is shown in a window.
  - Document view: references are marked as superscript, and the footnotes follow the document
    under a "Footnotes" heading.
  - Saving: real Word footnotes and endnotes (Word shows and numbers them), HTML footnote links
    and a footnotes section, Markdown footnotes; RTF, text and braille get a "Footnotes"
    section at the end; the notes of a PDF page follow that page.
- **Document view (like Word)** for Word, RTF, HTML and Markdown files (View, Document view,
  Ctrl+Shift+E; on by default, Preferences, General). The whole document is shown in the Edge
  WebView2 control with real headings, bulleted and numbered lists, tables and inline bold,
  italic and underline, so NVDA reads and navigates it as in Word (browse mode H, T, L,
  NVDA+F7, Ctrl+Alt+arrows in tables, NVDA+F). Editing with the Format menu, Tab between table
  cells (a new row from the last cell), find and replace with all options, structural
  navigation, where am I, saving. Program keys are passed out of the control; browser keys that
  would reload or leave the page are blocked and every navigation away is refused.
- **Inline formatting kept**: bold, italic and underlined words (not only whole paragraphs) are
  read from Word, HTML and Markdown files and saved to Word, HTML and Markdown; numbered lists
  stay numbered. Headings 4 to 6 (Ctrl+4 to Ctrl+6), numbered list (Ctrl+Alt+N).
- **Lines as in the document**: the lines of PDF, text and Markdown files and of OCR text are
  shown one below the other as in the file, instead of being joined into one paragraph line
  (Preferences, General, "Keep the line breaks of the document"; C core flag
  `SHARADA_AT_KEEP_LINES`, new `sharada_structure_lines_ex`).
- **File types** page in Preferences: choose which file types Sharada Reader opens; the others
  are left out of the Open dialog, refused from recent documents, drag and drop and the command
  line, and removed from the Windows "Open with" menu of the current user.
- **NVDA**: the controller client is looked for in the running NVDA's own folder first, then the
  copy in `lib`.
- **Licence**: GNU GPL version 3 or later (`LICENSE`, licence page in the setup, About box).
- Tests: `tests/docview_check.py` runs every menu command in every state (nothing open,
  document view, page view, text file, PDF, after closing) and checks footnotes and the
  document view; `tests/footnote_samples.py` makes documents with footnotes.

### Fixed
- Closing the program from the document view could be slow or not finish (the Edge control was
  given a new page while it was being closed).
- **Gemini "model no longer available" (404)**: the model is now chosen automatically from the
  models the key may use (newest stable Flash); a retired model is replaced by the one Google
  names and the page is read again. *Choose a model* on the Gemini page lists the key's models.
- **OCR all pages left pages unread**: scanned pages whose text layer is only a page number or
  a watermark are now treated as scanned pages; "Pages without text" uses the same rule; online
  engines wait and ask again on "too many requests" (429) or a busy service (5xx), and Stop
  works while waiting.
- **Arrow keys across pages**: Down on the last line now says the page number and then reads the
  first line of the next page; Up on the first line reads the last line of the previous page
  (the screen reader did not read the new line, because the key press turned the page).

### Changed
- OCR pages dialog: the From and To page boxes appear only for Page range, and "Also recognise
  pages that have their own existing text" only for All pages and Page range.
- Version 3.0.0.

## 2.5.0 - 2026-11-29

### Added
- **Toolbar** for mouse users: Open, Save, Previous and Next page, OCR page, OCR all pages,
  Stop, Quick braille, Read aloud, Bigger, Smaller, OCR settings, Help (View, Toolbar hides it).
- **Mouse wheel page turning**: scrolling on past the end of a page opens the next page (and
  back to the previous one), with "Recognise pages reached by mouse scrolling" in OCR settings,
  General (on by default, like Chrome's PDF reader). Preferences, General can switch it off.
- **New OCR engines** with the user's own API key, stored encrypted:
  - **Google Gemini** (AI vision model).
  - **Sarvam AI** Document AI (Sarvam Vision, 22 Indian languages and English).
- **OCR accuracy** setting: Recommended (best; a page that reads with low confidence is read a
  second time in black and white and the better reading is kept), Fast, or Custom.
- **Kannada and Hindi interface** (Preferences, General, Interface language). Translations live in
  `sharadareader/locale/*.json`; untranslated texts stay in English.
- `BUILDING.md` (developer guide, separate from the user manual), this changelog,
  `docs/CODE_SIGNING.md`, `sign.cmd` (Authenticode signing hook in `installer.cmd`),
  `.gitignore`, `.gitattributes` and a GitHub Actions workflow that builds and tests.

### Changed
- OCR settings reorganised: General, Tesseract (document language first: Auto detected, User
  selected languages - recommended for Indian languages - or one language; the list of languages
  appears only for "User selected"; then the engine and language data), Performance, Chrome,
  Gemini, Sarvam AI, Google Vision.
- Closing the program no longer asks "Exit?"; it only asks whether to save recognised or edited
  text.
- Braille options: the fourth tab is now called "Automatic braille tables".

## 2.0.0 - 2026-11-25

### Changed
- **Renamed to Sharada Reader** everywhere: program, folders (`%APPDATA%\SharadaReader`,
  `C:\Program Files\Sharada Reader`), files and package names. Settings, bookmarks and downloaded
  OCR data of Odu Reader and Pathaka are taken over; the setup replaces older installations.
- Progress windows speak less (text changes at most every two seconds) and have a focused
  **Stop** button (Stop recognition, Stop download, Stop training); Escape also stops.
- OCR, training and the Chrome OCR helper run at lower priority with a core left free, so the
  screen reader never stalls. **OCR settings, Performance** shows the computer's cores and memory
  and recommends a priority and number of cores (Automatic by default).

### Added
- Recognise the **next page in advance** while reading (OCR settings, General).
- **OCR, Stop recognition** (and Escape in the text) stops a running OCR at once.
- Editor: Enter in a list item starts the next item, Enter on an empty item ends the list, Enter
  at the end of a heading continues with normal text.

### Fixed
- "The handle is invalid" errors in the installed program (programs were started with an invalid
  standard input).
- NVDA controller errors (NVDA restarted, RPC errors) no longer show error messages; the client
  is loaded again.
- Very large PDF pages (posters, maps) no longer use hundreds of MB of memory when rendered.

## 1.2.0 - 2026-11-24

### Added
- **Chrome OCR** uses Chrome's own OCR library (Screen AI, the OCR of Chrome's PDF viewer)
  directly: offline, about a second per page, very accurate also for Indian scripts; "Get Chrome
  OCR" helps to download it through Chrome.
- **OCR training**: correct OCR line by line (screen-reader friendly), then fine-tune Tesseract
  (`lstmtraining`); trained models are used automatically.
- **Images**: about 45 image formats (PNG, JPEG, TIFF, WebP, AVIF, JPEG 2000, BMP, GIF, TGA, PSD,
  ICO...), camera orientation, transparency, enlarging small images, turning sideways pages, and
  a Preferences, Images tab.
- Separate **OCR menu**.

### Changed
- Braille options: the main options first (table as one list, cells, lines), layout, page
  numbers and the per-script tables on their own tabs; per-script lists show only that
  language's tables.
- Page turns announce only the result ("Page 5 of 20"), plus "last page" / "first page".
- Tesseract is the default OCR engine again.

### Fixed
- NVDA did not hear page changes: the NVDA controller client is now included.
- Duplicate access keys in menus and dialogs.

## 1.1.0 - 2026-11-22 (Pathaka)

### Added
- **Braille (BRF)** with liblouis: Braille ASCII for Duxbury DBT, embossers and notetakers, or
  Unicode braille; a table per script (Bharati braille, UEB...), braille layout in C (headings,
  alignment, verse, lists, tables, braille and print page numbers). Quick braille (Ctrl+Alt+B).
- Ctrl+S saves an opened .txt, .md or .rtf file into itself, in its own encoding.
- The installer can install for all users (Program Files) or only for the current user.

### Changed
- Renamed from Odu Reader to Pathaka; Tesseract and OCR languages are downloaded on demand
  (setup 191 MB to 38 MB); simpler OCR language settings; shorter menu and dialog texts; the
  arrow-key page turning option moved to Preferences.

## 1.0.0 - 2026-11-20 (Odu Reader)

### Added
- Accessible reader for PDF, Word, RTF, text, Markdown, HTML and images, page by page in a
  native rich edit control (NVDA, JAWS, Narrator), with structure recovery (headings, lists,
  tables), structural navigation, bookmarks, find and replace, editing and saving as Word, RTF,
  HTML, text and Markdown.
- OCR with Tesseract, Google Cloud Vision and Windows OCR; Indian-language accuracy work (script
  models, C purification, automatic script detection), leaving out page numbers and running
  headers, old non-Unicode font detection.
- Speech output, read aloud, low-vision themes and zoom, NSIS installer.
