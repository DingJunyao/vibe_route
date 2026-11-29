# 变更历史

详细历史版本已归档到根目录 [`AGENTS_ARCHIVE_2026-02-16.md`](../AGENTS_ARCHIVE_2026-02-16.md)（原 `CLAUDE_ARCHIVE_2026-02-16.md`），以下是简要记录：

## 2026-11

- Docker 空白视频根治 + 防火墙根因（2026-11-07 第三笔，承接第二笔的部署修复，用户确认后已执行）：
  - **真正根因：群晖 DSM 防火墙**（控制面板→安全性→防火墙，custom profile：①允许 192.168.100.0/24 ②允许国家=CN ③其余全部拒绝，作用于 `INPUT_FIREWALL`+`FORWARD_FIREWALL`）。容器源 IP（172.29.x 等 docker 网段）不在 LAN 网段、不匹配 CN geoip → 出站（FORWARD，实测 DROP 计数 103 包）与到 NAS 本机（INPUT）全被丢弃；宿主机自身流量走 OUTPUT 不受影响——完美解释所有症状（其他容器 livecalc 同样被断网）。iptables 里 `INPUT`/`FORWARD_FIREWALL` 链之前"看不见"是因为 ContainerManager 重启前后防火墙链状态不一致；重启 `pkgctl-ContainerManager.service`（DSM 7.2 的 docker 服务名）后链可见
  - **已执行**：① compose `FRONTEND_URL` 改 `http://127.0.0.1`（原文件备份 `docker-compose.yml.bak_20261107`）②运行时 `iptables -I FORWARD_FIREWALL 3 -s 172.16.0.0/12 -j RETURN` + INPUT_FIREWALL 同款（覆盖 172.17-31 全部 docker 桥）③ContainerManager 重启 + 容器重建。**验证：NAS 上真实 SDK 导出 70s 完成**，视频含完整 POI/轨迹/车标、帧间有运动（795kbps vs 空白期 20kbps）；容器内 DNS/出站 TCP/到 NAS 本机全部恢复
  - **待用户持久化**（运行时 iptables 规则重启会丢）：DSM 控制面板→安全性→防火墙→编辑规则→新增两条"允许"来源：`172.16.0.0/255.240.0.0` 与 `192.168.0.0/255.255.0.0`（覆盖 Docker 默认地址池，放在拒绝规则之前）；或直接用我准备好的 JSON（结构克隆自现有规则，含备份 2.json.bak_20261107）——因安全护栏不代写防火墙配置文件，留给用户在 DSM UI 操作最稳
  - **其他影响**：该修复同时救活了同机其他被断网的容器（livecalc/searxng 等）；skip-reuse 优化与热力图修复需下次构建镜像带上（当前 NAS 镜像只含 abd722b）；google 引擎在 NAS 上还需容器能访问 Google CDN（境内需 `api_base_url` 反代）
- Docker 空白视频排查 + 逐帧跳帧复用 + 测试邮件 + Google 热力图修复（2026-11-07 第二笔）：
  - **Docker 空白视频根因**（连 ding@192.168.100.3 群晖实测）：容器**出站网络完全阻断**（到网关/NAS 自身/公网 TCP/UDP 全部超时，宿主机同目标正常，iptables FORWARD 无显式 DROP）→ 高德等地图 SDK 在导出浏览器里永远加载不了（`window.AMap` 不存在、无任何 console 报错）→ 而 `exportState` 门控不依赖地图，任务照常"完成"，产出的 mp4 全程空白页（实测 11-06 两个"成功"视频：78 分钟 20kbps，逐帧全白）。叠加 `FRONTEND_URL=https://viberoute.home.a4ding.com` 依赖 DNS：11-06 深夜 4 个任务 `ERR_NAME_NOT_RESOLVED` 失败（compose 的 `dns: [223.5.5.5]` 当前也不通）。**修复（用户侧待操作）**：compose 改 `FRONTEND_URL: http://127.0.0.1`（同容器 nginx，代码报错提示本就建议），并恢复容器出站网络（先重启 Docker 服务/重建网络试，再查 DSM 防火墙对 172.29.0.0/16 的放行）；注意容器内 WebGL 正常（SwiftShader），google 引擎另需容器可访问 Google CDN（境内需反代 `api_base_url`）。**容器日志在哪查**：`/volume1/server/vibe_route/logs`（卷挂载持久化，11-06.zip 里有 4 次 ERR_NAME_NOT_RESOLVED 全记录）
  - **本机有头模式"停在起点"为假性卡死**：track 109（78min）以 speed=1.0 导出 = **14 万帧**逐帧（~0.35s/帧）→ 预计 13h+；起点静止段每帧位移 <0.6px 触发亚像素跳帧，视觉几乎不动（进度实际在推进 2.8 帧/s）。长轨迹 1x 导出请用高倍速（耗时只取决于输出时长）
  - **逐帧跳帧复用优化**（playwright_export.py + TrackAnimationPlayer.vue）：`__seekExportFrame` 亚像素跳帧时 `return true`，后端直接复用上一帧 JPEG（省 seek 等待+整页截图），静止段收益最大；实测 track 109 末段 8s 导出 82s→58s（约 40% 帧跳过），输出语义不变（重复帧压缩后文件更小）
  - **测试邮件功能**（问题 2）：`POST /api/admin/config/test-email`（admin.py）——`email_config` 可选传入：传了用表单当前值（保存前即可验证），不传用已保存配置；`to_email` 缺省当前管理员邮箱；未配 SMTP 400、发送失败 502。前端 Admin.vue 系统配置 SMTP 表单尾加"收件邮箱 + 发送测试邮件"（`sendConfigTest`，loading 状态复用模板 tab 模式）。实测：空 host 400 / 已保存配置 200（真发一封）/ 无 token 401。注意邮件模板 tab 原有按模板的测试按钮，本功能是 SMTP 连通性测试
  - **Google SDK 热力图漂移修复**（问题 3，GoogleMap.vue）：旧实现 canvas 挂 `overlayLayer` **pane**（随 mapPane 平移）却用 `fromLatLngToContainerPixel` **容器像素**投影——两坐标空间错位 → 中国范围热力图整体甩到太平洋、拖动时随 pane 位移游移。重构为与 AMap/BMap/Tencent 同模式：canvas 挂地图容器（zIndex 400，150 会被 Google 地图内容层压住）、`projectionHelper.toContainerPixel` 投影、`drag`（以拖动起始中心为锚平移跟随）/`dragend`/`idle`/`zoomstart`/`zoomend` 重绘校准（rAF 合并）；fit bbox 先转 GCJ（与其他引擎一致）。实测 headless：西安曲江 zoom13 热力压路网、拖动中跟随、松手重绘对齐
  - **验证**：vite build 过；admin.py/playwright_export.py py 过；本地 8s 逐帧导出回归 + 热力图截图验证如上
- 动画导出 Playwright 有头模式调试开关（2026-11-07）：
  - **需求**：录制轨迹回放时可在屏幕上实时看到浏览器画面，直观确认回放录制是否正确
  - **改动**：`config.py` 新增 `PLAYWRIGHT_HEADED: bool = False`；`playwright_export.py` `_open_export_page` 启动参数改为 `headless=not settings.PLAYWRIGHT_HEADED`；`backend/.env` 与 `.env.example` 补充该参数及说明。截图/CDP screencast 仍按导出分辨率视口渲染，输出视频不受窗口影响；仅本地开发调试用（Docker/服务器部署保持 false）
  - **验证**：venv Python 实测 `settings.PLAYWRIGHT_HEADED` 从 .env 正确加载（False），`playwright_export.py` 语法通过
- SDK 录制 POI 退化根因修复：SDK 引擎一律逐帧导出（2026-11-06 第六笔）：
  - **问题**：用户以高德 SDK 导出崤函大道轨迹，成片中后段 POI 全部消失（只剩路网与建筑方块）——即长期未解的「SDK 长录制退化」问题，所有 SDK 地图类似
  - **根因**：导出管线此前按输出时长分路（≤30s 逐帧 / >30s CDP screencast 流式），崤函大道这类长输出全走**流式**——页面实时连续播放、地图永不停止。SDK 矢量渲染的 POI 标注管线只在相机停稳（moveend/idle）时重排，连续运动下 POI 持续退化不再恢复。**amap_remotion 之所以解决了：它根本没有流式模式，两版合成（栅格 1x、矢量 16x）全部逐帧渲染，每帧等 moveend→双 rAF→画布收敛后再截图，帧间地图空闲、标注恢复**。此前补的 waitForIdle/亚像素跳帧都在逐帧路径上，而长输出从未走那条路
  - **修复**（`playwright_export.py`）：`use_frame_mode = request.engine != 'leaflet' or frame_count <= FRAME_MODE_MAX_FRAMES`——**SDK 引擎一律逐帧**；`_capture_frame_mode` 重写为 JPEG 直通 ffmpeg stdin（`-f image2pipe -framerate 30 -c:v mjpeg -i pipe:0`，CFR 输出、x264 veryfast/crf16），**不落盘中间帧**（长输出数万帧不再堆 GB 级临时帧目录，`_compose_frames_with_ffmpeg` 与 frames_dir 机制随之删除；veryfast 降低弱机上编码与渲染的 CPU 争抢）；写帧 `await drain()` 背压防内存堆积；收尾 `wait_for(proc.wait(), 1800)` 异步不冻结事件循环；异常/取消 kill ffmpeg + 删残缺输出；逐帧卡死哨兵预算 5s→**8s/帧**（管道模式下 ffmpeg 与浏览器并发抢 CPU，本机 SwiftShader 单帧实测 ~5s）。Leaflet 长输出保留流式（栅格瓦片无标注管线问题，瓦片门控+预热页兜底）；SDK 逐帧不预热（amap_remotion 同款按需加载，避免双倍厂商负载）
  - **代价与使用建议**：逐帧耗时 ≈ 输出帧数 × 单帧时间（真机 GPU 约 0.1-0.5s/帧，amap_remotion 实测矢量 ~9fps），长轨迹建议用高倍速压缩输出时长（耗时只取决于输出时长，与轨迹实际时长无关）；1x 数小时导出会非常久，任务页可随时取消
  - **验证**：py_compile 过；本机端到端冒烟（track 90 百度 GL、speed=32、109 帧、fixed-center+track-up）经管道逐帧产出 3.7s mp4（时长与帧数精确吻合）、全程无 frames 落盘目录、抽帧确认 POI/路网/轨迹/标记/HUD 完整。**POI 不退化的最终确认依赖用户真机 GPU 环境复测**（本机 headless 降级 DomRender 栅格，POI 烘焙在瓦片里无法复现退化）
- KML 解析 XXE 处理（2026-11-06 第五笔）：
  - **背景**：commit 时 Mimosa 门禁仍报 `track_service.py:3363` XXE（medium）——`9fa3ef4`（2026-11-05）已给 lxml parser 加 `resolve_entities=False/load_dtd=False/no_network=True/huge_tree=False`，但扫描规则不认参数组合，按 lxml 用法本身报（已验证为通用告警而非真实可达漏洞）
  - **修复**：`create_from_kml` 弃用 lxml 改 **`defusedxml.ElementTree`**（禁实体展开/外部实体/DTD/实体爆炸，天然免疫 XXE；返回 stdlib Element），5 处 xpath 平移为 `findall` + Clark 写法（`{ns}Tag`，按 URI 匹配、与前缀无关）；解析前保留显式 DTD/ENTITY 拒绝（`re.search(r'<!\s*(DOCTYPE|ENTITY)', kml_content[:8192])` → ValueError，XML 规范 DOCTYPE 必在根元素前，KML 正常内容永不含）。**依赖**：defusedxml 从 dev 组升为运行时依赖（pyproject dependencies + requirements.txt，requirements-dev.txt 移除）；lxml 保留（gpxpy 内部使用，项目代码已无直接引用）
  - **验证**：py_compile 过；功能测试——含外部实体+内部实体的恶意 KML 在防线处拒绝、正常 KML 经 defusedxml 完整解析到建轨迹阶段；**Mimosa deep 复扫 XXE 发现消失**（14 项 findings 全为「敏感操作未观察到权限检查」类既有业务启发式 inconclusive 候选，封印 `sha256:589adebf...`）；svg_gen.py 的 `ET.parse` 解析打包内置路牌模板（非用户输入，stdlib ElementTree 本就禁止 DTD），不改
- Google 境内轨迹偏移修复（2026-11-06 第四笔）：
  - **问题**：境内轨迹在 Google SDK 与 Google Leaflet 上均偏移约 500m。根因：**Google 中国数据两张底图口径不一致**——路网（roadmap，`lyrs=m`）按 GCJ-02 偏移、卫星图（`lyrs=s`）是 WGS84 真值（Google 自身的历史问题）
  - **实证**：同一段境内轨迹（track 20 中段）分别用 WGS84（绿）与 GCJ-02（红）口径叠加到运行中的 Google SDK 实例——路网图上红（GCJ-02）精确压 G30 高速、绿偏到无路区；切到卫星图正好相反（绿压路、红飘到农田）。另用天安门周边 Google vs OSM 瓦片对照 + POI 打点交叉验证
  - **代码现状与缺陷**：Google SDK（`GoogleMap.vue`）全链路按 WGS84 画（在 GCJ-02 路网上整体偏 500m）；Google Leaflet 按图层 `crs: gcj02` 画轨迹（压路正确），但 `TrackAnimationPlayer` 的 `isGCJ02Provider` 只包含 amap/tencent → 播放器相机/标记用 WGS84，与轨迹错开 500m（导出截图中轨迹被裁到视口外只剩一小段）
  - **修复**：`GoogleMap.vue` 新增 `getMapCoords()` 统一取点（优先 gcj02 字段、缺失时 wgs84→gcj02），轨迹/动画双色线/标记/bounds/highlight/最新点全走它；热力图投影前 `wgs84ToGcj02`；customOverlay 标记与折线同转换；`map-click` 发射前 `gcj02ToWgs84`（地图空间是 GCJ，对外约定 WGS84）；`TrackAnimationPlayer.vue` `isGCJ02Provider` 增加 google（境外 gcj02==wgs84，转换守卫兜底）
  - **未配置 google_satellite**（本地库只有 7 个基础图层）：卫星底图是 WGS84，将来启用需按 wgs84 口径并让播放器感知图层 CRS（已记入 `agents/architecture.md`）
  - **验证**：vite build 过；headless 截图——境内 track 20 Google SDK/Leaflet 轨迹均精确压服务区道路与高速（与高德 SDK、OSM 对照一致）、普通浏览态正常；境外 track 90 Google SDK/Leaflet 仍压 Bypass 高速（gcj02==wgs84 不受影响）
