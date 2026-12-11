"""
YouTube 專屬影音下載網站 — 後端 (FastAPI + yt-dlp + FFmpeg)
- 只接受 http/https 網址，解析前做 SSRF 防護（DNS 解析 + 私有 IP 封鎖 + 重新導向逐跳檢查）
- 外部程式一律用 subprocess list 參數呼叫，絕不拼 shell 指令
- 每個下載任務有獨立暫存目錄，限制檔案大小 / 處理時間 / 同時處理數，逾時或完成後清理
"""
import hashlib
import ipaddress
import json
import os
import re
import shutil
import socket
import subprocess
import threading
import time
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timezone
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

BASE_DIR = Path(__file__).resolve().parent.parent
STATIC_DIR = BASE_DIR / "static"
JOBS_DIR = Path(os.environ.get("JOBS_DIR", str(BASE_DIR / "jobs")))
JOBS_DIR.mkdir(parents=True, exist_ok=True)

MAX_CONCURRENT = int(os.environ.get("MAX_CONCURRENT_JOBS", "2"))
MAX_FILE_MB = int(os.environ.get("MAX_FILE_MB", "800"))
JOB_TIMEOUT_SECONDS = int(os.environ.get("JOB_TIMEOUT_SECONDS", "600"))
FILE_TTL_SECONDS = int(os.environ.get("FILE_TTL_SECONDS", "3600"))
PARSE_TIMEOUT = int(os.environ.get("PARSE_TIMEOUT_SECONDS", "60"))
FFMPEG_PATH = os.environ.get("FFMPEG_PATH", "ffmpeg")
def _resolve_ytdlp():
    env = os.environ.get("YTDLP_PATH")
    if env:
        return env
    found = shutil.which("yt-dlp")
    if found:
        return found
    # 專案 venv：video-downloader/.venv/bin/yt-dlp（BASE_DIR 是 backend/）
    for cand in (BASE_DIR.parent / ".venv" / "bin" / "yt-dlp", BASE_DIR / ".venv" / "bin" / "yt-dlp"):
        if cand.exists():
            return str(cand)
    return "yt-dlp"
YTDLP_PATH = _resolve_ytdlp()

LEGAL_FOOTER = "本站僅供合法合規用途。請確認您擁有相關權利、已取得權利人授權，或依法得下載及轉檔，並遵守來源平台的使用條款。"

app = FastAPI(title="YouTube 專屬影音下載")

# CORS：允許 GitHub Pages 等其他網域的前端呼叫 /api。
# 預設允許所有來源（本 API 無帳號、無敏感資料）；部署時可用
# CORS_ALLOW_ORIGINS 以逗號分隔指定來源，例如
# CORS_ALLOW_ORIGINS=https://neil071298712-gif.github.io,https://example.com
_cors_env = os.environ.get("CORS_ALLOW_ORIGINS", "*").strip()
_cors_origins = ["*"] if _cors_env == "*" else [o.strip() for o in _cors_env.split(",") if o.strip()]
app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_credentials=False,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["*"],
)

# ---------- SSRF 防護 ----------

BLOCKED_HOSTS = {
    "localhost", "metadata.google.internal", "metadata",
}
BLOCKED_SUFFIXES = (".local", ".internal", ".lan", ".intranet", ".corp")

def _ip_is_safe(ip_str: str) -> bool:
    try:
        ip = ipaddress.ip_address(ip_str)
    except ValueError:
        return False
    # 明確封鎖：迴圈、RFC1918 私有、連結本地（含雲端中繼資料 169.254.169.254）、
    # 未指定、群播、保留位址。
    # 注意：Python 的 ip.is_private 在 3.12+ 會把 CGNAT（100.64/10、198.18/15）
    # 也算成私有，但本執行環境的對外代理正是用 198.18.x.x，且 YouTube/Bilibili
    # 在此環境下都解析到該代理位址；因此只封鎖 RFC1918，不封鎖 CGNAT。
    # 正式部署若不經此類代理，可把 100.64/10、198.18/15 加入下方封鎖網段。
    blocked = [
        ipaddress.ip_network("127.0.0.0/8"),
        ipaddress.ip_network("10.0.0.0/8"),
        ipaddress.ip_network("172.16.0.0/12"),
        ipaddress.ip_network("192.168.0.0/16"),
        ipaddress.ip_network("169.254.0.0/16"),
        ipaddress.ip_network("0.0.0.0/8"),
        ipaddress.ip_network("::1/128"),
        ipaddress.ip_network("fe80::/10"),
        ipaddress.ip_network("fc00::/7"),
        ipaddress.ip_network("::/128"),
    ]
    if ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_reserved or ip.is_unspecified:
        return False
    for net in blocked:
        if ip.version == net.version and ip in net:
            return False
    return True

