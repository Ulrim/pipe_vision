"""MES 연계 운영 CLI (CLAUDE.md §7.3).

사용 예(서비스 디렉터리 services/api 에서):
  python -m mes.cli status                  # 연계 상태(총/완료/미전송/연계율) 출력
  python -m mes.cli watchdog --once         # 미전송 1배치 재연계
  python -m mes.cli watchdog --cycles 5     # 5주기 실행 후 종료
  python -m mes.cli watchdog                # 무한 주기(중단: Ctrl-C)
  python -m mes.cli retry-held              # 보류 행 수동 재전송(원인을 고친 뒤)
  python -m mes.cli evidence --from 2026-11-01 --to 2026-11-30 --out out/mes_evidence
                                            # 연계율 증빙(Markdown + CSV, 날짜는 KST)

MES_MODE / MES_REST_URL / MES_WATCHDOG_* 환경변수로 동작 전환.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date

from db.base import SessionLocal, init_db
from mes.config import get_mes_config
from mes.watchdog import (
    get_linkage_status,
    run_watchdog_forever,
    run_watchdog_once,
)


def _cmd_status() -> int:
    init_db()
    db = SessionLocal()
    try:
        status = get_linkage_status(db)
    finally:
        db.close()
    print(json.dumps(status.as_dict(), ensure_ascii=False, indent=2))
    return 0


def _cmd_watchdog(args: argparse.Namespace) -> int:
    init_db()
    cfg = get_mes_config()
    if args.once:
        db = SessionLocal()
        try:
            result = run_watchdog_once(db, cfg=cfg)
        finally:
            db.close()
        print(json.dumps(result.as_dict(), ensure_ascii=False, indent=2))
        return 0

    run_watchdog_forever(cfg=cfg, max_cycles=args.cycles)
    return 0


def _cmd_retry_held() -> int:
    from mes.adapter import retry_held

    init_db()
    db = SessionLocal()
    try:
        result = retry_held(db)
    finally:
        db.close()
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


def _cmd_evidence(args: argparse.Namespace) -> int:
    from mes import evidence

    d0, d1 = date.fromisoformat(args.date_from), date.fromisoformat(args.date_to)
    if d1 < d0:
        print("끝 날짜가 시작보다 앞이다", file=sys.stderr)
        return 2
    init_db()
    db = SessionLocal()
    try:
        ev = evidence.collect(
            db, d0, d1, label=args.label or "",
            demo_cam_prefixes=tuple(args.demo_cam or ["SIM"]),
            demo_lot_prefixes=tuple(args.demo_lot or ["DEMO"]),
        )
    finally:
        db.close()
    md, cs = evidence.write(ev, args.out)
    print(f"전체 {ev.total}건 · 스테이징 {ev.staged} · MES 수신 {ev.consumed} · "
          f"미연계 {ev.pending}(보류 {ev.held}) · 방식 {ev.mode}")
    print(f"{md}\n{cs}")
    return 0


def _cmd_ensure_indexes() -> int:
    from core.config import get_settings
    from db.base import ensure_sqlite_indexes

    if not get_settings().is_sqlite:
        print("sqlite 가 아니다 — Postgres 는 `alembic upgrade head` 가 색인을 만든다")
        return 0
    out = ensure_sqlite_indexes(max_rows=None)
    print("만든 색인:", ", ".join(out["created"]) or "없음(이미 다 있다)")
    return 0


def _cmd_prune(args) -> int:
    from mes.config import get_mes_config
    from mes.retention import prune_consumed

    cfg = get_mes_config()
    days = args.days if args.days is not None else cfg.if_retention_days
    if days <= 0:
        print("보관기한이 0 이하다 — 정리하지 않는다(--days 또는 MES_IF_RETENTION_DAYS)")
        return 1
    total = 0
    db = SessionLocal()
    try:
        while True:
            n = prune_consumed(db, cfg=cfg, retention_days=days)
            total += n
            if n < cfg.if_retention_batch:
                break
    finally:
        db.close()
    print(f"정리: MES 가 가져간 지 {days:g}일이 지난 연계 행 {total}건")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="mes.cli", description="AIVIS MES 연계 CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("status", help="연계 상태 조회")

    wd = sub.add_parser("watchdog", help="미전송 재연계 워치독")
    wd.add_argument("--once", action="store_true", help="1배치만 실행")
    wd.add_argument("--cycles", type=int, default=None, help="N주기 실행 후 종료")

    sub.add_parser("retry-held", help="보류 행 수동 재전송")

    sub.add_parser("ensure-indexes",
                   help="sqlite: 빠진 색인을 표 크기와 무관하게 만든다(검사가 없는 시간에)")
    pr = sub.add_parser("prune", help="MES 가 가져간 지 오래된 연계 행 정리(수신 사실은 검사 행에 남긴다)")
    pr.add_argument("--days", type=float, default=None,
                    help="보관기한(일). 비우면 MES_IF_RETENTION_DAYS")

    ev = sub.add_parser("evidence", help="연계율 증빙 출력(Markdown + CSV)")
    ev.add_argument("--from", dest="date_from", required=True, help="시작일 YYYY-MM-DD (KST)")
    ev.add_argument("--to", dest="date_to", required=True, help="종료일 YYYY-MM-DD (KST, 포함)")
    ev.add_argument("--out", required=True, help="출력 경로(확장자 없이) — .md 와 .csv 를 쓴다")
    ev.add_argument("--label", default="", help="데이터 출처 표기(예: '개발 DB', '운영 DB')")
    ev.add_argument("--demo-cam", action="append",
                    help="데모로 볼 cam_id 접두어(여러 번 가능, 기본 SIM)")
    ev.add_argument("--demo-lot", action="append",
                    help="데모로 볼 LOT 접두어(여러 번 가능, 기본 DEMO)")

    args = parser.parse_args(argv)
    if args.command == "status":
        return _cmd_status()
    if args.command == "retry-held":
        return _cmd_retry_held()
    if args.command == "ensure-indexes":
        return _cmd_ensure_indexes()
    if args.command == "prune":
        return _cmd_prune(args)
    if args.command == "evidence":
        return _cmd_evidence(args)
    if args.command == "watchdog":
        return _cmd_watchdog(args)
    parser.print_help()
    return 1


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