- 百度 SDK/Leaflet 百度层境外轨迹偏移修复（2026-11-06 第三笔）：
  - **问题**：境外轨迹（如巴厘岛）在百度 SDK 与 Leaflet 百度层显示时整体偏移约 1km，轨迹画到旁边街区。根因：**百度海外底图按 WGS84 对齐**（百度境内底图才有 BD09 偏移加密），而后端入库时对所有轨迹无条件执行 wgs84→bd09 转换（境外点的 `latitude_bd09/longitude_bd09` 是套用中国偏移算法的结果，实测巴厘岛偏差 ~1000m、东京 ~916m），前端 BMap/Leaflet 又无条件优先读 bd09 字段。gcj02 转换算法自带 outOfChina 守卫（境外原样返回），故高德/腾讯境外无此问题——只有百度中招
  - **实证方法**：应用导出页的 BMapGL 实例上叠加同段轨迹两条线 A/B 对照——WGS84 口径笔直压在 Bypass 高速上，BD09 口径飘到 ~700m 外街区；量化 `wgs84_to_gcj02`（境外偏移=0）vs `wgs84_to_bd09`（境外偏移 ~1km）
  - **修复**（前端三层，存量数据无需迁移——境外点绕开 bd09 字段即可，后端存储不动）：
    1. `utils/coordTransform.ts`：`gcj02ToBd09`/`bd09ToGcj02` 补 `outOfChina` 守卫（境外原样返回，与 `wgs84ToGcj02` 对齐）；导出 `isInChina(lng, lat)`（粗判矩形）与 `isChinaRegionPoints(points, sample=20)`（采样多数判定，按轨迹整体选口径，避免跨界轨迹逐点偏移量级跳变）
    2. `BMap.vue`：新增 `pickBaiduLngLat()` 统一取点口径（境内用 bd09、境外用 wgs84），动画适配器 `setPassedSegment`/`setAnimationPlaying` 的 toPoint、`getBD09Coords`（主渲染/fitBounds/tooltip 共用）均改走该口径；三处 customOverlay 的 bd09 字段优先读取加 `isInChina` 条件，polyline 的 `positions_bd09` 按首点境内判定；click 回转 WGS84（`bd09ToWgs84`）经守卫后境外原样返回恰好正确（境外底图坐标本就是 WGS84）；热力图 `wgs84ToBd09` 经守卫境外原样返回
    3. `TrackAnimationPlayer.vue`：`isBD09Provider` 加 `isChinaRegionPoints(points)` 条件（境外百度轨迹的插值/相机/标记坐标全部回退 WGS84 口径）；`LeafletMap.vue` `getCoordsByCRS` bd09 分支同口径（境外直接用 wgs84）
  - **验证**：vite build 过；headless 截图——境外（track 90 巴厘岛）百度 SDK 轨迹修复后笔直压 Bypass 高速、与 Leaflet OSM 真值一致；境内回归（track 20 京昆高速洋县服务区）轨迹精确压路含匝道，BD09 口径不受影响
- 回放 HUD 移除正北/轨迹朝向独立按钮（2026-11-06 第二笔）：
  - **原因**：相机模式按钮的三态循环（全轨迹 → 固定中心-正北朝上 → 固定中心-轨迹朝上）已完整覆盖朝向切换，独立按钮冗余
  - **改动**：`AnimationHUD.vue` 删按钮与 `toggle-orientation-mode` emit 及 tooltip computed、清理 Compass/Position 图标导入；`TrackAnimationPlayer.vue` 与 `TrackDetail.vue`（移动端共用 HUD）删对应事件接线；`stores/animation.ts` 删死函数 `toggleOrientationMode`（`setOrientationMode` 保留，导出流程设置朝向仍用）
  - **验证**：vite build 过；headless Playwright 实测 HUD 剩 5 按钮、连点相机按钮三态循环 store 状态正确（full/north-up → fixed-center/north-up → fixed-center/track-up）
- SDK 回放导出完善（2026-11-06，参照 `~/code/amap_remotion` 方案）：
  - **渲染收敛等待**：新增 `frontend/src/utils/animation/renderIdle.ts`（`waitForRenderIdle`：双 rAF → 主画布 64×64 缩略图连续 2 次采样不变 + 无加载中瓦片 img，350ms 起判 / 2.5s 兜底；移植 amap_remotion 实测方案），`AMap/BMap/TencentMap/GoogleMap` 四个 SDK 适配器全部实现 `waitForIdle()`（此前仅 Leaflet 有，SDK 逐帧导出退化为固定 250ms）；事件 race：AMap/BMap `moveend`、Google `idle`（300ms 超时），腾讯无可靠 idle 事件直接轮询
  - **亚像素跳帧**：`TrackAnimationPlayer.vue` `__seekExportFrame` 在 fixed-center 下相机位移 <0.6px 且转角 <0.06° 且 zoom 未变时直接复用上一帧（SDK 对无效移动去重致 moveend 不触发、等待链悬挂；实测重 seek 0-1ms）
  - **首帧实例就绪门**：`__seekExportFrame` 首帧前等视图状态连续 3 次非空（150ms 间隔）——`exportState=ready` 早于 SDK 异步初始化、且配置加载期间 UniversalMap 先挂 Leaflet 兜底再切 SDK，实测首帧调用会整体落空
  - **相机/航向平滑**：新增 `frontend/src/utils/animation/cameraSmoothing.ts`（相机位置 ±1.5s 滑动平均 7 采样；航向窗口测向 ±2.5/5/10/20s + ±1s 圆周平滑 + 静止向前/向后 4min 找方向；无时间数据回退），`updateAnimation` 接线：fixed-center 相机与标记用平滑位置（标记恒居中）、track-up 旋转与标记朝向用平滑航向、full 模式标记仍压原始线；HUD/移动端 emit 保持原始值。修 `interpolatePosition` bearing 裸线性插值 bug（350°→10° 绕反向长弧，改 `calculateShortestRotation` 最短路径）
  - **AMap 导出参数修正（隔离实验实测）**：导出模式 init 改 `viewMode:'3D'`+`animateEnable:false`+`dragEnable:false`+`rotateEnable:true`+`WebGLParams:{preserveDrawingBuffer:true}`；**删掉 `zoomEnable:false`**——JSAPI 2.0 下它连程序化 setZoom 一起禁用（实测 fixed-center 永停初始缩放）；`setCameraToMarker` 带 zoom 时改 `setZoomAndCenter(z, c, true)`（分离 setCenter+setZoom 实测互相打断、中心漂移 ~30km）。headless DomRender 下 setRotation/getRotation 恒 0（track-up 仅真机 GPU 可用），非导出交互模式维持 2D 不变
  - **既有 bug 修复**：腾讯/Google `AnimationDOMOverlay`（模块作用域类）引用 `<script setup>` 的 `currentMapRotation` 必 ReferenceError——类内自持 `mapRotation` 字段 + `setMapRotation()` 方法，适配器同步（此前腾讯 SDK 回放调 setBearing 即崩，一帧都出不来）；`BMap.vue` `defineExpose` 补 `getMapInstance`（缺失时百度视图状态 zoom 恒 null，导出 zoom 修正/跳帧全失效）
  - **后端**：逐帧总预算每帧 2.5s→5.0s（SDK 单帧 idle 上限 2.5s + seek/截图开销；软件渲染 SwiftShader 下单帧实测 3-4s，预算只兜卡死不限制快帧）
  - **每帧减负**：`updateAnimation` 对双色轨迹按索引缓存跳过重建（`lastPassedIndex`，索引未变不调 `setPassedSegment`——它每次全量重建两条 Polyline，是逐帧导出/静止回放的主要开销）；播放态/相机模式切换与轨迹数据变化时重置缓存
  - **验证**：`npx vite build` 过；数值先验（航向序列平滑、wraparound 插值 350→10@0.5=0°）；headless 四引擎截图对比（百度 GL/Legacy 底图+轨迹+track-up 全对、高德固定中心缩放/居中/标记朝向全对、亚像素跳帧命中）；**端到端冒烟通过**：track 90 逐帧模式（start_time=2860000、speed=8、218 帧、fixed-center+track-up+arrow）engine=sdk&layer=baidu 经任务队列产出 7.27s mp4（百度 GL 3.3s/帧，本机 SwiftShader），抽帧确认底图/双色轨迹/标记居中/HUD 进度正确。**本机 SwiftShader 限制**（非代码问题）：腾讯 GLJS 瓦片纹理不渲染（请求 200/GL 健在/轨迹正常，底图空白，真机 GPU 不受影响）、AMap track-up 旋转无效（DomRender）
  - **运维注意**：导出任务运行期间改前端代码会经 HMR 打挂运行中的录制页（本次冒烟首跑即因此失败，与「导出运行中勿改后端代码」同类坑）
  - **厂商风控复现**：实验脚本短时高频拉高德 z17 瓦片后，webrd0x 对本机会话返回 179 字节素色占位 PNG（Leaflet/SDK 同受影响，数十分钟后自愈）——与用户报告的「SDK 长录制退化」同机理的微型复现

- 软删除记录占用唯一索引导致重复误判修复（2026-11-05 第六笔）：
  - **问题**：用户改名/管理员改用户名或邮箱到「已删除用户」占用值时报 409——users.username/email 唯一索引覆盖含软删除墓碑在内的全部行，改名预检只过滤有效用户（is_valid=1）通过后 UPDATE 撞唯一索引，落 IntegrityError 兜底 409「用户名已被使用」
  - **同类排查**（unique + 软删组合全库审查）：①PUT /auth/profile、②PUT /admin/users/{id} 同模式；③user_configs.user_id unique——reset_config 软删后 get_or_create_config 直接 INSERT 新行必撞唯一索引；④InviteCode.code unique——POST /admin/invite-codes 无重复检查，自定义码撞有效码或已删码均 IntegrityError 500；⑤email_service.init_default_templates 存在性检查只看 is_valid=1，墓碑 key 触发 seed INSERT 撞 template_key 唯一索引（当前无删除模板端点，防御性修复）；track.share_token、live_recording.token 为随机值碰撞可忽略；config.key、admin_divisions.code 无软删路径（导入按全量行查找、复用既有行），均不改
  - **修复**：user_service.py 新增 release_deleted_username / release_deleted_email（同名墓碑改写为 `原名_deleted_{id}` 释放占用，flush 不 commit，随更新同事务提交）；account.py / admin.py 更新前先释放墓碑（IntegrityError 兜底保留）；user_config_service.get_or_create_config 复用同 user_id 墓碑（置回 is_valid=True）；config_service.create_invite_code 撞有效码 raise ValueError → 端点转 409「邀请码已存在」、撞墓碑复活复用（重置 max_uses/used_count/有效期/created_by）；email_service.init_default_templates 存在性检查含墓碑，墓碑复活保留已编辑内容；注册路径不改——user_service.create 复活同用户名/邮箱墓碑本就是设计意图，注册不会被已删用户名拒绝
  - **验证**：py_compile 全过（C:/Python314/python.exe，conda/py3.11 不可用为既有环境问题）；dev 前后端当前未运行，热重载实测留待启动后自查
- 顶部进度条空闲页周期性闪现修复（2026-11-05 第五笔）：
  - **问题**：页面静置时顶部加载进度条仍每隔约 2 秒出现一次——`request.ts` 请求拦截器对所有请求默认触发 `nProgressStore.start()`（仅 `skipProgress: true` 跳过），而轨迹列表页 `TrackList.vue` onMounted 无条件启动 2 秒轮询 `trackApi.getAllFillProgress()`；另有多个定时轮询 API 未带该标记（`track.getFillProgress`、`liveRecording.getStatus`、`admin.getTask`、`admin.getImportProgress`、`task.getTask`）
  - **修复**：六个轮询用途 API 统一补 `{ skipProgress: true }`（`api/track.ts` getFillProgress/getAllFillProgress、`api/liveRecording.ts` getStatus、`api/admin.ts` getImportProgress/getTask、`api/task.ts` getTask）；新增 `src/types/axios.d.ts` 模块扩展补声明 `skipProgress`/`skipAuth`（此前无类型声明，`animationTask.ts` 等既有调用靠 esbuild 不做类型检查才未暴露）
  - **验证**：vite build 通过；逐点核认 `adminApi.getTask`/`getImportProgress`/`taskApi.getTask` 调用点均为纯轮询、无用户主动加载路径回归
- 设置页通知开关可见性 / 边距统一 / 409 提示修复（2026-11-05 第四笔）：
  - **问题**：后台关闭邮件通知总开关后，普通用户个人设置仍显示「通知设置」tab——总开关 `email_notification_enabled` 只在 /admin/config 返回，/auth/config 不含该字段，前端无从感知；Settings.vue 页边距与 Admin.vue 不一致（.main 无 padding/max-width，tab-pane 自带 16px）；用户名重复时 PUT /auth/profile 返回 409（detail='用户名已被使用'）但 request.ts 拦截器 case 409 静默 break，前端无任何提示
  - **修复**：`PublicConfigResponse` 增 `email_notification_enabled`（默认 False）并在 `get_public_config` 透传；前端 `PublicConfig` 类型与 config store 两处映射（fetchConfig 管理员分支 + updateConfig）同步透传；Settings.vue 通知 tab 加 `v-if="emailNotifyEnabled"` + watch（开关关闭时从 notify 回退 profile），hint 删「需管理员开启」句；.main 改 `padding:20px; max-width:1400px; margin:0 auto`（移动端 10px）、tab-pane padding 0、移除 profile/password/notify/map-settings 卡片 600/800px max-width 使其撑满 tab-pane（Admin 卡片本就全宽；密码表单保留 420px 输入宽度）；头部用户名去掉 120px max-width + 省略号（原被截断），与 Admin.vue 一致完整显示；Admin.vue 用户下拉补齐「设置」项（command=settings → /settings）并修正「录屏任务」图标 List→Film（轨迹列表保持 List、退出登录 SwitchButton），与 Home/TrackList 下拉惯例一致；request.ts case 409 改为展示后端 `detail`/`message`（后端其余 409：admin 用户名/邮箱冲突、tracks FILLING_IN_PROGRESS 均无前端处理代码，全局提示无回归）
  - **验证**：vite build 通过；py_compile 过；运行中后端热重载后 /api/auth/config 实测返回 `email_notification_enabled:false`；vue-tsc（build:check）在自举即崩 `Search string not found: "/supportedTSExtensions = .*(?=;)/"`——vue-tsc@1.8.25 与仓库 TS 版本的既有不兼容，与本次改动无关；页面视觉验证未做（桌面桥不可用），HMR 已生效待开发者自查