def validate_host(host: str) -> None:
    if not host:
        raise ValueError("無效網址")
    h = host.lower().rstrip(".")
    if h in BLOCKED_HOSTS or h.endswith(BLOCKED_SUFFIXES):
        raise ValueError("不支援的網址")
    # IP 字面值
    try:
        ipaddress.ip_address(h)
        if not _ip_is_safe(h):
            raise ValueError("不支援的網址：禁止存取本機或內網位址")
        return
    except ValueError as e:
        if str(e).startswith("不支援"):
            raise
        pass
    # DNS 解析並檢查所有位址
    try:
        infos = socket.getaddrinfo(h, 443, proto=socket.IPPROTO_TCP)
    except Exception:
        raise ValueError("無法解析該網址的主機")
    ips = {info[4][0] for info in infos}
    if not ips:
        raise ValueError("無法解析該網址的主機")
    for ip in ips:
        if not _ip_is_safe(ip):
            raise ValueError("不支援的網址：禁止存取本機或內網位址")

def resolve_redirects(url: str, max_hops: int = 5) -> str:
    """逐跳檢查重新導向，只允許 http/https 且每跳主機都通過 SSRF 檢查。"""
    current = url
    for _ in range(max_hops + 1):
        parsed = urllib.parse.urlparse(current)
        if parsed.scheme not in ("http", "https"):
            raise ValueError("只接受 http 或 https 網址")
        if not parsed.hostname:
            raise ValueError("無效網址")
        validate_host(parsed.hostname)
        # 用不自動跟隨重新導向的方式發 HEAD（失敗時改 GET 範圍請求）
        req = urllib.request.Request(current, method="HEAD", headers={"User-Agent": "Mozilla/5.0"})
        try:
            opener = urllib.request.build_opener(NoRedirectHandler())
            with opener.open(req, timeout=10) as resp:
                # 200 等非重新導向：視為終點
                return current
        except RedirectError as e:
            loc = e.location
            if not loc:
                raise ValueError("無法解析該網址")
            current = urllib.parse.urljoin(current, loc)
            continue
        except urllib.error.HTTPError as e:
            # 405/403 等表示主機可達但拒絕 HEAD，視為終點，交給 yt-dlp 判斷
            if e.code in (400, 401, 403, 404, 405, 429):
                return current
            raise ValueError("目前無法取得這支影片")
        except Exception:
            # 網路問題或伺服器不支援 HEAD：不阻擋，交給 yt-dlp 做最終判斷
            # 但主機已通過 DNS/IP 檢查
            return current
    raise ValueError("重新導向次數過多")

class NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise RedirectError(newurl)

class RedirectError(Exception):
    def __init__(self, location):
        self.location = location

def validate_and_normalize_url(raw: str) -> str:
    if not raw or not isinstance(raw, str):
        raise ValueError("請貼上影片網址")
    url = raw.strip()
    if len(url) > 2048:
        raise ValueError("網址過長")
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise ValueError("只接受 http 或 https 網址")
    if not parsed.hostname:
        raise ValueError("無效網址")
    # 先檢查原始主機，再檢查重新導向後的終點
    validate_host(parsed.hostname)
    return resolve_redirects(url)

# ---------- 平台判定 ----------

def platform_from_url(url: str, extractor: str = "") -> str:
    host = (urllib.parse.urlparse(url).hostname or "").lower()
    ex = (extractor or "").lower()
    if "youtube" in host or "youtu.be" in host or "youtube" in ex:
        return "YouTube"
    if "bilibili" in host or "b23.tv" in host or "bilibili" in ex:
        return "Bilibili"
    if ex:
        # yt-dlp extractor 名稱，如 youtube / bilibili / vimeo 等
        return ex.capitalize()
    return "其他平台"

# 本站為 YouTube 專屬下載：只接受 youtube.com / youtu.be 連結，
# 其他平台（含 Bilibili）一律在解析與下載入口明確拒絕。
TESTED_PLATFORMS = [
    {"id": "youtube", "name": "YouTube", "hosts": ["youtube.com", "youtu.be", "music.youtube.com"], "tested": True, "note": "本站為 YouTube 專屬下載，僅支援 YouTube。"},
]

# ---------- yt-dlp 呼叫 ----------

def _is_youtube_url(url: str) -> bool:
    h = (urllib.parse.urlparse(url).hostname or "").lower()
    return "youtube" in h or "youtu.be" in h

