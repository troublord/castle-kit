#!/usr/bin/env python3
"""今日報的離線測試：不連 Google、不叫 Claude。行事曆、信件換成假的，檢查頁面產得出來、資料塞得進去、
空檔與早上推播文字的算法。castle test 會把 HOME 指到暫存資料夾，所以寫檔不會碰到正式資料。"""
import json
import os
import re
import sys
import tempfile
from datetime import date, datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
tmp = Path(tempfile.mkdtemp())
os.environ["TODAY_REPORT_OUTPUT"] = str(tmp / "index.html")
import build_report as br  # noqa: E402
import brief as bf  # noqa: E402

br.PAGE_CACHE_DIR = tmp / "state"
br.STATUS_PATH = tmp / "近況.md"
br.STATUS_PATH.write_text("- 定調：先把一件事做完。\n", encoding="utf-8")
today = datetime.now(br.TZ).date()
d = today.isoformat()

br.fetch_events = lambda t: [
    {"summary": "牙醫", "start": {"dateTime": f"{d}T19:00:00+08:00"}, "end": {"dateTime": f"{d}T20:00:00+08:00"}},
    {"summary": "讀書會", "start": {"dateTime": f"{d}T19:30:00+08:00"}, "end": {"dateTime": f"{d}T21:00:00+08:00"}},
]
br.fetch_tasks = lambda t: ([{"id": "x", "title": "寫週報", "due": d, "time": None, "isP1": True, "project": "今天到期",
                              "task": True, "kind": "today", "rep": False, "slot": None}], {})


def no_mail(now):
    raise br.MailAuthError("Gmail 還沒授權")


br.fetch_mail = no_mail
fails = 0


def check(name, ok):
    global fails
    fails += not ok
    print(("✓ " if ok else "✗ ") + name)


try:
    br.build("full")
    check("有來源失敗時要丟 ReportError", False)
except br.ReportError as e:
    check("Gmail 失敗算來源失敗、頁面照樣產生", "Gmail" in str(e) and Path(os.environ["TODAY_REPORT_OUTPUT"]).exists())
html = Path(os.environ["TODAY_REPORT_OUTPUT"]).read_text(encoding="utf-8")
m = re.search(r"const REPORT = (\{.*?\n\});", html, re.S)
check("REPORT 換成正式資料", m is not None)
rep = json.loads(m.group(1).replace("<\/", "</"))
check("不是範例資料", rep["meta"]["sample"] is False)
check("行程、待辦、定調都進去", len(rep["events"]) == 2 and rep["tasks"][0]["title"] == "寫週報" and rep["tone"] == "先把一件事做完。")
check("信件失敗時帶登入指令", rep["mail"]["needLogin"] is True and "--gmail-login" in rep["mail"]["login"])
check("沒有今天的判斷時 brief 是 null", rep["brief"] is None)
check("存了 page 快取", (br.PAGE_CACHE_DIR / f"page-{d}.json").exists())
check("頁面沒有個人模組的欄位", not any(k in rep for k in ("fortune", "portfolio", "leamas", "budget", "rq")))

# refresh 沿用快取裡的信件
br.fetch_mail = lambda now: (_ for _ in ()).throw(AssertionError("refresh 不該抓信"))
msg = br.build("refresh")
check("refresh 不抓信、成功", "已更新行動地圖" in msg)

# 空檔：工作日下班後才算，避開行程
mon = date(2026, 12, 7)
al, timed = bf.today_parts([{"title": "a", "all_day": False, "start": "2026-12-07T19:00:00+08:00", "end": "2026-12-07T20:00:00+08:00"}], mon)
check("工作日空檔從下班開始、避開行程", bf.free_slots(timed, mon, al) == ["18:00–19:00", "20:00–23:00"])
sat = date(2026, 12, 12)
check("休息日從早上開始", bf.free_slots([], sat)[0].startswith(f"{br.FREE_DAY_START_HOUR:02d}:00"))
check("休假的全天行程讓工作日變休息日", br.day_start_hour(mon, ["特休"]) == br.FREE_DAY_START_HOUR)

# 推播文字
text = bf.fit(mon, [{"title": "牙醫和讀書會重疊"}], [], al, timed,
              [{"title": "寫週報", "due": "2026-12-07", "priority": "p1", "is_subtask": False}], [])
check("推播文字有重點、行程、待辦", "牙醫和讀書會重疊" in text and "19:00–20:00 a" in text and "寫週報（優先）" in text)
check("推播文字在長度限制內", len(text) <= 1800)

print("全部通過" if not fails else f"{fails} 項失敗")
sys.exit(1 if fails else 0)
