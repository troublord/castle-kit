# Castle

> A personal AI assistant I built and use every day. A small always-on server
> runs the schedule; Claude Code is how I talk to it. Every morning it reads my
> calendar, todos and inbox, picks the three things worth knowing today, and
> pushes reminders to my phone until I mark them done.
> This repo is the core of that system, with my personal data removed.

我自己搭、自己每天在用的 AI 個人助理。從 2026 年 11 月起每天運作，這個 repo 是它的核心，拿掉了我的個人資料。

![今日報](docs/screenshots/today-judgment.jpg)

## 它每天做什麼

- **早上一則判斷**：讀完行事曆、待辦、信箱，挑出今天最值得知道的事，最多三件。像是行程撞期、逾期的事、哪段空檔適合做什麼。
- **今日報**：一頁看完今天的行程、空檔、待辦、接下來七天。白天每小時自動更新。
- **AI 讀信**：重要的信會讀完全文，寫成「說什麼、要做什麼、看起來正常還是可疑」。可疑的判斷會檢查寄件網域與 SPF/DKIM/DMARC，信裡的連結指向哪裡。
- **追著你的提醒**：有時間的待辦推到手機（Bark），沒勾掉會再來；逾期的留在今日報上。
- **記得你存過什麼**：文章、清單、口述的心得收進知識庫；之後隨口問一句，AI 先搜過，有存過就提醒你「你存過這個」。
- **說一句話就好**：「明天三點提醒我繳電話費」、「週六晚上跟朋友吃飯」，Claude Code 照 `CLAUDE.md` 的規則判斷該進待辦、提醒還是行事曆，做完讀回來給我確認。

![行動地圖](docs/screenshots/today-map.jpg)
![信件](docs/screenshots/today-mail.jpg)

## 怎麼運作

```text
 手機 / 電腦                     中控（常駐主機）
┌──────────────┐   ssh    ┌────────────────────────────────┐
│ Claude Code  │ ───────▶ │ castle <功能>   統一入口        │
│ + CLAUDE.md  │          │  ├ remind   提醒中心（待辦正本） │
└──────────────┘          │  ├ today    今日報              │
       ▲                  │  └ brief    早上的判斷（Claude）│
       │ Bark 推播         │ systemd timers：每分鐘、每小時、 │
       └──────────────────│ 早上 06:30                      │
                          └────────────────────────────────┘
                              │ Google Calendar / Gmail API
```

- **一個入口**：每個功能是 `commands/` 裡的一個可執行檔，`castle` 不加參數就列出全部。新增功能就是放一個檔案。
- **AI 是入口，也是一個零件**：使用者透過 Claude Code 說話；系統內部要判斷的地方（排信件重要性、寫早上的判斷）也呼叫 Claude，但輸出一律是結構化資料，頁面與推播由程式產生。
- **規則寫成文件**：`CLAUDE.md` 告訴 AI 待辦和行程該放哪、哪些事要先問；多步驟的程序（例如把一串事排進行事曆）寫成 skill，放在 `.claude/skills/`。
- **改了就測**：`castle test` 在隔離的暫存環境跑所有測試，碰不到正式資料、發不出推播；commit 前自動跑一次。

## 知識庫

想留下、之後會再查的東西（學到的方法、別人推薦的清單、面試紀錄）收在一個 Markdown 資料夾，Obsidian 也能直接開。結構只為一件事設計：**AI 要在需要的時候找得到**。

```text
library/
├── index.md     每個資料夾一句「收什麼、不收什麼」，只在收東西時讀
├── log.md       每次異動一行
├── wiki/
│   ├── 我/       頂層資料夾＝你提問時會說的第一個詞
│   ├── 咖啡/
│   └── 換工作/   進行中的專案也放這裡
├── archive/     結束的專案整個搬來，預設搜不到
└── raw/         原始來源原樣保存，只增不改
```

- **用你會問的詞分類**：不分「長期」「進行中」這種生命週期，因為沒有人會用這種詞發問。問「手沖怎麼調」，`咖啡/` 就在那裡。
- **每頁第一行寫這頁收什麼**：AI 搜到檔案後讀前幾行就知道要不要讀整頁；收新東西時也靠這一行決定加進哪頁。
- **不想被搜到就靠位置**：專案結束整個搬進 `archive/`，不靠 AI 每次記得排除。
- **兩層查法**：平常問問題，AI 自動先 grep 一次，有命中只提一句、不展開；要認真查時打 `/query`。全文搜尋很快，不需要先建索引或向量資料庫。
- **收東西走固定流程**（`.claude/skills/library-ingest/`）：先講要放哪、使用者點頭才寫；原文存進 `raw/`；`castle library check` 查死連結與格式；最後記一行 log。

範例在 `library/example/`（內容是編造的）。

## 裡面有什麼

| 路徑 | 是什麼 |
|---|---|
| `CLAUDE.md` | 給 AI 的規則：結構、待辦與行程怎麼放、知識庫怎麼查、行為邊界 |
| `.claude/skills/plan-day/` | 把一串事排成時間軸，定版後寫進行事曆 |
| `.claude/skills/library-ingest/`、`query/` | 把東西收進知識庫；認真查知識庫（`/query`） |
| `.claude/specs/library.md` | 知識庫的結構與頁面規則 |
| `bin/castle`、`commands/` | 統一入口與各功能 |
| `lib/castle/` | 共用函式庫：呼叫 Claude、Bark 推播、站台設定 |
| `library/` | 知識庫檢查與範例知識庫 |
| `remind/` | 提醒中心與待辦頁 |
| `today/` | 今日報、早上的判斷、信件規則 |
| `systemd/` | 排程與常駐服務 |

![待辦](docs/screenshots/remind.jpg)

## 我自己的版本

這個 repo 是核心。我每天實際在用的版本多了記帳、財務總報、資產、投資、利馬斯的手記（記錄已經做到的事）、運勢，以及 Telegram bot。這些綁著我的銀行帳單格式與個人工作流，所以沒有收進來，只放截圖（全部是假資料）。

**完整的今日報**：側欄多了記帳、手記、財務頁；頂端數字卡多了本期花費、手記、部落格搜尋點擊。

![完整今日報](docs/screenshots/mine-today.jpg)
![投資與手記](docs/screenshots/mine-invest-journal.jpg)
![運勢](docs/screenshots/mine-fortune.jpg)

**記帳**：Telegram 傳一句「午餐 120」就記好；信用卡帳單到了自動對帳。

![記帳](docs/screenshots/mine-ledger.jpg)

**財務總報與資產**：每月收入照計畫分到各桶，看實際有沒有超出；資產頁看持股、存款與總資產走勢。

![財務總報](docs/screenshots/mine-overview.jpg)
![資產](docs/screenshots/mine-assets.jpg)

## 關於

這是我的個人作品，用來展示我怎麼把 AI 接進一個每天真的在用的系統。
設定檔要自己填（Google API 憑證、Bark key、主機網址），這裡不提供一鍵安裝。
