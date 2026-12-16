# Changelog

## [v1.0.1] - 2026-12-16

### 🐛 錯誤修復

- 安全刪除後影片本體保留原地、資料庫紀錄移除；重新掃描資料來源即可讓檔案以未刮削身分回到列表（此前刪除後列表直接消失，容易誤以為檔案遺失）。
- 保留自更新（`/api/version`、`/api/check-update`、頁首鈴鐺）與 NAS 部署修正的合併結果，避免部署版與 repo 版分叉。


## [v1.0.0] - 2026-12-16

### ✨ 新功能亮點

- **AI 協助搜尋（Agent）**：AI 上網查證並核對 TMDB，找出可刮的 TMDB 候選卡，含電視劇特別篇（S00）集數；你點卡片確認後才走 TMDB 原生刮削寫入。
- **AI 刮削（爬網草稿）**：AI 上網爬完整 metadata（標題、劇情、年份、演員、圖片來源），產生可編輯草稿，預覽確認後直接寫入 NFO 與圖片；特別篇模式會先認母劇與 S00 集號，再對齊 TMDB 第 0 季清單，對不齊才用草稿寫入。
- **LLM 供應商管理（比照 docgraphical 操作邏輯）**：獨立 `llm.json`、已存供應商 CRUD、金鑰遮罩、連通測試、Auto-fill 模型清單、儲存並啟用；模型清單採累加保存，切換模型不遺失。
- **自更新**：`version.txt` 為單一版號來源；啟動時檢查 GitHub semver tags，有新版時頁首鈴鐺提示，乾淨的 git checkout 可 fast-forward 套用並重啟；Docker 部署為僅檢查模式。

### 🎨 介面與體驗優化

- 搜尋失敗提示改為直接說明旁邊兩個 AI 功能的區別；刪除僅憑模型記憶的快速建議模式，避免用過期知識誤導新作搜尋。
- TMDB API Key 未設定時，設定頁籤（齒輪）亮紅燈脈衝，設定頁區塊頂部同步紅框警示。
- 多語系地毯式補齊：八種介面語言（繁中原文 + 簡中/英/日/韓/德/法/西）字典統一 1045 鍵，後端訊息、trace 與錯誤提示一併涵蓋，片名與路徑等使用者資料不會誤翻。

### 🐛 錯誤修復

- 刪除媒體時絕不搬移或刪除影片本體，只清資料與附屬檔（`.deletedByTMM`）。
- AI 草稿 JSON 截斷、特別篇集名正規化與多語言對齊、圖片候選回填與 vision 驗圖降級等多處穩定性修復。
- 靜態資源強制 no-cache，部署後瀏覽器不再吃到舊版 `app.js`。

### 🏗️ 代碼重構與架構升級

- AI 路徑收斂為兩條明確路徑：協助搜尋只找身分、AI 刮削只產草稿；一般刮削與批次流程永不自動呼叫 LLM。
- CI：GitHub Actions 執行語法檢查與完整測試集（push / pull_request / tag）。

## 0.2.0
- Version bump for the self-update end-to-end verification release.

## 0.1.0
- Self-update ported from OpenCodeMgr: `version.txt` is the single version source;
  startup checks GitHub semver tags (`gh api` -> `git ls-remote` -> public REST),
  shows a bell badge in the header, and a clean git checkout can apply the update
  with a fast-forward pull followed by a restart. Docker deployments check-only.
- Manual-update guidance in the dialog when auto-apply is not available.
- i18n: added the new update strings to all 7 UI languages; filled pre-existing
  gaps (zh-Hans via OpenCC traditional->simplified, ja/ko/de/fr/es fragments).
- GIF/provider hardening inherited from the working tree (scrape, episode groups).
