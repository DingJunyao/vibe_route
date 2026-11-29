# backend/app/utils/playwright_export.py

import asyncio
import base64
import io
import json
import math
import os
import subprocess
import sys
import time
from typing import Callable, Optional
from pathlib import Path
from datetime import datetime
from urllib.parse import urlencode, urlparse

from PIL import Image
from playwright.async_api import async_playwright
from playwright.async_api import TimeoutError as PlaywrightTimeoutError

from ..core.config import settings
from ..schemas.animation import AnimationExportRequest

# 分辨率映射（视口尺寸）
RESOLUTION_DIMENSIONS = {
    '720p': (1280, 720),
    '1080p': (1920, 1080),
    '4k': (3840, 2160),
}

# 导出参数
EXPORT_FPS = 30                 # 逐帧模式的输出帧率
# 页面更换周期（秒）：headless + SwiftShader 下渲染进程长时间高频 seek/截图会逐渐
# 劣化直至挂死（11-21/11-22 两次长导出失败根因，分别 12h/6h15m），定期换新页面
PAGE_REOPEN_INTERVAL_S = 45 * 60
FRAME_JPEG_QUALITY = 92         # 逐帧截图 JPEG 质量
SCREENCAST_JPEG_QUALITY = 90    # 流式录制 CDP screencast JPEG 质量
FRAME_MODE_MAX_FRAMES = 900     # Leaflet 引擎逐帧模式帧数上限（约 30s @30fps），更长输出走流式录制（SDK 引擎不受此限，一律逐帧防 POI 退化）
FFMPEG_CRF = '16'               # H.264 恒定质量（越小越清晰）
WARM_LEAD_OUTPUT_S = 45.0       # 预热页领先主录制页的输出时间（秒）
WARM_FOLLOW_INTERVAL_S = 2.0    # 预热页跟随定位间隔（秒）

# 流式录制：CDP screencast 每帧事件回调 → ffmpeg stdin 的传输任务
def _start_frame_pump(
    cdp,
    ffmpeg_stdin,
) -> tuple:
    """
    启动帧搬运线程：从同步队列取 screencast 帧写入 ffmpeg stdin
    （挂钟时间戳由 -use_wallclock_as_timestamps 赋予），随后调度 screencastFrameAck。

    base64 解码与管道写放在独立线程（阻塞写天然形成对编码器的背压），
    事件循环每帧只剩入队与 ACK 调度——避免 HTTP 接口在录制期间被饿死。

    Returns:
        (on_frame, stop)：on_frame 为 CDP screencastFrame 事件回调；stop 用于收尾
    """
    import queue as pyqueue
    import threading

    sync_q: pyqueue.Queue = pyqueue.Queue(maxsize=400)
    loop = asyncio.get_running_loop()

    def ack(session_id: str) -> None:
        async def _ack() -> None:
            try:
                await cdp.send('Page.screencastFrameAck', {'sessionId': session_id})
            except Exception:
                pass
        loop.create_task(_ack())

    def worker() -> None:
        while True:
            params = sync_q.get()
            if params is None:
                break
            try:
                ffmpeg_stdin.write(base64.b64decode(params['data']))
            except (BrokenPipeError, OSError, ValueError):
                break
            ack(params['sessionId'])

    thread = threading.Thread(target=worker, daemon=True)
    thread.start()

    def on_frame(params) -> None:
        # 队列满时立即回执丢弃该帧（挂钟时间轴下表现为一瞬停帧），防止内存堆积
        try:
            sync_q.put_nowait(params)
        except pyqueue.Full:
            ack(params['sessionId'])

    def stop() -> None:
        sync_q.put(None)

    return on_frame, stop


def _capture_in_proactor_loop(
    track_id: int,
    duration_ms: float,
    token: str,
    request: AnimationExportRequest,
    progress_callback: Optional[Callable[[float], None]],
    task_id: str = '',
    cancel_check: Optional[Callable[[], bool]] = None,
    runtime_state: Optional[dict] = None,
) -> str:
    """
    在独立线程的 Proactor 事件循环中执行录制

    Windows 上 VSCode debugpy 调试时主事件循环为 SelectorEventLoop（不支持子进程），
    无法启动 Playwright 浏览器子进程；此处直接实例化 Proactor 循环规避。
    注意：不能通过 set_event_loop_policy 设置（debugpy 会拦截该调用），
    因此直接用构造器创建，绕过 policy 机制。
    线程无法被 asyncio 取消，取消依赖 cancel_check 的协作式检查。
    """
    loop = asyncio.ProactorEventLoop()
    asyncio.set_event_loop(loop)
    try:
        return loop.run_until_complete(
            _capture_impl(track_id, duration_ms, token, request, progress_callback, task_id, cancel_check, runtime_state)
        )
    finally:
        loop.close()
        asyncio.set_event_loop(None)


