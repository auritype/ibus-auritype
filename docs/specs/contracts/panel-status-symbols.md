# Panel status symbols

| engine / scheme | simplified | traditional | direct | caps |
|---|---|---|---|---|
| pinyin · full（含简拼） | 简 | 繁 | En | A |
| pinyin · shuangpin | 双 | 雙 | En | A |
| wubi | 五 | 繁 | En | A |

Tooltips：
- full：「简体中文 / 繁体中文」
- shuangpin：「双拼 · 简体输出 / 双拼 · 繁体输出」
- wubi：「五笔 · 简体输出 / 五笔 · 繁体输出」

`panel_status_from_frame(mode, lock_obs, schema=..., pinyin_scheme=...)`；
`schema` 未知时按 pinyin；`pinyin_scheme` 默认 `full`（`"shuangpin"` 才换 双/雙）。
wubi 忽略 `pinyin_scheme`。