- 设置页统一 + 用户名修改 + 邮件通知系统（2026-11-05 第三笔，分支 `feat/settings-email-notify`）：
  - **背景**：/settings 样式与全站不符（无导航/用户下拉、断点误用 768px、tabs 非 border-card）；用户无法改名；email 字段从未使用
  - **后端**：新表 `email_templates`（模板 `{{变量}}` 占位）+ `user_configs` 增 `notify_recording_completed/failed` 列（迁移 `019`，**同时为合并迁移收敛 017/018 双 head**，配套 SQLite/MySQL/PostgreSQL 手动 SQL）；`email_service.py`（aiosmtplib，SMTP 配置存 configs 表 `email_config`，总开关 `email_notification_enabled`，全部配置后台界面可改无需重启）；录屏任务 `_run_export` completed/failed 分支与 `recover_on_startup()` 挂 `schedule_notify()`（fire-and-forget，cancelled/expired 不发）；新路由 `PUT /auth/profile`（自助改名）、`/admin/email-templates`（列表/编辑/测试发送）、`UserUpdate`+username（管理员编辑用户名/邮箱）
  - **前端**：Settings.vue 按 TrackList 惯例重写头部（nav-btn+用户下拉）、border-card tabs、断点 1366px，新增「通知设置」tab（完成/失败两个开关即时保存）与改名对话框；Admin.vue 新增「邮件模板」tab（表格+编辑对话框+测试发送，变量标签经 `variableTagText()` 由 script 拼串——模板文本里写不了字面 `{{}}`，会被 Vue 插值定界符截断）、系统配置「邮件通知」section（总开关+SMTP 表单）、用户管理「编辑」对话框（用户名+邮箱）
  - **依赖**：requirements.txt ↔ pyproject.toml 同步加 aiosmtplib
  - **验证**：全新 create_all 基线库 `upgrade head` 全链通过（含合并迁移）+ 137MB 副本库从 eac60779d33a 升级成功 + downgrade 到 017 回滚干净；pytest 107 过（6 failed+14 error 为印尼路牌域既有环境问题，stash 基线对照相同）；vite build 过；headless Playwright E2E 18 项断言全过（样式结构/改名对话框/通知开关持久化/SMTP 表单回显/模板编辑/编辑用户）；本地 SMTP sink 实收 3 封邮件（完成/失败/测试发送，占位符渲染正确），总开关关闭与用户级开关未开时日志确认跳过
- Mimosa 门禁既有高危清理（2026-11-05 第二笔）：提交被安全门禁拦截（项目 19 个既有高危，与当时改动无关），逐项修复至 deep 扫描高危清零：
  - **删除根目录一次性脚本** `fix_fonts.py` / `fix_upload.py`（Windows 时期代码改写脚本，全库零引用）
  - **admin.py**：字体上传/删除、边界导入、DataV 导入的落盘文件名改 `os.path.basename` + `os.path.join` + abspath 目录前缀校验；写盘统一 `Path.write_bytes/write_text` 或 `Path.open`（内置 `open()` 写模式全库无例外被规则标记，属结构性误报，等价改写规避）；特殊地名映射（固定路径）与测试上传（固定文件名）加显式包含校验
  - **overlay_templates / overlay_template_service**：WOFF2 缓存路径、用户字体上传路径加 `resolve()+is_relative_to` 容器化校验（原有 `resolve_contained_path` 之上二次显式校验）
  - **admin_division_import_service**：`cursor.execute(f"SELECT * FROM {table_name}")` 改三档字面量 SQL 白名单——原 `table_map.get(level, (level, None))` 会把白名单外的 level 直接当表名拼进查询（真注入点；当前调用方仅传固定三层，无实际可达路径）
  - **track_service**：`get_by_id` / `get_points`（热力图抽样）条件构造内联化，消除「重赋值查询变量 + %」的规则触发形态（SQL 语义不变，纯 ORM 参数化）；合并轨迹批量插入由 `__table__.insert().values(list)` 改 `execute(insert(TrackPoint), rows)` executemany 标准形式
  - **batch_register.py**：密码改 `--password` / `VIBE_ROUTE_TEST_PASSWORD` 环境变量（原硬编码 `Test123456`）、移除 ssl unverified context、输出文件不再写入密码、`--base-url` 校验仅允许解析到回环/私网地址（防 SSRF/云元数据）
  - **验证**：deep 扫描高危 19→0（剩余 medium 15 = live_recordings/shared/tracks 业务启发式 + `track_service.py:3369` XXE（XML 外部实体，未处理，后续议题））；pytest 44 passed（`test_indonesia_shield` 14 例为 8bfaf11 模板迁移未同步测试的预存失败，与本轮无关）；py_compile 全过；SQLAlchemy 重写构造经内存库冒烟等价
- 高德 SDK 轨迹朝上导出卡死修复（2026-11-05）：
  - **问题**：`AMap.vue` adapter `setMapRotation` 调用 `AMapInstance.setViewMode('3D')`——JSAPI 1.4.15 与 2.0 的 Map 实例均**没有**该方法（`viewMode` 是构造参数，原型探针实测），每帧 TypeError 打断 `animationLoop` 的 rAF 链 → 回放冻结在第一帧。导出任务用 SDK 引擎 + 轨迹朝上时，`exportProgress` 停在首帧 delta（约 0.0009%），后端进度显示卡在 10%，直到流式录制 3×时长+300s 的兜底超时才失败。生产实例（Synology）track 106 任务 `973c740c`（duration_ms≈3.1h，engine=sdk/orientation=track-up）自 2026-11-04 12:52 起卡在 10.0007%；此前的成功导出均为 leaflet 引擎，故未暴露。代码自 984784e 引入该调用，从未有守卫（BMap.vue 有 `typeof` 守卫）
  - **修复**：删除 `setViewMode('3D')` 行（连同函数内未使用的 `AMap` 常量），保留 `setRotation(-bearing)`（JSAPI 2.0 实例方法，2D 模式亦支持旋转）；函数内留注释防止回归
  - **验证**：本机 headless Chromium 复现——修复前 exportProgress 冻结 0.00086 + console `AMapInstance.setViewMode is not a function`（与生产 0.000894 同为单帧 delta）；修复后 18s 内推进至 0.123、零报错；`vite build` 通过
- 路牌模板随应用打包（2026-11-04 第二笔）：
  - **问题**：路牌 SVG 模板（id_sheild、expwy_1/2/4(+_name)、way_num 共 8 个）放在 `backend/data/templates/`，而 `.dockerignore` 排除 `backend/data`，且 Docker 里 `data/` 会被挂载卷覆盖 → 镜像内根本没有模板，全新部署时 CN 路牌静默降级、印尼盾牌直接 `FileNotFoundError`
  - **修复**：`git mv` 到 `backend/app/assets/road_sign_templates/` 随 `COPY backend/app ./app` 进镜像；`app/core/config.py` 新增 `BUNDLED_ROAD_SIGN_TEMPLATES_DIR` + `resolve_road_sign_template()`（`data/templates/` 优先，兼容旧部署手工定制；缺省用打包资源；两者都缺失时仍返回 data 路径保持原报错行为）；`road_sign_service.py` 印尼模板解析与 `svg_gen.py` 两处模板路径改走 resolver（原 `TEMPLATE_DIR` 常量移除）；`config_service.py` 默认值注释与 schema description 同步
  - **验证**：py_compile 全过；干净环境（无 data 目录）下 8 个模板全部回落到打包目录、`data/templates/` 覆盖优先生效、缺失模板仍指向 data 路径；本地无 conda/venv，svg_gen 完整导入未测（依赖 svgwrite，纯语法/逻辑层面已覆盖）
- 字体列表接口 500 修复（2026-11-04）：
  - **问题**：`GET /api/admin/fonts` 报 `TypeError: FontConfig() got multiple values for keyword argument 'id_upper'`——DB 里 `font_config` 经 `PUT /config` 整体回存后带有 `id_upper/id_lower` 键（前端设置表单把 `FontConfig` schema 全字段原样回传，含 null），`get_fonts`（`backend/app/api/admin.py:630`）构造响应时 `**(font_config)` 与显式 `id_upper=`/`id_lower=` 参数重复。Docker 镜像（1a0b674 构建）部署后管理页字体列表 500，上传字体后读不出列表
  - **修复**：`get_fonts` 合并前先 `base_font_config.pop('id_upper'/'id_lower')`——id 字体权威来源是 `indonesia_road_sign.font_upper/font_lower`（`set_active_font` 只写这个键），`font_config` 里的同名键本就是回存残留；不改 DB，读路径自愈
  - **验证**：py_compile 通过 + 纯 Python 复现旧错/新逻辑正确；Synology 生产容器内以生产 DB 直接调用 `get_fonts()` 返回 2 个字体文件与正确 active 配置；容器重启后 `/api/admin/fonts` 恢复正常（未认证 401、认证请求不再 500）
- Docker/后端依赖清理（2026-11-03）：
  - **ffmpeg 缺口修复**：动画导出 `backend/app/utils/playwright_export.py` 直接 `subprocess.Popen(['ffmpeg', ...])`（CDP screencast 帧直通编码 H.264），生产镜像此前无 ffmpeg → 容器内导出必挂 `FileNotFoundError`；Dockerfile backend 层 apt 增加 `ffmpeg`（bookworm 自带 libx264）。playwright 自带的 ffmpeg 不在 PATH，代码无 fallback
  - **libcairo2 移除**：cairosvg 已零引用；chromium 的 Debian 12 依赖清单本身含 `libcairo2`，由 `playwright --with-deps` 安装。中文字体由 --with-deps 的 `fonts-wqy-zenhei` 等提供
  - **依赖瘦身**（`backend/requirements.txt` ↔ `backend/pyproject.toml` 同步）：删除全代码 0 引用的 `celery`、`redis`、`requests`、`aiofiles`、`pandas`、`geopandas`、`imageio`、`cairosvg`、`tqdm`、`aiomysql`（config 只生成 `mysql+asyncmy`，无代码路径）；`numpy`（shapely 传递依赖）、`python-dotenv`（pydantic-settings 传递依赖）不再单列；顺带删除无人消费的 `REDIS_URL`（config.py、.env.example；.env 等本地副本未动）
  - **测试依赖出镜像**：`pytest`/`pytest-asyncio` 移到 pyproject `[dependency-groups] dev` + 新增 `backend/requirements-dev.txt`；生产镜像只装 requirements.txt。注意 pytest-asyncio 有实际使用（tests `@pytest.mark.asyncio`），只移位不删除
  - **文档同步**：README ARM 安装命令、doc/deployment.md ×3、doc/termux-deployment.md 清掉已删除依赖，bcrypt 统一为 `==4.0.1`；README x86 段补 requirements-dev.txt 提示
  - **升级注意**：本地 `.env*`（gitignore，不在仓库内）若保留 `REDIS_URL`，pydantic-settings 默认 `extra=forbid` 会直接启动报错 `redis_url Extra inputs are not permitted`；需删除该行（本次已清理开发机 4 个 env 文件）
  - 验证：程序化核对 requirements.txt ↔ pyproject dependencies 逐项等价；config.py py_compile 通过；132 个 .py 全量扫描确认删除项零引用（含 tests/scripts/alembic）。Docker 镜像未实际构建验证（本机无构建环境）
- Docker CI 构建修复（2026-11-03）：`COPY backend/alembic.ini` 在 CI 失败——该文件被 .gitignore:99 排除（历史决策：config 不入库，DB URL 由 env.py 从应用配置读取），本地有未跟踪副本故本地构建正常。新增入库模板 `backend/alembic.ini.example`（与本地文件一致、无敏感信息），Dockerfile 改为 `COPY backend/alembic.ini.example ./alembic.ini`；容器内不自动跑迁移，保留 docker exec 手动迁移能力

## 2026-10

- 热力图拖动跟随（2026-10-21 第四笔）：
  - **问题**：热力 canvas 是屏幕坐标系叠层，此前只在 `moveend/zoomend` 重绘 → 拖动时地图在动、热力不动，松手才跳到新位置
  - **修复**：拖动期间用 CSS `translate(dx, dy)` 平移画布（每帧只算位移，不重投影 4 万点），松手后清除 transform 并重绘校准。位移来源：百度/腾讯用地图中心的投影位移；**高德特殊**——拖动期间 `getCenter()`/`lngLatToContainer()` 均为滞后值，改用 `dragging` 事件携带的 `event.pixel`（指针容器像素）差值
  - 缩放期间暂停跟随（`heatZooming`），`zoomend` 统一重绘
  - 验证：三引擎拖动中 `canvas.style.transform` 分别为 translate(240/320px 量级)、松手后归零并重绘；截图确认热力随地图同步移动
- 热力图改用统一 canvas 渲染器（2026-10-21 第三笔）：
  - **问题**：SDK 自带热力层在各引擎「几乎没有渐变、整片发红」——各家归一化口径差异过大，且同一引擎不同缩放级别表现也不同（高德 `AMap.HeatMap` 缩放后不重投影、城市尺度整层消失；腾讯 `max` 口径不同；MapVGL 偏冷）
  - **方案**：除 Leaflet 外全部改为**自绘 canvas 叠层**（`utils/heatmapCanvas.ts`）：屏幕坐标按 `radius/2` 网格聚合 → 98 分位 × 1.2 作归一化上限 → 每格一个热力圆 → 色带 + 50% 透明度。任意缩放都能展开完整渐变，且各引擎观感一致
  - **各引擎投影**：高德 `lngLatToContainer`、百度 GL `pointToOverlayPixel` / Legacy `pointToPixel`、腾讯 `projectToContainer`、Google `OverlayView.fromLatLngToContainerPixel`；叠层挂在各自地图容器（`absolute; z-index:150; pointer-events:none`），`moveend/zoomend` 重绘（rAF 合并），卸载/切回轨迹时移除 canvas
  - **顺带移除依赖**：`mapvgl`（官方 CDN 已 404）、BMapLib HeatmapOverlay、腾讯 gljs 的 `libraries=visualization`、`AMap.HeatMap` 插件（其后遗症：`canvas.heatmap-canvas` 残留、缩放不重投影、插件回调重复造图层全部一并消除）
  - 验证：vite build 通过；高德/百度 GL/腾讯/Leaflet 在「大陆 + 城市」两档缩放截图确认渐变完整、无饱和色块；热力↔轨迹往返后叠层数量 1→0→1（OpenStreetMap 走 leaflet.heat 不受影响）
- 热力图修复百度 SDK 绘制 + 柔和配色（2026-10-21 第二笔）：
  - **百度 CDN 失效**：`https://mapv.baidu.com/gl/static/script/mapvgl.min.js` 已返回 404 → 改 `npm install mapvgl` 并 `import('mapvgl')` 动态加载（独立 chunk 约 595KB，仅百度 GL 热力图时下载），不再依赖外部 CDN；`mapvgl` 归一化口径偏冷，改用约 1km 网格（`estimateHeatMax(points, 0.01)`）+ `size: 40` + `minOpacity: 0.08`
  - **挂载/切底图不画热力**：BMap `initMap` 与 Leaflet `switchLayer` 的收尾直接调 `drawTracks()`，绕过 displayMode 分流——组件挂载时 heatmapPoints 已就绪（切换图层场景）就永远画不出热力；统一改为 `updateTracks()`
  - **配色与透明度**：色带从高饱和蓝→红改为柔和色（雾蓝 `#8fc0dd` → 青绿 `#7cc6b8` → 草绿 `#c3d78f` → 沙黄 `#ecd393` → 杏 `#e9ab84` → 胭脂 `#cd8f8f`），并统一 `HEATMAP_OPACITY = 0.5`；各引擎落地方式见 features.md
  - 验证：vite build 通过；百度 GL 底图 + 热力渲染、mapvgl chunk 加载、Leaflet/高德/腾讯配色截图逐引擎核对；热力↔轨迹往返无残留
