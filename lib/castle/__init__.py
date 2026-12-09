"""Castle 的共用函式庫。各程式直接 `import castle.<模組>`；
venv 與系統 python3 都靠 site-packages 裡的 castle-kit.pth 找到這裡（lib/install-pth.sh 建）。
新程式要做的事這裡已經有，就用這裡的，不要再寫一份；模組等第一次真的需要時才加。
  castle.ai   呼叫 Claude Code（claude -p）的一次性判斷
  castle.bark 推播到 iPhone（提醒中心、castle notify）
  castle.site 時區與網頁的對外網址
"""
