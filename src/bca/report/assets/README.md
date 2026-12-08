# Vendored report assets

这些文件让报告可以离线打开；来源如下：

| 文件 | 来源 | 用途 |
|---|---|---|
| `echarts.min.js` | npm `echarts@5.5.1` | 图表 |
| `echarts-wordcloud.min.js` | npm `echarts-wordcloud@2.1.0`（ISC） | 词云 |
| `china.json` | DataV `areas_v3/bound/100000_full.json` | 中国省级地图 |
| `world.json` | npm `echarts@4.9.0/map/json/world.json` | 世界国家地图 |

ECharts 使用 Apache-2.0 许可证；地图 JSON 仅用于数据可视化。若要将报告公开发布，
请使用带有审图号的标准地图服务，并遵守相应地图数据的使用条款。
