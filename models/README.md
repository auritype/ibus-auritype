# Runtime Models & Assets (Moved Upstream)

Runtime model assets are no longer stored in `ibus-auritype`:

- **Channel-cost table (`channel-cost-v1.txt`)**: lives in
  [`auritype/libauri`](https://github.com/auritype/libauri) and is packaged in
  `libauri-common` (`/usr/share/auritype/models/channel-cost-v1.txt`).
- **4M on-device neural reranker (`auri-rerank-4m`)**: lives in
  [`auritype/auritype-data`](https://github.com/auritype/auritype-data) and is
  packaged separately in `auritype-model-4m` (`Section: non-free/misc`,
  `LicenseRef-AuriRerank-Model`). `ibus-auritype` declares `Recommends:
  auritype-model-4m` so the core IME stays 100% DFSG-free and fails open when
  the model is absent.