def _is_bilibili_url(url: str) -> bool:
    h = (urllib.parse.urlparse(url).hostname or "").lower()
    return "bilibili" in h or "b23.tv" in h

def _first_err_line(text: str) -> str:
    """取 yt-dlp 輸出第一行可讀錯誤，去掉網址與前綴，方便診斷。"""
    for line in (text or "").splitlines():
        line = re.sub(r"https?://\S+", "[url]", line.strip())
        line = re.sub(r"^ERROR:\s*", "", line, flags=re.I)
        line = re.sub(r"^\[[^\]]+\]\s*", "", line)
        if line:
            return line[:200]
    return ""

def _run_ytdlp_json_once(url: str, extra_args: list[str]) -> dict:
    """跑一次 yt-dlp 解析；成功回傳 info，失敗回傳 (None, 原始錯誤文字)。"""
    cmd = [
        YTDLP_PATH,
        "--no-playlist",
        "--skip-download",
        "--dump-json",
        "--no-warnings",
        "--socket-timeout", "20",
        "--retries", "1",
    ] + extra_args
    if _is_youtube_url(url):
        # Render 出口可能走 IPv6 且該位址已被 YouTube 標記；強制 IPv4 再試
        cmd += ["--force-ipv4"]
    cmd += [url]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=min(PARSE_TIMEOUT, 40))
    except subprocess.TimeoutExpired:
        return None, "解析逾時，請稍後再試"
    except FileNotFoundError:
        return None, "後端缺少 yt-dlp，請檢查部署設定"
    if proc.returncode != 0:
        return None, (proc.stderr or proc.stdout or "")
    out = (proc.stdout or "").strip()
    if not out:
        return None, "目前無法取得這支影片"
    try:
        info = json.loads(out.splitlines()[0])
    except Exception:
        return None, "目前無法取得這支影片"
    if isinstance(info, dict) and info.get("_type") == "playlist":
        return None, "這是播放清單連結，請貼上單集影片的連結"
    return info, ""

def _yt_fallback_args(err_text: str) -> bool:
    """YouTube 解析失敗時是否值得換 client 再試。
    登入 / 機器人驗證類錯誤，以及取不到播放器回應 / 格式的錯誤，
    換 client（走不同的播放器 API）都可能成功；其他錯誤（已刪除、
    不支援等）直接回報。
    2026-12-11：Render 的 web client 開始回「Failed to extract any
    player response」，舊版只在登入類錯誤換 client，導致只試了一次
    就放棄；因此取不到播放器回應 / 格式時也要換 client 再試。"""
    t = (err_text or "").lower()
    return any(k in t for k in ("sign in", "log in", "login required", "private", "bot", "confirm you're not a bot", "confirm you are not a bot", "po token", "nsig", "failed to extract", "unable to extract", "player response", "no video formats", "no formats"))

def run_ytdlp_json(url: str) -> dict:
    # YouTube：先用預設 web client；若被要求登入 / 懷疑是機器人，
    # 依序換單一 client 再試（android、android_music、tv_embedded、ios_music）。
    # 本機實測：android、android_music、android_creator、ios_music、
    # tv_embedded 都可解析 Big Buck Bunny；多 client 混用
    # （android,web）會觸發 yt-dlp 內部錯誤，故一次只用一個 client。
    # Render 上 android 仍被擋（2026-12-10 手動部署 9a5feaa 後重測），
    # 因此改為多個 client 依序重試，並把原始錯誤行附在訊息後方便診斷。
    attempts: list[list[str]] = [[]]
    if _is_youtube_url(url):
        for client in ("android", "android_music", "tv_embedded", "ios_music", "android_vr"):
            attempts.append(["--extractor-args", f"youtube:player_client={client}"])
    last_err = ""
    for extra in attempts:
        info, err = _run_ytdlp_json_once(url, extra)
        if info is not None:
            # 記下解析成功的 client，供下載時沿用（避免下載時又走被擋的 client）
            info["_yt_client_args"] = extra
            return info
        last_err = err
        # 只有登入 / 機器人類錯誤才換 client；其他錯誤（已刪除、不支援等）直接回報
        if not _yt_fallback_args(err):
            break
    mapped = map_ytdlp_error(last_err) if last_err else "目前無法取得這支影片"
    raw = _first_err_line(last_err)
    if raw and raw not in mapped:
        raise ValueError(f"{mapped}（{raw}）")
    raise ValueError(mapped)

