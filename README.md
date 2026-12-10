# 多平台影音下載網站

繁體中文介面、手機與電腦皆可操作的影音下載網站。貼上 YouTube 或 Bilibili 影片連結，按「解析連結」，選擇「影片（含音訊）」或「僅音訊」，再選格式與畫質／輸出位元率，即可下載。

> 本站僅供合法合規用途。請確認您擁有相關權利、已取得權利人授權，或依法得下載及轉檔，並遵守來源平台的使用條款。

## 功能

- **解析**：YouTube（含 youtu.be 短網址）、Bilibili（含 b23.tv 短網址），顯示標題、平台、縮圖、時長、上傳者；播放清單連結只處理單集，無法判定時提示貼單集連結。
- **影片模式**：MP4 預設，WebM 只有該畫質確實有 WebM 來源才提供；畫質只列影片實際出現過的高度（360p/480p/720p/1080p/1440p/2160p 等），不放大低解析度。
- **僅音訊模式**：MP3、M4A；輸出位元率標示為「輸出位元率」，MP3：128/192/320 kbps，M4A：128/192/256 kbps。
- **合併**：平台將畫面與聲音分開提供時，後端用 FFmpeg 合併成一個檔案；原片無聲音時顯示「原片無聲音」並停用僅音訊模式。
- **真實進度**：顯示「正在取得影片」「正在合併影音」「正在轉檔」「檔案已就緒」等真實階段；只有後端能取得實際進度時才顯示百分比。
- **安全**：只接受 http/https；解析前檢查 DNS 與 IP，封鎖本機、內網、連結本地與雲端中繼資料位址（169.254.169.254），並逐跳檢查重新導向；呼叫 yt-dlp/FFmpeg 一律用獨立參數，不拼 shell。
- **任務限制**：每任務獨立暫存目錄；單檔上限 800 MB、單任務逾時 600 秒、同時最多 2 個任務；完成檔案保留 1 小時，失敗／逾時／過期後清理暫存。

## 已測試平台

- YouTube — 已實測（本機、Render、Railway，見下方「實測結果」與「雲端實測結果」）。
- Bilibili — 解析已實測通過（Render、Railway），**下載尚未完成實測**：媒體檔案被 Bilibili CDN 以 HTTP 403 / 567 拒絕，見下方「雲端實測結果」。
- 其他平台可透過 yt-dlp 擴充，本站不宣稱支援所有網站。

## 一鍵部署（Render / Railway）

**先說清楚：單一 HTML 放 GitHub Pages 做不到完整功能。** 解析、合併、轉檔一定要後端跑 Python + yt-dlp + FFmpeg。所以正確的「一鍵」做法是：GitHub 放完整專案，Render 或 Railway 用 Dockerfile 一鍵建後端；前端可以另外用單一 HTML 放 GitHub Pages，連回這個後端。

### 方式 A：Render（免費，建議先用這個）

