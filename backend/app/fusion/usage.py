"""Persistent per-operation admission control. No prompts, credentials or outputs are stored."""
import asyncio
import os
import time
from contextlib import asynccontextmanager, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from uuid import uuid4

from sqlalchemy import Column, DateTime, Integer, Numeric, String, Table, func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from .repository import metadata, RepositoryError


budgets = Table("fusion_llm_budgets", metadata,
    Column("owner", String(128), primary_key=True), Column("trace_id", String(128), primary_key=True),
    Column("token_limit", Integer, nullable=False), Column("charged", Integer, nullable=False),
    Column("reserved", Integer, nullable=False))
calls = Table("fusion_llm_calls", metadata,
    Column("id", String(32), primary_key=True), Column("owner", String(128), index=True, nullable=False),
    Column("trace_id", String(128), index=True, nullable=False), Column("task_id", String(128), index=True),
    Column("role", String(48)), Column("model", String(64)), Column("effort", String(12)),
    Column("started", DateTime(timezone=True)), Column("duration_ms", Integer),
    Column("reserved", Integer), Column("status", String(24)), Column("source", String(24)),
    Column("input_tokens", Integer), Column("output_tokens", Integer), Column("cached_tokens", Integer),
    Column("total_tokens", Integer), Column("cost_cny", Numeric(18, 8)))


class BudgetExceeded(RepositoryError):
    status_code = 429

    def __init__(self):
        super().__init__("本次调用超出剩余 Token 预算，已拦截。请人工核对已生成的内容。", code="token_budget")


def limit():
    n = int(os.getenv("FUSION_TOKEN_BUDGET", "120000"))
    if not 1 <= n <= 100_000_000:
        raise ValueError("FUSION_TOKEN_BUDGET 必须介于 1 和 100000000")
    return n


@dataclass(frozen=True)
class Scope:
    repo: object
    owner: str
    trace: str
    task: str
    cap: int | None = None


current = ContextVar("usage_scope", default=None)
request_repo = ContextVar("usage_repo", default=None)


@contextmanager
def scope(repo, owner, trace, task=None, *, cap=None):
    token = current.set(Scope(repo, str(owner), trace, task or trace, cap))
    try:
        yield
    finally:
        current.reset(token)


class RequestRepository:
    """Make the request's repository available to the original creative workflow."""
    def __init__(self, app):
        self.app = app

    async def __call__(self, request, receive, send):
        if request["type"] != "http":
            return await self.app(request, receive, send)
        token = request_repo.set(request["app"].state.fusion.repo)
        try:
            await self.app(request, receive, send)
        finally:
            request_repo.reset(token)


def _thread_root(repo, owner, thread):
    with repo.engine.connect() as conn:
        return conn.scalar(select(calls.c.trace_id).where(
            calls.c.owner == owner, calls.c.task_id == thread).limit(1)) or thread


@asynccontextmanager
async def creative_scope(owner, thread):
    parent = current.get()
    repo = parent.repo if parent else request_repo.get()
    if repo is None:
        yield
        return
    trace = parent.trace if parent else await asyncio.to_thread(_thread_root, repo, str(owner), thread)
    with scope(repo, owner, trace, thread):
        yield


def _key(owner, trace):
    return (budgets.c.owner == owner) & (budgets.c.trace_id == trace)


def _insert_budget(db, owner, trace, cap):
    insert = sqlite_insert if db.dialect.name == "sqlite" else pg_insert
    ceiling = limit()
    db.execute(insert(budgets).values(owner=owner, trace_id=trace, token_limit=min(cap or ceiling, ceiling),
                                      charged=0, reserved=0).on_conflict_do_nothing())


def ensure_budget(repo, owner, trace, cap):
    with repo._transaction() as db:
        _insert_budget(db, owner, trace, cap)


def reserve(ctx, role, model, effort, amount):
    """Insert/lock one budget row before checking all outstanding parallel reservations."""
    key = _key(ctx.owner, ctx.trace)
    with ctx.repo._transaction() as db:
        _insert_budget(db, ctx.owner, ctx.trace, ctx.cap)
        row = db.execute(select(budgets).where(key).with_for_update()).mappings().one()
        ok = amount <= min(row["token_limit"], limit()) - row["charged"] - row["reserved"]
        identity = uuid4().hex
        if ok:
            db.execute(update(budgets).where(key).values(reserved=budgets.c.reserved + amount))
        db.execute(calls.insert().values(id=identity, owner=ctx.owner, trace_id=ctx.trace, task_id=ctx.task,
            role=role, model=model, effort=effort, started=datetime.now(timezone.utc), reserved=amount,
            status="pending" if ok else "blocked", source="pending" if ok else "none"))
    if not ok:
        raise BudgetExceeded()
    return identity