def map_ytdlp_error(text: str) -> str:
    t = text.lower()
    if "private" in t or "login required" in t or "sign in" in t or "log in" in t or "請先登入" in t:
        return "這支影片需要登入或為私人影片，目前無法取得"
    if "drm" in t:
        return "這支影片受 DRM 保護，目前無法取得"
    if "video unavailable" in t or "removed" in t or "deleted" in t or "has been removed" in t or "not found" in t:
        return "這支影片已刪除或無法取得"
    if "unsupported url" in t:
        return "不支援的平台或網址"
    if "no video formats" in t or "no formats" in t:
        return "目前無法取得這支影片"
    if "age" in t and "confirm" in t:
        return "這支影片有年齡或登入限制，目前無法取得"
    if "geo" in t or "not available in your country" in t:
        return "這支影片在目前地區無法播放"
    if "timed out" in t or "timeout" in t:
        return "解析逾時，請稍後再試"
    if "unable to extract" in t or "failed to extract" in t:
        return "目前無法取得這支影片"
    # 保留第一行可讀訊息（去掉 yt-dlp 前綴），否則用通用訊息
    for line in text.splitlines():
        line = line.strip()
        if line and "error" in line.lower():
            msg = re.sub(r"^(ERROR:\s*)", "", line, flags=re.I)
            if len(msg) < 200:
                return msg
    return "目前無法取得這支影片"

def safe_filename(title: str, ext: str) -> str:
    base = re.sub(r'[\\/:*?"<>|]', "_", (title or "video").strip())
    base = re.sub(r"\s+", " ", base).strip() or "video"
    if len(base) > 120:
        base = base[:120].rstrip()
    return f"{base}.{ext}"

def pick_thumbnail(info: dict) -> str:
    thumbs = info.get("thumbnails") or []
    best = None
    for th in thumbs:
        if isinstance(th, dict) and th.get("url"):
            if best is None or (th.get("width") or 0) >= (best.get("width") or 0):
                best = th
    if best:
        return best["url"]
    return info.get("thumbnail") or ""

def build_options(info: dict) -> dict:
    formats = info.get("formats") or []
    heights = set()
    webm_heights = set()
    has_audio = False
    has_video = False
    for f in formats:
        if not isinstance(f, dict):
            continue
        vcodec = f.get("vcodec") or "none"
        acodec = f.get("acodec") or "none"
        if vcodec != "none":
            has_video = True
            h = f.get("height")
            if isinstance(h, int) and 144 <= h <= 2160:
                heights.add(h)
                if (f.get("ext") or "") == "webm":
                    webm_heights.add(h)
        if acodec != "none":
            has_audio = True
    # 也檢查合併格式（vcodec+acodec 同時存在）
    # 高度只列實際出現過的，不放大
    video_heights = sorted(heights)
    # 影片格式：MP4 一定提供（可由 yt-dlp 合併/轉碼產出）；WebM 只有該高度確實有 webm 來源才提供
    video_options = []
    for h in video_heights:
        fmts = ["mp4"]
        if h in webm_heights:
            fmts.append("webm")
        video_options.append({"height": h, "label": f"{h}p", "formats": fmts})
    audio_options = []
    if has_audio:
        audio_options = [
            {"format": "mp3", "label": "MP3", "bitrates": [128, 192, 320]},
            {"format": "m4a", "label": "M4A", "bitrates": [128, 192, 256]},
        ]
    return {
        "video_heights": video_heights,
        "video_options": video_options,
        "audio_options": audio_options,
        "has_audio": has_audio,
        "has_video": has_video,
    }

def ffmpeg_location_dir() -> str:
    """yt-dlp 的 --ffmpeg-location 要給目錄（或完整二進位路徑的目錄）。
    若只給 bare 名稱 "ffmpeg"，yt-dlp 會把它當成目錄而找不到 FFmpeg，
    導致合併失敗、只剩畫面。"""
    p = FFMPEG_PATH
    resolved = shutil.which(p) or p
    if os.path.isfile(resolved):
        return os.path.dirname(resolved) or "."
    if os.path.isdir(resolved):
        return resolved
    return "/usr/bin"

# ---------- 任務管理 ----------

jobs: dict[str, dict] = {}
jobs_lock = threading.Lock()
semaphore = threading.Semaphore(MAX_CONCURRENT)
parse_cache: dict[str, tuple[float, dict]] = {}

class ParseRequest(BaseModel):
    url: str = Field(..., max_length=2048)

class DownloadRequest(BaseModel):
    url: str = Field(..., max_length=2048)
    mode: str = Field(..., pattern="^(video|audio)$")
    format: str = Field(..., max_length=10)
    quality: str = Field(..., max_length=20)  # video: "720" / audio: "192"

def get_cached_info(url: str):
    key = hashlib.sha256(url.encode()).hexdigest()
    item = parse_cache.get(key)
    if item and time.time() - item[0] < 600:
        return item[1]
    return None

