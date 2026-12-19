# 发布 ibus-auritype

先确认上游 Release 已存在且资产齐全：

- libauri：`LIBAURI_TAG` 上有目标架构的 deb，以及 `.fc42` rpm（amd64）。
- auritype-data：`AURITYPE_DATA_PACKAGES_TAG`（`data-v*`）上有对应版本的
  deb/rpm，且 `SHA256SUMS` 列出这些文件。原始词库/模型 tag 只给运行时用。

## 步骤

1. 更新 `packaging/upstream-pins.env`。
2. `bash scripts/set-version.sh X.Y.Z-N "变更说明"`（同步 VERSION、IBus XML、
   debian changelog、rpm %changelog）。
3. `bash scripts/check-version.sh`，确认 `main` CI 全绿（含 rpm-smoke）。
4. 推送 tag `vX.Y.Z-N`。tag 必须与 `VERSION` 完全一致，否则 Release workflow
   在构建前失败。Release workflow 构建 amd64/arm64 deb、amd64 fc42 rpm、
   vendored tarball，publish job 用 softprops 创建 Release。
5. 未产生 Release 的失败 tag 可以在修复后移动；已发布的 tag 不要移动。

RPM 目前只有 amd64/fc42：libauri 尚未发布 arm64 RPM。

## 签名、SBOM 与 attestation

publish job 会为每个 Release 生成 `ibus-auritype-sbom.spdx.json`，用
`RELEASE_SIGNING_KEY` secret 对 `SHA256SUMS` 做 SSH 签名（`SHA256SUMS.sig`，
命名空间 `auritype-releases`），并为全部资产生成 build-provenance
attestation。验证方法见根目录 `SIGNING.md`。手工补发资产时同样要重签
`SHA256SUMS` 并重新上传 `.sig`。

## tag 命名（决策记录）

tag 采用 `vX.Y.Z-N`，其中 `N` 是 Debian 修订号、与 deb/rpm 版本号完全
对应。这是既定方案，不再变更：改名需要同步改上游 pins、fetch 脚本与
`check-version.sh`，收益为零。已发布的 tag 视为不可变。
