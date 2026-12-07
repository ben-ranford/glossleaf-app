# Run the web interface

Install Glossleaf and EPUBCheck as described in the [README](../README.md). A
portable release starts this service when you open its browser application. For
a Homebrew or source installation, start the server in a terminal:

```sh
glossleaf-web
```

Open the printed address on the same computer. Press **Ctrl+C** in the terminal to shut the server down. To open the interface on a phone or tablet on your trusted local network, supply the server computer’s private IPv4 address with `--bind`. Open the printed address on the other device. Use `--port` to choose another port. The service uses plain HTTP and anyone who can reach the listener can start a conversion. Keep the listener on a trusted network.

The container image listens inside its container on all interfaces so Docker can
forward it. Publish it only to a loopback host address, for example
`-p 127.0.0.1:8765:8765`, unless you have separately secured the network path.

## Convert a book

1. Select **Try the Glossleaf sample**, drop a DRM-free EPUB on the book chooser, or use the file control. The sample works with the local dictionary.
2. For Mandarin or Korean, select **Pronunciation** under **Hint type**. Choose above or beside placement. Leave **Density** at **Unlimited** and **Maximum hints per book** empty to show all qualifying hints. Set either control to limit hints. Add any words you already know.
3. Compare the original passage with the annotated preview. The hint count covers the whole book.
4. Select **Generate and download EPUB**. Glossleaf applies the previewed selections and validates the result with EPUBCheck. Save the download under a new name.

When you load a book with the keyboard, focus moves to the comparison heading
when the preview is ready. If you move focus or scroll while it loads, the
reader keeps your place. Press **Tab** to reach the download button. In Safari
on macOS, press **Option+Tab** if **Tab** skips buttons.

The reader controls keep the original output settings until you select a
reading level or translation. Choose **Define** for English definitions, or
**Translate** and a target language for translated hints. The target-language
list comes from this local Glossleaf service. It marks choices that work
offline. Define retains your target-language choice for a later translation,
but always renders English hints.

## Optional Advanced hints

Open **Advanced hints** to show the optional provider controls. For LM Studio,
start the server on the same computer or a trusted computer on your network.
Make a chat model available, then open `glossleaf-web`. When **LM Studio** is
the selected provider, the reader lists
its models at startup, even before you choose a book. Switching to **LM Studio**
also loads the list.

Select a model and check the consent box. Choose a book or the sample. Select
**Use Advanced hints** to send eligible short passages to that model.
If the model list is empty, load a chat model and retry. If the reader cannot
reach the server, check its address and authentication, then retry.

For a native install the default address is `http://127.0.0.1:1234/v1`. Set
`GLOSSLEAF_LMSTUDIO_BASE_URL` to use a private LAN IP address or another port. If LM
Studio requires a token, set `LM_API_TOKEN` before starting `glossleaf-web`.
Model discovery sends a request for IDs. Glossleaf sends eligible passages
to the selected server when you click **Use Advanced hints**.

Advanced mode can discover eligible colloquial expressions when the local plan
has no hint. Its request budget and route are retained for the temporary book
after the first Advanced action. To switch providers or models after that,
open the book again. Generate the EPUB only after the Advanced
preview finishes.

If the preview finds zero hints, check the reading level and your known words. The starter dictionary covers a limited set of English words and senses. A book with DRM, a fixed layout or an unsupported language needs a different source edition. If validation fails, the interface shows an error. After a job expires, select the source file again.

### LM Studio from Docker

On the computer running LM Studio, start its server and enable **Serve on
Local Network** if you connect across the network or use Docker Engine on Linux.
Load a chat model. Use a trusted network and set an API token when the server
supports authentication.

Docker Desktop exposes the host as `host.docker.internal`. Pass the address
explicitly to use it with any Glossleaf image that supports Docker networking.

```sh
docker run --rm -p 127.0.0.1:8765:8765 \
  -e GLOSSLEAF_LMSTUDIO_BASE_URL=http://host.docker.internal:1234/v1 \
  -e LM_API_TOKEN \
  ghcr.io/ben-ranford/glossleaf:latest
```

With Docker Engine on Linux, add
`--add-host=host.docker.internal:host-gateway` before the image name.
LM Studio must listen on an address reachable from the container. Leave
`LM_API_TOKEN` unset for a server that uses no token.

If LM Studio runs on a different computer, replace `host.docker.internal` with
that computer's private IP. If LM Studio runs in a separate container, publish
its API port to the Docker host and use the same host address, or attach both
containers to the same Docker network and set the URL to the LM Studio
container's private IP. Select **LM Studio** in Glossleaf and check that the
model list loads before you start Advanced hints.

## Temporary files

The computer running Glossleaf holds each upload in a private temporary directory. By default each EPUB can be up to 64 MiB, with eight stored books and two active operations. An idle book expires after one hour. Normal shutdown removes the temporary directory. A forced termination can leave temporary files in the operating system’s temporary folder. The service keeps no reading history. It sends no book content to a third party unless you explicitly use Advanced hints; then it sends only eligible bounded passages to the selected configured route.

## Check an installation

Open the sample and preview it with hints above the words. Change the placement to beside and check the same passage. Use the keyboard to move through the controls and generate a download. Open the copy in your reader and check both normal and large text. To check a book of your own, repeat with an EPUB you have permission to convert. Run `epubcheck annotated.epub` against the downloaded file if you need a separate validation report.