def set_cached_info(url: str, info: dict):
    key = hashlib.sha256(url.encode()).hexdigest()
    parse_cache[key] = (time.time(), info)

def parse_video(url: str) -> dict:
    normalized = validate_and_normalize_url(url)
    cached = get_cached_info(normalized)
    if cached is not None:
        return normalized, cached
    info = run_ytdlp_json(normalized)
    set_cached_info(normalized, info)
    return normalized, info

def find_video_format(info: dict, height: int, prefer_ext: str):
    formats = info.get("formats") or []
    cands = [f for f in formats if isinstance(f, dict) and f.get("height") == height and (f.get("vcodec") or "none") != "none" and "-drc" not in str(f.get("format_id") or "")]
    if not cands:
        return None
    # 優先指定副檔名，其次選檔案較大者（通常品質較好）
    for ext in ([prefer_ext, "mp4", "webm"] if prefer_ext else ["mp4", "webm"]):
        m = [f for f in cands if (f.get("ext") or "") == ext]
        if m:
            return sorted(m, key=lambda x: x.get("filesize") or x.get("filesize_approx") or 0, reverse=True)[0]
    return sorted(cands, key=lambda x: x.get("filesize") or x.get("filesize_approx") or 0, reverse=True)[0]

def find_audio_format(info: dict, prefer_container: str = "mp4"):
    formats = info.get("formats") or []
    cands = [f for f in formats if isinstance(f, dict) and (f.get("acodec") or "none") != "none" and (f.get("vcodec") or "none") == "none" and "-drc" not in str(f.get("format_id") or "")]
    if not cands:
        # 合併格式也可能有音軌
        cands = [f for f in formats if isinstance(f, dict) and (f.get("acodec") or "none") != "none" and "-drc" not in str(f.get("format_id") or "")]
    if not cands:
        return None
    # 容器相容性：WebM 只能配 Opus/Vorbis，MP4 配 AAC（m4a）
    order = ("webm", "opus", "m4a", "mp4", "mp3") if prefer_container == "webm" else ("m4a", "mp4", "webm", "opus", "mp3")
    for ext in order:
        m = [f for f in cands if (f.get("ext") or "") == ext]
        if m:
            return sorted(m, key=lambda x: x.get("abr") or 0, reverse=True)[0]
    return sorted(cands, key=lambda x: x.get("abr") or 0, reverse=True)[0]

def update_job(job_id: str, **kw):
    with jobs_lock:
        if job_id in jobs:
            jobs[job_id].update(kw)

def cleanup_job_dir(job_id: str):
    d = JOBS_DIR / job_id
    try:
        shutil.rmtree(d, ignore_errors=True)
    except Exception:
        pass

def sweep_expired():
    while True:
        time.sleep(60)
        now = time.time()
        with jobs_lock:
            expired = [jid for jid, j in jobs.items() if j.get("expires_at") and now > j["expires_at"]]
        for jid in expired:
            cleanup_job_dir(jid)
            with jobs_lock:
                jobs.pop(jid, None)

threading.Thread(target=sweep_expired, daemon=True).start()

