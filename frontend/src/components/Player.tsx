// 文件职责：管理原视频及代理播放、跳转和方向变换，提供给工作区的播放器控制接口。
import {
  forwardRef,
  useCallback,
  useEffect,
  useImperativeHandle,
  useRef,
  useState,
  type ReactNode,
} from "react";
import type { MediaAsset, ProxyStatus } from "../types";
import type { EditMode } from "../analysisTypes";
import { api } from "../api";
import { useMouseDrag } from "../hooks/useMouseDrag";
import { clamp, formatTimecode } from "../utils";
import { useImageViewport } from "../hooks/useImageViewport";
import { ImageViewContext } from "./ImageViewContext";
import {
  AlertIcon,
  FullscreenIcon,
  PauseIcon,
  PlayIcon,
  RefreshIcon,
  StepBackIcon,
  StepForwardIcon,
  VolumeIcon,
  LinkIcon,
  SparkIcon,
} from "./Icons";

export interface PlayerHandle {
  seek: (time: number) => void;
  step: (frames: number) => void;
  toggle: () => void;
  play: () => void;
  pause: () => void;
  nudge: (seconds: number) => void;
}

export interface PlayerProgress {
  time: number;
  duration: number;
  playing: boolean;
}

export interface PlayerPreferences {
  rate: number;
  volume: number;
  muted: boolean;
}

interface PlayerProps {
  media: MediaAsset;
  onProgress: (progress: PlayerProgress) => void;
  onRequestRelink: () => void;
  onReveal: () => void;
  preferences: PlayerPreferences;
  onPreferencesChange: (patch: Partial<PlayerPreferences>) => void;
  overlay?: ReactNode;
  stillImageUrl?: string | null;
  focusView?: boolean;
  onFocusView?: () => void;
  showDetails?: boolean;
  onToggleDetails?: () => void;
  analysisMode?: EditMode;
  onFinishAnalysisEdit?: () => void;
  trial?: { pending: boolean; disabled: boolean; status: string | null; onToggle: () => void };
  reviewClip?: { start: number; end: number; eventStart: number; eventEnd: number };
}

const SPEEDS = [0.25, 0.5, 1, 1.5, 2, 4];
const analysisHints: Record<Exclude<EditMode,null>, string> = {
  axis:"拖动绘制轴线",roi:"拖动框选分析区域",zero:"点击画面设置零点",gravity:"沿重力方向拖动",
  calibration:"拖动标记标尺两端",
};

