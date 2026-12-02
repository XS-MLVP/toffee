# Coverview

This standalone viewer is built from [Antmicro Coverview](https://github.com/antmicro/coverview/tree/e02e77f9d8db5b69df3b02c9e154217bb03ff339), Copyright (c) 2023–2026 Antmicro. `LICENSE` is the upstream Apache-2.0 license; the pinned revision does not contain an upstream `NOTICE`. `THIRD-PARTY-NOTICES.txt` records licenses and attributions for the bundled code.

Toffee uses the upstream offline ZIP data format. `zip-only.patch` removes optional `.xz` import and its dependency from the browser bundle: `xz-decompress` declares MIT in the published package metadata, but its pinned package and source did not include a copyright and permission notice. ZIP/LCOV import and the normal Coverview UI are retained. The built HTML carries a modification notice; each generated report also embeds the notices and identifies Toffee's data injection.

To update or inspect the build, check out the pinned commit, run `git apply /path/to/zip-only.patch`, install the locked dependencies with `npm ci`, run `npm run build`, then run `python embed.py`. The vendored `index.html` is the resulting `dist/index.html` with the provenance comment prepended. SHA-256: `0a055dd7635536d5a1ab71781c0e40f44afa95b5a871eb4ea391b7495c1d6480`. Node is only used to rebuild the vendored asset, not to install or run Toffee.