def run_download(job_id: str, url: str, mode: str, fmt: str, quality: str):
    job_dir = JOBS_DIR / job_id
    job_dir.mkdir(parents=True, exist_ok=True)
    acquired = semaphore.acquire(timeout=JOB_TIMEOUT_SECONDS)
    if not acquired:
        update_job(job_id, status="failed", stage="處理逾時", error="目前同時處理的任務太多，請稍後再試")
        return
    try:
        update_job(job_id, status="processing", stage="正在取得影片", progress=None)
        normalized, info = parse_video(url)
        title = info.get("title") or "video"
        opts = build_options(info)
        if mode == "audio" and not opts["has_audio"]:
            update_job(job_id, status="failed", stage="原片無聲音", error="原片無聲音，無法下載音檔")
            return
        outtmpl = str(job_dir / "output.%(ext)s")
        # 沿用解析成功的 YouTube client（例如 android），避免下載時又走被擋的 web client
        yt_client_args = info.get("_yt_client_args") or []
        # 媒體下載改用 curl_cffi 並模擬 Chrome 的 TLS 指紋：YouTube 實測
        # 可用（Rick Astley MP3/MP4 在 Render 上下載成功）。但 Bilibili
        # 下載時 --impersonate 會讓 yt-dlp 重新解析時回「No video formats
        # found!」，疑似模擬的標頭干擾 Bilibili 的 playurl API，因此
        # Bilibili 只用 curl_cffi 下載器、不模擬瀏覽器。
        retries = "10" if _is_bilibili_url(normalized) else "1"
        cmd = [YTDLP_PATH, "--no-playlist", "--no-warnings", "--newline",
               "--socket-timeout", "20", "--retries", retries,
               "--downloader", "curl_cffi",
               "--max-filesize", f"{MAX_FILE_MB}M",
               "--ffmpeg-location", ffmpeg_location_dir(),
               "-o", outtmpl] + list(yt_client_args)
        if _is_youtube_url(normalized):
            cmd += ["--impersonate", "chrome", "--force-ipv4"]
        if _is_bilibili_url(normalized):
            # Bilibili 403 時重試片段下載（曾有回報多次重試後成功）
            cmd += ["--fragment-retries", "10"]
            # Bilibili 媒體檔案在 Render 上回 HTTP 403 Forbidden（2026-12-10
            # 診斷訊息證實），疑似媒體 CDN 檢查 Referer / User-Agent；
            # 下載時明確帶上 Bilibili 來源與瀏覽器 UA 再試。
            cmd += ["--add-header", "Referer:https://www.bilibili.com/",
                    "--add-header", "User-Agent:Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"]
        if mode == "video":
            try:
                height = int(quality)
            except ValueError:
                update_job(job_id, status="failed", stage="選項錯誤", error="請選擇正確的畫質")
                return
            if height not in opts["video_heights"]:
                update_job(job_id, status="failed", stage="該畫質無法取得", error="該畫質目前無法取得，請改選其他選項")
                return
            vfmt = find_video_format(info, height, fmt)
            afmt = find_audio_format(info, prefer_container=fmt)
            if vfmt is None:
                update_job(job_id, status="failed", stage="該畫質無法取得", error="該畫質目前無法取得，請改選其他選項")
                return
            if afmt is None:
                # 無音軌影片：只下載畫面，並標示原片無聲音
                cmd += ["-f", vfmt["format_id"]]
                update_job(job_id, has_audio=False, no_audio_note="原片無聲音")
            else:
                cmd += ["-f", f"{vfmt['format_id']}+{afmt['format_id']}"]
            if fmt == "mp4":
                # 只合併/重封裝，不重新編碼：h264+aac 可直接進 MP4，保留原始畫質與音軌
                cmd += ["--merge-output-format", "mp4", "--remux-video", "mp4"]
            elif fmt == "webm":
                cmd += ["--merge-output-format", "webm", "--remux-video", "webm"]
            else:
                update_job(job_id, status="failed", stage="選項錯誤", error="不支援的影片格式")
                return
            ext = fmt
        else:  # audio
            if fmt not in ("mp3", "m4a"):
                update_job(job_id, status="failed", stage="選項錯誤", error="僅音訊模式只支援 MP3 / M4A")
                return
            try:
                bitrate = int(quality)
            except ValueError:
                update_job(job_id, status="failed", stage="選項錯誤", error="請選擇正確的輸出位元率")
                return
            allowed = {"mp3": [128, 192, 320], "m4a": [128, 192, 256]}[fmt]
            if bitrate not in allowed:
                update_job(job_id, status="failed", stage="選項錯誤", error="該輸出位元率不適用於此格式")
                return
            afmt = find_audio_format(info)
            if afmt is None:
                update_job(job_id, status="failed", stage="原片無聲音", error="原片無聲音，無法下載音檔")
                return
            cmd += ["-f", afmt["format_id"], "-x", "--audio-format", fmt, "--audio-quality", f"{bitrate}K"]
            ext = fmt

        # 執行下載（用 list 參數，不經 shell）
        update_job(job_id, stage="正在取得影片", progress=0)
        proc = subprocess.Popen(cmd + [normalized], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1)
        start = time.time()
        merged = False
        converting = False
        out_lines: list[str] = []
        def _diag() -> str:
            # 只取最後幾行 ERROR / 關鍵行，並去掉網址（簽名連結），方便診斷又不外洩
            errs = [re.sub(r"https?://\S+", "[url]", ln.strip()) for ln in out_lines if "error" in ln.lower()]
            tail = [re.sub(r"https?://\S+", "[url]", ln.strip()) for ln in out_lines[-3:]]
            parts = (errs[-2:] + tail) if errs else tail
            msg = "；".join(p for p in parts if p)[:400]
            return f"所選版本處理失敗，請改選其他畫質或格式再試（{msg}）" if msg else "所選版本處理失敗，請改選其他畫質或格式再試"
        try:
            assert proc.stdout is not None
            for line in proc.stdout:
                out_lines.append(line)
                if len(out_lines) > 200:
                    out_lines.pop(0)
                if time.time() - start > JOB_TIMEOUT_SECONDS:
                    proc.kill()
                    update_job(job_id, status="failed", stage="處理逾時", error="處理逾時，請改選較低畫質或較短影片再試")
                    return
                low = line.lower()
                # 進度解析：[download]  12.3% of ...
                m = re.search(r"\[download\]\s+(\d+(?:\.\d+)?)%", line)
                if m:
                    try:
                        pct = float(m.group(1))
                        update_job(job_id, progress=pct, stage="正在取得影片")
                    except Exception:
                        pass
                if "merger" in low or "merging" in low:
                    merged = True
                    update_job(job_id, stage="正在合併影音", progress=None)
                if "extractaudio" in low or "recode" in low or "postprocessing" in low or "ffmpeg" in low and "audio" in low:
                    converting = True
                    update_job(job_id, stage="正在轉檔", progress=None)
                if "destination:" in low:
                    update_job(job_id, stage="正在取得影片")
            proc.wait(timeout=30)
        except subprocess.TimeoutExpired:
            proc.kill()
            update_job(job_id, status="failed", stage="處理逾時", error="處理逾時，請稍後再試")
            return
        if proc.returncode != 0:
            update_job(job_id, status="failed", stage="處理失敗", error=_diag())
            return
        # 找出產出檔案
        files = [p for p in job_dir.iterdir() if p.is_file() and p.name.startswith("output.")]
        if not files:
            update_job(job_id, status="failed", stage="處理失敗", error=_diag())
            return
        out_file = files[0]
        # 檢查實際副檔名與要求一致；若 yt-dlp 產出不同副檔名，視為失敗（不偷換副檔名）
        actual_ext = out_file.suffix.lstrip(".").lower()
        # mp4 轉碼後應為 mp4；webm 應為 webm；音訊同理
        if actual_ext != ext:
            # 允許 m4a 產出 mp4 容器？不行，必須一致；但 yt-dlp 有時用 .m4a 正確
            update_job(job_id, status="failed", stage="格式不符", error=f"實際產出格式為 {actual_ext}，與所選 {ext} 不符，請改選其他選項")
            return
        size = out_file.stat().st_size
        if size == 0 or size > MAX_FILE_MB * 1024 * 1024:
            update_job(job_id, status="failed", stage="檔案異常", error="檔案大小異常，請改選較低畫質再試")
            return
        # ffprobe 驗證：實際解析度 / 音軌必須與所選一致，不符就失敗、不偷降畫質
        try:
            probe = subprocess.run(
                ["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,width,height",
                 "-of", "json", str(out_file)],
                capture_output=True, text=True, timeout=30)
            pinfo = json.loads(probe.stdout or "{}")
            streams = pinfo.get("streams") or []
            if mode == "video":
                try:
                    want_h = int(quality)
                except ValueError:
                    want_h = None
                if want_h is not None and not any(s.get("height") == want_h for s in streams if s.get("codec_type") == "video"):
                    update_job(job_id, status="failed", stage="解析度不符", error="實際解析度與所選畫質不符，請改選其他選項")
                    return
                # 原片有音軌時，成品必須有音軌
                if info.get("formats") and find_audio_format(info) is not None and not any(s.get("codec_type") == "audio" for s in streams):
                    update_job(job_id, status="failed", stage="缺少音軌", error="成品缺少音軌，請改選其他選項再試")
                    return
            else:
                if any(s.get("codec_type") == "video" for s in streams) or not any(s.get("codec_type") == "audio" for s in streams):
                    update_job(job_id, status="failed", stage="音檔異常", error="音檔內容異常，請改選其他選項再試")
                    return
        except ValueError:
            raise
        except Exception:
            # ffprobe 本身失敗時不阻擋交付（檔案已存在且大小正常），但不偽造驗證結果
            pass
        filename = safe_filename(title, ext)
        # 重新命名為標題檔名（內部仍保留 output.* 以供下載端點對應）
        update_job(job_id, status="done", stage="檔案已就緒", progress=100,
                   filename=filename, file_path=str(out_file), file_size=size,
                   expires_at=time.time() + FILE_TTL_SECONDS)
    except ValueError as e:
        update_job(job_id, status="failed", stage="無法取得影片", error=str(e))
    except Exception as e:
        update_job(job_id, status="failed", stage="處理失敗", error="處理失敗，請改選其他選項再試")
    finally:
        semaphore.release()
        # 失敗時清理暫存
        with jobs_lock:
            st = jobs.get(job_id, {}).get("status")
        if st == "failed":
            cleanup_job_dir(job_id)