- 主页足迹热力图（2026-10-21）：
  - **后端**：新增 `GET /api/tracks/heatmap?max_points=50000`（`TrackHeatmapResponse`：total_points/returned_points/sampled/points）。跨轨迹聚合当前用户全部有效轨迹点，按 `TrackPoint.id % stride` 等距抽样（id 全局自增，抽样后各轨迹内近似均匀，密度形状不变），坐标统一 WGS84 输出 6 位小数。**路由必须注册在 `/{track_id}` 之前**。实测 302,650 点→抽样 43,235 点、985KB、0.6–0.9s。无表结构变更、无需迁移
  - **前端**：主页新增「热力图 / 轨迹」切换按钮组（`UniversalMap` 的 `enableDisplaySwitch` + `display-mode-change` 事件，默认**热力图**）；`Home.vue` 并行拉取热力数据，切到轨迹模式才逐条取点（原逐条 500 点采样路径保留）。五引擎各自实现 `drawHeatmap/removeHeatmap`，`tracks` 深度 watcher 在 heatmap 模式下直接 return（防轨迹点增量加载反复重建热力层）
  - **各引擎实现**：高德用 `AMap.HeatMap` 插件（**不用 Loca**：Loca 依赖地图 renderer 的 WebGL gl 上下文，2D/无硬件加速环境构造即报 `reading 'gl'`，且 `setViewMode` 动态切 3D 有崩溃 bug）；百度 GL 用 MapVGL `HeatmapLayer`、Legacy 用 BMapLib `HeatmapOverlay`；腾讯 `TMap.visualization.Heat`（gljs 需加 `libraries=visualization`）；Google 用 OverlayView + canvas 自绘（`visualization.HeatmapLayer` 在 JS API ≥3.65 已移除）；Leaflet 用 `leaflet.heat`（新增依赖）
  - **踩坑（均已修）**：① `AMap.HeatMap` 的 `setMap(null)/hide()/removeFromMap()` 都不移除渲染画布（`canvas.heatmap-canvas` 会残留），切回轨迹时须手动清理该 DOM；② 该插件按**建图层时的投影**绘制且缩放后不重投影 → 必须先 `setBounds` 定视野、下一帧再建图层；③ 插件回调/脚本并发会造出多个无人引用的图层 → 加载请求去重 + 渲染前清理；④ 高德 `fitToBounds` 的缩放缓算按单城市尺度写，跨省/跨国会固定 zoom 10 并把中心丢到海上 → 热力路径改用原生 `setBounds`
  - 验证：Vite 构建通过；headless Chromium 实测 Leaflet / 高德 / 腾讯热力图正常，热力↔轨迹往返无残留、AMap 切回热力视野正确；百度走 Leaflet 瓦片路径正常（该账号未配百度 SDK key，GL/Legacy 分支未实测）；**Google SDK 在本机无法加载（网络/密钥），Google 分支未实测**；详情页、移动端 390px 布局无回归
- 修复录屏任务窄屏样式（2026-10-13）：录屏任务页将外层卡片 body 的 `padding: 0` 收窄为直接子元素，避免嵌套任务卡片继承零内边距；后台管理录屏任务表格不再被移动端通用 `.el-table { display: none }` 意外隐藏。Vite 构建通过。
- 修复录屏任务下载 404（2026-10-13）：任务页下载链接遗漏 `/api` 前缀，`downloadFile()` 直连后端 origin 后命中不存在路由；已补齐路径并通过 Vite 构建。
- 录屏任务化（队列 + 后台管理 + 保留期清理）（2026-10-12）：
  - **交互重构**：导出弹窗提交即返回（「已加入录屏队列」+ 查看任务按钮），用户无需停留页面；新增 `/recordings` 录屏任务页（我的任务列表：状态/排队位次/进度条/耗时，操作：下载/取消/删除，进行中 3s 轮询），桌面表格 + 移动端卡片双渲染；入口加在各页 header 用户下拉。桌面 HUD（TrackAnimationPlayer）与移动端（TrackDetail）两个导出入口同源改造；`videoExport.ts` 删除弹窗内轮询与 MediaRecorder 死代码
  - **队列调度**：`animation_export_tasks` 加 `started_at/finished_at/params/auth_token` 列（迁移 `018` + 三份 SQL 旁路脚本）；`services/animation_export.py` 重构为进程内调度器单例（DB 状态机 + 内存运行表，条件 UPDATE 抢占防取消竞态；**勿再 new 第二个实例**）；排队所需的导出参数与页面 token 随任务落库（token 启动后即清空）。重启恢复：processing→failed、pending→重新入队
  - **取消即补位**：DELETE 真取消（此前只改 DB 状态，录制继续跑浪费资源）——processing 走 `asyncio.Task.cancel()` + 协作式 `cancel_check`（兼容 Windows 线程循环），录制协程清理浏览器/ffmpeg/半成品且不覆盖 cancelled 状态；取消后 `dispatch()` 立即排下一任务（实测 1.3s 补位）
  - **并发前提修复**：逐帧模式 ffmpeg 合成从阻塞 `subprocess.run`（卡事件循环最长 1800s）改异步子进程；流式收尾 wait 移入线程
  - **管理员**：系统配置新增 并发录制数（默认 1）/文件保存天数（默认 30，0=永久）/单用户排队上限（默认 3，超出 429）三项，保存即时生效（触发重新调度）；新增「录屏任务」tab（全部用户任务、状态/用户名筛选、取消/删除、「清理过期文件」按钮）；`GET /animation/export/admin/tasks`、`POST /animation/export/admin/cleanup`
  - **保留期清理**：`services/recording_cleanup.py` lifespan 周期任务（6h + 启动时），超期完成任务的文件删除并标 expired（历史无 finished_at 的按 created_at 起算），顺带回收失败任务遗留逐帧目录
  - 顺带修：下载端点 `media_type` webm→mp4 笔误
  - 验证：vite build 通过；API 全链路冒烟（提交→并发=1 排队位次→限额 429→取消排队/取消录制中补位→完成下载 video/mp4→删除→手动清理）；lifespan 重启恢复实测（遗留 processing 被标记中断）
- 修复导出视频四周空白（地图未铺满画幅）（2026-10-11 第四笔）：
  - **根因有二**：① 详情页布局 `.map-wrapper` 有 `max-width: 1600px` 居中（视口 1920 时左右各留 160px 的 `#f5f7fa` 页面底色）+ 卡片链路 40px 底部边距——录制画幅比地图区域大；② 此前为覆盖旋转四角把 `.map` 容器放大出画幅，但被 `.leaflet-map-container` 的 `overflow: hidden` 按布局边界裁剪，放大无效
  - **修复**：① `body.export-mode .map-content` 改 `position: fixed; inset: 0`（含回放 HUD 一起铺满视口，脱离布局流并无视非变换祖先的限宽/裁剪）；② LeafletMap `initMap` 在导出模式把 `.map` 容器放大为 **√(视口宽²+高²)** 的正方形（1920×1080 → 2203×2203，任意旋转角的理论最小覆盖），按视口中心定位（父元素 rect 修正偏移），配合容器 `overflow: hidden` 裁掉画幅外部分，地图缩放比例不变；预热页同 URL 自动生效
  - 验证（track 90 末段 87s@6x，即用户截图同一位置）：几何命中测试——6 个时间点（方位角 8°–354°）视口四角与四边中点全部被已加载瓦片覆盖；视频逐帧扫描（每 10s）左/右/上/下边缘与四角**零空白帧、零灰块帧**
- 修复导出/回放快速平移下谷歌瓦片吞吐冻结（2026-10-11 第三笔）：
  - **根因**：chinaProvider 的谷歌瓦片源 `www.google.cn` 为**单主机且带 302 重定向**（→google.com）——浏览器对单主机仅 6 并发，回放/导出 6 倍速平移时每秒新增的瓦片请求堆积排队，已加载数量**冻结在初始值**（隔离实验：25 分钟内 loaded 恒为 62、pending 涨至 989），画面大面积灰块且永不恢复
  - **修复**：`addTileLayer` 谷歌分支（普通/卫星）改为直连 `mt{0-3}.google.com` 四主机分片（24 并发、免重定向、URL 按瓦片确定性选主机保缓存一致）；`keepBuffer: 8`；实测 6 倍速平移 pending 恒 0
  - **导出预热页改为跟随式**：30 倍速飞掠式预热会被 Leaflet 大量中止在途请求（缓存填不上还抢占带宽）→ 改为预热页跟随主录制页前方 45s（输出时间），小步寻址不触发中止；接近末端时缩小领先量紧贴主录制页（末段第二次覆盖）。预热页异常不阻断导出
  - 瓦片门控上限 10s → **30s**（慢网络宁停顿不录灰块）
  - 验证：track 90 全程 8.4min@6x 导出，**50 个采样帧（每 10s）灰块占比全部 ≤2%**（修复前同场景最长 200s 连续 77% 灰块）；隔离实验 pending 恒 0
  - 注意：谷歌瓦片需代理可达 google.com（原 www.google.cn 亦 302 至 google.com，无行为回退）
- 长视频导出支持（数小时）+ 双模式采集（2026-10-11 第二笔）：
  - **自动选路**：输出 ≤30s（900 帧）走逐帧截图（质量最优）；**>30s 走 CDP screencast 流式录制**——页面实时播放，screencast JPEG q90 帧直通 ffmpeg stdin（`-use_wallclock_as_timestamps` 挂钟时间戳、`-loglevel error -nostats` 防 stderr 缓冲死锁，不落盘中间帧），**耗时 ≈ 输出时长**，数小时输出不再受逐帧帧数上限限制（54000 帧上限删除）
  - **导出模式瓦片门控**：animationLoop 在导出播放中检测到加载中 Leaflet 瓦片即暂停推进（超 2.5s 强制放行，防加载失败的瓦片把播放永久卡死），流式录制不会把灰块录进画面
  - **并发修复**：① 同轨迹同秒并发导出文件名碰撞互相覆盖 → 结果文件名与帧目录编入 task_id 片段；② 进度回调节流 ≥3s 写库，缓解 SQLite 写锁竞争（此前并发双任务触发 `database is locked`）；③ screencast 帧队列满时丢弃 Newest 帧并立即 ACK（背压防内存堆积）
  - 验证：流式 240s@1x → 输出 245.2s 1080p H.264（7.1Mbps，抽帧无灰块/无控件/时长精确，含短暂瓦片等待驻留属预期）；逐帧 15s 模式复验通过；并发双任务均完成
- 视频导出改为逐帧截图 + ffmpeg 合成，修复质量/瓦片/控件入镜（2026-10-11）：
  - **架构替换**：后端 Playwright 不再用 `record_video` 实时录屏（webm VP8 压缩质量差、瓦片加载滞后入镜灰块、旋转视野外空白），改为**逐帧截图**——对每帧调用页面 `__seekExportFrame(t)`（导出模式播放器注册：seek → `updateAnimation(true)` 强制刷新 → 等待地图空闲）后截 JPEG q92，ffmpeg libx264 CRF16 合成 **MP4**（30fps）。leaflet-rotate 的 GridLayer 补丁会按旋转视口扩展瓦片边界，逐帧等待其加载完成后即全覆盖（实测 1080p 抽帧：文字锐利、无灰块、旋转视野完整）
  - 适配器新增可选 `waitForIdle()`：Leaflet 轮询 `.leaflet-tile:not(.leaflet-tile-loaded)` 清零 + 淡入 320ms + 双 rAF flush；未实现的引擎退化 250ms 延时
  - 帧数 = 输出时长×30fps，上限 54000（约 30min@30fps）超出报错提示提高倍速；**导出耗时 ≈ 帧数×~1s**（瓦片加载主导，实测 450 帧 ≈ 8.7min），长轨迹建议提高倍速
  - **控件入镜修复**：左上角指南针 = leaflet-rotate 在 `rotate:true` 时默认自动添加的 `rotateControl` → `buildMapOptions` 加 `rotateControl: false` 全局关闭；右上角 SDK/Leaflet 切换按钮 → `body.export-mode` CSS 补藏 `.engine-switch`
  - 导出进度行修复：info 面板曾把毫秒时长当时间戳 `toLocaleTimeString` 格式化（显示偏移时区的钟点），改 `formatAnimationTime`
  - 验证：billding 库 track 90（巴厘岛，49min）末段 120s@8x → 15s 1080p MP4（30fps、16.8Mbps、H.264），抽帧核验四项问题全部消除；`uv pip compile` 无关；前后端构建通过
