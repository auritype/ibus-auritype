# 打包缓存的唯一清单。路径相对 packaging/（dpkg-buildpackage 的源码根）。
# 仓库根 `make clean` 直接 make -f 本文件，不解析 debian/rules（后者依赖 dpkg 的 default.mk）。
# debian/rules 的 override_dh_auto_clean 复用同一份 PACKAGING_CACHES。

PACKAGING_CACHES := \
	debian/.cargo-target \
	debian/.panel-target \
	debian/.cargo-home \
	debian/tmp

.PHONY: clean-cache

clean-cache:
	rm -rf $(PACKAGING_CACHES)