# ---------- API ----------

@app.get("/api/platforms")
def list_platforms():
    return {"platforms": TESTED_PLATFORMS, "note": "本站為 YouTube 專屬下載，僅支援 YouTube。"}

def _require_youtube(url: str) -> None:
    if not _is_youtube_url(url):
        raise ValueError("本站僅支援 YouTube 影片連結，請貼 youtube.com 或 youtu.be 的連結")

@app.post("/api/parse")
def parse(req: ParseRequest):
    try:
        _require_youtube(req.url)
        normalized, info = parse_video(req.url)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception:
        raise HTTPException(status_code=400, detail="目前無法取得這支影片")
    if info.get("_type") == "playlist":
        raise HTTPException(status_code=400, detail="這是播放清單連結，請貼上單集影片的連結")
    opts = build_options(info)
    platform = platform_from_url(normalized, info.get("extractor_key") or info.get("extractor") or "")
    return {
        "title": info.get("title") or "未知標題",
        "platform": platform,
        "thumbnail": pick_thumbnail(info),
        "duration": info.get("duration"),
        "uploader": info.get("uploader") or info.get("channel") or "",
        "webpage_url": info.get("webpage_url") or normalized,
        "has_audio": opts["has_audio"],
        "has_video": opts["has_video"],
        "no_audio_note": None if opts["has_audio"] else "原片無聲音",
        "video_options": opts["video_options"],
        "audio_options": opts["audio_options"],
        "legal": LEGAL_FOOTER,
    }