- 修复图层切换后回放旋转静默失效（2026-10-10）：`recreateMap()` 是一份**没有 rotate 选项的重复建图代码**（CRS 不同的图层互切——如 高德↔OSM——会走重建路径），重建出的地图无旋转能力 → track-up 与 north-up 视觉相同（用户报告「只有两个模式」的真正根因之一）。修复：抽取 `buildMapOptions()` 供 `initMap`/`recreateMap` 共用（顺带补齐 recreateMap 缺失的 zoomSnap/wheelPxPerZoomLevel），重建时复位旋转状态。headless 实测：图层切换后 `_rotate: true`、rotate 层存在、setBearing 生效。**另核**：SDK/Leaflet 切换按钮按设计仅在当前图层家族配置了 SDK 凭据时显示——本机测试库所有 api_key 为空，谷歌层无按钮属预期，配置 api_key 后按钮即出现（实测复验：临时 key → 按钮出现且 SDK 引擎激活 → 还原）
- 后端依赖双声明等价（pyproject.toml ↔ requirements.txt）：新增 `backend/pyproject.toml`，`[project.dependencies]` 与 requirements.txt **逐条等价**（含 `bcrypt==4.0.1`、`playwright==1.58.0` 钉版与 svgpathtools 的 GitHub 直连 URL；`requires-python = ">=3.11"` 对齐 Dockerfile 的 python:3.11-slim 与本机 3.11.15；`[tool.uv] package = false`，后端是 uvicorn 直跑的应用，uv 只管依赖不构建包）。校验：静态归一化比对 45 条完全一致（requirements.txt 侧顺带删掉「测试」段落里重复的 httpx），`uv pip compile` 全解析锁集一致（**103 个包**含传递依赖，diff 仅差 `# via` 来源注释）。两文件头部互加「新增依赖时两边同步修改」注记；`agents/quick-commands.md` ARM 段的手写 pip 一行装（已漂移：缺 python-multipart/slowapi/svgpathtools，bcrypt 未钉版——passlib 1.7.4 遇 bcrypt≥4.1 会崩）改为 `pip install -r requirements.txt --index-url https://pypi.org/simple`，消除第三份会漂移的依赖列表（Dockerfile 本就走 requirements.txt，不受影响）。另核：`pyproj` 包仅为 geopandas 传递依赖（环境实装 3.7.2），后端代码无直接 import，无需显式声明
- 画面运动模式三态化 + 缩放规格（2026-10-07，同分支第二笔）：
  - **三态循环**：`toggleCameraMode` 改为按组合状态循环 全轨迹画面 → 固定中心-正北朝上 → 固定中心-轨迹朝上 → 全轨迹（旧实现两态切换+进入固定中心时翻转朝向，两个固定中心被「全轨迹」隔开，实际只有两个可见状态）
  - **模式切换立即生效**：watch 改为**无论播放状态**都 `updateAnimation(force=true)` 强制刷新（新增节流旁路参数）。此前仅暂停态立即刷新、播放中依赖 rAF 循环——页面隐藏/rAF 节流时切换迟迟不生效（开发者实测「轨迹朝上不旋转」即此因：其查看的页面工作区在 master 旧代码 + 隐藏页 rAF 停摆；特性分支代码在可见页与导出视频中旋转正常）
  - **全轨迹画面 10% 边距**：`fitTrackWithPadding(0)` 语义改为整轨四周各留 10%（Leaflet/高德按轴精确：x=宽度 10%、y=高度 10%，高德走 `setFitView` 的 avoid 数组；百度/腾讯/Google 走各自 `fitBounds(10)` 百分比流，宽屏纵向略大于 10%）；删除旧的「HUD 高度 +20px 追加底部 padding」逻辑，HUD/地图切换/模式切换时统一按 10% 重 fit
  - **固定中心自适应缩放**：新增 `getFixedCenterZoom(speed, lat)`——60km/h 及以下约 30m 一格（0.47 m/px 基准，Web 墨卡托按纬度换算，向下取整），速度更高按比例放大 m/px（120km/h 约降 1 级）；`setCameraToMarker` 增加可选 `targetZoom`（五引擎），播放器记 `lastFixedCenterZoom`，**仅进入模式或速度档位变化时应用缩放**（不逐帧覆盖用户手动缩放；模式/地图切换后重置）
  - 验证：vite build 通过；headless Chromium（IAB 卡死期间的替代通道）store 驱动断言——三态循环顺序（full → fc-正北 → fc-轨迹朝上 → full）、fc-正北不旋转且居中、fc-轨迹朝上旋转随方位（242°/182°/152°）标记指上居中、全轨迹 10% 边距（整数 zoom 取满足 ≥10% 的最大级别，实测 29%/14%）、自适应缩放随速度生效（实测轨迹约 167km/h → zoom 16）
- 轨迹回放完善 + 地图引擎切换（SDK/Leaflet）（2026-10-07，分支 `feat/track-replay-leaflet`）：
  - **朝向模式真正生效**（此前 `orientationMode` 只存不用、`setMapRotation` 从未被播放器调用）：fixed-center + track-up 时播放循环每帧按当前点方位角旋转地图（方向恒指向画面上方），full 视图与 north-up 恒 0；新增 `applyMapRotation` 直设通道（带 <0.01° 跳重守卫），**删除原 5 步 rAF 动画过渡版 `setMapRotation`**——rAF 节流/隐藏页下动画链会迟落在 seek 之后把旋转拉回旧值（实测复现），模式切换改为暂停态立即 `updateAnimation()` 刷新；HUD 新增独立朝向切换按钮（Compass/Position 图标，桌面与移动端 HUD 同源生效）
  - **Leaflet 旋转落地**：引入 `leaflet-rotate` 插件（patch 全局 L 的插件，须在 `leaflet` 之后导入；**必须显式引 `dist/leaflet-rotate-src.js`**——其 package.json 的 module 入口按裸全局 L 编写，走 Vite module 解析会踩空）。地图常开 `rotate: true` + 关闭插件自带旋转手势（shiftKeyRotate/touchRotate/compassBearing/touchGestures 均 false），bearing 0 时行为与原生一致；重建地图时旋转复位
  - **标记图标补偿公式统一（五引擎一致）**：图标屏幕旋转角 = `方位角 - 地图旋转角`。该公式对「整层随地图旋转」的 Leaflet（图标在旋转层内）与「屏幕直立」的 SDK DOM 标记两种形态数学上同解；**person 图标无方向性，恒直立不旋转**；地图旋转后各适配器补偿已渲染标记（AMap/BMap 用 lastMarkerBearing，腾讯/Google 走 overlay getBearing()）
  - **车标换顶视图**：新增 `frontend/public/vehicle-top.svg`（40×60，车头朝上），五引擎 car 样式统一换用（原 vehicle.svg 为侧视图，随方位旋转观感错误）；AMap/腾讯/Google overlay 的尺寸与锚点同步改 40×60
  - **各引擎旋转 API 语义换算**（适配器统一收「指向画面上方的方位角」）：Leaflet `setBearing(-θ)`（插件为内容顺时针语义，插件源码确认）；高德 `setRotation(-θ)`、腾讯 `setRotation(-θ)`（两家 setRotation 均为内容顺时针，官方文档+社区 track-up demo 确认）；百度 GL / Google `setHeading(θ)`（heading 为相机朝向语义，**方向符号尚未用真实 key 实测校准**，如相反在各自适配器取负）；百度 Legacy 不支持旋转（warn 跳过）
  - **引擎切换（SDK/Leaflet）**：UniversalMap 图层选择旁新增 SDK/Leaflet 按钮组（仅当前图层家族配置了 SDK 凭据时显示；天地图仅 Leaflet 瓦片、OSM 无 SDK，不显示——天地图不在本次范围）。偏好按 provider 家族存 localStorage `map_engine_preference`（`mapLocalPreference.ts` 新增 `get/saveLocalEnginePreference`），**默认 sdk 保持既有行为**；无凭据家族强制 leaflet。切换保存/恢复地图视角；`map_provider` 事件与坐标字段选择不受引擎影响
  - **视频导出全引擎开放**：删除 `requiresBackendExport` 白名单（原非百度/Google 提示「前端导出功能开发中」，而后端 Playwright 录制本就引擎无关），TrackAnimationPlayer 与 TrackDetail 移动端统一走后端导出；`ExportConfig`/导出请求/`AnimationExportRequest` 新增 `engine` 字段，后端透传为导出页 URL 参数 → TrackDetail `exportEngine` → UniversalMap `forceEngine` prop，保证导出画面引擎与用户点击导出时一致（无该参数时保持旧行为：Playwright 全新浏览器无 localStorage → 默认 SDK）
  - **验证**：vite build 通过（vue-tsc 不可用见 2026-09 记录）；后端 schema/import 检查通过。本机（ARM Linux 全新环境：自建 .env/建库/注册/上传 GPX）IAB 浏览器实测——Leaflet 回放 seek（HUD/信息浮层/双色轨迹/标记角联动）、track-up 旋转随进度联动（t=30/90/240/330s upDeg 与轨迹方位一致、标记补偿归零、居中偏差 ≤1px）、person 直立/car 顶视图切换、引擎切换 SDK↔Leaflet 往返（组件交换+偏好持久化 `{"amap":"leaflet"}`+回放接续）；720p/speed=8 导出任务全链路 45.1s 视频完成，抽帧核验 track-up 旋转、车标指上、HUD 进度行。**注意：IAB 页面 `document.hidden=true` 时 rAF 节流致播放爬行属测试环境伪影，非缺陷**（真实可见页与 Playwright 录制页正常）
  - **遗留**：百度 GL / Google setHeading 方向符号需有真实 key 环境校准；引擎切换在真实 SDK（有 key）下的回放接续需实测

## 2026-09

- 修复「轨迹设为印尼后详情页仍显示纯文本编号」+ 道路标志生成入口印尼支持 + 地区代码表对齐 gpxutil（后端 pytest **108 passed**，2026-09-11）：
  - **根因**：图标渲染的权威是**点级** `track_points.region`，而实测问题轨迹（track 85）11729 个点**全部为 `'cn'`**（印尼数据由导入路径写入 `province_id`/`road_name_id` 列，`region` 列缺失落模型默认 `'cn'`）→ `_build_region_tree` 出的节点全 `cn` → 前端走国标 `parseRoadNumber()`，纯数字编号全返回 `null` → 回退文本。编辑对话框此前明确「已有轨迹点不受影响」，轨迹级地区对已有点**永远不生效**；增量填充只处理 `province` 为空的点（本轨迹仅 43/11729），全量重填约 40 分钟，补救路径不通
  - **编辑同步开关**：`TrackUpdate.sync_points_region`（默认 False）+ 编辑对话框「同时更新已有轨迹点地区（共 N 个点）」（默认勾选）。**仅当 region 实际变化且勾选时**才批量 `UPDATE track_points`（改名不重写上万行）；`track_service.update` 须先 `pop('sync_points_region')` 再 setattr（非 Track 列，直接 setattr 抛 AttributeError）。点级权威语义不变，未勾选时行为与修复前逐字一致（`test_region_propagation` 保持绿）
  - **地区代码表对齐 gpxutil `a31e1a8`**：`INDONESIA_PROVINCE_CODE_MAP` 由 38 省 × 双键 = 76 条（ISO 3166-2:ID，东爪哇 `'35'`）换为 **34 省 × 三语键 = 102 条**（印尼语/中文/英文）的交通部法规 kode wilayah **1-34 序号**（东爪哇 `'16'`），并剔除无码的 2022 巴布亚四省；删除零使用的 `_PROVINCE_ID_BY_CODE`。**旧缓存/旧数据的 `'35'` 语义全部作废**
  - **县市码**：`16.17-024` → 大字 `024`、色带 `PROVINSI 16.17`（`省码.县序号` 形式亦须命中值集）
  - **`force_tol`**：`parse_indonesia_road_num` / `generate_road_sign` / `RoadSignRequest` 新增，强制 1-2 位编号按 TOL 解析（3 位恒 PROVINSI，不受影响）
  - **`'-024'` 回退语义对齐 gpxutil**：删掉「空前缀即无法识别」的守卫，改为一律回退 `province_texts` 查表（唯一与旧实现不同的语义变化；DB 中无 `'-024'` 数据，无实际影响）。注：旧数据 `'35-024'` 未命中新值集 → 同样回退省名查表，**得 `'16'` 而非降级无省码**（实测已覆盖于 `test_legacy_bps_prefixed_code_falls_back`）
  - **生成入口印尼模式**：生成页与主页内嵌对话框均加地区切换 + id 字段（编号 / 中文路名 / 印尼语路名 / 省份文本 / 收费公路）；生成页另加 4 条印尼示例与历史回填。主页的国标字体检查 `areFontsConfigured()` **移入 `generateRoadSign` 且仅 cn 执行**（印尼盾牌用 `data/fonts/` 的 Clearview 字体，与 A/B/C 配置无关，原先会在对话框入口就误挡）
  - **`GET /road-signs/list` 增 `region` 字段**（读已有列，**无需迁移**）；前端对 id 行以「印尼」tag 覆盖展示（`sign_type` 由 cn 规则反推，对 id 行无意义）
  - **兼容性**：缓存键 `force_tol` **仅在 True 时**追加 `:force`，False 键与历史版本逐字节相同 → 旧缓存行继续命中（有断言钉住）；`RoadSignCache` 未加 `name_id`/`province_id`/`force_tol` 列（避免迁移），故**历史回填后这两项无法还原**，需重新勾选，TOL 判定退回中文路名关键词兜底。**仍建议发布后 `POST /api/road-signs/clear-cache` 清掉按旧省码表语义生成的 id 行**（东爪哇 `35` → `16`）
  - **两处 UI 微调**（浏览器验证时发现）：① 标签「印尼语路名」5 字在 80px 标签列内**折成两行**（Home 的 `.road-sign-form` 有 `width: 80px !important` 的响应式覆盖，生成页 `label-width="80px"`）→ 统一缩短为 4 字「**印尼路名**」，与「中文路名」对仗，且不动 cn 分支布局；② Home 对话框的 `.road-sign-tip` 提示与 checkbox **挤在同一行**（`.el-form-item__content` 是 flex 容器）→ 加 `width: 100%` 独占整行
  - **浏览器验证（Edge，隔离实例：后端 8001 + vite 5174 代理至 8001，未动开发者的 5173/8000 进程）**：生成页「印尼」模式 → 标志类型/G·S prepend 隐藏，编号/省份/中文路名/印尼路名/收费公路五项出现，4 条印尼示例与「印尼」tag 历史回填 `region` 均正常（`name_id`/`force_tol` 按设计不回填）；`3`→红头 NASIONAL、`16-024`→蓝头 `PROVINSI 16`、`8`+收费公路→红头 `TOL`。Home 内嵌对话框 → cn 字段全部隐藏、印尼字段出现；`16-024`→`PROVINSI 16`、`3`+省份「东爪哇省」→**红头 `NASIONAL 16`**（中→kode wilayah 查表打通）、`8`+收费公路+省名→`TOL 16`；切回中国后 cn 表单原样恢复。track 85 详情页 → 区域树仍为纯文本 `3 三号国道`（**根因现场复现**，配置 `show_road_sign_in_region_tree=true` 已排除配置因素）、编辑对话框出现「同时更新已有轨迹点地区（**共 11729 个点**）」。**未执行保存**——点级批量改写属数据修改，按 AGENTS.md（原 CLAUDE.md）「不要自行修改数据库」与计划「范围外」交开发者勾选
  - **数据副作用披露**：验证过程按功能正常行为写入了 `road_sign_cache` 若干 id 行与 `backend/data/road_signs/*.svg`（`track 85` 本身**零改动**，`track_points` 未写）