def normalized(raw):
    """Normalize OpenAI and LangChain metadata. Missing usage is never counted as free."""
    raw = raw or {}
    inp = int(raw.get("prompt_tokens", raw.get("input_tokens", 0)) or 0)
    out = int(raw.get("completion_tokens", raw.get("output_tokens", 0)) or 0)
    total = int(raw.get("total_tokens") or (inp + out))
    detail = raw.get("prompt_tokens_details") or raw.get("input_token_details") or {}
    hit = int(raw.get("prompt_cache_hit_tokens", detail.get("cached_tokens", detail.get("cache_read", 0))) or 0)
    if total <= 0 or total != inp + out or min(inp, out, hit) < 0 or hit > inp:
        return {}
    # Flash peak list prices per million tokens. Store the estimate at call time.
    rates = [Decimal(os.getenv("FUSION_PRICE_" + k, default))
             for k, default in (("HIT", "0.04"), ("MISS", "2"), ("OUTPUT", "8"))]
    if any(not n.is_finite() or n < 0 for n in rates):
        raise ValueError("模型单价无效")
    cost = (hit*rates[0] + (inp-hit)*rates[1] + out*rates[2]) / 1_000_000
    return dict(input_tokens=inp, output_tokens=out, total_tokens=total, cached_tokens=hit, cost_cny=cost)


def settle(ctx, identity, raw, status, duration):
    values = normalized(raw)
    with ctx.repo._transaction() as db:
        row = db.execute(select(calls).where(calls.c.id == identity, calls.c.owner == ctx.owner,
                         calls.c.trace_id == ctx.trace).with_for_update()).mappings().one()
        if row["status"] != "pending":
            return
        # Timeouts and interrupted streams may already have incurred charges.
        charged = values.get("total_tokens", row["reserved"])
        db.execute(update(budgets).where(_key(ctx.owner, ctx.trace)).values(
            charged=budgets.c.charged + charged, reserved=budgets.c.reserved - row["reserved"]))
        db.execute(update(calls).where(calls.c.id == identity).values(
            **values, status=status, duration_ms=duration, source="api" if values else "unknown"))


@asynccontextmanager
async def meter(role, model, effort, messages, max_output):
    ctx = current.get()
    raw = {}
    if ctx is None:
        if request_repo.get() is not None:
            raise RuntimeError("缺失模型计量上下文")
        yield raw  # standalone library callers and offline tests
        return
    # Conservative UTF-8 byte estimate + chat wrapper overhead. No prompt is persisted.
    estimate = 128 + sum(32 + len(str(m.get("content") if isinstance(m, dict) else m.content).encode())
                         for m in messages) + max_output
    ticket = asyncio.create_task(asyncio.to_thread(reserve, ctx, role, model, effort, estimate))
    try:
        identity = await asyncio.shield(ticket)
    except asyncio.CancelledError:
        identity = await ticket
        await asyncio.to_thread(settle, ctx, identity, {}, "cancelled", 0)
        raise
    start = time.monotonic()
    status = "failed"
    try:
        yield raw
        status = "ok"
    finally:
        elapsed = int((time.monotonic() - start) * 1000)
        await asyncio.shield(asyncio.to_thread(settle, ctx, identity, raw, status, elapsed))


def _report(trace, budget, rows):
    cap = min(limit(), budget["token_limit"]) if budget else limit()
    charged, pending = (budget["charged"], budget["reserved"]) if budget else (0, 0)
    for row in rows:
        row.pop("owner")
        if row["cost_cny"] is not None:
            row["cost_cny"] = float(row["cost_cny"])
    totals = {k: sum(r[k] or 0 for r in rows) for k in
              ("input_tokens", "output_tokens", "cached_tokens", "total_tokens")}
    return dict(trace_id=trace, token_limit=cap, charged=charged, reserved=pending,
        remaining=max(0, cap-charged-pending), blocked=sum(r["status"]=="blocked" for r in rows),
        unknown=sum(r["source"]=="unknown" for r in rows),
        estimated_cny=round(sum(r["cost_cny"] or 0 for r in rows), 8), **totals, calls=rows)


def recent(repo, owner):
    with repo.engine.connect() as db:
        ids = db.scalars(select(calls.c.trace_id).where(calls.c.owner == owner).group_by(
            calls.c.trace_id).order_by(func.max(calls.c.started).desc()).limit(30)).all()
        return _reports(db, owner, ids)


def summary(repo, owner, trace):
    with repo.engine.connect() as db:
        return _reports(db, owner, [trace])[0]


def _reports(db, owner, ids):
    if not ids:
        return []
    # One consistent snapshot of all budget balances and their calls.
    query = (select(budgets.c.token_limit, budgets.c.reserved.label("held"), budgets.c.charged, calls)
             .select_from(budgets.outerjoin(calls, _key(calls.c.owner, calls.c.trace_id)))
             .where(budgets.c.owner == owner, budgets.c.trace_id.in_(ids))
             .add_columns(budgets.c.trace_id.label("root")).order_by(calls.c.started))
    balances = {}
    groups = {trace: [] for trace in ids}
    for row in db.execute(query).mappings():
        trace = row["root"]
        balances[trace] = dict(token_limit=row["token_limit"], reserved=row["held"], charged=row["charged"])
        if row["id"]:
            groups[trace].append({field.name: row[field] for field in calls.c})
    return [_report(trace, balances.get(trace), groups[trace]) for trace in ids]
