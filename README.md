# Glossleaf

Glossleaf adds vocabulary hints to English EPUBs and pronunciation hints to Mandarin and Korean EPUBs. It saves the hints in a separate copy of your DRM-free book. Hints appear above the word by default. Choose beside placement to put the gloss in parentheses. The default dictionary runs offline. For model-generated hints, configure a local or cloud provider.

## Install

### Homebrew

Install the command-line tool with Homebrew:

```sh
brew install ben-ranford/tap/glossleaf
```

Homebrew also installs Java and EPUBCheck. Confirm the installation with
`glossleaf --version`, then run `glossleaf annotate --help`.

### Portable desktop archives

The [GitHub releases](https://github.com/ben-ranford/glossleaf-app/releases)
include self-contained archives for Apple Silicon macOS, Intel macOS, Windows
x64, Linux x64, and Linux ARM64. Download the archive for your operating
system, extract it, and start the local browser application:

```sh
# macOS and Linux
./glossleaf-*/browser/glossleaf-browser
```

On Windows, open `glossleaf-*/browser/glossleaf-browser.exe`. The browser
application opens a loopback-only local interface. Each archive also includes
the `cli/glossleaf` command (`cli/glossleaf.exe` on Windows) and its required
runtime resources. Do not separate `browser`, `cli`, and `resources`.

Linux archives are built and tested on Ubuntu 22.04, which has glibc 2.35.
Use them on Ubuntu 22.04 or another Linux system with glibc 2.35 or later.
The portable archives are unsigned. The macOS archives have no notarization
ticket. If an operating-system security prompt blocks launch, use the Docker
or Homebrew instructions. Verify archive downloads against the release
checksums.

### Container image

The Alpine-based image is available for Linux AMD64 and ARM64 at
`ghcr.io/ben-ranford/glossleaf`. This starts the browser interface on a
loopback-only host port.

```sh
docker run --rm -p 127.0.0.1:8765:8765 \
  ghcr.io/ben-ranford/glossleaf:latest
```

Open `http://127.0.0.1:8765`. Choose an EPUB through the browser, then save
the validated download to your output folder.

To build from the Dockerfile, run `docker build -t glossleaf:local .` from the
checkout. Use `glossleaf:local` in place of the published image in these
commands.

For CLI batch conversion, mount the source folder read-only and the destination
folder read-write. Place the source EPUBs directly in `input` before running
this example from macOS or Linux.

```sh
mkdir -p input output
docker run --rm --user "$(id -u):$(id -g)" \
  --mount "type=bind,source=$PWD/input,target=/books,readonly" \
  --mount "type=bind,source=$PWD/output,target=/annotated" \
  ghcr.io/ben-ranford/glossleaf:latest \
  glossleaf annotate --folder /books --output /annotated
```

For a single book, use
`glossleaf annotate /books/book.epub --output /annotated/book.annotated.epub`
as the container command. On Windows with Docker Desktop, omit `--user` and
use absolute Windows paths for the mount sources.

For LM Studio on the Docker host or another computer, follow the
[container network setup](docs/web.md#lm-studio-from-docker).

To annotate new Chaptarr EPUB imports automatically on a private Docker
network, see [Chaptarr import automation](docs/chaptarr.md).

### From source

Use Python 3.11 and put the `epubcheck` executable on your PATH. Check it with `epubcheck --version`. Install Glossleaf from a checkout with `uv tool install --python 3.11 .`. For a new Ubuntu installation, see [Install on Ubuntu](docs/ubuntu.md).

## Use the local web interface

Run `glossleaf-web` and open the address it prints. Choose **Try the Glossleaf sample** or select a DRM-free EPUB. The preview uses the local dictionary by default. Compare the passage and select **Generate and download EPUB**. Save the validated copy under a new name.

The preview uses the same word selections as the download. Line breaks and spacing depend on your reading software. See [running the web interface](docs/web.md) for local network access and temporary file limits.

Open **Advanced hints** to choose a provider route. Choose **Target language** in the reading settings. To use model-generated hints, configure a provider and check the consent box. The LM Studio route lists available models. Select **Use Advanced hints** to send eligible passages to the selected server.

## Annotate a book

The default has no hint count or density limit. For example, add `--max-hints 100` for at most 100 hints per book, or `--density sparse` for about one hint per 150 words. You can combine them. Use `--density unlimited` to override a saved spacing preference. The web interface offers both controls under **Hints**.

```sh
glossleaf annotate book.epub --output book.annotated.epub --profile profiles/reader.toml
```

Glossleaf 1.0 accepts saved profiles with schema versions 1, 2 and 3. Use
your existing profile file with `--profile`.

Leave out `--profile` for above-word hints. Use `profiles/reader-beside.toml` for inline hints. Set `known_words` in a copy of either profile. Use `profiles/reader-level-a1.toml` as a schema 2 example. It adds a `reading_level` from A1 to C2 while keeping level and placement separate. Levelled profiles use the CEFR-J A1–B2 and Octanove C1–C2 word lists, plus Glossleaf’s context-specific words and phrases. A B1 profile considers B2, C1 and C2 vocabulary. See [vocabulary data](docs/data.md).

Save the hint type and target language in a profile like [reader-spanish.toml](profiles/reader-spanish.toml). Define keeps the saved target language for your next translation. Glossleaf annotates qualifying words throughout the book. Use `--placement beside` to put hints after words. Simplified Chinese has an extended offline dictionary. Other languages have local hints for the original vocabulary and can use an explicitly selected provider for additional graded words. The CLI skips unavailable translations.

## Read in another language

If you’re learning Mandarin, choose **Pronunciation** to see tone-marked pinyin above the characters. For example, 银行 reads *yín háng*. For a Korean book, the same mode shows Hangul in Latin letters. Glossleaf reads the language from the EPUB. If the book is labelled incorrectly, add `--source-language zh` or `--source-language ko`.

```sh
glossleaf annotate mandarin.epub --output mandarin.pinyin.epub --hint-type pronunciation
```

If you’re learning English, choose **Define** for a short explanation in English or **Translate** for a hint in your own language. This example adds Spanish hints to English vocabulary above A2.

```sh
glossleaf annotate book.epub --output book.es.epub --level A2 --hint-type translate --language es
```

## Annotate a folder

Give `--folder` the directory containing the source EPUBs. Use a separate
output directory. This example adds Simplified Chinese hints to a folder of
English books for a B1 reader.

```sh
glossleaf annotate --folder "$HOME/Books" --output "$HOME/Books annotated" \
  --level B1 --hint-type translate --language zh-Hans
```

Glossleaf processes EPUBs directly inside the source directory. It accepts
zipped files and expanded `.epub` book directories, including Finder bundles.
Each annotated copy is a regular EPUB file with the source book’s name. It skips existing copies on a rerun. Pass
`--overwrite` to replace them, for example after changing the hint language.
Use `--dry-run --json` to preview the batch without writing books. If a book
fails, Glossleaf reports the filename, continues with the others, and exits
with a nonzero status.

To update existing editions, pass the original EPUB or source folder and its
previous output to `--reprocess`. For example:

```sh
glossleaf annotate --folder "$HOME/Books" --output "$HOME/Books annotated" \
  --reprocess --level B2 --hint-type translate --language zh-Hans \
  --advanced-provider lmstudio --model MODEL_ID
```

In Advanced mode, Glossleaf reuses matching graded and dictionary hints in the
requested language. It asks the model about newly eligible words, missing hints
and previously hinted unlisted words. A model skip removes the old hint. A failed
decision can use a valid previous gloss as a fallback. Offline mode builds the
new selection locally. An existing output must be a Glossleaf edition of the same
source. Missing outputs are created normally. EPUBCheck runs before replacement.
Use `--overwrite` to rebuild all hints, for example when you want a new model to
retranslate every word. Add `--progress` for passage counts on standard error.
With `--json`, the final report on standard output includes `reused_hints`.

Add `--advanced-provider lmstudio` to choose one model for the whole folder.
Local models can process the whole book. To set your own per-book budget, use `request_limit` and `time_limit_seconds` in the profile’s `[advanced]` section. For an unattended run, pass a model ID
from `glossleaf models` with `--model`.

## Advanced contextual hints

### LM Studio

Start the local server in LM Studio and make a chat model available. Run this
command to choose a model and annotate a book at reading level B1.

```sh
glossleaf annotate book.epub --output book.annotated.epub --level B1 --advanced-provider lmstudio
```

The terminal lists the model IDs reported by the server. Enter a number or an
ID. To see the list at any time, run `glossleaf models`. For scripts, use
`glossleaf models --json` and pass the chosen ID with `--model`.

To use LM Studio regularly, save a reader profile and pass it with `--profile`.

```toml
schema_version = 3
reading_level = "B1"

[advanced]
enabled = true
provider = "lmstudio"
```

An optional `model` in that section sets the default choice. If omitted,
Glossleaf uses `GLOSSLEAF_LMSTUDIO_MODEL` as the default. In the terminal,
press Enter to accept an available default. A batch run needs an explicit or
default model. A dry run stays offline.

Glossleaf connects to `http://127.0.0.1:1234/v1`. Set
`GLOSSLEAF_LMSTUDIO_BASE_URL` if the server uses a different port or a private LAN IP address, for example
`http://192.168.1.20:1234/v1`. If server authentication is enabled, set `LM_API_TOKEN`. Use
`GLOSSLEAF_LMSTUDIO_OUTPUT_TOKENS` to change the 512-token limit per reply.

### Provider configuration

Set provider variables on the computer or container running Glossleaf. Choose
the route in the browser, or pass `--advanced --advanced-provider ROUTE` to
the CLI. Use a model or deployment that supports structured JSON output. If
you set a provider in a reader profile, set `enabled = true` in its
`[advanced]` section to opt in.

| Provider | Route | Environment variables |
| --- | --- | --- |
| OpenAI | `openai` | `OPENAI_API_KEY`, `GLOSSLEAF_OPENAI_MODEL` |
| Azure OpenAI | `azureopenai` | `GLOSSLEAF_AZUREOPENAI_ENDPOINT`, `GLOSSLEAF_AZUREOPENAI_DEPLOYMENT`, and one of `GLOSSLEAF_AZUREOPENAI_API_KEY` or `GLOSSLEAF_AZUREOPENAI_ACCESS_TOKEN` |
| Azure Foundry | `foundry` | `AZURE_OPENAI_ENDPOINT`, `GLOSSLEAF_AZURE_DEPLOYMENT`, and one of `AZURE_OPENAI_API_KEY` or `AZURE_OPENAI_ACCESS_TOKEN` |
| Anthropic | `anthropic` | `ANTHROPIC_API_KEY`, `GLOSSLEAF_ANTHROPIC_MODEL` |
| OpenRouter | `openrouter` | `OPENROUTER_API_KEY`, `GLOSSLEAF_OPENROUTER_MODEL`, `GLOSSLEAF_OPENROUTER_PROVIDER` |
| Ollama | `ollama` | `GLOSSLEAF_OLLAMA_MODEL`; optional `GLOSSLEAF_OLLAMA_BASE_URL` (default `http://127.0.0.1:11434`) |
| LM Studio | `lmstudio` | Optional `GLOSSLEAF_LMSTUDIO_BASE_URL`, `LM_API_TOKEN` and `GLOSSLEAF_LMSTUDIO_MODEL` |

For the Azure routes, use the HTTPS resource URL, with an optional
`/openai/v1` suffix. For each cloud route, also set these variables with its
uppercase route ID as `ROUTE`. Prices are integer nano-US dollars.

- `GLOSSLEAF_ROUTE_INPUT_NANOUSD_PER_TOKEN`
- `GLOSSLEAF_ROUTE_OUTPUT_NANOUSD_PER_TOKEN`
- `GLOSSLEAF_ROUTE_NANOUSD_PER_REQUEST`
- `GLOSSLEAF_ROUTE_OUTPUT_TOKENS`

For example, OpenAI requires `GLOSSLEAF_OPENAI_OUTPUT_TOKENS` and its matching
price variables. The default book budget is 1,000,000 nano-US dollars
(US$0.001). Set `GLOSSLEAF_ROUTE_BOOK_COST_LIMIT_NANODOLLARS` to set a
different per-book cap for that route. Choose a cap that covers your
configured model's estimated request cost. The operator cap takes precedence
over the cap in a reader profile.

The local routes have a default output limit of 512 tokens.
Use `GLOSSLEAF_LMSTUDIO_OUTPUT_TOKENS` or `GLOSSLEAF_OLLAMA_OUTPUT_TOKENS` to
change it. In Docker, see the [host network setup](docs/web.md#lm-studio-from-docker)
and use port 11434 for Ollama.

The profile limits requests, time, estimated cost, and source excerpt size for
each book. Use `colloquialisms = true` only when you want provider discovery of
eligible expressions. Glossleaf validates every reply, rejects hints in the wrong
writing system, and omits invalid hints rather than substituting another language.
It sends neither a full book nor EPUB paths to the provider.

Use `--dry-run --json` to inspect the count without writing a book. A JSON report distinguishes `completed`, `dry-run`, `no-hints`, and `failed`. A failed command exits with status 1. If no words qualify, Glossleaf reports zero hints and leaves the destination alone.

Choose a separate output path. An existing file requires `--overwrite`. Glossleaf stages the copy beside the destination and publishes it after EPUBCheck passes. Open the annotated copy in your reader or transfer it yourself.

## Supported input

Glossleaf reads reflowable EPUB 2 and EPUB 3 books with an XHTML reading order. Definitions and translations use English source text. Pronunciation supports Mandarin Chinese and Korean. It writes annotated EPUB 2 books as EPUB 3 so readers can display ruby above the words. It preserves the original book, its reading order and embedded fonts, including fonts that use standard EPUB font obfuscation.

Fixed-layout books, scripted chapters and books with encrypted content are unsupported. Chapters may use a bare HTML doctype. External DTD declarations and custom XML entities are unsupported. Glossleaf skips headings, navigation, links, notes and existing ruby. It refuses a book that it has already annotated.

## Contribute

Install Python 3.11, uv, Java and EPUBCheck. From the repository root run:

```sh
uv sync --frozen
scripts/install-hooks.sh
make ci
```

The local hooks check the staged files. CI repeats the suite on Linux and macOS. Tests enforce a 98% minimum for lines and branches per package. Include a regression test with behavior changes.

See the [release instructions](docs/releases.md) to build, verify and publish a release.