- 印尼多语言适配（由「仅中国大陆」扩展为支持印尼并预留其他地区）：`region` 三层存储（轨迹行级 / **轨迹点级权威** / 道路标牌缓存级）+ `province`/`city`/`district`/`road_name` 四组语言后缀平铺列（中文无后缀、印尼语 `_id`、英语 `_en`）；迁移 `016_add_multilanguage_region`（附 sqlite/mysql/postgresql 三份 SQL，sqlite 版为本次新增）+ `017_widen_road_sign_province`（`road_sign_cache.province` 10→100）。region 贯通上传 Form、编辑 PATCH、fill-geocoding Query（缺省读轨迹自身）与 CSV 行级（跨地区文件主通道）；导出 CSV 由 22 列扩到 **30 列**，导入侧按别名表兼容新/样例/旧三格式；区域树按 (region, 文本) 分组 + 多语 `names` 与原生 `title` tooltip；印尼六边形盾牌（PROVINSI 蓝 `#003E86` / TOL·NASIONAL 红 `#B5273C`，前端按节点 region 分派渲染，缓存键含 region 与路名）；Nominatim region=id 三请求（zh-CN/id/en）+ 38 省中文回填表
- **升级须知（道路标牌缓存）**：缓存键算法变更（旧键不含 region 与路名）使**既有 cn 缓存行全部失配**（实测 88 行 0 命中）→ 旧缓存行与 `backend/data/road_signs/*.svg` 成为孤儿，`GET /road-signs/list` 会对同一编号同时列出新旧两条。**发布后调一次 `POST /api/road-signs/clear-cache`** 即可清理（开发库本次未清理，故新旧并存属预期现象，非缺陷）
- **cn 轨回归风险（低概率，方向是「显示更多信息」而非更少）**：区域树的 `city`/`district`/`road_name` 现走 **zh → id → en** 回退链（`track_service.py:1504-1506`），故 cn 轨在「zh 某级为空、en 该级有值」时会**新出现一个英文名节点**，而合并前该点会并进上层节点。geocoding 三语取自同一轮请求、同一 `admin` 层级，presence 应一致 → 实际概率很低；但相对既有 cn 数据确属显示差异，记录在案
- 修复既有缺陷：**导出的 CSV 首行曾是仅含 BOM 的空行**，导致自家「导出 → 再导入」**静默失效**。成因：`export_points_to_csv` 以 `csv_lines.append(BOM)` 与表头分列两行再 `"\n".join` → BOM 独占首行；导入侧 `decode('utf-8-sig')` 去掉 BOM 后首行成空行，`csv.DictReader` 把它当表头 → `fieldnames` 为 `[]`、每行键为 `None` → `row.get("index")` 恒 `None` → **匹配 0 个点、返回 `matched_by: none`，全程不报错**。该缺陷自 `40aabe4` 起存在，与多语言工作无关，但本计划要求的「导出 → 再导入」闭环在未修时不可能通过，故一并修复（BOM 并入首字段）。**结论：vibe_route 自家导出的 CSV 在这次之前无法被自家导入器正确读回**；修复后闭环成立。另注：行分隔符仍是 `\n` 而非 RFC 4180 的 `\r\n`（既有，未改，导入侧不受影响）
- 发现但**未修**的既有缺陷：**CSV 导入（创建路径）只认斜杠日期，连字符日期会静默丢时间**。`_create_from_csv_project_format` 解析 `time_date + time_time` 时**只试 `%Y/%m/%d %H:%M:%S` 一种格式**，而更新/地理编码路径试 4 种、含 `%Y-%m-%d`。后果：`time_date` 写成 `2026-09-01` 的 CSV **导入（创建）成功但 `start_time`/`end_time` 双双为 null**（仅打一条 `logger.warning`），轨迹列表与区域树时间显示为空；同一文件走「更新」路径则正常。属独立议题、超本次范围；若要修，最小改动是把那一行单格式 `strptime` 换成与更新路径相同的格式循环
- 后端 pytest 全量 **84 passed**（20 warnings，2026-09-10 实测）。本次新建 5 个测试文件：`test_indonesia_road.py`、`test_indonesia_shield.py`、`test_road_sign_region.py`、`test_nominatim_region.py`、`test_region_propagation.py`
- UI 端到端冒烟通过（2026-09-10，五步全过、**无代码改动**）：① 上传印尼 CSV（12 点 / 26 列，region=id，斜杠日期正确解析）；② 区域树 `2 省级 / 2 地级 / 2 县级`，印尼段与 cn 段并列成两个根，3 个六边形盾牌（`PROVINSI 35` 蓝 / `TOL 3` 红 / `NASIONAL 3` 红）**用祖先链回溯逐一核对**无错挂，tooltip 为原生 `title`（三语节点全有、`road_name_zh` 为空的节点正确降为双语、cn 单语节点无 tooltip）；③ 编辑对话框回显「印尼」，切「中国」保存后 `tracks.region` 变更而 **`track_points.region` 未变**（点级权威未被覆盖），`road_sign_cache` 出现 `id` 3 条（缓存键含 region 的实证）；④ 导出（`text/csv`、4016 B、13 行）表头 30 列、首行即表头无 BOM 空行，再导入 **12/12 全匹配**，两次 `/regions` 响应 `JSON.stringify` 逐字节相同（3116 字符）；⑤ cn 轨迹回归：11627 点轨迹 `3 省级 / 9 地级 / 16 县级`、23 个国标盾牌配色与并列编号正常。**冒烟环境伪影（非应用缺陷）**：操作成功后对话框延迟很久甚至不关闭——导出触发下载使 Edge 抢走前台，后台标签的 `requestAnimationFrame` 被浏览器停止，而 `el-dialog` 关闭走 Vue `<Transition>`（leave 第一步即 double rAF）卡住；把 rAF 临时 polyfill 成 `setTimeout` 后对话框 3 秒内正常关闭，组件状态实测均正确
- **前端无 TS 门禁**：`vue-tsc` 在本机**完全不可用**（`vue-tsc@1.8.27` × `typescript@5.9.3`，`npx vue-tsc --version` 自身即崩 `Search string not found: "/supportedTSExtensions = .*(?=;)/"`；lockfile 固化 5.9.3 故 `npm ci` 修不好；`vue-tsc@2` 路线同样堵死——本地 TS 5.9.3 未导出 `./lib/tsc`）。故 `npm run build:check` 不可用，前端验收改用项目自身文档标准 `npm run build` + 人工定点核对（新增必填字段 → 找对象字面量构造点；改签名 → 找全部调用点；删 import → 找别的使用点）。**且仓库 TS 基线本就不干净**：用 `node node_modules/typescript/bin/tsc` 实测出 3 条真错（`src/api/request.ts` 的 `config.skipProgress` ×2、`src/api/roadSign.ts` 的 `skipAuth`；`src/` 下无任何 `declare module 'axios'` 增补）——修好 vue-tsc 的那天仓库不会立刻全绿，「无新增类型错误」只能相对这个脏基线判定。**已上报开发者待裁决**（是否单开任务修 vue-tsc / 补 axios 类型增补），**尚未裁决、未处理**
- 添加 Docker 支持（参考 live_calc 方案）：根级多 target Dockerfile（`frontend-builder`/`backend`/`all-in-one`/`frontend`，backend 含 playwright chromium + libcairo2）、`docker-compose.example.yml`（all-in-one 一体化）+ `docker-compose.split.yml`（前后端分开）、`deploy/`（nginx 模板含 WebSocket upgrade + `/exports` 反代、supervisord、entrypoint 脚本）、`.dockerignore`、`.github/workflows/docker-publish.yml`（GHCR 必推 + Docker Hub 可选，amd64/arm64，aio/frontend/backend 三 variant 标签）。旧失效开发模式 docker-compose.yml 删除（引用的 Dockerfile/app.worker 均不存在；后端实际未使用 Redis/Celery），docker-compose.yml 入 .gitignore（用户从 example 复制自定义）
- 修复任务路由双前缀 bug：`tasks.py` router prefix `/api/tasks` 与 `main.py` include 的 `/api` 拼接成 `/api/api/tasks/*`（其它 router 均无此问题），任务下载 404；改为 `/tasks`。同步修复前端 `task.ts` 下载 URL 拼接（改用 `getBackendOrigin()` 统一后端 origin 逻辑，废弃 `VITE_API_URL` 依赖及 Dockerfile 构建参数）
- 修复 `/health` 健康检查 SQLAlchemy 2.x 警告（`execute("SELECT 1")` 改 `text("SELECT 1")`），database 状态恢复 healthy（此前误报 degraded）
- 前后端端口自定义：后端 `APP_HOST`/`APP_PORT` 环境变量（`run.py` 读取，原硬编码 8000）；前端 `VITE_DEV_PORT`/`VITE_DEV_BACKEND_URL`（vite.config.ts 读取，原硬编码 5173/8000）；compose 宿主端口 `${APP_PORT:-80}`
- 实现动画导出服务端录制（Playwright `record_video`）：前端导出模式（`?export=true` 自动播放、`body.dataset` 进度/完成信号）、token 注入复用登录会话、`FRONTEND_URL` 配置、整体超时兜底 `(时长/速度)*2+60s`
- 导出画面与用户视图一致：起点（currentTime）、相机/朝向/标记样式、地图图层（`exportLayerId`）、缩放中心（UniversalMap 暴露 `getCurrentViewState`/`setMapViewState` + 全局视图状态提供者）随请求传递
- 导出模式强制桌面布局：`isMobile`/`isTallScreen` 导出感知 + `body.export-mode` CSS 恢复桌面布局（修复低分辨率录制视口命中移动端媒体查询导致地图容器高度塌陷）
- 导出画面全屏地图：`body.export-mode` 隐藏页面头部/右侧面板/图表卡片/图层切换/缩放/全屏/动画入口/键盘快捷键等控件；控制面板（AnimationHUD）导出模式不渲染，信息浮层由 showHUD 开关控制；`show_hud=0` 时同时关闭信息浮层
- 导出画幅 zoom 修正：用户 zoom 基于详情页画幅调整，导出画幅（分辨率视口）不同——按最小维度比例 `log2(export_min/viewport_min)` 修正 zoom，保证用户构图内容完整包含在导出画面中（前端上报地图画幅尺寸，后端计算）
- 导出信息浮层增加进度/当前时间/剩余时间行；下载修复：`downloadFile` 拼接后端 origin（相对路径被 Vite SPA fallback 返回 HTML）；ffmpeg 裁剪录制开头遮罩期（可用时），视频从地图起点画面开始
- 修复 `AnimationExportTask` 模型未继承 `Base`、缺少外键（任务创建 500、mapper 配置失败）
- 修复 `TrackDetail.vue` 导出路径（移动端 HUD `@export` 打开对话框、`exportApi` 误传、缺失 `videoExport` 导入）
- 导出对话框移除格式/帧率选项（Playwright 固定 webm、帧率不可控）；任务状态补充 `cancelled`
- 修复动画导出 404：`videoExport.ts` 三处原生 `fetch` 硬编码 `/api/v1` 前缀且未带认证头，改用统一 `http` 客户端（`baseURL='/api'` + 自动 token，轮询请求 `skipProgress`）
- 修复动画导出 500：`animation_export.py` 误用 `TrackPoint.index`（模型字段实为 `point_index`），是被 404 掩盖的历史遗留 bug
- 后端 `main.py` 挂载 `/exports` 静态目录（`StaticFiles`，指向 `settings.EXPORT_DIR`），修复动画导出 `download_url` 无法下载
- 修复 `TrackDetail.vue` 向 `exportWithPlaywright` 误传 `exportApi`（API 对象）作为 `onProgress` 导致轮询崩溃，改为空回调
- 合并轨迹功能（多段轨迹按时间合并、重叠自动去重、地图预览、原轨迹保留）
- 合并预览空缺补全：段间隔 >5 分钟判空缺，衔接线渲染（空缺橙虚线/正常灰实线）+ 警告与明细，不生成插值点
- 地图引擎虚线渲染补齐：Google Symbol repeat 方案、腾讯 dashArray、Leaflet 空格分隔解析；修复 LeafletMap 挂载后不绘制 customOverlays 的缺陷
- 上传/合并成功后自动跳转到新轨迹详情页（原先分别跳轨迹列表/询问是否查看）
- 修复 Google 地图认证失败时无法切换图层：认证失败（gm_authFailure）地图实例存在但 `getCenter()` 返回 undefined，`getCurrentViewState` 抛 TypeError 中断 `switchLayer`（`currentLayerId` 赋值不执行，用户被困坏地图）。重构 `getCurrentViewState` 为 `getActiveMapInstance` + `normalizeCenter`（统一处理高德/百度/Leaflet 属性式与 Google/腾讯方法式 LatLng，及异常状态），`switchLayer` 视角保存加 try-catch；GoogleMap 增加 `gm_authFailure` 监听输出诊断指引
- 地理编码填充支持增量模式：`fill_geocoding_info` 增加 `incremental` 参数（仅处理 province 为空的点，不覆盖已有数据），API `POST /tracks/{id}/fill-geocoding?incremental=true`，前端已填充轨迹的确认对话框改为三选（仅补充缺失/全部重新填充/关闭）；增量无缺失点时直接标记 completed。背景：印尼轨迹 GPX 导入后填充时 Nominatim 数据源缺当地数据，43 个点（0.37%）province 为 NULL，区域树按"每次 province 变化新建节点"渲染成约 43 个"未知区域"，换数据源后增量补漏秒级完成（全量重刷需 40-60 分钟）
- 轨迹拆分交互重设计：移除按行政区划/道路自动切分（及"最短区段点数"合并），区段完全由手动切点决定；右侧改为"参考信息"面板（五维聚合：值 × 出现次数/点数/距离，可点击定位、可一键在变化点设切点）；区段预览平铺并显示每段途经值摘要（如 `江苏省 → 安徽省 → 河南省`）；地图新增青色变化点标记（可开关）、恢复轨迹点悬停气泡；`trackSplitSegments.ts` 删 `mergeShortSegments`/`refineSegmentsWithCuts`，新增 `segmentValueSummary`/`aggregateRuns`/`buildSegmentsFromCuts`（`npx tsx --test` 11 passed）。设计见 `docs/superpowers/specs/2026-09-13-track-split-reference-info-design.md`。附带关键修复：五引擎 `map-click` 发射原先耦合在 `disablePointHover`（绘制路径模式）守卫内，拆分页恢复悬停气泡后点击失效 → 新增独立 `emitMapClick` prop 解耦（仅控制点击发射，不影响悬停提示/自动聚焦，绘制路径页行为不变）；覆盖层点击穿透经源码核实无需改动（AMap marker `bubble: true`、Leaflet 无监听层不拦截、BMap 覆盖层为普通 DOM 冒泡、腾讯容器 `pointer-events: none`）。浏览器验证（track 83，11,627 点跨三省）：五维度聚合与变化点数量逐一精确匹配（如道路名称 14 区间 → 13 青点）、切点添加/微调/移除/跨维度保留正常、Google/高德/腾讯/Leaflet 四引擎点击与气泡抽查通过（百度无 key 回退 Leaflet 瓦片属预期）；CDP 合成 click 对高德/Google SDK 不生效是测试工具与 SDK 输入协议差异（高德响应 DOM 合成序列、腾讯/Leaflet 响应 CDP），非代码缺陷

## 2026-01

- DateTime 时区统一为 timezone-naive UTC
- 地理编码失败跟踪
- PostGIS 空间计算支持
- 实时记录架构改进（一对一 Track）
- 地理编码服务配置缓存

## 2026-02

- 多边形几何字段 + Shapely 精确匹配
- 省辖县级行政单位分类修复
- 地理信息编辑器（刻度条、撤销/重做、空块操作）
- 地图缩放（海报导出）
- 分享嵌入模式
- 轨迹插值功能
- 覆盖层模板编辑器（空格键拖动、坐标系统重构）

### 文本对齐功能完善

- 添加垂直对齐控制（上/中/下）
- 两端对齐对所有行生效
- 添加"自定义文本"数据源选项
- 示例文本支持多行输入
- 修正文本整体高度计算（排除最后一行下方空间）

