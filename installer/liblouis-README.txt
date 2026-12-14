liblouis - braille translator and back-translator
=================================================

Sharada Reader uses liblouis to translate text into braille (File, Braille).
This folder holds liblouis.dll (64-bit, the official release from github.com/liblouis,
version in VERSION.txt) and the braille tables (tables\), among
them the Bharati braille tables for Kannada, Sanskrit, Hindi, Marathi, Telugu,
Tamil, Malayalam, Bengali, Gujarati, Punjabi and Odia, and Unified English Braille.

liblouis is free software: you can redistribute it and/or modify it under the
terms of the GNU Lesser General Public License, version 2.1 or (at your option)
any later version. The braille tables carry their own licence notes (mostly
LGPL 2.1 or later) at the top of each table file.

Home page and source code: https://liblouis.io  -  https://github.com/liblouis/liblouis

Sharada Reader always uses this copy, not the liblouis inside NVDA, so its braille
stays the same when NVDA is updated. You may replace liblouis.dll and the tables
folder with a newer 64-bit release of liblouis; Sharada Reader loads them at start-up.
