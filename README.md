# 每日重點新聞（Daily News Briefing）

打開網頁點一下，即可播放 3～5 分鐘的今日重要新聞語音播報（國內 4 則、國際 3 則，附原文來源連結）。

- **線上收聽網址**：https://lpjhylcedutw-bot.github.io/daily-news-briefing/
- **自動更新時間**：每天台灣時間 `06:30`（UTC `22:30`，由 GitHub Actions 執行；GitHub 排程偶爾會有數分鐘系統延遲）
- **新聞來源（公開 RSS）**：中央通訊社、公視新聞網、BBC 中文
- **語音引擎**：Microsoft Edge TTS 台灣繁體中文語音（`zh-TW-HsiaoChenNeural`），自動驗證 MP3 長度落在 `3～5 分鐘`（180～300 秒）

---

## 失敗處理與防誤導保護

1. **先驗證再取代**：腳本會先在暫存檔產製並檢查篇數（國內 4＋國際 3）、原文連結與 MP3 實測長度（180～300 秒），全部合格才取代正式檔。
2. **失敗不覆蓋並停止**：若 RSS 抓不到或語音產製失敗，工作流程會回傳失敗狀態（GitHub 會寄送失敗通知信），不會把壞檔推上線。
3. **網頁嚴格比對台灣今日日期**：網頁每次開啟都會核對 `docs/data/latest.json` 的日期是否等於台灣當日且狀態為 `ok`。若當天尚未產出或失敗，網頁會明確顯示 **「今天尚未更新」**，並隱藏舊日新聞與播放按鈕，絕不冒充今日新聞。
4. **重複執行不覆蓋**：同一天重複執行腳本時，若當天已有合格檔案，預設會直接沿用，不會重複覆蓋（如需強制重產才加 `--force`）。

---

## 日常維運與緊急處理

### 1. 手動立即重跑（補產今日新聞）
1. 打開本儲存庫的 **Actions** 分頁 → 點選左側 **Daily News Briefing**。
2. 點右側 **Run workflow** 按鈕。
3. 若今天尚未產出，直接按 **Run workflow**；若今天已有檔案但想強制重抓重產，將 `force` 勾選為 `true` 後執行。

### 2. 暫停每日自動排程
1. 打開本儲存庫的 **Actions** 分頁 → 點選左側 **Daily News Briefing**。
2. 點右上角 `...` 選單 → 點選 **Disable workflow** 即可立即暫停。
3. 要恢復時，在同一個位置點 **Enable workflow**。

### 3. 回復上一版
本專案每次更新都會在 `main` 分支留下清楚的提交紀錄（例如 `chore(briefing): update daily news for YYYY-MM-DD`）：
1. 打開儲存庫首頁 → 點選 **Commits** 查看歷史版本。
2. 若需回退某次錯誤變更，可直接在本機執行：
   ```bash
   git revert <commit-sha>
   git push
   ```
   或在 GitHub 介面透過 Pull Request 還原。

---

## 專案結構

```text
├── .github/workflows/daily-briefing.yml  # 每日 06:30（台灣時間）自動排程與驗證閘門
├── scripts/generate_briefing.py          # RSS 抓取、均衡選題去重、語音合成與長度控管
├── requirements.txt                      # Python 依賴（feedparser, edge-tts, mutagen）
└── docs/                                 # GitHub Pages 靜態網站發布目錄
    ├── .nojekyll
    ├── index.html                        # 手機友善一鍵播放網頁
    ├── styles.css
    ├── app.js                            # 台灣日期比對、「今天尚未更新」防護與播放器
    ├── audio/today.mp3                   # 當日新聞語音檔
    └── data/
        ├── latest.json                   # 當日新聞資料與原文連結
        └── run-log.json                  # 最近 14 次執行紀錄
```
