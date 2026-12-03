# Publish a Glossleaf release

Use a Bash shell with Git, GitHub CLI, Docker with Buildx, `curl`, `jq` and
`sha256sum`. Use the full commit SHA from `main` after the release PR passes the
required checks. Set `VERSION` to the version in `pyproject.toml`, without the
`v` prefix. Set `SOURCE_SHA` to that commit SHA.

## Build and accept the candidate

```sh
gh workflow run release-candidate.yml -f source_sha="$SOURCE_SHA" -f version="$VERSION"
gh run list --workflow release-candidate.yml --event workflow_dispatch
```

Set `CANDIDATE_RUN` to the ID for that dispatch. Open the run and confirm its
source SHA and version. Wait for the workflow to complete.

```sh
gh run watch "$CANDIDATE_RUN" --exit-status
gh run download "$CANDIDATE_RUN" --name "release-candidate-$VERSION" --dir "candidate-$VERSION"
```

The [candidate workflow](../.github/workflows/release-candidate.yml) must pass
source verification, all five desktop jobs, both Alpine jobs and the manifest
job. The Linux AMD64 archive and image must also pass a browser export with
EPUBCheck. Both Alpine jobs compare saved profiles and Chaptarr imports with the
published 1.0.0 images. Keep the run ID and candidate manifest. If a check fails,
fix the cause and run a new candidate from the checked commit.

## Publish and verify

```sh
gh workflow run release-publish.yml -f candidate_run_id="$CANDIDATE_RUN" \
  -f source_sha="$SOURCE_SHA" -f version="$VERSION"
gh run list --workflow release-publish.yml --event workflow_dispatch
```

Set `PUBLISH_RUN` to the ID for that dispatch. Run
`gh run watch "$PUBLISH_RUN" --exit-status`. Confirm the published tag resolves
to the verified source SHA.

```sh
git fetch origin "refs/tags/v$VERSION"
test "$(git rev-parse 'FETCH_HEAD^{commit}')" = "$SOURCE_SHA"
```

Set `CANDIDATE_MANIFEST` to the absolute path of the downloaded candidate
manifest. From a new directory, fetch the public files without credentials.
Verify every artifact against both the manifest and the checksum file.

```sh
set -euo pipefail
url="https://github.com/ben-ranford/glossleaf-app/releases/download/v$VERSION"
for name in release-manifest.json promotion.json SHA256SUMS; do
  curl --fail --location --output "$name" "$url/$name"
done
cmp "$CANDIDATE_MANIFEST" release-manifest.json
jq -e --arg sha "$SOURCE_SHA" --arg version "$VERSION" \
  '.source_sha == $sha and .version == $version' release-manifest.json
jq -r '.artifacts[] | "\(.sha256)  \(.name)"' release-manifest.json | sort > from-manifest
sort SHA256SUMS | cmp from-manifest -
while read -r _ name; do
  curl --fail --location --output "$name" "$url/$name"
done < from-manifest
sha256sum --check from-manifest
```

Compare the image index for the version tag and `latest` with `promotion.json`
at publication. The two public platform digests must match the manifest.
Use a fresh Docker configuration to confirm anonymous pulls for both platforms.

```sh
set -euo pipefail
image="$(jq -r .image promotion.json)"
index="$(jq -r .index_digest promotion.json)"
test "$index" = "$(jq -r .image.candidate.index_digest release-manifest.json)"
for tag in "$VERSION" latest; do
  test "$(docker buildx imagetools inspect --format '{{.Manifest.Digest}}' "$image:$tag")" = "$index"
done
docker buildx imagetools inspect --raw "$image@$index" > public-index.json
(
  export DOCKER_CONFIG="$(mktemp -d)"
  trap 'rm -rf -- "$DOCKER_CONFIG"' EXIT
  for arch in amd64 arm64; do
    platform="linux/$arch"
    expected="$(jq -r --arg platform "$platform" '.image.candidate.platform_digests[$platform]' release-manifest.json)"
    actual="$(jq -r --arg arch "$arch" '.manifests[] | select(.platform.os == "linux" and .platform.architecture == $arch) | .digest' public-index.json)"
    test -n "$actual"
    test "$actual" = "$expected"
    docker pull --platform "$platform" "$image@$actual"
  done
)
```

## Recover a partial publication

Check the Git tag commit, release manifest, asset hashes and versioned image
digests against the candidate. If the existing assets and versioned tags match,
rerun the [publication workflow](../.github/workflows/release-publish.yml) with
the same candidate run ID, source SHA and version while its artifacts remain
available. Resolve any discrepancy in those assets or tags before retrying.

Check `latest` separately. When the versioned image tag already exists, the
workflow leaves `latest` in place on retry. If `latest` differs from the
candidate index, ask the release maintainer to reconcile it after confirming
the checked commit on `main`, the accepted candidate and the intended newest
release. Keep the publish run ID with the candidate record.

## Update the Homebrew tap

Update `Formula/glossleaf.rb` in `ben-ranford/homebrew-tap` with the public
wheel's version, URL and verified SHA-256. Open a tap PR and merge it after the
tap checks pass. In a clean Linux ARM64 Homebrew environment, run
`brew install ben-ranford/tap/glossleaf`. Confirm `glossleaf --version`, annotate
a fixture with the offline dictionary, and run `epubcheck` on the annotated
EPUB. Verify that the source EPUB's checksum is unchanged.