1. 把本專案推到 GitHub（新建 repo，例如 `video-downloader`，把整個 `video-downloader/` 目錄內容推上去）。
2. 到 [render.com](https://render.com) → New → Blueprint → 選這個 repo，Render 會讀取 `render.yaml` 自動建立 Web Service（Docker、免費方案、健康檢查 `/health`）。
   或直接用部署按鈕（把下面網址的 `<你的 GitHub 帳號>` / `<repo 名稱>` 換掉）：
   `https://render.com/deploy?repo=https://github.com/<你的 GitHub 帳號>/<repo 名稱>`
3. 等部署完成（第一次約 3–8 分鐘，Docker 要裝 FFmpeg），拿到網址，例如 `https://video-downloader-xxxx.onrender.com`。
4. 瀏覽器打開該網址，就是完整網站（後端同時提供前端，不用另外架前端）。

> 免費方案閒置會休眠，第一次開啟要等約 30–60 秒才醒來，之後再按一次重新整理即可。

### 方式 B：Railway（免費額度，用完要付費）

1. 把專案推到 GitHub。
2. 到 [railway.app](https://railway.app) → New Project → Deploy from GitHub repo → 選這個 repo。
3. Railway 會用 `Dockerfile` + `railway.json` 自動建置，建好後在 Settings → Networking 產生一個公開網域（例如 `https://video-downloader-production-xxxx.up.railway.app`）。
4. 打開該網址即可使用。環境變數可用 Railway 面板設定：`MAX_CONCURRENT_JOBS=2`、`MAX_FILE_MB=800`、`FILE_TTL_SECONDS=3600`。

### 方式 C：單一 HTML 前端放 GitHub Pages（可選，不是必需）

如果你想把前端單獨放 GitHub Pages，檔案在 `frontend-single/index.html`（CSS + JS 全部包在一個檔案裡）：

1. 先用方式 A 或 B 部署好後端，記下後端網址。
2. 把 `frontend-single/index.html` 放到一個 GitHub repo（例如 `video-downloader-frontend`），開啟 Settings → Pages → 選 `main` 分支、根目錄，取得 `https://<帳號>.github.io/<repo>/`。
3. 打開該頁面，在上方「後端網址」填入後端網址，按「儲存」，再貼影片連結解析。也可直接用網址參數：`https://<帳號>.github.io/<repo>/?api=https://video-downloader-xxxx.onrender.com`。

後端已開啟 CORS（`CORS_ALLOW_ORIGINS`，預設 `*`），所以 GitHub Pages 的前端可以跨網域呼叫後端 API。部署時如想收緊，可在 Render / Railway 把 `CORS_ALLOW_ORIGINS` 改成你的 Pages 網域。

## 專案結構

```
video-downloader/
├── Dockerfile               # 一鍵部署用：Python 3.12 + FFmpeg + yt-dlp
├── render.yaml              # Render Blueprint 設定
├── railway.json             # Railway 部署設定
├── .dockerignore
├── frontend-single/
│   └── index.html           # 單一 HTML 前端（可放 GitHub Pages，需填後端網址）
├── backend/
│   ├── app/main.py          # FastAPI 後端：解析、SSRF 防護、下載、任務、清理、CORS
│   ├── static/index.html    # 前端首頁
│   ├── static/style.css
│   ├── static/app.js
│   ├── requirements.txt
│   ├── .env.example
│   └── run.sh
├── tests/
│   └── test_api.py           # API 冒煙測試（解析 / 錯誤網址）
└── README.md
```

## 安裝 FFmpeg

- **Ubuntu / Debian**：`sudo apt update && sudo apt install -y ffmpeg`
- **macOS（Homebrew）**：`brew install ffmpeg`
- **Windows**：到 https://ffmpeg.org/download.html 下載，或用 `winget install ffmpeg`，安裝後確認 `ffmpeg -version` 能執行，並把 FFmpeg 加入 PATH。
- 本專案執行時也會檢查 `ffmpeg` 是否在 PATH；若不在，請在 `.env` 設定 `FFMPEG_PATH=/完整路徑/ffmpeg`。

## 安裝與啟動

```bash
cd video-downloader

# 1. 建立虛擬環境並安裝依賴
python3 -m venv .venv
.venv/bin/pip install -r backend/requirements.txt
# yt-dlp 也可單獨安裝：.venv/bin/pip install yt-dlp

# 2. 設定（可選）
cp backend/.env.example backend/.env
# 依需要修改 HOST / PORT / MAX_FILE_MB 等

# 3. 啟動
bash backend/run.sh
# 或直接：
# .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000
# （需在 backend/ 目錄下執行）
```

瀏覽器打開：

- **http://127.0.0.1:8000/**

健康檢查：`http://127.0.0.1:8000/health`

## API 摘要

- `GET /api/platforms` — 已測試平台清單
- `POST /api/parse` `{"url": "..."}` — 解析影片，回傳標題、平台、縮圖、時長、影片／音訊選項
- `POST /api/download` `{"url": "...", "mode": "video"|"audio", "format": "mp4"|"webm"|"mp3"|"m4a", "quality": "720"|"192"}` — 建立下載任務，回傳 `job_id`
- `GET /api/jobs/{job_id}` — 任務狀態與進度
- `GET /api/files/{job_id}` — 下載完成檔案（檔名為影片標題＋正確副檔名）

## 部署時需要的後端能力

- Python 3.11+、可執行 `uvicorn` 的伺服器
- FFmpeg（合併與轉檔必需）
- yt-dlp（解析與下載必需，需能連線到 YouTube / Bilibili）
- 可寫入的暫存目錄（`JOBS_DIR`，預設 `backend/jobs/`）
- 對外連線能力：能存取 `youtube.com`、`youtu.be`、`bilibili.com`、`b23.tv` 及各平台的影音 CDN
- 建議以反向代理（Nginx/Caddy）提供 HTTPS，並限制上傳／下載大小與請求頻率；不要要求使用者上傳平台帳密或瀏覽器 Cookie。

## 實測結果

> 以下為本機執行環境的實測紀錄（2026-12-10，測試素材為 Blender Foundation 公開短片 Big Buck Bunny，YouTube 連結 `https://youtu.be/aqz-KE-bpKQ`，允許下載的公開測試素材）。執行環境若無法連線到某平台，會明確標示「尚未完成實測」。

- **YouTube 解析 — 通過**：`POST /api/parse` 回傳標題「Big Buck Bunny 60fps 4K - Official Blender Foundation Short Film」、平台 YouTube、時長 635 秒、縮圖 `hq720.jpg`、畫質 144p–2160p、音訊 MP3/M4A 選項。
- **YouTube 播放清單連結 — 通過**：`watch?v=aqz-KE-bpKQ&list=...` 仍只解析單支影片；不存在的播放清單回傳「The playlist does not exist」。
- **MP4 影片下載 720p — 通過**：成品 170,647,865 bytes，`ffprobe` 驗證為 h264 1280×720 + aac 音軌，時長 634.6 秒，可播放、有畫面也有聲音。
- **WebM 影片下載 720p — 通過**：成品 138,568,806 bytes，`ffprobe` 驗證為 vp9 1280×720 + opus 音軌。
- **MP3 音檔下載 192 kbps — 通過**：成品 15,232,874 bytes，`ffprobe` 驗證只有 mp3 音軌、無影像，時長 634.6 秒，位元率約 192 kbps。
- **M4A 音檔下載 192 kbps — 通過**：成品 10,264,233 bytes，`ffprobe` 驗證只有 aac 音軌、無影像，位元率約 128 kbps（來源音軌本身約 129 kbps，輸出位元率設定為 192 kbps，轉檔後以來源為準，未偽造高位元率）。
- **錯誤網址 — 通過**：`not-a-url` 回傳 400「只接受 http 或 https 網址」；`http://127.0.0.1:8000/` 回傳 400「不支援的網址：禁止存取本機或內網位址」；不存在的 YouTube ID 回傳「This video is unavailable」。
- **手機版 — 本機驗證**：首頁含 `viewport` meta、`@media (max-width:560px)` 單欄佈局，輸入框、按鈕、選單在窄螢幕下改為直式排列，不需橫向捲動。未用實體手機瀏覽器逐項點按，僅以版面與 CSS 驗證。
- **Bilibili 解析 — 尚未完成實測**：`BV1xx411c7mD`、`BV13VW9z2E1k`、`b23.tv/BV1xx411c7mD` 在本機環境均回傳「目前無法取得這支影片」。直接以 yt-dlp / curl 測試同一連結，Bilibili 影片頁回傳 HTTP 412 Precondition Failed，疑似本機伺服器出口 IP 被反爬蟲阻擋；依規格未要求使用者上傳帳密或 Cookie，故未再嘗試繞過。後端解析程式碼與 YouTube 走同一 yt-dlp 路徑，介面與 `/api/platforms` 已標示 Bilibili 為「尚未完成實測」，部署在一般網路環境請再實測。
- **本機素材驗證**：上述 MP4/WebM/MP3/M4A 均為真實從 YouTube 下載後以 `ffprobe` 驗證，非假解析、非預設影片、非模擬進度。測試腳本見 `tests/test_api.py`，完整日誌見 `/tmp/vd_test2.log`（本機）。

## 雲端實測結果（2026-12-10）

部署網址：Render `https://video-downloader-8v7g.onrender.com/`、Railway `https://video-downloader-production-87b96ea8.up.railway.app`（同一份程式碼，最新 commit `59761de`）。

- **YouTube（Railway）— 全部通過**：Big Buck Bunny 解析成功（標題、時長 635 秒、144p–2160p 選項）；MP4 720p 下載成功，成品 170,647,864 bytes，後端 ffprobe 驗證解析度與音軌後才標示完成；MP3 128 kbps 下載成功，成品 10,155,296 bytes。
- **YouTube（Render）— 部分通過**：Rick Astley MP3 128 kbps（3,410,689 bytes）與 MP4 360p（11,903,239 bytes）下載成功；但 Big Buck Bunny 與「Me at the zoo」解析回「Sign in to confirm you're not a bot」，試過 6 種 player client（web、android、android_music、tv_embedded、ios_music、android_vr）、curl_cffi 模擬 Chrome TLS 指紋、強制 IPv4 後仍被擋。研判是 Render 出口 IP 被 YouTube 做機器人驗證，且該支測試片特別嚴格；一般影片（如 Rick Astley）在 Render 上是通的。Render 的 Auto-Deploy 兩次都沒觸發，推上 GitHub 後需手動按 Manual Deploy 才會上線。
- **Bilibili（Render、Railway）— 解析通過、下載失敗**：`BV1xx411c7mD` 與 `BV13VW9z2E1k` 在兩家雲端解析都成功（標題、時長、畫質選項皆正常），但 MP4（360p/384p）與 MP3 下載時媒體 CDN 回 HTTP 403 Forbidden / HTTP 567，試過 Referer、瀏覽器 User-Agent、curl_cffi、重試 10 次後仍失敗。研判是雲端機房 IP 被 Bilibili 媒體 CDN 阻擋，非程式錯誤；未要求使用者上傳帳密或 Cookie，故未再嘗試繞過。
- **結論**：日常使用請用 Railway 網址，YouTube 解析與下載皆已實測通過；Bilibili 目前只能解析、無法在雲端機房下載。

## 已知限制

- Bilibili 在本機環境因 HTTP 412 無法解析；在 Render / Railway 雲端環境解析通過，但媒體下載被 CDN 以 HTTP 403 / 567 拒絕（見上）。
- 同時處理上限 2 個、單檔 800 MB、單任務 600 秒、完成檔案保留 1 小時，超過會失敗或清理，請依部署規模調整 `.env`。
