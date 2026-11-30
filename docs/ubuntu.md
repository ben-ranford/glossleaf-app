# Install on Ubuntu

These steps install Glossleaf from a source checkout on Ubuntu 24.04. Run the commands from the directory that contains `pyproject.toml`.

Install Java and the download tools. On a machine with a root shell, omit `sudo`.

```sh
sudo apt-get update
sudo apt-get install -y ca-certificates curl openjdk-21-jre-headless python3-venv unzip
```

Install the EPUBCheck release used by the test suite in your user account.

```sh
mkdir -p "$HOME/.local/bin" "$HOME/.local/share/glossleaf"
curl -fL --output "$HOME/.local/share/glossleaf/epubcheck.zip" \
  https://github.com/w3c/epubcheck/releases/download/v5.4.0/epubcheck-5.4.0.zip
(
  cd "$HOME/.local/share/glossleaf" &&
  echo '33350c61038e71dfb3d45a76aed04bf5481e6d5500cb780f6e98db8bbd15a28c  epubcheck.zip' | sha256sum -c - &&
  unzip -qo epubcheck.zip
)
cat > "$HOME/.local/bin/epubcheck" <<'SH'
#!/bin/sh
exec java -jar "$HOME/.local/share/glossleaf/epubcheck-5.4.0/epubcheck.jar" "$@"
SH
chmod +x "$HOME/.local/bin/epubcheck"
export PATH="$HOME/.local/bin:$PATH"
epubcheck --version
```

Install uv in a virtual environment, then use it to install the Python 3.11 application.

```sh
python3 -m venv "$HOME/.local/share/glossleaf/uv"
"$HOME/.local/share/glossleaf/uv/bin/pip" install uv==0.6.10
"$HOME/.local/share/glossleaf/uv/bin/uv" tool install --python 3.11 .
glossleaf annotate --help
```

Keep `$HOME/.local/bin` on your PATH in new terminals. Run `glossleaf-web` and open the local address it prints. Select **Try the sample**, compare the passage, then generate the annotated copy. To use your own DRM-free English EPUB from the command line, run this command.

```sh
glossleaf annotate book.epub --output book.annotated.epub --level A1 --density dense
```
