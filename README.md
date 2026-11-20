# tmm-web

用 Python（FastAPI）重寫的網頁版刮削管理，取代 tinyMediaManager 的 VNC 桌面介面。
保留 `tmm-custom` 的自訂規則，與 TMM 寫出的 NFO 和圖片命名相容，兩邊可以並存。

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

## 資源用量
單一 uvicorn 程序，閒置時記憶體約 60MB。資料庫使用 SQLite（`/data/library.db`），海報縮圖產生一次後會快取。