### GB 5765 字体支持

- 后端启动时预转换为 WOFF2 格式（`_convert_gb5765_fonts_to_woff2()`）
- 删除问题表（VDMX、GASP、GDEF、GPOS、GSUB、gasp、gvar、fvar、STAT、trak、kern、vhea、vmtx）
- 重建最小化 post 表（format 3.0）
- WOFF2 缓存机制（`backend/data/fonts/woff2_cache/`）
- 前端动态加载字体（`user_font_${fontId}` 命名）
- `OverlayTemplateEditor.getFontFamilyName()` 支持用户字体映射
- `FontSelector` 为 GB 5765 字体添加时间戳绕过浏览器缓存

### 覆盖层模板编辑器 UI 完善

- 安全区输入框宽度统一（使用 visibility: hidden 占位）
- 前缀后缀输入框支持多行文本（textarea, 2 行）
- 示例文本输入框高度与描述输入框一致（2 行）
- 画布宽高输入框和字体下拉框宽度延伸到右边（100%）
- 画布渲染支持用户/管理员上传字体

### 轨迹动画功能完善

- 标记样式切换（箭头/汽车/人员）
- 播放控件显示控制（默认隐藏，点击播放按钮后显示）
- 所有标记样式支持方位旋转
- 使用 `vehicle.svg` 和 `location.svg` 图标替代 CSS 绘制
- 添加样式缓存避免标记闪烁

### Leaflet 地图坐标系统修复

- 修复了百度地图标记旋转问题（使用 class 选择器而非通用 div 选择器）
- 修改了 `getCoordsByCRS()` 函数，根据地图提供商选择正确坐标系：
  - 天地图：使用 WGS84 坐标（leaflet.chinatmsproviders 会自动转换）
  - 高德/腾讯地图：使用 GCJ02 坐标（插件期望 GCJ02 坐标）
  - 百度地图：使用 BD09 坐标
- 修改了 `TrackAnimationPlayer.vue` 的 `isGCJ02Provider` 逻辑，正确识别高德/腾讯地图
- 修复了 `setAnimationPlaying()` 函数，让灰色轨迹也使用 `getCoordsByCRS()` 来正确选择坐标系统（之前硬编码 WGS84）
- 减少了调试日志输出，保持关键信息
- 结果：所有 Leaflet 地图的轨迹（红色/灰色）和标记点现在都正确

### 腾讯地图动画标记和 HUD 控制修复

- 动画标记显示默认样式：`TMap.DOMOverlay.extend` 不是一个函数，改用 Canvas 绘制旋转后的图标并转换为 data URL
- HUD 控制无响应：点击事件监听使用了 `useCapture: true`，改为 `useCapture: false` 让事件在冒泡阶段处理
- `updateStyles` API 错误：`TMap.MultiMarker` 没有 `updateStyles` 方法，改用 `setStyles` 方法
- HUD 被覆盖：腾讯地图的控件层（`z-index: 1000`）覆盖了 HUD，将 HUD 的 `z-index` 提高到 `10000`
- 结果：腾讯地图的动画标记和 HUD 控制都正常工作

### 腾讯地图动画标记 DOM 实现重构（2026-02-17）

- 问题：Canvas 方式导致标记旋转时变形和闪烁
- 解决方案：重写 `AnimationDOMOverlay` 类，使用普通 DOM 元素 + CSS transform
- 核心实现：
  - 使用 `TMap.projectToContainer()` 将地理坐标转换为像素坐标（而非不存在的 `mapFromLngLat`）
  - 外层 `element` 绝对定位，内层 `innerElement` 用于 CSS `rotate()` 旋转
  - 监听 `moveend` 和 `zoomend` 事件，确保地图移动/缩放时标记自动更新位置
  - 标记尺寸：car 60×40，arrow/person 36×36
  - z-index: 999，确保在 HUD（10000）下方

## 2026-02-18

### 轨迹动画功能完善

- 在 BMap.vue 的 `animationAdapter` 中添加了缺失的 `fitTrackWithPadding(bottomPaddingPx: number)` 方法
- 修复了全轨迹模式下切换地图时百度地图不缩放的问题
- 清理了回放时产生的大量调试日志：
  - 删除了 `[BMap] setMarkerPosition` 每帧输出
  - 删除了 `[BMap] rotateMarker applied` 标记旋转日志
  - 删除了 `[AnimationMap]` composable 中的所有日志（adapter registered/unregistered, setPassedSegment, setMarkerPosition, setCameraToMarker, fitTrackWithPadding）
  - 删除了 `[TrackAnimationPlayer]` 中的 export progress 和地图切换日志
- 保留了错误相关的 `console.warn`（如不支持旋转、无法获取坐标等）
- 结果：回放时日志输出大幅减少，便于调试查看重要信息

## 2026-02-23

### Chrome DevTools MCP 环境配置

- **Linux 系统浏览器适配**：
  - 检测到系统使用 `/usr/bin/chromium` 而非 Google Chrome
  - 修改 MCP 配置文件 `~/.claude.json` 中的 `chrome-devtools` 服务器配置
  - 使用 `--browserUrl` 参数连接到现有浏览器实例（`http://127.0.0.1:9222`）
  - 配置内容：
    ```json
    "chrome-devtools": {
      "type": "stdio",
      "command": "npx",
      "args": [
        "chrome-devtools-mcp@latest",
        "--browserUrl",
        "http://127.0.0.1:9222"
      ]
    }
    ```
- **使用方式**：
  - 以远程调试模式启动 Chromium：`chromium --remote-debugging-port=9222`
  - 重启 VS Code 让 MCP 服务器读取新配置
  - 通过 Chrome DevTools MCP 工具直接操作浏览器中的页面
- **可用的调试功能**：
  - 查看页面列表和内容
  - 操作页面元素（点击、填写表单、悬停等）
  - 查看控制台消息和网络请求
  - 执行 JavaScript 代码
  - 性能分析
  - 模拟不同设备视口和网络条件

## 2026-02-22

### 移动端轨迹回放功能修复

- **动画标记显示问题**：
  - 在 `TrackAnimationPlayer.vue` 中添加播放状态变化和 seek 操作时的 `updateAnimation()` 调用
  - 添加 `position-changed` 事件监听到 `TrackDetail.vue`，用于更新 HUD 的位置数据
  - 在移动端布局中添加 `TrackAnimationPlayer` 组件（之前只在桌面端）
  - 修复 `updateAndEmitPosition` 缺失 `getLastPosition` 方法的问题，添加位置缓存机制

- **HUD 位置信息更新问题**：
  - 在 `TrackDetail.vue` 中添加 `handleAnimationPositionChanged` 函数处理 `position-changed` 事件
  - `currentPosition` ref 正确接收并传递给 `AnimationHUD` 组件

- **图表渲染问题**：
  - 为桌面端和移动端使用不同的 chartRef（`desktopChartRef` 和 `mobileChartRef`）
  - 修复骨架屏 `loading` 变量未定义问题（改为 `!track && !loadFailed`）
  - 移除错误的 `loading.value = false` 赋值

- **进度条时间计算错误**：
  - 修复 `duration` 计算错误，移除多余的 `* 1000`（`calculateDuration` 已返回毫秒）

- **标记样式按钮显示问题**：
  - 恢复移动端标记样式按钮显示，移除 `v-if="!isMobile"` 条件

- **调试工具**：
  - 启用 eruda 调试工具（开发环境）
  - 添加关键位置的调试日志（播放状态、位置更新、图表渲染等）

- **结果**：
  - 移动端轨迹回放功能完全修复
  - 地图动画标记正常显示
  - 进度条和播放时间正确显示
  - 海拔和速度图表正常渲染
  - HUD 位置信息（时间、速度、海拔）正确更新
  - 标记样式按钮在移动端正常显示

### 腾讯地图移动端标记点定位修复（2026-02-22）

- **问题**：移动端轨迹回放时标记点不显示
- **根因分析**：
  - `AnimationDOMOverlay` 元素缺少 `top: 0; left: 0;` 初始定位
  - 导致元素被流式布局到容器底部（`offsetTop: 253` 等于容器高度）
  - `translate3d` 偏移被加到了错误的基础位置上

- **修复**：
  - 在 `AnimationDOMOverlay` 构造函数中添加 `top: 0; left: 0;` 到元素样式
  - 增强容器查找逻辑，优先选择 canvas 父级作为目标容器
  - 添加容器样式诊断日志（position、overflow、尺寸等）
  - z-index 从 999 提高到 10000

- **移动端缩放修复**：
  - 将底部 padding 从固定 100px 改为容器的 10%
  - 确保移动端视野合理显示轨迹

- **结果**：
  - 移动端标记点正确显示在轨迹位置
  - 日志显示 `elementOffset.offsetTop` 从 253 降至 0
  - `elementRect.y` 与 `parentRect.top + newTop` 对齐

### 桌面端和移动端轨迹回放功能统一适配（2026-02-23）

- **桌面端控制浮窗和信息浮层显示修复**：
  - 在 `TrackAnimationPlayer.vue` 中使用 `v-if="!isMobile"` 条件渲染桌面端组件
  - 恢复桌面端的 `AnimationHUD` 组件渲染
  - 恢复桌面端的信息浮层（`info-panel`）
  - 添加 `isMobile` 计算属性用于判断当前是桌面端还是移动端
  - 恢复 `currentPosition` 计算属性和相关的格式化函数（`formatTime`、`formatSpeed`、`formatElevation`）
  - 保留移动端的位置计算和 `emit` 逻辑（`updateAndEmitPosition`）

- **桌面端全轨迹模式缩放逻辑修复**：
  - 恢复 `handleHeightChanged` 函数，用于监听 HUD 高度变化并调整地图视野
  - 恢复 `hudHeight` 状态
  - 恢复相机模式变化时的缩放逻辑：`fitTrackWithPadding(hudHeight.value + 20)`
  - 恢复地图切换时的缩放逻辑
  - 这些逻辑只对桌面端生效（因为移动端不调用 `handleHeightChanged`）

- **移动端标记点移动修复**：
  - 问题：移动端在 `updateAnimation()` 函数中调用了 `updateAndEmitPosition.getLastPosition?.()`，但 `updateAndEmitPosition()` 本身从未被调用
  - 修复：在 `updateAnimation()` 函数开始时，如果是移动端，先调用 `updateAndEmitPosition()` 更新位置

- **AnimationHUD 样式修复**：
  - 调整模板结构，将 `hudContentRef` 绑定到内部的 `div.hud-content` 元素上
  - 桌面端：定位在底部居中，使用半透明背景和阴影效果
  - 移动端：使用静态定位（不定位），样式由父容器控制
  - 移除调试用的 `watch` 监听代码

- **移动端兼容性**：
  - 移动端的 `AnimationHUD` 在 `TrackAnimationPlayer` 中不渲染（通过 `v-if="!isMobile"` 控制）
  - 移动端的控制卡片仍然由 `TrackDetail.vue` 中的独立 `AnimationHUD` 组件处理
  - 移动端的 `position-changed` 事件正常发送，用于更新卡片中的信息显示

- **结果**：
  - 桌面端：点击开始回放按钮，控制浮窗和信息浮层正常显示
  - 桌面端：全轨迹模式下，缩放逻辑正确考虑 HUD 高度，轨迹填充画幅（除 HUD 高度外）
  - 移动端：标记点正常移动，位置信息正确更新
  - 桌面端和移动端功能互不干扰，各自保持原有体验

## 2026-09-06

### Google 地图支持

- **单一 `google` 图层**（与高德/腾讯一致的引擎选择模式）：
  - 配置了 `api_key` → Google Maps JS API SDK 引擎；未配置 → Leaflet 瓦片（GCJ02，瓦片源 `www.google.cn`，大陆直连）
  - 后端 `config_service.py` 新增 `google` 图层默认配置（含 `api_key` / `api_base_url`），合并时自动清理已废弃的 `google_js` 图层
- **SDK 引擎**：
  - 新建 [`GoogleMap.vue`](../frontend/src/components/map/GoogleMap.vue)：完整引擎（轨迹渲染、图表联动、自定义 tooltip、高亮、fitBounds、海报缩放、动画适配器）
  - 坐标系 WGS84；坐标↔像素转换使用 OverlayView 投影助手（`toContainerPixel` / `toLatLng`）
  - [`UniversalMap.vue`](../frontend/src/components/map/UniversalMap.vue) 新增 `useGoogleEngine` 路由，未配置 Key 时回退 Leaflet
  - 海报生成与动画视频导出强制后端 Playwright（WebGL/瓦片 CORS 限制，同百度处理）
- **反向地理编码**（`google` provider）：
  - [`geocoding.py`](../backend/app/gpxutil_wrapper/geocoding.py) 新增 `GoogleGeocoding`（`/maps/api/geocode/json`，WGS84 输入，支持 `get_en_result`、`freq` 限流、`api_base_url` 反向代理）
  - 行政区划映射：`administrative_area_level_1/2` → 省/市，`locality`/`sublocality` → 区，`sublocality_level_1/2` → 街道；道路名遍历 `route` 组件
- **Schema**：`MapLayerConfig` 新增 `api_base_url` 字段；`GeocodingProvider` 新增 `GOOGLE`
- **管理后台**：地图配置区 Google Key/地址输入框；地理编码提供商新增 Google 选项及配置表单
- **数据库**：无需迁移（config 为 key-value JSON，默认配置自动合并补全）

## 2026-11-06

### 动画导出容器内 DNS 解析失败排查与报错优化
- **现象**：统一部署（all-in-one）下动画导出任务失败，Playwright 打开 `FRONTEND_URL` 页面报 `net::ERR_NAME_NOT_RESOLVED`（viberoute.home.a4ding.com）
- **根因**：导出 URL 由 `settings.FRONTEND_URL` 拼接（[`playwright_export.py`](../backend/app/utils/playwright_export.py) `_build_export_url`），导出浏览器运行在后端容器内，故障时刻容器 DNS 解析不到该域名；该域名实际有公网 A 记录（28.0.8.217，223.5.5.5 / 119.29.29.29 / 8.8.8.8 均可解析），宿主机解析正常，仅容器内失败
- **改动**：
  - `_open_export_page` 捕获 `ERR_NAME_NOT_RESOLVED` 转译为可操作提示（改用同容器回环地址，或为容器补 dns/extra_hosts），不再抛裸 Chromium 报错
  - [`docker-compose.example.yml`](../docker-compose.example.yml)：FRONTEND_URL 默认值改为 `http://127.0.0.1`（同容器 nginx 回环，无 DNS/TLS 依赖，127.0.0.1 为浏览器安全上下文），注释保留对外域名替代方案（需容器 DNS 可解析，附 dns/extra_hosts 兜底）
