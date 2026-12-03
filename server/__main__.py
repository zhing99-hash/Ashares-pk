"""CLI 入口：
  python -m server serve            启动 API + 调度器（默认端口 8787）
  python -m server run fast|mid|sweep|news|batch   手动执行一个任务
  python -m server snapshot         打印当前快照摘要（不启动服务）
      注意：榜单/分时/新闻/指数报价保存在运行中服务的内存里，离线执行只能看到
      已落库部分（集团板块、连板、基线）。完整快照请读运行中服务的 GET /api/snapshot
  python -m server status           任务日志与落库状态
  python -m server watch list|add 600522|remove 600522
"""
from __future__ import annotations

import argparse
import json
import logging
import sys


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="jrxq", description="金融星球数据服务")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("serve"); p.add_argument("--host", default=None); p.add_argument("--port", type=int, default=None)
    p.add_argument("--no-scheduler", action="store_true", help="只起 API，不跑调度")
    p = sub.add_parser("run"); p.add_argument("job", choices=["fast", "mid", "sweep", "news", "batch", "fund", "flow"])
    sub.add_parser("snapshot")
    sub.add_parser("status")
    p = sub.add_parser("watch"); p.add_argument("action", choices=["list", "add", "remove"]); p.add_argument("code", nargs="?")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    from . import config, db
    from .service import Service
    svc = Service()

    if args.cmd == "serve":
        import uvicorn
        from . import api
        api._svc = svc
        if not args.no_scheduler:
            svc.start()
        uvicorn.run(api.app, host=args.host or config.API_HOST, port=args.port or config.API_PORT, log_level="warning")
        return 0
    if args.cmd == "run":
        if args.job == "fast":
            svc.run("fast", force=True)          # 先拿交易日
        res = svc.run(args.job, force=True)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0 if res["status"] == "ok" else 1
    if args.cmd == "snapshot":
        snap = svc.snapshot()
        m = snap["meta"]
        print(f"trade_date={m['trade_date']} tushare={m['sources']['tushare']} errors={list(m['errors'])}")
        mk = snap["market"]
        print("market:", mk)
        for z in snap["zones"]:
            print(f"  {z['name']:<4} idx={z.get('idx')} pct={z.get('pct')} amount={(z.get('amount') or 0)/1e8:.0f}亿 "
                  f"turnover={z.get('turnover')}% sectors={len(z['sectors'])}")
            for s in z["sectors"][:4]:
                print(f"      - {s['name']:<8} pct={s['pct']:+.2f} amount={s['amount']/1e8:.0f}亿 limit_n={s['limit_n']} n={s['n']}")
        for k in ("gainers", "losers", "turnover_top"):
            print(k, [(r["name"], r["pct"], r["turnover"]) for r in snap[k][:3]])
        print("streaks", [(g["group"], g["count"]) for g in snap["streaks"]])
        print("sector_streaks", snap["sector_streaks"])
        print("red", snap["red_news"][:2]); print("green", snap["green_news"][:2])
        print("csrc", [n["title"][:30] for n in snap["csrc_news"][:2]])
        print("watchlist", snap["watchlist"])
        print("intraday bars", len(snap["intraday"]), snap["intraday"][:2], snap["intraday"][-1:] if snap["intraday"] else None)
        return 0
    if args.cmd == "status":
        print(json.dumps({"last_ok": svc.state["last_ok"], "jobs": db.recent_jobs(20)}, ensure_ascii=False, indent=2))
        return 0
    if args.cmd == "watch":
        if args.action == "list":
            for w in svc.watchlist():
                print(w["code"], w["name"], w["price"], w["pct"])
        elif args.action == "add":
            print(svc.watch_add(args.code or ""))
        else:
            print("removed", svc.watch_remove(args.code or ""))
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
