# Candidate Panel Default Fonts

Alibaba PuHuiTi 3.0 (`AlibabaPuHuiTi-3-55-Regular.ttf` and `AlibabaPuHuiTi-3-55-Regular-L3.ttf`,
total ~30 MiB) are distributed via the `fonts-v1` GitHub Release rather than committed as raw Git
blobs.

Fetch and verify before building packages or running `make dev-install`:

```bash
bash scripts/fetch-fonts.sh
# Mainland China / intranet / offline directory override:
# AURI_FONT_MIRROR=file:///path/to/fonts-v1 bash scripts/fetch-fonts.sh
# Or the unified flat mirror (one directory holding every repo's assets by
# basename; build it with auritype-data's `make export-mirror`):
# AURI_MIRROR=file:///mnt/mirror/auritype bash scripts/fetch-fonts.sh
```

`AlibabaPuHuiTi-3-55-Regular*.ttf` are redistributed unmodified under the Alibaba PuHuiTi 3.0
license (`LicenseRef-Alibaba-PuHuiTi`).
