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

1. Choose the sample, drop an EPUB on the book chooser, or use the file control.
2. Set the hint density and choose above or beside placement. Add any words you already know.
3. Compare the original passage with the annotated preview. The hint count covers the whole book.
4. Generate the EPUB. Glossleaf applies the previewed selections and validates the result with EPUBCheck. Save the download under a new name.

The reader controls keep the original output settings until you select a
reading level or translation. Choose **Define** for English definitions, or
**Translate** and a target language for translated hints. The target-language
list comes from this local Glossleaf service. It marks choices that work
offline. Define retains your target-language choice for a later translation,
but always renders English hints.

## Optional Advanced hints

Advanced hints are off by default. Start the local server in LM Studio on the
computer running Glossleaf. Make a chat model available, then open
`glossleaf-web`. When **LM Studio** is the selected provider, the reader lists
its models at startup, even before you choose a book. Switching to **LM Studio**
also loads the list.

Enable **Advanced hints**, select a model, and choose a book or the sample.
Click **Use Advanced hints** to send eligible short passages to that model.
If the model list is empty, load a chat model and retry. If the reader cannot
reach the server, check its address and authentication, then retry.

The default server address is `http://127.0.0.1:1234/v1`. Set
`GLOSSLEAF_LMSTUDIO_BASE_URL` to use another loopback address or port. If LM
Studio requires a token, set `LM_API_TOKEN` before starting `glossleaf-web`.
Model discovery sends a request for IDs. OpenRouter and Foundry send passages
to the selected remote service when you click **Use Advanced hints**.

Advanced mode can discover eligible colloquial expressions when the local plan
has no hint. Its request budget and route are retained for the temporary book
after the first Advanced action. To switch providers or models after that,
open the book again. Generate the EPUB only after the Advanced
preview finishes.

If the preview finds zero hints, try a higher density or a different book. The starter dictionary covers a limited set of English words and senses. A book with DRM, a fixed layout or an unsupported language needs a different source edition. If validation fails, the interface shows an error. After a job expires, select the source file again.

## Temporary files

The computer running Glossleaf holds each upload in a private temporary directory. By default each EPUB can be up to 64 MiB, with eight stored books and two active operations. An idle book expires after one hour. Normal shutdown removes the temporary directory. A forced termination can leave temporary files in the operating system’s temporary folder. The service keeps no reading history. It sends no book content to a third party unless you explicitly use Advanced hints; then it sends only eligible bounded passages to the selected configured route.

## Check an installation

Open the sample and preview it with sparse hints above the words. Change the placement to beside and check the same passage. Use the keyboard to move through the controls and generate a download. Open the copy in your reader and check both normal and large text. To check a book of your own, repeat with an English EPUB you have permission to convert. Run `epubcheck annotated.epub` against the downloaded file if you need a separate validation report.
