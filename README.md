# Personal website and CV

A static website built with HTML, CSS and vanilla JavaScript. It includes a public profile, Markdown posts and encrypted CV variants with Research and Job layouts. The browser renders the CV, generates its QR code locally and supports A4 printing.

## Local preview

Run `python3 preview.py` and open [the CV page](http://127.0.0.1:8000/#/cv). The preview serves a temporary copy of the public site. Restart it after editing files or rebuilding the vault.

Entering a key manually shows the layout selector. A QR visitor sees the selected layout. This is a display preference, not an authorization boundary.

## Private builds

Keep the plaintext source, access keys and private exports in the ignored `private/` directory. They are intentionally absent from a public checkout. Build locally with Python 3 and the `cryptography` package using `python3 build_vault.py --keep-others`. This preserves unrelated slots. The alternative `node build-vault.mjs` replaces the vault with the variants in the source.

The public site loads encrypted records from `data/vault.json`. The browser decrypts a matching record locally and stores the key in session storage. Historical encrypted records may remain in Git after a rebuild.

## Sharing a CV

Every private QR code contains the access key and layout in its URL fragment. Anyone with the code or printed PDF can open that version. The default local preview points to localhost and cannot be used from another device.

For a shareable PDF, replace the example address with the trusted deployed page, including its subfolder, and run `python3 preview.py --online-page https://example.org/cv/`. The deployed vault must accept the same key. Check the destination before distributing the PDF.

The bundled QR encoder is distributed under [its included license](assets/qr-license.txt).
