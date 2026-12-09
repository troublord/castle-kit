"""這台主機的基本設定：時區與網頁的對外網址。換成你自己的值。

ORIGIN 只用在「一定要完整網址」的地方：推播裡的連結、API 檢查請求的 Origin。
同一個網域裡的頁面互連、呼叫 API 一律寫相對路徑（/remind/、/api/remind/），不要從這裡拼。
"""
TIMEZONE = "Asia/Taipei"
ORIGIN = "https://your-host.your-tailnet.ts.net:8443"
