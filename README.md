# windy-field

「风迹」风力预报 App 的云端数据源。每 6 小时自动拉取 NOAA GFS 0.25 度逐小时预报（1–120 小时），
裁剪到东亚区域（95–145°E / 10–48°N），打包成二进制 + gzip，发布到 `gh-pages` 分支供 App 直接下载。

- `manifest.json` —— 轮次、网格、每帧字节偏移
- `frames.bin.gz` —— int16 数据块（gzip）

数据来源：NOAA NOMADS / GFS 0.25°（美国政府公开数据，公有领域）。
不做二次分发保证，仅个人使用。