async def capture_animation_video(
    track_id: int,
    duration_ms: float,
    token: str,
    request: AnimationExportRequest,
    progress_callback: Optional[Callable[[float], None]] = None,
    task_id: str = '',
    cancel_check: Optional[Callable[[], bool]] = None,
    runtime_state: Optional[dict] = None,
) -> str:
    """
    使用 Playwright 录制动画视频，合成为 H.264 MP4

    打开前端轨迹详情页的导出模式，按引擎选择采集方式：
    - SDK 引擎（amap/baidu/tencent/google，engine 为空时页面默认也是 SDK）：
      一律逐帧截图——对每帧调用页面 `__seekExportFrame(t)`（定位动画 → 等待
      moveend 与画布收敛，让 SDK 矢量标注管线恢复）后截图。SDK 矢量渲染的
      POI 标注只在相机停稳时重排，连续播放会使 POI 在录制中后段持续退化消失
      （路网/建筑仍在；amap_remotion 项目以逐帧方案验证为唯一不退化的录制方式）。
      JPEG 帧直通 ffmpeg stdin（CFR），不落盘中间帧；
    - Leaflet 引擎：短输出（≤ FRAME_MODE_MAX_FRAMES/EXPORT_FPS 秒）逐帧截图；
      长输出（数小时）CDP screencast 流式录制——页面实时播放，JPEG 帧经
      ffmpeg stdin（挂钟时间戳）流式编码，耗时 ≈ 输出时长。栅格瓦片没有
      标注管线问题，瓦片门控与预热页兜底加载质量。

    Args:
        track_id: 轨迹 ID
        duration_ms: 轨迹总时长（毫秒）
        token: 用户 token（注入页面 localStorage 以复用登录会话）
        request: 导出请求（含分辨率、倍速与视图状态）
        progress_callback: 进度回调（0-100）
        task_id: 任务 ID（用于文件命名）
        cancel_check: 取消检查（返回 True 时尽快抛出中止录制），线程路径必须提供

    Returns:
        下载路径（相对于 EXPORT_DIR，例如 animation/xxx.mp4）
    """
    if sys.platform == 'win32':
        return await asyncio.to_thread(
            _capture_in_proactor_loop,
            track_id,
            duration_ms,
            token,
            request,
            progress_callback,
            task_id,
            cancel_check,
            runtime_state,
        )
    return await _capture_impl(track_id, duration_ms, token, request, progress_callback, task_id, cancel_check, runtime_state)


def _build_export_url(track_id: int, request: AnimationExportRequest, width: int, height: int) -> str:
    """构造导出模式页面 URL（含视图状态参数）"""
    params = {
        'export': 'true',
        'speed': request.speed,
        'startTime': request.start_time,
        'camera': request.camera_mode,
        'orientation': request.orientation_mode,
        'marker': request.marker_style,
        'infoPanel': '1' if request.show_info_panel else '0',
        'hud': '1' if request.show_hud else '0',
    }
    if request.layer_id:
        params['layer'] = request.layer_id
    if request.engine:
        # 地图引擎（SDK / Leaflet 瓦片），与用户点击导出时一致
        params['engine'] = request.engine
    if request.zoom is not None:
        # 画幅修正：用户在详情页的 zoom 是基于其地图画幅调整的，
        # 导出画幅（如 1920x1080）与详情页画幅不同，按最小维度比例修正 zoom，
        # 保证用户在详情页看到的内容完整包含在导出画面中。
        zoom = request.zoom
        if request.viewport_width and request.viewport_height:
            export_min = min(width, height)
            viewport_min = min(request.viewport_width, request.viewport_height)
            if viewport_min > 0 and export_min > 0:
                zoom += math.log2(export_min / viewport_min)
        params['zoom'] = zoom
    if request.center_lat is not None and request.center_lng is not None:
        params['centerLat'] = request.center_lat
        params['centerLng'] = request.center_lng

    return f"{settings.FRONTEND_URL}/tracks/{track_id}?{urlencode(params)}"


async def _open_export_page(
    p,
    track_id: int,
    width: int,
    height: int,
    token: str,
    request: AnimationExportRequest,
):
    """
    启动浏览器并打开导出模式页面，等待就绪（数据加载 + 地图渲染完成）

    Returns:
        (browser, context, page)
    """
    url = _build_export_url(track_id, request, width, height)

    browser = await p.chromium.launch(
        # PLAYWRIGHT_HEADED 开启时有头模式：可在屏幕上实时观看回放录制过程（调试用）。
        # 截图/CDP screencast 仍按视口分辨率渲染，输出视频不受窗口大小影响
        # SwiftShader 软件 WebGL：headless 无 GPU 环境下让高德 JSAPI 走 WebGL 矢量
        # 渲染而非 DomRender 降级（DomRender 下 setRotation 无效，track-up 导出失效，
        # 地图恒正北朝上）。Chromium 129+ 软件渲染需显式 --enable-unsafe-swiftshader
        headless=not settings.PLAYWRIGHT_HEADED,
        args=[
            '--enable-webgl',
            '--ignore-gpu-blocklist',
        ],
    )
    context = await browser.new_context(
        viewport={'width': width, 'height': height},
    )
    # 注入登录会话（复用导出用户自己的 token）
    await context.add_init_script(
        f"localStorage.setItem('token', {json.dumps(token)});"
    )

    page = await context.new_page()
    # 页面存在持续轮询/WebSocket 连接，networkidle 永不满足，改用 domcontentloaded
    try:
        await page.goto(url, wait_until='domcontentloaded', timeout=60000)
    except Exception as e:
        # FRONTEND_URL 域名在容器内解析失败时 Playwright 只抛裸的 net::ERR_NAME_NOT_RESOLVED，
        # 难以定位；转译成可操作的提示（改用容器内可达地址，或为容器补 dns/extra_hosts）
        if 'ERR_NAME_NOT_RESOLVED' in str(e):
            host = urlparse(settings.FRONTEND_URL).hostname or settings.FRONTEND_URL
            raise RuntimeError(
                f"FRONTEND_URL 域名在容器内无法解析（{host}）。导出浏览器运行在后端容器内，"
                "该地址必须容器内可达：统一部署建议改为 http://127.0.0.1（同容器 nginx）；"
                "如需保留对外域名，请为容器配置 dns 或 extra_hosts 保证域名可解析。"
            ) from e
        raise

    await _wait_export_ready(page, track_id)
    return browser, context, page