// 协调原视频与播放代理，统一输出播放时间。画面缩放、旋转、镜像只用于显示。
export const Player = forwardRef<PlayerHandle, PlayerProps>(function Player(
  { media, onProgress, onRequestRelink, onReveal, preferences, onPreferencesChange, overlay, stillImageUrl,focusView,onFocusView,showDetails,onToggleDetails,
    analysisMode,onFinishAnalysisEdit,trial,reviewClip },
  ref,
) {
  const videoRef = useRef<HTMLVideoElement>(null);
  const shellRef = useRef<HTMLDivElement>(null);
  const barRef = useRef<HTMLDivElement>(null);
  const restoreTime = useRef(0);
  const clipEnd = useRef<number | null>(null);

  const fps = media.fps && media.fps > 0 ? media.fps : 25;
  const [source, setSource] = useState<"original" | "proxy">("original");
  const [proxy, setProxy] = useState<ProxyStatus | null>(null);
  const [proxyError, setProxyError] = useState<string | null>(null);
  const [decodeFailed, setDecodeFailed] = useState(false);
  const [playing, setPlaying] = useState(false);
  const [time, setTime] = useState(0);
  const [duration, setDuration] = useState(media.duration_s ?? 0);
  // 切换素材重建播放器时，沿用工作区保留的播放偏好。
  const { rate, volume, muted } = preferences;
  const [failed, setFailed] = useState(false);
  const [buffered, setBuffered] = useState(0);
  const [videoSize, setVideoSize] = useState<{ w: number; h: number } | null>(null);
  const imageWidth = media.width || videoSize?.w || 1;
  const imageHeight = media.height || videoSize?.h || 1;
  const viewport = useImageViewport(media.id, imageWidth, imageHeight);
  const planeWidth = imageWidth * viewport.fit;
  const planeHeight = imageHeight * viewport.fit;
  const hasOverlay = Boolean(overlay);
  const [shortcutHeld, setShortcutHeld] = useState(false);
  const [previewButtonHeld, setPreviewButtonHeld] = useState(false);
  const showOriginal = hasOverlay && (shortcutHeld || previewButtonHeld);

  // 比较原画只改变叠加层的可见性。离开窗口时也要松开，防止错过 keyup 或 pointerup。
  useEffect(() => {
    const release = () => {
      setShortcutHeld(false);
      setPreviewButtonHeld(false);
    };
    if (!hasOverlay) {
      release();
      return;
    }
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.code !== "KeyH" || event.repeat || event.ctrlKey || event.metaKey || event.altKey || event.shiftKey) return;
      const target = event.target as HTMLElement | null;
      if (target?.isContentEditable || target?.closest('input,textarea,select,[role="dialog"]')) return;
      event.preventDefault();
      setShortcutHeld(true);
    };
    const onKeyUp = (event: KeyboardEvent) => {
      if (event.code === "KeyH") setShortcutHeld(false);
    };
    const onVisibilityChange = () => { if (document.hidden) release(); };
    window.addEventListener("keydown", onKeyDown);
    window.addEventListener("keyup", onKeyUp);
    window.addEventListener("blur", release);
    document.addEventListener("visibilitychange", onVisibilityChange);
    return () => {
      window.removeEventListener("keydown", onKeyDown);
      window.removeEventListener("keyup", onKeyUp);
      window.removeEventListener("blur", release);
      document.removeEventListener("visibilitychange", onVisibilityChange);
    };
  }, [hasOverlay]);

  const emit = useCallback(
    (patch: Partial<PlayerProgress> = {}) => {
      const video = videoRef.current;
      const reportedDuration = patch.duration ?? video?.duration ?? media.duration_s ?? 0;
      onProgress({
        time: patch.time ?? video?.currentTime ?? 0,
        duration: Number.isFinite(reportedDuration) ? reportedDuration : media.duration_s ?? 0,
        playing: patch.playing ?? !(video?.paused ?? true),
      });
    },
    [media.duration_s, onProgress],
  );

  // 播放器初始尝试原视频，并异步查询已有代理。依赖变化后旧查询的结果不能切换当前素材的播放来源。
  // 重置播放状态并检查已有代理。
  useEffect(() => {
    setFailed(false);
    setPlaying(false);
    setProxy(null);
    setDecodeFailed(false);
    setProxyError(null);
    setTime(0);
    setDuration(media.duration_s ?? 0);
    setVideoSize(null);
    setBuffered(0);
    setSource("original");
    restoreTime.current = 0;
    let cancelled = false;
    api
      .proxyStatus(media.id)
      .then((status) => {
        if (cancelled) return;
        setProxy(status);
        if (status.status === "ready") {
          setSource("proxy");
          setDecodeFailed(false);
          setFailed(false);
        }
      })
      .catch(() => undefined);
    return () => {
      cancelled = true;
    };
  }, [media.id, media.duration_s]);

  // 只在转码中轮询，并跳过仍有请求未完成的轮次。代理就绪时保存当前秒数，换源后恢复位置。
  // 转码期间查询代理进度。
  useEffect(() => {
    if (proxy?.status !== "running") return;
    let cancelled = false;
    let pending = false;
    const timer = window.setInterval(async () => {
      if (pending) return;
      pending = true;
      try {
        const status = await api.proxyStatus(media.id);
        if (cancelled) return;
        setProxy(status);
        if (status.status === "ready") {
          restoreTime.current = videoRef.current?.currentTime ?? 0;
          setSource("proxy");
          setDecodeFailed(false);
          setFailed(false);
        }
      } catch {
        /* 保留轮询，等待下一次读取。 */
      } finally {
        pending = false;
      }
    }, 1200);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [proxy?.status, media.id]);

  useEffect(() => {
    const video = videoRef.current;
    if (video) {
      video.playbackRate = rate;
      video.volume = volume;
      video.muted = muted;
    }
  }, [rate, volume, muted, source]);

  // 播放器尚未取得元数据时保留跳转意图，待视频可定位后应用。
  const seek = useCallback(
    (target: number) => {
      const video = videoRef.current;
      if (!video || !Number.isFinite(target)) return;
      clipEnd.current = null;
      if (video.readyState === 0) { restoreTime.current = target; return; }
      const max = Number.isFinite(video.duration) && video.duration > 0 ? video.duration : duration;
      const next = clamp(target, 0, Math.max(0, max - 0.001));
      try {
        video.currentTime = next;
      } catch {
        return; // Metadata may not yet be ready for seeking.
      }
      setTime(next);
      emit({ time: next });
    },
    [duration, emit],
  );

  // 逐帧定位先在整数帧编号上加减，再换算成秒，避免越过视频尾部的最后一帧。
  const step = useCallback(
    (frames: number) => {
      const video = videoRef.current;
      if (!video) return;
      video.pause();
      const durationFrames = Number.isFinite(video.duration) && video.duration > 0
        ? Math.ceil(video.duration * fps - 1e-7) : Infinity;
      const sourceFrames = media.frame_count && media.frame_count > 0 ? media.frame_count : Infinity;
      const lastFrame = Math.max(0, Math.min(durationFrames, sourceFrames) - 1);
      const index = clamp(Math.round(video.currentTime * fps) + frames, 0, lastFrame);
      seek(index / fps);
    },
    [fps, media.frame_count, seek],
  );

  const play = useCallback(() => {
    void videoRef.current?.play().catch((error: DOMException) => {
      if (error.name !== "AbortError") setFailed(true);
    });
  }, []);

  const toggle = useCallback(() => {
    const video = videoRef.current;
    if (!video || decodeFailed) return;
    if (video.paused) play();
    else video.pause();
  }, [decodeFailed, play]);

  // 重播保留少量前后画面。拖动进度条或暂停会结束这次片段播放。
  const replayEvent = () => {
    if (!reviewClip || decodeFailed || failed || media.status !== "online") return;
    seek(reviewClip.start);
    clipEnd.current = Math.min(duration || reviewClip.end, reviewClip.end);
    play();
  };

  useImperativeHandle(
    ref,
    () => ({
      seek,
      step,
      toggle,
      play,
      pause: () => videoRef.current?.pause(),
      nudge: (seconds: number) => seek((videoRef.current?.currentTime ?? 0) + seconds),
    }),
    [seek, step, toggle, play],
  );

  const startProxy = async () => {
    setProxyError(null);
    try {
      const status = await api.startProxy(media.id);
      setProxy(status);
    } catch (error) {
      setProxyError((error as Error).message);
    }
  };

  const handleScrub = (clientX: number) => {
    const bar = barRef.current;
    if (!bar) return;
    const rect = bar.getBoundingClientRect();
    if (rect.width <= 0) return;
    const ratio = clamp((clientX - rect.left) / rect.width, 0, 1);
    seek(ratio * (duration || 0));
  };
  const beginScrub = useMouseDrag(handleScrub);

  const usingProxy = source === "proxy";
  const frameIndex = Math.round(time * fps);
  const timecode = formatTimecode(frameIndex / fps, fps);
  const durationCode = formatTimecode(duration, fps);
  const shownWidth = videoSize?.w || media.width;
  const shownHeight = videoSize?.h || media.height;
  const sizeMismatch = Boolean(videoSize?.w && media.width && videoSize.w !== media.width);
  const proxyRunning = proxy?.status === "running";
  const directionControls = <>
    <button type="button" onClick={()=>viewport.setView(current=>({...current,rotation:(current.rotation+270)%360,panX:0,panY:0}))} title="向左旋转90°">↶ 90°</button>
    <button type="button" onClick={()=>viewport.setView(current=>({...current,rotation:(current.rotation+90)%360,panX:0,panY:0}))} title="向右旋转90°">↷ 90°</button>
    <button type="button" aria-pressed={viewport.view.mirrorX} onClick={()=>viewport.setView(current=>({...current,mirrorX:!current.mirrorX}))}>水平镜像</button>
    <button type="button" aria-pressed={viewport.view.mirrorY} onClick={()=>viewport.setView(current=>({...current,mirrorY:!current.mirrorY}))}>垂直镜像</button>
  </>;

  return (
    <div className="player" ref={shellRef}>
      <div className="image-toolbar" aria-label="画面查看工具">
        <div className="image-zoom-tools"><button onClick={()=>viewport.zoom(1/1.25)} title="缩小画面">−</button>
          <button className="image-zoom-readout" onClick={viewport.reset} title="适应窗口，保留旋转与镜像">{Math.round(viewport.view.zoom*100)}%</button>
          <button onClick={()=>viewport.zoom(1.25)} title="放大画面">＋</button>
          <button onClick={viewport.reset}>适应窗口</button>
        </div>
        {hasOverlay&&<button type="button" className="original-preview-button" aria-pressed={showOriginal}
          aria-keyshortcuts="H" title="按住按钮或 H 显示原画，松开恢复标注"
          onPointerDown={event=>{
            if (!event.isPrimary || event.button!==0) return;
            event.currentTarget.setPointerCapture(event.pointerId);
            setPreviewButtonHeld(true);
          }}
          onPointerUp={()=>setPreviewButtonHeld(false)}
          onPointerCancel={()=>setPreviewButtonHeld(false)}
          onLostPointerCapture={()=>setPreviewButtonHeld(false)}
          onBlur={()=>setPreviewButtonHeld(false)}
          onKeyDown={event=>{
            if (event.code!=="Space" && event.code!=="Enter") return;
            event.preventDefault();
            setPreviewButtonHeld(true);
          }}
          onKeyUp={event=>{
            if (event.code!=="Space" && event.code!=="Enter") return;
            event.preventDefault();
            setPreviewButtonHeld(false);
          }}>按住看原画 <kbd>H</kbd></button>}
        {trial&&<button type="button" className="trial-frame-button" disabled={trial.disabled} onClick={trial.onToggle}>
          {trial.pending?"正在试跑…":trial.status?"关闭试跑":"试跑当前帧"}
        </button>}
        <button aria-pressed={!!focusView} onClick={onFocusView}>{focusView?"返回工作布局":"专注画面"}</button>
        {onToggleDetails&&<button aria-pressed={!!showDetails} onClick={onToggleDetails}>{showDetails?"收起素材属性":"素材属性"}</button>}
        <div className="image-direction-tools" role="group" aria-label="画面方向">{directionControls}</div>
        <details className="image-direction-menu"
          onKeyDown={event=>{if(event.key==="Escape"){event.currentTarget.open=false;event.currentTarget.querySelector("summary")?.focus();}}}>
          <summary>画面方向</summary>
          <div className="image-direction-options" onClick={event=>{
            if(event.target instanceof Element&&event.target.closest("button")){
              const menu=event.currentTarget.parentElement as HTMLDetailsElement;
              menu.open=false;menu.querySelector("summary")?.focus();
            }
          }}>{directionControls}</div>
        </details>
      </div>
      <div className="video-stage" ref={viewport.ref} data-original-preview={showOriginal} data-zoom={viewport.view.zoom} data-rotation={viewport.view.rotation} data-mirror-x={viewport.view.mirrorX}
        onPointerDownCapture={viewport.pointerDown} onPointerMove={viewport.pointerMove} onPointerUp={viewport.pointerUp} onPointerCancel={viewport.pointerUp} onLostPointerCapture={viewport.pointerUp} onAuxClick={event=>event.preventDefault()}>
        <div className="image-plane" style={{width:planeWidth,height:planeHeight,
          transform:`translate(-50%, -50%) translate(${viewport.view.panX}px, ${viewport.view.panY}px) rotate(${viewport.view.rotation}deg) scale(${viewport.view.zoom*(viewport.view.mirrorX?-1:1)}, ${viewport.view.zoom*(viewport.view.mirrorY?-1:1)})`}}>
        <video
          key={source}
          ref={videoRef}
          src={usingProxy ? api.proxyStreamUrl(media.id) : api.streamUrl(media.id)}
          preload="metadata"
          playsInline
          muted={muted}
          onLoadedMetadata={(event) => {
            const video = event.currentTarget;
            const nextDuration = Number.isFinite(video.duration) ? video.duration : media.duration_s ?? 0;
            setDuration(nextDuration);
            video.playbackRate = rate;
            video.volume = volume;
            video.muted = muted;
            setVideoSize({ w: video.videoWidth, h: video.videoHeight });
            if (restoreTime.current > 0 && restoreTime.current < nextDuration) {
              video.currentTime = restoreTime.current;
            }
            restoreTime.current = 0;
            emit({ time: video.currentTime, duration: nextDuration, playing: false });
          }}
          onLoadedData={(event) => {
            const video = event.currentTarget;
            setVideoSize({ w: video.videoWidth, h: video.videoHeight });
            if (video.videoWidth === 0) {
              if (!usingProxy) setDecodeFailed(true);
            } else {
              // 当前播放源成功解码，清除旧的格式不支持状态，
              // 例如此前尝试播放原始 HEVC 文件留下的提示。
              setDecodeFailed(false);
            }
          }}
          onTimeUpdate={(event) => {
            const video = event.currentTarget;
            if (!video.seeking && clipEnd.current !== null && video.currentTime >= clipEnd.current) {
              clipEnd.current = null;
              video.pause();
            }
            setTime(video.currentTime);
            emit({ time: video.currentTime, duration: Number.isFinite(video.duration) ? video.duration : duration, playing: !video.paused });
          }}
          onProgress={(event) => {
            const video = event.currentTarget;
            if (video.buffered.length && video.duration) {
              setBuffered(video.buffered.end(video.buffered.length - 1) / video.duration);
            }
          }}
          onPlay={() => {
            setPlaying(true);
            emit({ playing: true });
          }}
          onPause={() => {
            clipEnd.current = null;
            setPlaying(false);
            emit({ playing: false });
          }}
          onError={(event) => {
            clipEnd.current = null;
            const code = event.currentTarget.error?.code;
            if (!usingProxy && media.status === "online" && (code === 3 || code === 4)) {
              setDecodeFailed(true);
              setFailed(false);
            } else {
              setFailed(true);
            }
          }}
          onClick={toggle}
        />

        {stillImageUrl && <img className="analysis-still" src={stillImageUrl} alt="原视频精确抽帧" />}
        <ImageViewContext.Provider value={{...viewport.view, width: planeWidth, height: planeHeight}}>{overlay}</ImageViewContext.Provider>
        </div>
        {analysisMode&&!showOriginal&&<div className="analysis-mode-tip">
          <span>{analysisHints[analysisMode]}</span>
          <button type="button" className="btn compact" onClick={onFinishAnalysisEdit}>完成</button>
        </div>}
        {trial?.status&&!analysisMode&&!showOriginal&&<div className="analysis-mode-tip" role="status">{trial.status}</div>}

        {!stillImageUrl && decodeFailed && !failed && (
          <div className="stage-error proxy">
            <AlertIcon size={26} />
            <h3>当前系统无法解码该视频（{media.codec ?? "未知编码"}）</h3>
            <p>
              实验室录像通常是 HEVC / H.265，Windows 默认不带该解码器，浏览器内核因此无法显示画面
              （元数据与缩略图已由 OpenCV 正常读取）。
              可生成一份本地 H.264 兼容代理用于预览，原文件不会被修改或上传。
            </p>

            {proxyRunning ? (
              <div className="proxy-progress">
                <div className="proxy-bar">
                  <span style={{ width: `${Math.round((proxy?.progress ?? 0) * 100)}%` }} />
                </div>
                <span>正在转码 {Math.round((proxy?.progress ?? 0) * 100)}%</span>
              </div>
            ) : proxy?.status === "ready" ? (
              <div className="proxy-progress">
                <span>代理已生成，若仍无画面请重新打开该素材。</span>
              </div>
            ) : (
              <button
                className="btn primary"
                onClick={startProxy}
                disabled={!proxy?.ffmpeg_available}
                title={proxy?.ffmpeg_available ? "调用本机 ffmpeg 生成 H.264 代理" : "未找到 ffmpeg"}
              >
                <SparkIcon size={14} /> 生成 H.264 兼容代理
              </button>
            )}

            {proxy && !proxy.ffmpeg_available && (
              <div className="proxy-note">
                未找到 ffmpeg。请安装 ffmpeg 并加入 PATH，或设置环境变量 FLAMESENSE_FFMPEG，
                也可以在本机安装 HEVC 视频扩展后直接播放原文件。
              </div>
            )}
            {proxyError && <div className="proxy-note error">{proxyError}</div>}
            {proxy?.status === "failed" && proxy.error && (
              <div className="proxy-note error">转码失败：{proxy.error}</div>
            )}
            <div className="stage-error-actions">
              <button className="btn ghost" onClick={onRequestRelink}>
                <LinkIcon size={14} /> 重新关联文件
              </button>
              <button className="btn ghost" onClick={onReveal}>
                打开所在文件夹
              </button>
            </div>
          </div>
        )}

        {!stillImageUrl && failed && (
          <div className="stage-error">
            <AlertIcon size={26} />
            <h3>无法播放该视频</h3>
            <p>请重新关联视频文件。</p>
            <code>{media.file_path}</code>
            <div className="stage-error-actions">
              <button className="btn primary" onClick={onRequestRelink}>
                <LinkIcon size={14} /> 重新关联文件
              </button>
              <button className="btn ghost" onClick={onReveal}>
                打开所在文件夹
              </button>
            </div>
          </div>
        )}

        <div className="video-badges">
          <span className="badge">
            {shownWidth ?? "?"}×{shownHeight ?? "?"}
          </span>
          <span className="badge">{fps} fps</span>
          <span className="badge">{stillImageUrl ? "原视频精确抽帧" : usingProxy ? "H.264 代理" : media.codec ?? "未知编码"}</span>
          {sizeMismatch && !usingProxy && (
            <span className="badge warn" title="解码尺寸与导入时探测值不一致">
              尺寸不一致
            </span>
          )}
          {media.status === "missing" && <span className="badge danger">文件离线</span>}
        </div>
      </div>

      <div className="transport">
        <div
          className="scrub"
          ref={barRef}
          onMouseDown={beginScrub}
        >
          <div className="scrub-track">
            <div className="scrub-buffered" style={{ width: `${buffered * 100}%` }} />
            <div
              className="scrub-played"
              style={{ width: `${duration ? clamp((time / duration) * 100, 0, 100) : 0}%` }}
            />
            {reviewClip&&duration>0&&<div className="review-scrub-range" title="所选事件区间"
              style={{left:`${clamp(reviewClip.eventStart/duration*100,0,100)}%`,
                width:`${clamp((Math.min(reviewClip.eventEnd,duration)-reviewClip.eventStart)/duration*100,0,100)}%`}}/>}
            <div
              className="scrub-thumb"
              style={{ left: `${duration ? clamp((time / duration) * 100, 0, 100) : 0}%` }}
            />
          </div>
        </div>

        <div className="transport-row">
          <div className="transport-left">
            <button className="transport-button primary" onClick={toggle} title={playing ? "暂停" : "播放"}>
              {playing ? <PauseIcon size={18} /> : <PlayIcon size={18} />}
            </button>
            <button className="transport-button" onClick={() => step(-1)} title="上一帧 (←)">
              <StepBackIcon size={16} />
            </button>
            <button className="transport-button" onClick={() => step(1)} title="下一帧 (→)">
              <StepForwardIcon size={16} />
            </button>
            {reviewClip&&<button type="button" className="btn compact replay-event" onClick={replayEvent}
              disabled={decodeFailed||failed||media.status!=="online"}>重播事件</button>}
            <div className="timecode" title={`时:分:秒:帧　${time.toFixed(3)} 秒`}>
              <span className="now">{timecode}</span>
              <span className="sep">/</span>
              <span className="total">{durationCode}</span>
            </div>
            <span className="frame-chip">帧 {frameIndex.toLocaleString()}</span>
          </div>

          <div className="transport-right">
            <label className="speed">
              <select value={rate} onChange={(e) => onPreferencesChange({ rate: Number(e.target.value) })}>
                {SPEEDS.map((value) => (
                  <option key={value} value={value}>
                    {value}×
                  </option>
                ))}
              </select>
            </label>
            <button
              className="transport-button"
              onClick={() => onPreferencesChange({ muted: !muted })}
              title={muted ? "取消静音" : "静音"}
            >
              <VolumeIcon size={16} />
            </button>
            <input
              className="volume"
              type="range"
              min={0}
              max={1}
              step={0.05}
              value={muted ? 0 : volume}
              onChange={(e) => {
                const nextVolume = Number(e.target.value);
                onPreferencesChange({ volume: nextVolume, muted: nextVolume === 0 });
              }}
              title="音量"
            />
            <button
              className="transport-button"
              onClick={() => {
                const node = shellRef.current;
                if (!node) return;
                if (document.fullscreenElement) void document.exitFullscreen().catch(() => undefined);
                else void node.requestFullscreen().catch(() => undefined);
              }}
              title="全屏"
            >
              <FullscreenIcon size={16} />
            </button>
            <button
              className="transport-button"
              onClick={() => {
                setFailed(false);
                setDecodeFailed(false);
                videoRef.current?.load();
              }}
              title="重新加载"
            >
              <RefreshIcon size={15} />
            </button>
          </div>
        </div>
      </div>
    </div>
  );
});
