# Build the SDK manual

Use Python 3.12. Run these commands from the repository root.

```sh
python -m pip install markdown-it-py==4.4.0 mdurl==0.1.2
python website/build.py
python -m http.server 17492 --bind 127.0.0.1 --directory build/pages
```

Open [the preview](http://127.0.0.1:17492/).

Edit README.md and docs/*.md in the SDK. The builder reads the SDK
version from pyproject.toml and checks the links inside the site.
The download links point to GitHub Releases and PyPI.

For GitHub Pages, select GitHub Actions as the publishing source in
the repository settings. Publish a GitHub release with a tag that matches
the package version, for example `v0.2.0b1`. A published prerelease also
updates the manual. A pull request only builds the site.

For a release that predates the workflow, run **Release documentation**
on main. Enter its published tag. This replaces the current Pages site.
The workflow uses the templates from main and the manual from that tag.

GitHub Pages requires no Freenet node or signing key. Keep all private
keys outside the checkout and the build output.
