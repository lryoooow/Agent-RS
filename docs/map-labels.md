# Map names and roads

The previous World_Boundaries_and_Places raster was disabled by default and
could be covered by uploaded imagery. Its street-scale reference tiles in the
tested Beijing / Guangdong areas were transparent, including the separate
World_Transportation service.

The satellite imagery remains Esri World Imagery (maximum native zoom 18).
The transparent reference overlay uses OpenFreeMap's OpenMapTiles vector tiles:
https://tiles.openfreemap.org/planet . Chinese names take priority, falling back
to each feature's local name. Reference data uses Web Mercator tiles derived from
geographic coordinates, so no GCJ-02 offset is introduced into uploaded imagery.

Names/roads start enabled. The `地名道路` button remembers its setting in
`agent-rs.map-labels.v1`. Zooming reveals towns, streets, water names, mountain
names and selected POIs where the source has data. The overlay does not promise
complete names for every rural road. Names are reference data, not analysis results.

Drawing order, shared by the primary and swipe maps:
satellite → uploaded imagery → analysis results → reference roads/names → ROI/drawing/grid.

The production HTML CSP must allow `https://tiles.openfreemap.org` in `connect-src`
for TileJSON, PBF tiles and glyphs. `deploy/serve.py` is the deployment wrapper
installed at `/etc/agent-rs/serve.py`; the API security policy is unchanged.
MapLibre's compact attribution control exposes Esri and the required
OpenMapTiles / OpenStreetMap credits.

Provider documentation: https://openfreemap.org/quick_start/ and
https://openfreemap.org/ . The public instance requires no account or API key.

## 周边三维建筑

在工作台地图左上角搜索地点，按回车定位，点击搜索框旁的「周边 3D」。默认显示该位置周围 1 公里的建筑。直接在地图上打开可查看地图中心周边。先在二维地图完成「框选」，再点击「周边 3D」则直接查询选区。已有选区也可在三维面板中通过「使用地图框选」切换。半径支持 100–2000 米，矩形每条边最多 4 公里。平移后点击「以地图中心查看」可查询新位置。

对话中可以说“看深圳市民中心周边 500 米的三维建筑”。两个入口打开同一视图。点击建筑可查看高度依据和原始记录，面板中的旋转按钮可改变观察方向。「退出周边 3D」恢复进入前的倾角和朝向。

青绿色建筑使用 OSM 记录中可解析的高度。橙色建筑按地上层数乘以 3 米估算。只有轮廓的建筑保留平面显示。地图显示与选区相交的完整建筑，包括可还原的内院。不同地区的覆盖率和高度资料完整度有所差异。建筑数据使用 ODbL 许可。[OpenStreetMap 版权与署名](https://www.openstreetmap.org/copyright)

完整查询超时时，工作台优先显示同一范围 24 小时内的完整缓存，并标明缓存时间。没有可用缓存时，地图会尝试一次轻量查询，显示已找到的建筑，并提示可能漏掉完全包住选区的大型建筑。点击「重试完整查询」后，当前建筑会保留在地图上，直到新结果返回。

后端通过 Overpass 查询公开建筑几何，默认使用 VK Maps 实例。同一范围 10 分钟内复用完整结果。部署者可通过后端环境变量 `OVERPASS_URL` 指向自己的 Overpass interpreter。浏览器调用平台的 `/api/map/buildings?allow_partial=true`；省略该参数的 API 调用沿用完整查询。轻量结果带有 `coverage: "bbox_only"` 标记。查询只向数据源发送地理范围。[Overpass 数据接口](https://dev.overpass-api.de/overpass-doc/en/full_data/osm_types.html)
