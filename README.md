# Personal site with private, per-visitor CVs

Static site for GitHub Pages. Public: `index.html`, `assets/`, `data/`, `posts/`. Private: `private/` (git-ignored).

1. Edit `data/site.json` (name, about, posts, public CV) and add posts as Markdown in `posts/`.
2. Edit your master CV and visitor variants in `private/cv-source.json` (never commit this file; it holds the keys).
3. Run `SITE_URL=https://USER.github.io/REPO node build-vault.mjs` (Node 18+). It encrypts every variant into `data/vault.json` and prints each visitor's link.
4. Commit and push. Send each visitor only their own link: `…/#/cv/<id>.<secret>`.

Re-running the script keeps existing links. To revoke a link, remove its variant and rebuild; to be safe, rotate the others too, because old copies of `vault.json` stay valid.
Local preview: `python3 -m http.server` and open http://localhost:8000.