@app.post("/api/download")
def start_download(req: DownloadRequest):
    # 先驗證網址格式與模式，避免建立無效任務
    try:
        _require_youtube(req.url)
        validate_and_normalize_url(req.url)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    if req.mode == "video" and req.format not in ("mp4", "webm"):
        raise HTTPException(status_code=400, detail="影片格式只支援 MP4 / WebM")
    if req.mode == "audio" and req.format not in ("mp3", "m4a"):
        raise HTTPException(status_code=400, detail="僅音訊模式只支援 MP3 / M4A")
    job_id = uuid.uuid4().hex[:16]
    with jobs_lock:
        jobs[job_id] = {
            "id": job_id, "status": "queued", "stage": "等待處理",
            "progress": None, "url": req.url, "mode": req.mode,
            "format": req.format, "quality": req.quality,
            "filename": None, "file_path": None, "file_size": None,
            "error": None, "created_at": time.time(), "expires_at": None,
        }
    t = threading.Thread(target=run_download, args=(job_id, req.url, req.mode, req.format, req.quality), daemon=True)
    t.start()
    return {"job_id": job_id, "status": "queued"}

@app.get("/api/jobs/{job_id}")
def job_status(job_id: str):
    with jobs_lock:
        job = jobs.get(job_id)
        if not job:
            raise HTTPException(status_code=404, detail="找不到此任務")
        data = dict(job)
    # 不回傳內部路徑
    data.pop("file_path", None)
    if data.get("status") == "done" and data.get("expires_at"):
        data["expires_in_seconds"] = max(0, int(data["expires_at"] - time.time()))
        data["download_url"] = f"/api/files/{job_id}"
    return data

@app.get("/api/files/{job_id}")
def download_file(job_id: str):
    with jobs_lock:
        job = jobs.get(job_id)
        if not job or job.get("status") != "done":
            raise HTTPException(status_code=404, detail="檔案尚未就緒或已過期")
        path = job.get("file_path")
        filename = job.get("filename") or "video"
        expires_at = job.get("expires_at") or 0
    if time.time() > expires_at or not path or not Path(path).exists():
        raise HTTPException(status_code=410, detail="檔案已過期，請重新下載")
    # 檔名用 RFC 5987 編碼，避免中文亂碼
    quoted = urllib.parse.quote(filename)
    return FileResponse(path, filename=filename, media_type="application/octet-stream",
                        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quoted}"})

@app.get("/health")
def health():
    ytdlp_ok = (shutil.which(YTDLP_PATH) is not None) or Path(YTDLP_PATH).exists()
    return {"ok": True, "ffmpeg": shutil.which(FFMPEG_PATH) is not None, "ytdlp": ytdlp_ok, "ytdlp_path": YTDLP_PATH}

# ---------- 前端 ----------

if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

@app.get("/", response_class=HTMLResponse)
def index():
    p = STATIC_DIR / "index.html"
    if p.exists():
        return p.read_text(encoding="utf-8")
    return "<h1>YouTube 專屬影音下載</h1><p>前端尚未建立</p>"

@app.get("/api/legal")
def legal():
    return {"text": LEGAL_FOOTER}
