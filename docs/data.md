# Vocabulary data

Glossleaf uses `wordfreq==3.1.1` only through `zipf_frequency`. It does not
extract, copy, or publish a derivative frequency list. The package code is
Apache-2.0. Its bundled data requires the notices and attribution recorded in
`THIRD_PARTY_NOTICES.md` when the application is distributed.

`src/glossleaf/data/lexicon-v1.json` contains original Glossleaf English hint
wording. Every entry has a sense guard and publication status. The selector
emits an entry only when its form and context guard match.

The frequency data represents language through about 2021. It is a fixed
ranking input, not a current-language claim.

The first profile schema supports English only. `schema_version` is optional
and defaults to `1`. A supplied unsupported language or schema version fails
clearly.

## Hint locale catalogue

`src/glossleaf/data/hint-locales-v1.json` is the separate, versioned target
language catalogue. It records canonical BCP 47-style tags, native labels,
text direction, and original short glosses by source sense.
`word-translations-v1.json` must cover every published source sense in every
locale. `locale_for()` requires an exact tag and `lookup_translation()` raises
when a sense lacks a local translation. Callers must present that condition
instead of substituting another language or starting a cloud request.

The catalogue includes original draft glosses for the published source senses,
and three nonliteral senses, in 30 languages, with two scripts for Mandarin Chinese. Every entry is
machine-checked for its schema and output safety. Native-speaker review remains
pending. The `offline` field describes local delivery only. A consumer must not
advertise an unreviewed translation path as verified.
Schema version 1 remains the original English dictionary selector. It has no reader-level filter.

## Reading levels

Profiles with a reading level use all 9,935 headword and part-of-speech rows
from CEFR-J v1.5 and Octanove C1/C2 v1.0. Source spelling variants and duplicate
headwords are retained. The six TSV files preserve source order. The level of a
word is the earliest level at which its spelling or an attested inflection occurs.
This conservative rule avoids hinting a familiar word solely because it also has
a rarer meaning. Glossleaf’s original context-specific entries take precedence
and use the estimates in `difficulty-v1.json`.

A B1 reader receives B2, C1 and C2 candidates. At C2 there is no higher band
in these lists. By default, Glossleaf sets no hint count or density limit. Set `density` to `sparse`, `standard` or `dense` to allow roughly one hint per 150, 80 or 35 words read, respectively. Set `max_hints` to a positive integer for a book-wide maximum. Both settings apply together when supplied. Known words and repeated
lemmas suppress candidates. With a contextual provider, Glossleaf also proposes words outside the lists. The provider sees the reader’s level and the passage and decides whether the meaning needs a hint. For example, an everyday compound can be clear from its parts, while a familiar-looking term can have a specialized meaning. The provider can skip a candidate. Word frequency is used only in offline selection.

English definitions and Simplified Chinese equivalents use local glosses when
available. A general dictionary gloss is withheld whenever WordNet records more
than one sense for a spelling, including senses in different parts of speech,
or marks a sense as restricted to a topic, region or usage. Its attested
inflections are withheld with it. An explicitly enabled provider can resolve a
candidate with no local gloss in the requested language. Output drops unresolved
terms. See the [third-party notices](../THIRD_PARTY_NOTICES.md) for data sources
and redistribution terms.

With Advanced enabled, a dry run counts candidates before the provider sees
them. The completed report counts hints that reached the book. Glossleaf processes eligible passages throughout the book. Paid routes enforce their configured cost budget. To set a request count or time budget yourself, use a profile like this one with `--profile`. Each book gets its own budget.

```toml
schema_version = 3
reading_level = "B1"
hint_type = "translate"
language = "zh-Hans"

[advanced]
enabled = true
provider = "lmstudio"
request_limit = 100
time_limit_seconds = 600
```

Schema 2 accepts any language tag in the catalogue. Set `hint_type` to
`translate` to use it. With `define`, Glossleaf remembers the target language
and writes the hint in English.

## Rebuilding the bilingual dictionary

Use ECDICT revision `39cfb9672c0906b63569e0453c2e6abfb9ab182a`, the
[profile revision](https://github.com/openlanguageprofiles/olp-en-cefrj/tree/d4e45b75b38f27b30dfc5c44d8c571aec7e7092f)
and the [WordNet 3.0 corpus archive](https://raw.githubusercontent.com/nltk/nltk_data/550b6625bcef1f2abff2ff770a5a0d272c9c6b2a/packages/corpora/wordnet.zip).
Also download [Open Multilingual Wordnet 1.4](https://raw.githubusercontent.com/nltk/nltk_data/550b6625bcef1f2abff2ff770a5a0d272c9c6b2a/packages/corpora/omw-1.4.zip). The generator looks up Chinese lemmas by the same WordNet sense and part of speech, and omits unconfirmed alternatives.
Run the generator from the repository root with paths to the downloaded files.

```sh
python scripts/build_level_glosses.py \
  --ecdict /path/to/ecdict.csv \
  --omw /path/to/omw-1.4.zip \
  --wordnet /path/to/wordnet.zip \
  --profile /path/to/cefrj-vocabulary-profile-1.5.csv \
  --profile /path/to/octanove-vocabulary-profile-c1c2-1.0.csv
```

Add `--check` to compare both generated files with the packaged copies.

## Korean readings

Glossleaf converts modern Hangul to lowercase Latin letters. It accounts for
regular sound changes within a word, including consonant assimilation in 국민
(*gungmin*) and the linking consonant in 같이 (*gachi*). Compound boundaries,
names and irregular readings can require a dictionary or a speaker’s judgment.
See the [National Institute of Korean Language’s romanization guide](https://www.korean.go.kr/front_eng/roman/roman_01.do).
