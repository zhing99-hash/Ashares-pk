"""FastAPI：前端唯一数据入口 GET /api/snapshot，以及自选股与管理接口。"""
from __future__ import annotations

import threading

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware

from . import config, db
from .service import Service

_svc: Service | None = None
_svc_lock = threading.Lock()


def get_service() -> Service:
    global _svc
    with _svc_lock:
        if _svc is None:
            _svc = Service()
        return _svc


app = FastAPI(title="JRXQ data service", version="0.1.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5177", "http://127.0.0.1:5177", "http://localhost:4173", "http://127.0.0.1:4173"],
    allow_methods=["*"], allow_headers=["*"],
)


@app.on_event("startup")
def _startup():
    get_service().start()


@app.on_event("shutdown")
def _shutdown():
    get_service().stop()


@app.get("/api/health")
def health():
    svc = get_service()
    return {"ok": True, "trade_date": svc.state["trade_date"], "running": sorted(svc.state["running"]),
            "last_ok": svc.state["last_ok"], "last_err": svc.state["last_err"]}


@app.get("/api/snapshot")
def snapshot():
    return get_service().snapshot()


@app.get("/api/sector")
def sector_detail(zone: str = Query(...), sector: str = Query(...)):
    try:
        return get_service().sector_detail(zone, sector)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@app.get("/api/stock")
def stock_detail(code: str = Query(..., min_length=6, max_length=6)):
    try:
        return get_service().stock_detail(code)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@app.get("/api/status")
def status():
    svc = get_service()
    return {
        "last_ok": svc.state["last_ok"], "last_err": svc.state["last_err"], "running": sorted(svc.state["running"]),
        "sweep_progress": svc.state["sweep_progress"],
        "jobs": db.recent_jobs(40),
        "db": {"path": str(config.DB_PATH), "size_kb": config.DB_PATH.stat().st_size // 1024 if config.DB_PATH.exists() else 0,
               "snapshot_days": [r["trade_date"] for r in db.query("SELECT DISTINCT trade_date FROM snapshot_stock ORDER BY 1 DESC LIMIT 10")]},
    }


@app.post("/api/admin/run")
def run_job(job: str = Query(..., description="fast | mid | sweep | news | batch")):
    if job not in ("fast", "mid", "sweep", "news", "batch", "fund", "flow"):
        raise HTTPException(400, "unknown job")
    return get_service().run(job, force=True)


@app.get("/api/watchlist")
def watchlist():
    return get_service().watchlist()


@app.post("/api/watchlist")
def watch_add(code: str = Query(..., min_length=6, max_length=6)):
    try:
        return get_service().watch_add(code)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@app.delete("/api/watchlist/{code}")
def watch_remove(code: str):
    return {"removed": get_service().watch_remove(code)}