async def _wait_export_ready(page, track_id: int) -> None:
    """等待页面就绪（前端设置 exportState='ready'）"""
    ready_deadline = time.time() + 60
    state = None
    while time.time() < ready_deadline:
        current_path = await page.evaluate("window.location.pathname")
        if not current_path.startswith(f'/tracks/{track_id}'):
            raise RuntimeError(f"导出页面跳转，当前路径: {current_path}")

        state = await page.evaluate("document.body?.dataset?.exportState || null")
        if state in ('ready', 'completed', 'failed'):
            break
        await asyncio.sleep(1)

    if state != 'ready':
        raise RuntimeError(f"导出页面未就绪（state={state or 'unknown'}）")


def _rotate_frame_jpeg(jpeg: bytes, rotation_deg: int) -> bytes:
    """正北帧按方位角逆时针旋转并居中裁剪回原尺寸。

    高德 JSAPI 2.0 在 headless/软件渲染环境降级 DomRender 后 setRotation 无效，
    页面按正北渲染并在 body.dataset.exportMapRotation 上报当前朝向；
    track-up 语义 = 方位角方向指向画面上方，故整帧逆时针旋转方位角度数，
    旋转扩边后取中心原图尺寸区域（无死角、无缩放损失）。"""
    img = Image.open(io.BytesIO(jpeg))
    w, h = img.size
    rotated = img.rotate(rotation_deg, expand=True, resample=Image.Resampling.BICUBIC)
    left = (rotated.width - w) // 2
    top = (rotated.height - h) // 2
    rotated = rotated.crop((left, top, left + w, top + h))
    buf = io.BytesIO()
    rotated.save(buf, "JPEG", quality=FRAME_JPEG_QUALITY)
    return buf.getvalue()


def _save_frame_thumbnail(jpeg: bytes, thumb_path: str) -> None:
    """帧 JPEG → 最长边 320px 缩略图落盘（录制实时预览用；失败由调用方忽略）"""
    img = Image.open(io.BytesIO(jpeg))
    img.thumbnail((320, 320))
    img.convert("RGB").save(thumb_path, "JPEG", quality=70)


