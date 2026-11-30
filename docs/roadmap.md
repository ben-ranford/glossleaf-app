# Glossleaf roadmap

The 0.3.0 release brings the wider reader, expanded provider routes and offline
Chaptarr integration to the existing distribution channels. The goal is to
install Glossleaf, produce an EPUB that passes EPUBCheck and run Chaptarr imports
from a published image on a private Docker network.

## Release 0.3.0

| Order | Milestone | Done when |
| --- | --- | --- |
| 1 | Test the release artifacts | All five desktop archives pass smoke tests. Each staged Alpine image passes browser export, authenticated Chaptarr Test, fixture import, EPUBCheck and replay that preserves the source and output. |
| 2 | Document Chaptarr setup | The [Chaptarr guide](chaptarr.md) uses a versioned image and a Compose example that validates. It shows the shared private network, a read-only library mount, a separate output folder and a local-build option. |
| 3 | Publish and verify | GitHub provides Apple Silicon and Intel macOS, Windows x64, Linux x64 and Linux ARM64 archives. GHCR serves the tested Alpine images for AMD64 and ARM64. A clean Homebrew install uses the verified release wheel and produces an EPUB that passes EPUBCheck. |

Complete steps 1 and 2 before promotion. Build the candidate from the approved
`main` commit and publish the same tested artifacts. Update the tap after the
public wheel passes its SHA-256 check. A failed check or a mismatched artifact
stops promotion. Pull requests still require platform and Docker end-to-end
tests and coverage above 98% per module and globally.

## Later decisions

- Use feedback from new readers to decide where to simplify setup and the first export.
- Use reports from Chaptarr library imports to decide whether to support upgrades.
- Revisit desktop signing when the maintainer has signing credentials.