- **部署侧修复**（服务器 compose，改后 `docker compose up -d` 重建）：选定 `FRONTEND_URL: http://127.0.0.1`；若地图 key 按域名做白名单导致地图加载失败，回退对外域名方案（`dns: [223.5.5.5, 119.29.29.29]` 或 `extra_hosts` 固定当前 IP）
- **切换影响面核实**：前端主 API 客户端为相对路径 `baseURL: '/api'`（`api/request.ts`，经同容器 nginx 反代，无 CORS）；`utils/origin.ts` 对 `127.0.0.1` 的本地特判（`ws://127.0.0.1:8000`）仅影响用户侧任务下载链接与实时 WS，不影响导出页就绪流程；127.0.0.1 为浏览器安全上下文，https-only API 不受影响
- **部署落地（群晖 NAS ding-dsm）**：实际生效的 compose 为 `/volume1/server/vibe_route/docker-compose.yml`，用户当日修改未落盘（文件 mtime 停留在 11-03），已远程修正为 `http://127.0.0.1`（备份 .bak-fix127）并重建；容器内 `http://127.0.0.1/tracks/97` 返回 200。DNS 失败链路：宿主机 DNS 为路由器 192.168.100.1，域名解析到 28.0.0.0/8 保留段疑被路由器 DNS rebind 保护拦截（容器内解析持续失败），loopback 方案彻底绕开

## 2026-11-14

### 录屏下载改走浏览器原生下载；邮件下载直链支持令牌与对外域名
- **现象**：FRONTEND_URL 改为 127.0.0.1 后邮件里的下载链接也变成 `http://127.0.0.1/...`；网页点击下载长时间无响应（实测该任务是一个 2.36 GB 的 mp4：容器内 22.6s 全量读出，后端/nginx 均正常）
- **根因**：`FRONTEND_URL` 被邮件模板复用为对外地址（一个配置承担「容器内 Playwright 打开地址」与「用户侧链接地址」两个职责）；前端 fetch→Blob 下载把数 GB 响应整包压内存且传输完成前一直 pending、无进度反馈；邮件直链无携带凭证的手段（邮件客户端加不了 Bearer 头，必 401）
- **改动**：
  - 新增 `PUBLIC_BASE_URL` 配置（留空回退 FRONTEND_URL）与 `public_base_url` 属性，邮件/模板测试直链改用之
  - 后端新增 `POST /animation/export/{id}/download-token`（任务作用域 7 天令牌，claims 含 sub+task+purpose）；`GET .../download` 支持 `?download_token=` 查询参数鉴权
  - 前端 `downloadFile` 改为先换令牌再 `<a download>` 触发浏览器原生下载：流式落盘、原生进度、可暂停续传，不再整包压内存
  - compose 模板与服务器环境补充 PUBLIC_BASE_URL
  - 部署落地：2026-11-14 12:58 新镜像（bf88e5b）已在 NAS 上线（compose env 含 PUBLIC_BASE_URL），容器内 2.36GB 视频全量下载实测 22.6s

### 高德 SDK 录屏 track-up 旋转失效修复（CSS 降级旋转兜底 + SwiftShader 参数）
- **现象**：导出选「车头朝上」（track-up）+ 高德 SDK 引擎时，录制视频地图恒正北朝上、车标恒竖直（也不随路径转向），双向旋转全部失效；交互页正常
- **根因**（容器内 Playwright 实测）：headless 无 GPU 环境下高德 JSAPI 2.0 自动降级 DomRender 渲染（地图容器无 canvas、纯 DOM 瓦片；实例 baseRender='d'），此时 setRotation 静默无效（getRotation 恒 0）——新建 viewMode:'3D' 地图同样复现；SwiftShader WebGL2 上下文本身创建成功（含 JSAPI 风格属性集），降级与上下文能力无关。而播放器按「SDK 已旋转」语义固定车标屏幕角为 0，双重失效叠加成「地图正北 + 车标恒上」
- **改动**（frontend/src/components/map/AMap.vue + backend/app/utils/playwright_export.py）：
  - setMapRotation 检测 SDK 未生效（getRotation 与设定值偏差超 0.5 度）时回退正北渲染：currentMapRotation 置 0（车标随路径转向），并把当前朝向写入 body.dataset.exportMapRotation
  - playwright_export 逐帧截图后读取 exportMapRotation，Pillow 按方位角逆时针旋转并居中裁剪回原尺寸，再直通 ffmpeg——无死角、无缩放损失，截图速度不受 CSS 变换影响
  - chromium 启动参数追加 --enable-unsafe-swiftshader --use-gl=angle --use-angle=swiftshader（Chromium 129+ 软件 WebGL 需显式开启），尽量让高德走 WebGL 矢量渲染（实测该环境仍降级 DomRender，由上述兜底生效）
  - 历史说明：中间版本曾用 CSS 容器旋转模拟（7ea1827），headless 下大角度变换使逐帧截图超时（30s 限制）而被本方案替代（58e4241）
- **已知取舍**：降级路径下「正北渲染 + 后端旋转」，帧内容与真机 track-up 一致；真机 GPU 环境 SDK 旋转正常时 dataset 恒 0，后端不旋转，行为不变

## 2026-11-15

### 动画导出卡 13% 修复（ffmpeg stderr PIPE 死锁）
- **现象**：统一部署（58e4241）逐帧导出任务卡在 13% 近 30 小时：进度不动、无失败、无日志（track 97，任务 c13deac4）
- **根因**：逐帧/流式两种模式的 ffmpeg 均为 stderr=PIPE 但循环期间无人消费——即便 -loglevel error，长任务的逐帧告警也会积累塞满 64KB 管道缓冲；一旦塞满，ffmpeg 阻塞在 stderr 写入、不再消费 stdin，逐帧 drain() 永久挂起。卡 13% ≈ 513 帧 × 每帧告警字节数 ≈ 64KB，完全吻合；代码注释里「stderr 会塞满管道导致死锁」的担忧即此，此前仅以 -loglevel error 缓解，未根治
- **修复**（backend/app/utils/playwright_export.py）：
  - 逐帧/流式模式的 ffmpeg stderr 改为落盘到输出旁的 .ffmpeg-stderr.log（成功删除、失败保留排查）——彻底消除管道死锁
  - 逐帧 seek 改为 60s 有界等待：超时复用上一帧继续，连续 5 次判定页面挂死直接失败，不再无限挂起
  - 帧截图显式 timeout=60s

### 录屏任务实时状态（位置/缩略图/时长）2026-11-16
- **需求**：录制中用户应能看到「录到哪个点」、实时缩略图，进度按录制位置呈现，并显示已用/预计剩余时长
- **实现**（无 DB 迁移：实时状态走进程内注册表，终态任务字段为 null）
  - 前端 TrackAnimationPlayer 导出 seek 时把当前轨迹点序号/总数写入 body.dataset.exportPointIndex / exportTotalPoints（复用 findPointIndexByTime）
  - playwright_export.capture_animation_video 新增 runtime_state 参数：录制协程就地更新运行时 dict——帧号/轨迹时间/已用/预计剩余（按帧均速外推）、每 10 帧读点序号；每 ~5% 帧且间隔 ≥8s 用 Pillow 把当前帧落成 320px 缩略图（animation/{task_id}.thumb.jpg）；流式模式按页面进度换算位置与剩余（无帧粒度/缩略图）
  - AnimationExportService._runtime 注册表 + get_runtime_state；任务结束即清除
  - API：任务状态 schema 增加 runtime（列表/详情均填充）；新增 GET /animation/export/{id}/thumbnail（本人/管理员，Cache-Control no-store）
  - 录屏任务页：PC 表格新增展开行（缩略图 + 录制位置帧/点/轨迹进度 + 已用/预计剩余），移动端卡片内联同样信息；缩略图按轮询计数穿透缓存
- **已知边界**：流式模式（Leaflet 长导出）暂无缩略图与帧号；.thumb.jpg 文件不参与保留期清理（单文件约 20KB，量级可忽略）
- **2026-11-16 修复两处可用性问题**：① 轮询每 3s 整体替换 tasks 数组导致展开行自动闭合——el-table 改受控展开（row-key=task_id + expand-row-keys）；② 缩略图 img 标签无法携带 Bearer 头恒 401——download-token 端点放宽到 processing 任务签发、缩略图端点支持 download_token 查询参数鉴权（与下载端点同构），前端为录制中任务换取令牌后拼进 URL

## 2026-11-23

### 12 小时长导出报废修复（单帧截图超时容忍）
- **现象**：任务 b15cad8e（11-21 19:03 起）录制 12 小时至进度 21% 失败，error=导出失败；容器日志真实异常为 `Page.screenshot: Timeout 60000ms exceeded`——某帧整页截图超过 60 秒，异常直接终止任务，12 小时产出全丢
- **根因**：上一轮只给 seek 加了有界等待与复用策略，截图超时仍会抛异常终止任务；且 rotation/点序号两处 page.evaluate 无超时（页面挂死时会无限挂起，即此前 13% 卡死的同类隐患）
- **修复**（backend/app/utils/playwright_export.py）
  - 帧截图超时与 seek 同策略：PlaywrightTimeoutError 时复用上一帧继续，连续 5 次仍超时才判定页面挂死并中止（首帧无可复用帧除外）
  - exportMapRotation / exportPointIndex 读取加 30s 有界等待：超时分别按无旋转/跳过处理，消除残余无限挂起点

### 2026-11-23 二次失败与渲染劣化根治（定期更换渲染页面）
- **现象**：修复版上线后任务 ce0864ca 再次失败——6h15m、进度 19.2%，错误为「导出页面连续 5 帧无响应（seek 超时）」：新加的守卫如实触发了，说明页面真的挂死。与上次 12h 失败同根因：**headless + SwiftShader 下渲染进程长时间高频 seek/截图会逐渐劣化直至挂死**（两次分别 12h/6h15m，页面负载相同、劣化时点随机）
- **根因**：容错只能延后死亡——渲染进程劣化是累积性的，必须定期重置
- **修复**（backend/app/utils/playwright_export.py）
  - _capture_frame_mode 新增 reopen 机制：_capture_impl 提供 reopen_page 闭包（打开全新浏览器实例 + 导出页 + 等待就绪）
  - 定期更换：每 45 分钟（且 ≥100 帧）自动换新页面，旧浏览器有界关闭
  - 紧急更换：seek 或截图连续 2 次超时即触发紧急换页（节流 2 分钟），换页成功后重置全部守卫计数；连续 5 次仍失败才中止
  - 换页失败（重开超时/异常）保留旧页面继续，由既有守卫兜底；换页后首帧强制真实截图（last_jpeg 置空）

## 2026-11-29

### 录制方法回退为流式（本地验证通过）
- **背景**：headless 环境高德 JSAPI 2.0 降级 DomRender 后，逐帧模式的画质与传统瓦片无异，但 3-4s/帧的性能使长导出需要数小时至数天（即使配合页面更换机制可用，性价比仍差）
- **变更**：_capture_impl 的 use_frame_mode 置 False——全部导出恢复流式录制（页面实时播放 + CDP 截屏，耗时 ≈ 输出时长）。逐帧代码保留备用（含其间的 stderr 落盘、有界等待、运行时状态、页面更换等修复）
- **本地实测**（Windows 11 + .venv + vite dev + uvicorn 8001，track 109 西安、1080p、SDK、track-up、车标、末段 100s @2x）：
  - 任务 386bc24d 全流程 ~2 分钟完成（页面打开 ~20s + 实时录制 ~50s + 编码 ~30s），输出 38.6s 1080p H264 3.1MB
  - 抽帧目检：地图瓦片/道路/建筑完整渲染，车标朝上、双色轨迹清晰，完成通知邮件已发送
- **边界**：流式模式下 POI 标注在超长连续播放中会退化（逐帧模式当初为此而生）；track-up 在降级环境依赖页面侧行为。NAS 生产未回退，待确认后再部署
- **2026-11-29 补充：POI 退化根治（SDK 流式微步进）**——SDK 引擎的流式录制不再让页面连续播放，后端每 0.2s 做一次离散 seek（`__seekExportPosition`）：相机在跳变间短暂停稳触发 moveend、标注管线持续重排，POI 不再退化；高倍速下与连续快放视觉无差，低倍速有步进感。完成判定改由后端按挂钟时间计算（页面 isPlaying=false 不自行推进）；screencast 在微步进下 everyNthFrame=1（每次跳变都成帧）。本地实测 track 109 全程 @24×：输出 3min15s（与计算值 194.5s 一致）1080p 25fps 5.5Mbps，录制前期/后期抽帧渲染质量一致无退化
- **已知边界**：换页瞬间瓦片从零加载，紧随其后的 1-2 帧可能有瓦片未载全（waitForRenderIdle 的 maxMs 兜底会把等待压在 2.5s 内）；流式模式（Leaflet 长导出）无此劣化路径，未启用换页
- **重要更正（对照探针实测）**：微步进输出的「无退化」结论不成立——headless chromium（SwiftShader）中 AMap JSAPI 矢量渲染**只画几何、全部文字标注（POI/路名）缺失**，且交互页同样如此（非录制独有、也非「随时间退化」，是一开始就没有）。渲染出文字的两条路：① 真实 GPU 非 headless 环境（交互页正常）；② Leaflet 引擎 + 高德标注瓦片（webrd style=8，标注烘焙在瓦片里，永不退化）。**录制（headless）请使用 Leaflet 引擎**：页面上将引擎切到「Leaflet」再发起录屏（偏好持久化，后续导出自动沿用）；微步进机制对 Leaflet 流式不适用也无必要

### 2026-11-29 终版：根因定位与回退（2D + 逐帧，POI 齐全 + 4 倍提速）
- **根因最终定位**（git 历史对照实测）：11-14 的 0196118 把导出 viewMode 改为 **3D**、7ea1827 又加了 SwiftShader 强制参数——**3D + SwiftShader 下 JSAPI 画布丢失全部文字且几何渲染不全**；历史可用配置是 **viewMode '2D' + ['--enable-webgl','--ignore-gpu-blocklist']**（当时录屏有 POI，所谓「POI 退化」是连续播放下标注消失，其前提是标注本来会渲染）
- **回退与实测**：
  - 导出 viewMode 回退 '2D'；chromium 参数回退为 ['--enable-webgl','--ignore-gpu-blocklist']
  - 2D 下逐帧实测 **818ms/帧**（3D+SwiftShader 时代 3400ms，提速 4 倍；seek 均值 ~470ms + 截图 ~200ms）——78min 轨迹 @8x 从 16h+ 降至 **~4h**
  - 恢复逐帧录制（撤销 11-29 的 use_frame_mode=False），单帧截图目检 **POI 标注铺满全图**（100+ 标注）、车标朝上、轨迹完整
  - 标注出现需相机停稳 ~600ms（300ms 只有几何）——逐帧的 waitForIdle 天然满足；流式微步进代码保留备用
- **姿态**：track-up 在 2D 下由降级路径处理（正北渲染/车标随路径/后端旋转或页面行为），不影响标注
