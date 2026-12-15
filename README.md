# LLMtmm

用 Python（FastAPI）重寫的網頁版刮削管理，取代 tinyMediaManager 的 VNC 桌面介面。
保留自訂規則，與 TMM 寫出的 NFO 和圖片命名相容，兩邊可以並存。

## 功能
- **掃描**：電影掃描遇到像電視劇的資料夾會整棵跳過；電視劇掃描會往下遞迴找出劇集那一層（移植自 `looksLikeTvShowLayer` / `collectTvShowDirs`）
- **電視劇判定規則**：`tvshow.nfo`、`seasonXX.nfo`、`Season N`／`第X季` 子資料夾、≥2 支影片且至少一半能解析出集數（SxxEyy / 1x02 / 第X集 / 第X話 / EP01 / `- 07` / `[07]`）
- **刮削**：使用 TMDB（zh-TW，簡介空白時改抓英文），寫入 Kodi 格式的 NFO、海報和背景圖，電視劇另外寫季海報、每集的 NFO 和縮圖
- **搜尋對話框**：搜尋欄沒有標題時，改用檔名或資料夾名（移植自 ChooserDialog）
- **自動配對**：分數低於門檻（預設 0.75）的標為「待確認」，由人工從候選中選擇
- **改名**：沿用 TMM 的範本語法 `${title}${ - ,edition,} (${year})`，先預覽、確認後才執行，附屬檔（nfo、海報、字幕、bif）會一起改名
- **讀取既有片庫**：讀 TMM 已經寫好的 NFO 還原片庫，不需要重新刮削
- **設定**：第一次啟動時自動從 TMM 的 `movies.json`、`tvShows.json`、`tmm.json` 匯入

## 檔案命名（與 TMM 設定相同）
| | NFO | 圖片 |
|---|---|---|
| 電影 | `<檔名>.nfo` | `<檔名>-poster.jpg`、`<檔名>-fanart.jpg` |
| 電視劇 | `tvshow.nfo` | `poster.jpg`、`fanart.jpg`、`seasonXX-poster.jpg` |
| 單集 | `<檔名>.nfo` | `<檔名>-thumb.jpg` |

## 部署（Docker）
先編輯 `docker-compose.yml`，把 `/path/to/your/media` 換成你的媒體資料夾。
```sh
docker compose up -d --build
```
網頁位址為 `http://<主機位址>:4100`。第一次使用前，請到「設定」填入 TMDB API Key，並按「測試 TMDB」確認連線。
容器設定了 `restart: unless-stopped`，主機重開機後會自動啟動。

## 本機開發
```sh
python -m venv .venv && .venv\Scripts\pip install -r requirements.txt pytest
.venv\Scripts\python -m pytest -q tests
set TMMWEB_DATA=data && .venv\Scripts\uvicorn app.main:app --port 4100 --reload
```

## 版本與自動更新

目前版號以 repo 根目錄的 `version.txt` 為準（畫面標題旁與 `/api/version`、`/api/health` 都讀同一份）。發版時把 `version.txt` 改新版號、commit，並打上 `vX.Y.Z` tag（`mbufo-vX.Y.Z`、`llmtmm-vX.Y.Z` 前綴亦可，程式會去除前綴後比較 semver）。

程式啟動時會在背景檢查遠端 GitHub 的最新版 semver tag（`gh api` → `git ls-remote` → 公開 GitHub REST API 依序 fallback，有更新時標題列出現 🔔 badge，點開可看目前／最新版號）：

- **git checkout 部署且工作區乾淨**：可一鍵套用更新——`git fetch --tags` 後 fast-forward 到該 tag，隨即重啟（systemd 監督下用 `systemctl restart`，其餘以 detached 方式重新執行同一組 uvicorn 命令後退出舊程序）。
- **Docker 部署**：容器內沒有 git，無法自動套用，請執行 `docker compose up -d --build` 重新建置（版號檢查仍可正常運作，公開 repo 時走 REST API，結果快取 1 小時）。
- **手動檢查**：`GET /api/check-update?force=1`；套用 `POST /api/apply-update {"tag": "vX.Y.Z"}`；重啟 `POST /api/restart`。未提交變更（dirty）或非 git 目錄時套用會直接拒絕，不會強制覆蓋。

## 資源用量
單一 uvicorn 程序，閒置時記憶體約 60MB。資料庫使用 SQLite（`/data/library.db`），海報縮圖產生一次後會快取。

## AI 功能（選填，需自備 LLM）

搜尋視窗有兩個獨立 AI 按鈕，一般刮削與批次流程永遠不會自動呼叫 LLM：

- **AI 協助搜尋**：AI 上網查證並核對 TMDB，產出可刮的 TMDB 候選卡（含電視劇特別篇 S00 集數），點卡片確認後才走 TMDB 原生刮削。
- **AI 刮削**：AI 上網爬完整 metadata（劇情、圖片來源等）產出可編輯草稿，預覽確認後直接寫入 NFO；特別篇模式先認母劇與 S00 集號，對齊 TMDB 第 0 季，對不齊才用草稿寫入。

TMDB API Key 未設定時，設定頁籤會亮紅燈，設定頁頂部也會同步警示。

## CI

GitHub Actions（`.github/workflows/ci.yml`）在 push、pull_request 與 `v*` tag 時跑 Python 3.11/3.12 測試集、語法檢查，並驗證 tag 與 `version.txt` 一致。
