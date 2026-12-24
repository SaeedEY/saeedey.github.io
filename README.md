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

## Docker Compose

Start the [local preview](http://127.0.0.1:8000/#/cv) from a public checkout with `docker compose up -d --build preview`. Only the web files are mounted. Run `docker compose restart preview` after changing those files because the preview takes a snapshot at startup.

The optional owner bot uses `telegram-bot.py` and requires a populated `.env` in the project root. Set `TELEGRAM_TOKEN`, `ALLOWED_USER_ID`, `GITHUB_TOKEN`, `GITHUB_REPO`, `GITHUB_BRANCH` and `SITE_URL`. Compose passes these settings only to the bot. Avoid sharing full Compose configuration or container inspection output because it can contain credentials.

- Preview the menu offline with `docker compose run --rm --build --no-deps bot --preview`.
- Start both services with `docker compose up -d --build`. This starts live Telegram polling. Stop any other instance of the same bot first.
- Check status with `docker compose ps` and stop both services with `docker compose down`.
- For printable QR links, run `docker compose stop preview` and then `docker compose run --rm --service-ports preview --online-page https://example.org/cv/` using your trusted deployment URL.

The bot edits GitHub directly. To preview changes from GitHub locally, synchronize the checkout and restart the preview.

### Bot PDF downloads

In the authorized private chat, send `/pdf` and follow the prompt, send `/pdf` with a key or QR link, or reply to a saved key with `/pdf`. A QR link selects its layout. A bare key uses the saved layout. The bot uses local Chromium and the mounted web assets to render A4 PDFs offline after fetching the encrypted vault. Rebuild with `docker compose up -d --build bot` after dependency changes. Verify both layouts without sending messages using `docker compose exec bot python telegram-bot.py --check-pdf`.

The bot replaces key commands with tap-to-reveal spoilers when Telegram permits deletion. Spoilers remain in chat history. Anyone with the PDF can scan its embedded private QR code.
