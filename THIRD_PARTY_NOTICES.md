# Third-party notices

## Portable runtime

Portable archives bundle a minimized Eclipse Temurin OpenJDK runtime built
from Temurin 21.0.13.1+2. It is licensed under GPLv2 with the Classpath
Exception. The archive retains the runtime's `resources/jre/legal/` files.
The matching source archive is
[OpenJDK21U-jdk-sources_21.0.13.1_2.tar.gz](https://github.com/adoptium/temurin21-binaries/releases/download/jdk-21.0.13.1%2B2/OpenJDK21U-jdk-sources_21.0.13.1_2.tar.gz)
with SHA-256
`427e3eaec042f61c93258b5a42c86f3ddbad45a2ba95132dd4a3e3c07414bc8c`.

Portable archives also bundle EPUBCheck 5.4.0. Its
[upstream source](https://github.com/w3c/epubcheck/tree/v5.4.0) is distributed
under the BSD 3-Clause license. The upstream `LICENSE.txt` is copied to
`resources/epubcheck/LICENSE.txt` in each portable archive.

## Reader interface assets

The interface includes IBM Plex Sans and IBM Plex Mono font files under their
SIL Open Font License. Their license files are packaged beside the fonts in
`glossleaf/static/assets/`.

## wordfreq 3.1.1

Glossleaf uses the `wordfreq` package through its public API for offline
frequency ranking. Its code is Apache-2.0. Its bundled data is subject to
CC BY-SA 4.0 and the upstream notice requirements. Releases retain the upstream
notice and attribution for Robyn Speer, OpenSubtitles and SUBTLEX data sources.
The data is a fixed ranking baseline and does not claim current coverage.
Glossleaf does not extract it into a separate list. Distribution retains the
upstream notice, names Robyn Speer, links to the upstream project, states any
modifications, and satisfies the applicable CC BY-SA 4.0 terms.

The complete upstream notice is included at
`src/glossleaf/data/wordfreq-NOTICE.txt`, pinned from
<https://github.com/rspeer/wordfreq/blob/9e033608b2538615fa4424569c18009a5c303376/NOTICE.md>.
Glossleaf depends on the published [wordfreq 3.1.1 package](https://pypi.org/project/wordfreq/3.1.1/).
Portable archives retain the intact upstream `large_en.msgpack.gz` and
`small_en.msgpack.gz` English data files because Glossleaf requests only
English frequency data. They omit the unused language data files; this does
not change the retained attribution or licence terms.

## Frozen Python application

Portable archives retain the exact installed CPython PSF license and the
licence, NOTICE, and COPYING files published in package metadata for
charset-normalizer, ftfy, langcodes, locate, lxml, msgpack, regex, wcwidth,
and wordfreq. They also retain PyInstaller's `COPYING.txt`, including its
bootloader exception. These files are preserved under `resources/licenses/`.

## English vocabulary profiles

The A1–B2 files in `data/levels/` reproduce the headwords and parts of speech
from *The CEFR-J Wordlist Version 1.5*, compiled by Yukio Tono, Tokyo University
of Foreign Studies. Copyright Tono Laboratory at TUFS. Its terms permit research
and commercial use with attribution. The upstream reference records retrieval
from the CEFR-J project on January 20, 2020.

The C1 and C2 files reproduce those fields from *Octanove Vocabulary Profile
C1/C2 Version 1.0*, by Octanove Labs. These two TSV files are adapted material
under [Creative Commons Attribution-ShareAlike 4.0 International](https://creativecommons.org/licenses/by-sa/4.0/).
Glossleaf split the source rows by level and omitted the notes column. The
authors of the profiles do not endorse Glossleaf.

[Pinned source data and terms](https://github.com/openlanguageprofiles/olp-en-cefrj/tree/d4e45b75b38f27b30dfc5c44d8c571aec7e7092f). The retained CEFR-J citation is
"The CEFR-J Wordlist Version 1.5. Compiled by Yukio Tono, Tokyo University of
Foreign Studies. Retrieved from http://www.cefr-j.org/download.html on
1/20/2020."

## Bilingual dictionary

Glossleaf selects short, part-of-speech-matched English and Simplified Chinese
glosses and attested word forms from ECDICT. It packages a subset of the
dictionary for the graded profiles.

[ECDICT source and license](https://github.com/skywind3000/ECDICT/tree/39cfb9672c0906b63569e0453c2e6abfb9ab182a)

MIT License

Copyright (c) 2025 Linwei

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.

ECDICT includes English definitions and word forms drawn from Princeton
WordNet. The [WordNet license](src/glossleaf/data/WORDNET-LICENSE.txt)
is included in the package.

## Chinese Open Wordnet

Simplified Chinese lemmas are aligned with English senses using Chinese Open
Wordnet as distributed in Open Multilingual Wordnet 1.4. Copyright 2013, 2014
Francis Bond and Shan Wang. See the [included license](src/glossleaf/data/COW-LICENSE.txt)
and Shan Wang and Francis Bond, *Building the Chinese Open Wordnet (COW):
Starting from Core Synsets* (2013).

## Mandarin pronunciation data

`src/glossleaf/data/pinyin-unihan.tsv.gz` adapts the Unicode 17.0.0
[Unihan database](https://www.unicode.org/Public/17.0.0/ucd/Unihan.zip).
Glossleaf extracts the first `kMandarin` reading for each character from
`Unihan_Readings.txt` and stores the readings as UTF-8 TSV. Copyright
© 1991–2026 Unicode, Inc. The Unicode License v3 is included in
`src/glossleaf/data/UNICODE-LICENSE.txt`.

`src/glossleaf/data/pinyin-cedict.tsv.gz` adapts
[CC-CEDICT](https://www.mdbg.net/chinese/dictionary?page=cc-cedict) from
the CC-CEDICT contributors, published by MDBG on 2026-12-06 at 07:40:29 UTC.
CC-CEDICT builds on CEDICT, Copyright © 1997, 1998 Paul Andrew Denisowski.
Glossleaf extracts the readings for entries with one Pinyin syllable per Han
character, keeps both traditional and simplified forms, converts tone numbers
to diacritics, deduplicates headwords, and drops definitions and other fields.
The adapted phrase table is available under
[Creative Commons Attribution-ShareAlike 4.0 International](https://creativecommons.org/licenses/by-sa/4.0/).

Run `uv run python scripts/build_pronunciation_data.py Unihan.zip cedict.gz` from
the repository root to regenerate the tables with the upstream archives. The
SHA-256 values for the inputs used here are
`f7a48b2b545acfaa77b2d607ae28747404ce02baefee16396c5d2d7a8ef34b5e` for
`Unihan.zip` and
`464fc64fbd78ce9f8b0278451ff009530f64a88a9171f533921c5f48473dd77b` for
`cedict.gz`. MDBG updates the download when it publishes a new snapshot.