async def _capture_frame_mode(
    page,
    track_id: int,
    duration_ms: float,
    request: AnimationExportRequest,
    final_path: Path,
    progress_callback: Callable[[float], None],
    cancel_check: Optional[Callable[[], bool]] = None,
    runtime_state: Optional[dict] = None,
    reopen_page: Optional[Callable] = None,
) -> None:
    """
    逐帧截图：每帧 seek → waitForIdle（moveend → 双 rAF → 画布收敛）→ 截图，
    JPEG 直通 ffmpeg stdin（-framerate CFR，不落盘中间帧）。

    为什么 SDK 引擎必须逐帧（amap_remotion 项目验证的唯一不退化方案）：
    SDK 矢量渲染的 POI 标注管线只在相机停稳（moveend/idle）时重排；流式模式的
    页面实时连续播放使地图永不停止，POI 在录制中后段持续退化消失（路网/建筑
    方块仍在）。逐帧模式每帧之间地图是空闲的，标注得以恢复后再截图。
    Leaflet 栅格瓦片没有标注管线问题，长输出保留流式模式（瓦片门控+预热页兜底）。
    """
    speed = max(request.speed, 0.25)
    start_ms = max(0.0, request.start_time)
    frame_count = int(math.ceil((duration_ms - start_ms) / 1000.0 / speed * EXPORT_FPS))

    if not await page.evaluate("typeof window.__seekExportFrame === 'function'"):
        raise RuntimeError("导出页面未暴露 __seekExportFrame（回放播放器未挂载）")

    # stderr 必须落盘而非 PIPE：即便 -loglevel error，长任务的逐帧告警也可能
    # 积累塞满 64KB 管道缓冲，ffmpeg 阻塞后不再消费 stdin，逐帧 drain 永久挂起
    #（2026-11-14 track 97 卡 13% 事故根因，见 changelog）。日志文件成功后删除、
    # 失败保留供排查。
    stderr_path = str(final_path) + ".ffmpeg-stderr.log"
    stderr_file = open(stderr_path, "wb")
    proc = await asyncio.create_subprocess_exec(
        'ffmpeg', '-y',
        '-loglevel', 'error', '-nostats',
        # 逐帧 JPEG 管道输入，输出强制 CFR = EXPORT_FPS（与帧序号一一对应）
        '-f', 'image2pipe', '-framerate', str(EXPORT_FPS), '-c:v', 'mjpeg',
        '-i', 'pipe:0',
        '-c:v', 'libx264', '-crf', FFMPEG_CRF, '-preset', 'veryfast',
        '-pix_fmt', 'yuv420p', '-movflags', '+faststart',
        str(final_path),
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.DEVNULL,
        stderr=stderr_file,
    )

    try:
        # 每帧预算 8s：SDK 引擎 waitForIdle 的画布收敛轮询上限 2.5s + seek/双色线更新/
        # 截图开销；预算只是卡死哨兵，尽量宽松（本机 SwiftShader + ffmpeg 并发编码时
        # 单帧实测 ~5s，真机 GPU 通常 <1s、amap_remotion 实测矢量 ~9fps）
        frame_deadline = time.time() + frame_count * 8.0 + 120
        last_jpeg: Optional[bytes] = None
        consecutive_seek_timeouts = 0
        consecutive_shot_timeouts = 0
        recording_started = time.monotonic()
        frames_since_reopen = 0
        last_reopen_mono = time.monotonic()

        async def _maybe_reopen_page(force: bool) -> None:
            """更换渲染页面（全新浏览器实例）：渲染进程长时间高频 seek/截图会逐渐
            劣化直至挂死——定期更换把劣化窗口限制在 reopen 间隔内；页面挂死时
            seek/截图守卫也会触发紧急更换（节流），录制不再因渲染劣化报废。"""
            nonlocal page, last_jpeg, frames_since_reopen, last_reopen_mono
            nonlocal consecutive_seek_timeouts, consecutive_shot_timeouts
            now_m = time.monotonic()
            if reopen_page is None:
                return
            if not force and (frames_since_reopen < 100 or now_m - last_reopen_mono < PAGE_REOPEN_INTERVAL_S):
                return
            if force and now_m - last_reopen_mono < 120:
                return  # 紧急更换至少间隔 2 分钟，避免重开风暴
            try:
                new_browser, new_page = await asyncio.wait_for(reopen_page(), timeout=180)
            except Exception:
                return  # 重开失败：保留旧页面继续，由 seek/截图守卫兜底
            try:
                await asyncio.wait_for(
                    _close_browser_quietly(page.context, page.context.browser), timeout=30
                )
            except Exception:
                pass  # 旧浏览器关闭失败不再阻塞（极少数渲染器完全僵死场景）
            page = new_page
            last_jpeg = None  # 新页面首帧必须真实截图
            frames_since_reopen = 0
            last_reopen_mono = now_m
            consecutive_seek_timeouts = 0
            consecutive_shot_timeouts = 0
        thumb_path = (runtime_state or {}).get('thumbnail_path')
        thumb_interval_frames = max(1, frame_count // 20)  # 每 ~5% 帧更新一次缩略图
        thumb_min_interval = 8.0  # 且至少间隔 8s，避免短视频缩略图刷屏
        last_thumb_time = 0.0
        for i in range(frame_count):
            if cancel_check is not None and cancel_check():
                raise RuntimeError("任务已取消")
            if time.time() > frame_deadline:
                raise RuntimeError(f"逐帧导出超时（{frame_count} 帧未在限时内完成）")
            t_ms = min(start_ms + i / EXPORT_FPS * speed * 1000, duration_ms)
            # 页面亚像素跳帧（相机位移 <0.6px）时返回 True：画面与上一帧完全相同，
            # 直接复用上一帧 JPEG，省掉一次 seek 等待与整页截图（静止段收益最大）
            # seek 有界等待：页面等待链意外卡死时不再无限挂起——复用上一帧继续，
            # 连续多次超时判定页面挂死，直接失败（避免任务永久卡在某帧）
            try:
                skipped = await asyncio.wait_for(
                    page.evaluate("(t) => window.__seekExportFrame(t)", t_ms),
                    timeout=60,
                )
                consecutive_seek_timeouts = 0
            except asyncio.TimeoutError:
                consecutive_seek_timeouts += 1
                if consecutive_seek_timeouts >= 5:
                    raise RuntimeError("导出页面连续 5 帧无响应（seek 超时），疑似页面挂死")
                if consecutive_seek_timeouts >= 2:
                    await _maybe_reopen_page(True)
                skipped = True
            if skipped and last_jpeg is not None:
                jpeg = last_jpeg
            else:
                # 截图超时与 seek 同策略：复用上一帧继续，单次卡顿不终止长任务
                #（b15cad8e 任务曾因单次 60s 截图超时报废 12 小时录制）；连续 5 次
                # 仍超时才判定页面挂死并中止，避免产出长时间重复画面
                reused = False
                try:
                    jpeg = await page.screenshot(type='jpeg', quality=FRAME_JPEG_QUALITY, timeout=60000)
                    consecutive_shot_timeouts = 0
                except PlaywrightTimeoutError:
                    consecutive_shot_timeouts += 1
                    if last_jpeg is None or consecutive_shot_timeouts >= 5:
                        raise RuntimeError("帧截图连续超时（页面疑似挂死），已中止避免产出重复画面")
                    if consecutive_shot_timeouts >= 2:
                        await _maybe_reopen_page(True)
                    reused = True
                if not reused:
                    # 高德 JSAPI 降级 DomRender（headless）时 track-up 旋转无效：页面按
                    # 正北渲染并把当前朝向写入 exportMapRotation——后端在此逐帧旋转画面
                    #（正北帧方位角 b → 画面逆时针旋转 b 度后轨迹指向画面上方）
                    try:
                        rotation_deg = await asyncio.wait_for(
                            page.evaluate(
                                "() => parseInt(document.body?.dataset?.exportMapRotation || '0', 10) || 0"
                            ),
                            timeout=30,
                        )
                    except asyncio.TimeoutError:
                        rotation_deg = 0  # 读取卡顿按无旋转处理，下一帧重试
                    if rotation_deg:
                        jpeg = _rotate_frame_jpeg(jpeg, rotation_deg)
                    last_jpeg = jpeg
                else:
                    jpeg = last_jpeg

            # 录制实时状态：位置/帧号/轨迹时间/已用/预计剩余（任务页轮询展示）；
            # 点序号每 10 帧读一次页面 dataset；缩略图按帧数+时间双节流落盘
            now_mono = time.monotonic()
            if runtime_state is not None:
                elapsed = now_mono - recording_started
                runtime_state.update({
                    'stage': 'recording',
                    'current_frame': i + 1,
                    'total_frames': frame_count,
                    'current_time_ms': int(t_ms),
                    'total_time_ms': int(duration_ms),
                    'elapsed_seconds': round(elapsed, 1),
                    'eta_seconds': round(elapsed / (i + 1) * (frame_count - i - 1), 1),
                })
                if i % 10 == 0:
                    try:
                        pt = await asyncio.wait_for(
                            page.evaluate(
                                "() => ({ i: parseInt(document.body?.dataset?.exportPointIndex || '-1', 10),"
                                " n: parseInt(document.body?.dataset?.exportTotalPoints || '0', 10) })"
                            ),
                            timeout=30,
                        )
                        if pt and pt.get('n', 0) > 0:
                            runtime_state['point_index'] = pt.get('i') if pt.get('i', -1) >= 0 else None
                            runtime_state['total_points'] = pt.get('n')
                    except Exception:
                        pass
                if thumb_path and (i == 0 or (i % thumb_interval_frames == 0 and now_mono - last_thumb_time >= thumb_min_interval)):
                    try:
                        _save_frame_thumbnail(jpeg, thumb_path)
                        last_thumb_time = now_mono
                        runtime_state['thumbnail_updated_at'] = round(time.time(), 1)
                    except Exception:
                        pass
            proc.stdin.write(jpeg)
            # drain 提供背压：ffmpeg 编码慢时暂停截图，不会堆积内存
            await proc.stdin.drain()
            if progress_callback:
                await progress_callback(10.0 + 80.0 * (i + 1) / frame_count)

            # 定期更换渲染页面，避免渲染进程长时间运行逐渐劣化挂死
            frames_since_reopen += 1
            if reopen_page is not None and (
                now_mono - last_reopen_mono >= PAGE_REOPEN_INTERVAL_S and frames_since_reopen >= 100
            ):
                await _maybe_reopen_page(False)

        if progress_callback:
            await progress_callback(92.0)

        # 收尾编码：帧写完后 ffmpeg 继续编码（x264 medium 长片需数分钟）。
        # asyncio wait_for 不会冻结事件循环，并发录制时其他任务不受影响
        proc.stdin.close()
        try:
            ffmpeg_returncode = await asyncio.wait_for(proc.wait(), timeout=1800)
        except asyncio.TimeoutError:
            proc.kill()
            raise RuntimeError("ffmpeg 逐帧合成超时")
        if ffmpeg_returncode != 0 or not final_path.exists():
            stderr_tail = open(stderr_path, "rb").read()[-400:].decode(errors="ignore")
            raise RuntimeError(f"ffmpeg 逐帧合成失败: {stderr_tail}")

        if progress_callback:
            await progress_callback(100.0)

        # 成功：stderr 日志已无排查价值，删除
        try:
            os.remove(stderr_path)
        except OSError:
            pass
    except BaseException:
        # 取消/异常/超时：终止 ffmpeg 并清理管道与残缺输出，防止残留进程
        try:
            if proc.stdin and not proc.stdin.closed:
                proc.stdin.close()
        except Exception:
            pass
        try:
            proc.kill()
        except Exception:
            pass
        raise
    finally:
        try:
            stderr_file.close()
        except Exception:
            pass


async def _capture_screencast_mode(
    context,
    page,
    track_id: int,
    duration_ms: float,
    request: AnimationExportRequest,
    final_path: Path,
    width: int,
    height: int,
    progress_callback: Callable[[float], None],
    cancel_check: Optional[Callable[[], bool]] = None,
    runtime_state: Optional[dict] = None,
    reopen_page: Optional[Callable] = None,
    micro_seek: bool = False,
) -> None:
    """
    流式录制：页面实时播放，CDP screencast JPEG 帧直通 ffmpeg stdin
    （挂钟时间戳，不落盘中间帧），耗时 ≈ 输出时长，支持数小时输出

    瓦片预热：录制全程开启「预热页」——同一上下文中的另一份同轨迹页面，
    由后端驱动它始终定位于主录制页前方 WARM_LEAD_OUTPUT_S（输出时间）的位置：
    小步寻址不触发 Leaflet 的瓦片请求中止，沿途瓦片（含旋转扩展范围与缩放
    档位变化）提前载入浏览器缓存（瓦片 max-age 3600），主录制页请求时命中
    缓存瞬时完成。预热页异常不阻断导出（瓦片门控兜底）。
    """
    speed = max(request.speed, 0.25)
    start_ms = max(0.0, request.start_time)
    out_duration_s = max(0.0, (duration_ms - start_ms) / 1000.0 / speed)

    # 阶段二：开启预热页（进度 2-8），初始定位于主录制页前方
    warm_page = None
    try:
        warm_url = _build_export_url(track_id, request, width, height)
        warm_page = await context.new_page()
        await warm_page.goto(warm_url, wait_until='domcontentloaded', timeout=60000)
        await _wait_export_ready(warm_page, track_id)
        warm_target_ms = min(start_ms + WARM_LEAD_OUTPUT_S * speed * 1000, duration_ms)
        await warm_page.evaluate("(t) => window.__seekExportPosition(t)", warm_target_ms)
        if progress_callback:
            await progress_callback(8.0)
    except Exception as e:
        # 预热页失败不阻断导出（瓦片门控兜底）
        print(f"[playwright_export] 预热页开启失败（门控兜底）: {e}")
        warm_page = None

    ffmpeg_proc = None
    stop_frame_pump = None
    # stderr 落盘（与逐帧模式同理：PIPE 长任务不消费会塞满缓冲导致死锁）
    stderr_path = str(final_path) + ".ffmpeg-stderr.log"
    stderr_file = open(stderr_path, "wb")
    try:
        ffmpeg_proc = subprocess.Popen(
            [
                'ffmpeg', '-y',
                '-loglevel', 'error', '-nostats',
                '-f', 'mjpeg', '-use_wallclock_as_timestamps', '1',
                '-i', 'pipe:0',
                '-c:v', 'libx264', '-crf', FFMPEG_CRF, '-preset', 'superfast',
                '-pix_fmt', 'yuv420p', '-movflags', '+faststart',
                str(final_path),
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=stderr_file,
        )

        cdp = await context.new_cdp_session(page)
        on_screencast_frame, stop_frame_pump = _start_frame_pump(cdp, ffmpeg_proc.stdin)

        cdp.on('Page.screencastFrame', on_screencast_frame)
        await cdp.send('Page.startScreencast', {
            'format': 'jpeg',
            'quality': SCREENCAST_JPEG_QUALITY,
            'maxWidth': width,
            'maxHeight': height,
            # 微步进模式每次跳变都是一次内容变化，必须逐帧送（约 5fps）；连续播放
            # 降至 ~20fps 降低事件循环与编码压力
            'everyNthFrame': 1 if micro_seek else 3,
        })

        if progress_callback:
            await progress_callback(10.0)

        # 播放驱动分两种：
        # - SDK 引擎微步进（micro_seek）：每 0.2s 一次离散 seek——相机在跳变之间短暂
        #   停稳，moveend 触发标注管线重排，解决连续播放时 POI 标注持续退化的问题
        #  （高倍速下跳进与连续快放视觉无差；低倍速会有步进感）；页面 isPlaying=false
        #   不自行推进，完成由后端按挂钟时间判定
        # - Leaflet 连续播放（rAF 驱动）：栅格瓦片无标注管线，离散跳进反而增加瓦片
        #   请求抖动
        seek_stop = asyncio.Event()
        seeker_task = None
        if micro_seek:
            async def _micro_seeker() -> None:
                base = time.monotonic()
                while not seek_stop.is_set():
                    try:
                        elapsed = time.monotonic() - base
                        t = min(start_ms + elapsed * 1000.0 * speed, duration_ms)
                        await asyncio.wait_for(
                            page.evaluate("(t) => window.__seekExportPosition && window.__seekExportPosition(t)", t),
                            timeout=5,
                        )
                        if t >= duration_ms:
                            seek_stop.set()
                            return
                    except Exception:
                        pass  # 页面暂忙时跳过本轮，下一轮按挂钟时间补进
                    await asyncio.sleep(0.2)
            seeker_task = asyncio.create_task(_micro_seeker())
        else:
            await page.evaluate("window.__startExportPlayback && window.__startExportPlayback()")

        out_duration_s = (duration_ms - start_ms) / 1000.0 / speed
        timeout_s = out_duration_s * 3 + 300
        deadline = time.time() + timeout_s
        sc_started = time.monotonic()
        state = None
        poll_i = 0
        while time.time() < deadline:
            if cancel_check is not None and cancel_check():
                raise RuntimeError("任务已取消")

            current_path = await page.evaluate("window.location.pathname")
            if not current_path.startswith(f'/tracks/{track_id}'):
                raise RuntimeError(f"导出页面跳转，当前路径: {current_path}")

            state = await page.evaluate("document.body?.dataset?.exportState || null")
            if state in ('completed', 'failed'):
                break

            if micro_seek:
                # 微步进模式：进度按挂钟时间换算（页面不自行推进，不会出现 completed）
                elapsed_now = time.monotonic() - sc_started
                t_now = min(start_ms + elapsed_now * 1000.0 * speed, duration_ms)
                pct = (t_now - start_ms) / max(1.0, (duration_ms - start_ms)) * 100.0
                if progress_callback:
                    await progress_callback(10.0 + pct * 0.8)
                if t_now >= duration_ms:
                    break
            else:
                pct = 0.0
                try:
                    pct = float(await page.evaluate(
                        "parseFloat(document.body?.dataset?.exportProgress || '0') || 0"
                    ))
                    if progress_callback:
                        await progress_callback(10.0 + pct * 0.8)
                except Exception:
                    pass  # 页面暂不可读时忽略，下轮再试

            # 预热页跟随：定位到主录制页前方 WARM_LEAD_OUTPUT_S（输出时间）的位置，
            # 该处瓦片提前入缓存；小步寻址避免 Leaflet 中止在途请求。
            # 接近末端时缩小领先量紧贴主录制页（对末段做第二次覆盖，重试失败的瓦片）
            if warm_page is not None and pct > 0 and poll_i % max(1, int(WARM_FOLLOW_INTERVAL_S)) == 0:
                try:
                    out_t = out_duration_s * pct / 100.0
                    remaining_output = out_duration_s - out_t
                    lead_s = WARM_LEAD_OUTPUT_S if remaining_output > 90.0 else max(10.0, remaining_output * 0.4)
                    warm_target_ms = min(
                        start_ms + (out_t + lead_s) * speed * 1000,
                        duration_ms,
                    )
                    await warm_page.evaluate(
                        "(t) => window.__seekExportPosition && window.__seekExportPosition(t)",
                        warm_target_ms,
                    )
                except Exception:
                    pass  # 预热页异常不影响录制（门控兜底）

            # 录制实时状态：流式模式按页面进度换算（无帧粒度与缩略图，仅位置+时长）
            if runtime_state is not None:
                elapsed = time.monotonic() - sc_started
                runtime_state.update({
                    'stage': 'recording',
                    'current_time_ms': int(start_ms + pct / 100.0 * (duration_ms - start_ms)),
                    'total_time_ms': int(duration_ms),
                    'elapsed_seconds': round(elapsed, 1),
                    'eta_seconds': round(elapsed / pct * (100.0 - pct), 1) if pct >= 2 else None,
                })

            poll_i += 1
            await asyncio.sleep(1)

        seek_stop.set()
        if seeker_task is not None:
            try:
                await asyncio.wait_for(seeker_task, timeout=10)
            except Exception:
                pass

        # 微步进模式由后端按挂钟时间判定完成（页面 isPlaying=false 不会自行到 completed）
        if state != 'completed' and not micro_seek:
            raise RuntimeError(
                f"动画导出{'失败' if state == 'failed' else '超时'}（state={state or 'unknown'}）"
            )

        # 收尾录制：关闭预热页（释放 CPU 供编码；异常时 context.close 统一兜底）
        if warm_page is not None:
            try:
                await warm_page.close()
            except Exception:
                pass
            warm_page = None

        # 停止采集，收尾编码
        await cdp.send('Page.stopScreencast')
        stop_frame_pump()
        ffmpeg_proc.stdin.close()
        # 阻塞 wait 会冻结事件循环（最长 300s），放到线程里等
        ffmpeg_returncode = await asyncio.to_thread(ffmpeg_proc.wait, timeout=300)
        if ffmpeg_returncode != 0 or not final_path.exists():
            stderr_tail = open(stderr_path, "rb").read()[-400:].decode(errors="ignore")
            raise RuntimeError(f"ffmpeg 流式合成失败: {stderr_tail}")

        if progress_callback:
            await progress_callback(100.0)

        # 成功：stderr 日志删除
        try:
            os.remove(stderr_path)
        except OSError:
            pass
    except BaseException:
        # 取消/异常/超时：终止 ffmpeg 并清理管道，防止残留进程
        seek_stop.set()
        if seeker_task is not None:
            seeker_task.cancel()
        try:
            if stop_frame_pump is not None:
                stop_frame_pump()
        except Exception:
            pass
        if ffmpeg_proc is not None:
            try:
                if ffmpeg_proc.stdin and not ffmpeg_proc.stdin.closed:
                    ffmpeg_proc.stdin.close()
            except Exception:
                pass
            try:
                ffmpeg_proc.kill()
            except Exception:
                pass
        try:
            stderr_file.close()
        except Exception:
            pass
        raise


async def _capture_impl(
    track_id: int,
    duration_ms: float,
    token: str,
    request: AnimationExportRequest,
    progress_callback: Optional[Callable[[float], None]] = None,
    task_id: str = '',
    cancel_check: Optional[Callable[[], bool]] = None,
    runtime_state: Optional[dict] = None,
) -> str:
    """
    导出实现（必须在支持子进程的事件循环中运行）：
    SDK 引擎一律逐帧截图（防 POI 退化，见 _capture_frame_mode docstring）；
    Leaflet 按输出时长选择逐帧截图（短）或 CDP screencast 流式录制（长）
    """
    if progress_callback is None:
        progress_callback = lambda p: None  # noqa: E731

    export_dir = Path(settings.EXPORT_DIR) / 'animation'
    export_dir.mkdir(parents=True, exist_ok=True)

    # 录制实时状态（任务页进度/缩略图/位置展示）：由任务服务传入的 dict，
    # 本模块就地更新，API 层读取快照；thumbnail_path 确定命名供缩略图端点直接取用
    if runtime_state is not None:
        runtime_state['thumbnail_path'] = str(export_dir / f'{task_id}.thumb.jpg')

    width, height = RESOLUTION_DIMENSIONS.get(request.resolution, (1920, 1080))

    speed = max(request.speed, 0.25)
    start_ms = max(0.0, request.start_time)
    out_duration_s = max(0.0, (duration_ms - start_ms) / 1000.0 / speed)
    frame_count = int(math.ceil(out_duration_s * EXPORT_FPS))
    if frame_count < 1:
        raise ValueError("导出区间时长为 0（起点已到轨迹末尾）")

    timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
    # 文件名含 task_id 片段：同轨迹并发导出同秒启动时也不会互相覆盖
    filename = f'track_{track_id}_animation_{timestamp}_{task_id[:8]}.mp4'
    final_path = export_dir / filename

    async with async_playwright() as p:
        browser, context, page = await _open_export_page(
            p, track_id, width, height, token, request
        )

        async def reopen_page():
            """更换全新浏览器实例（渲染进程劣化恢复通道，见 _capture_frame_mode）"""
            nb, nc, np_ = await _open_export_page(p, track_id, width, height, token, request)
            return nb, np_

        try:
            if progress_callback:
                await progress_callback(5.0)

            try:
                # SDK 引擎（amap/baidu/tencent/google，engine 为空时页面默认也是 SDK）
                # 一律逐帧：流式模式的连续播放会让 SDK 矢量标注管线持续退化（POI 消失），
                # 逐帧每帧之间地图停稳、标注恢复后再截图。逐帧 JPEG 直通 ffmpeg，
                # 不落盘中间帧，长输出（数万帧）也不会堆积临时文件
                # 2026-11-29 实测决策：viewMode 回退 2D 后逐帧实测 818ms/帧（3D+SwiftShader
                # 时代 3400ms，提速 4 倍），且 2D 文字标注渲染正常——恢复逐帧录制
                # （每帧间地图停稳，标注管线恢复后再截图，全程 POI 齐全、30fps 流畅）。
                # 78min 轨迹 @8x ≈ 4h（原 3D 时代 16h+）。流式+微步进代码保留备用。
                use_frame_mode = request.engine != 'leaflet' or frame_count <= FRAME_MODE_MAX_FRAMES
                if use_frame_mode:
                    await _capture_frame_mode(
                        page, track_id, duration_ms, request,
                        final_path, progress_callback, cancel_check,
                        runtime_state=runtime_state,
                        reopen_page=reopen_page,
                    )
                else:
                    # 流式录制，耗时 ≈ 输出时长；SDK 引擎用微步进驱动（离散 seek 保持
                    # 标注管线刷新，解决 POI 退化），Leaflet 保持连续播放
                    await _capture_screencast_mode(
                        context, page, track_id, duration_ms, request,
                        final_path, width, height, progress_callback, cancel_check,
                        runtime_state=runtime_state,
                        micro_seek=(request.engine != 'leaflet'),
                    )
            except BaseException as e:
                # 失败/取消不留下残缺的输出文件
                final_path.unlink(missing_ok=True)
                if runtime_state is not None:
                    thumb = runtime_state.get('thumbnail_path')
                    if thumb:
                        Path(thumb).unlink(missing_ok=True)
                raise
        finally:
            # 关闭动作不能被打断（取消/关闭风暴下保证浏览器退出）
            try:
                await asyncio.shield(_close_browser_quietly(context, browser))
            except asyncio.CancelledError:
                pass

    return f'animation/{filename}'


async def _close_browser_quietly(context, browser) -> None:
    try:
        await context.close()
    except Exception:
        pass
    try:
        await browser.close()
    except Exception:
        pass
