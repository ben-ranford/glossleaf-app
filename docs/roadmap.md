# Glossleaf roadmap

## Release 1.0.0

The 1.0 release focuses on setup, reliability and compatibility. A reader can
start in the browser, try the sample with the local dictionary and download an
EPUB that passes EPUBCheck. An existing installation can reuse its saved profiles
and keep its Chaptarr library and annotated copies.

| Order | Milestone | Release check |
| --- | --- | --- |
| 1 | Simplify the first export | Test sample and own-book exports in the browser. Check keyboard navigation and focus at phone and desktop widths. Keep provider controls available under Advanced hints. |
| 2 | Test upgrades from 0.3.0 | Convert an EPUB with saved profiles for schemas 1, 2 and 3. Replay an import against a Chaptarr copy created with 0.3.0 and verify that both the source and the copy are preserved. |
| 3 | Verify release candidates | Require platform and Docker end-to-end checks and coverage above 98% per module and globally. Test all five desktop archives and the staged Alpine images for AMD64 and ARM64. |
| 4 | Publish and verify installs | Publish the tested archives on GitHub and images on GHCR. Update the Homebrew tap from the verified release wheel. Run a clean tap install and validate its EPUB output. |

Build the candidate from the approved `main` commit. Promote the same
artifacts after the checks pass. Use the [browser setup](web.md) and the
[Chaptarr setup and upgrade steps](chaptarr.md) to verify the packaged release.

## Release 0.3.0

The [0.3.0 release](https://github.com/ben-ranford/glossleaf-app/releases/tag/v0.3.0)
introduced the wider reader, expanded provider routes and offline Chaptarr
import support on the existing release channels.

## Later decisions

- Use reports from Chaptarr library imports to decide whether to support upgrades.
- Revisit desktop signing when the maintainer has signing credentials.
