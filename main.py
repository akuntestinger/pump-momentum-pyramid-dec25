"""Selective momentum pyramid (sizes halved per pre-registered rule after dev < -0.5 SOL). with a separate guardrail-probe sleeve.

One entry engine: flow+breadth momentum on coins that are already aged and
liquid (age >= 300 slots, real quote reserve 8-75 SOL, net inflow >= 0.75 SOL
over 40 slots from >= 4 distinct buyers with no dominant buyer, price up
4-60% and near the window high, creator has not sold >= 0.5 SOL). First buy
0.075 SOL (capped at 90% of the per-reply size cap); pyramid adds of 0.075 SOL
only into a profitable position whose price rose >= 3% since the last buy,
max 0.375 SOL cost per position, max 4 main positions, max 1.2 SOL main
exposure, one filled main entry per mint ever. Exits are asymmetric and fast:
stop-loss -18%, one 50% partial take-profit at +75%, trailing stop 22%
(15% in protect-profit mode) after +25%, flow/creator exit, time-stop.
A 0.015 SOL probe sleeve runs only when round-trip pacing falls behind the
8/14/22 targets at 3/6/12 hours, so the >= 20-coin guardrail never forces
the main engine to lower its standards. No new main entries after 23h;
everything is flattened by the bot itself at 23.5h. Deterministic: no wall
clock, no randomness, sorted tie-breaks (score desc, mint asc); time comes
only from event block_time / slots.
"""

import os
import sys
from collections import deque

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bot  # noqa: E402

SOL = makefun_bot.LAMPORTS_PER_SOL

# --- parameters (brainstorm-locked values) ---
MIN_AGE_SLOTS = 300
MIN_RQ = 8 * SOL
MAX_RQ = 75 * SOL
MIN_TRADES_300 = 10
CREATOR_SELL_MAX = SOL // 2          # 0.5 SOL cumulative creator sells
BIG_SELL = 3 * SOL                   # single sell >= 3 SOL in window blocks entry
WINDOW = 40                          # trigger window, slots
NET_INFLOW_MIN = 3 * SOL // 4        # 0.75 SOL
MIN_BUYERS = 4
MAX_BUYER_SHARE = 0.50
MAX_SELL_SHARE = 0.40                # sell SOL <= 40% of buy SOL
PRICE_UP_MIN = 1.04
PRICE_UP_MAX = 1.60
NEAR_HIGH = 0.92
MAX_ENTRIES_PER_BATCH = 2
MAX_MAIN_POSITIONS = 4
MAX_EXPOSURE = 12 * SOL // 10        # 1.2 SOL main cost exposure (halved, see below)
BUY_SIZE = 75 * SOL // 1000          # 0.075 SOL first buy / pyramid add (halved, see below)
MAX_STAKE = 375 * SOL // 1000        # 0.375 SOL cost per position (halved, see below)
MAX_BUYS_PER_POSITION = 4
ADD_MIN_GAP_SLOTS = 20
ADD_PRICE_RISE = 1.03
BUY_SLIPPAGE_BPS = 800
SELL_SLIPPAGE_BPS = 5000
RETRY_GAP_SLOTS = 10
MAX_ATTEMPTS_PER_MINT = 3
STOP_LOSS = 0.82                     # value <= cost * 0.82
PARTIAL_TP = 1.75                    # value >= cost * 1.75 -> sell 50% once
TRAIL_ARM = 1.25                     # trailing arms at +25%
TRAIL_DROP = 0.22
TRAIL_DROP_PROTECT = 0.15
FLOW_EXIT_NET = -3 * SOL // 2        # net outflow < -1.5 SOL over 30 slots
FLOW_EXIT_WINDOW = 30
TIME_STOP_SLOTS = 1800
TIME_STOP_MIN_GAIN = 1.15
ABS_STOP_SLOTS = 6000
ABS_STOP_RQ = 60 * SOL
PROBE_SIZE = 15 * SOL // 1000        # 0.015 SOL
PROBE_MIN_RQ = 15 * SOL
PROBE_MIN_AGE = 1000
PROBE_RECENT_SLOTS = 100
PACING = ((3 * 3600, 8), (6 * 3600, 14), (12 * 3600, 22))
STOP_ENTRY_SEC = 23 * 3600
FLATTEN_SEC = 23 * 3600 + 1800
STOP_ENTRY_SLOTS = 390_000           # slot fallback if block_time stalls
FLATTEN_SLOTS = 400_000
PROTECT_EQUITY = 103 * SOL // 10     # 10.3 SOL
DD_HALVE = 12 * SOL // 10            # 1.2 SOL drawdown from peak equity
DD_STOP = 2 * SOL
SELL_FEE_KEEP = 1.0 - 125 / 10_000   # liquidation value net of 125 bps sell fee
MIN_ORDER = SOL // 100               # 0.01 SOL


class MintInfo:
    __slots__ = ("created_slot", "first_seen_slot", "creator", "creator_sold",
                 "trades", "last_trade_slot")

    def __init__(self, slot):
        self.created_slot = None
        self.first_seen_slot = slot
        self.creator = None
        self.creator_sold = 0
        self.trades = deque()        # (slot, is_buy, sol, user, price_after)
        self.last_trade_slot = -1


class PosMeta:
    __slots__ = ("kind", "entry_slot", "buys", "last_buy_slot", "last_buy_price",
                 "cost", "peak_per_token", "partial_done", "partial_intent",
                 "exit_intent", "attempts", "last_attempt_slot")

    def __init__(self, kind, slot):
        self.kind = kind             # "main" or "probe"
        self.entry_slot = slot
        self.buys = 0
        self.last_buy_slot = -10**9
        self.last_buy_price = 0.0
        self.cost = 0                # own ledger: filled buy quote, scaled on partial sell
        self.peak_per_token = 0.0
        self.partial_done = False
        self.partial_intent = False
        self.exit_intent = False
        self.attempts = 0
        self.last_attempt_slot = -10**9


infos = {}                           # mint -> MintInfo
metas = {}                           # mint -> PosMeta (open or pending positions)
entered_filled = set()               # mints with a filled main buy (never re-enter)
attempts = {}                        # mint -> main entry attempts (rejected retries)
last_attempt = {}                    # mint -> slot of last main entry attempt
bought_big = set()                   # mints with filled buy >= 0.01 SOL
sold_filled = set()                  # mints with a filled sell
first_block_time = None
last_block_time = None
first_slot = None
peak_equity = 0


def price_of(curve):
    if curve is None or curve.virtual_token_reserves <= 0:
        return 0.0
    return curve.virtual_quote_reserves / curve.virtual_token_reserves


def liquidation_value(curve, tokens):
    """SOL proceeds of selling `tokens` into the curve now, net of sell fee."""
    if curve is None or tokens <= 0 or curve.virtual_token_reserves <= 0:
        return 0
    gross = curve.virtual_quote_reserves * tokens / (curve.virtual_token_reserves + tokens)
    if curve.real_quote_reserves > 0:
        gross = min(gross, float(curve.real_quote_reserves))
    return int(gross * SELL_FEE_KEEP)


def window_stats(info, slot, window):
    """(buy_sol, sell_sol, buyers dict, buy_trades, price_start, price_high, big_sell)."""
    buy_sol = sell_sol = 0
    buyers = {}
    buy_trades = 0
    price_start = None
    price_high = 0.0
    big_sell = False
    cutoff = slot - window
    for (s, is_buy, sol, user, price) in info.trades:
        if s <= cutoff:
            price_start = price       # last price at/before window start
            continue
        if price_start is None:
            price_start = price
        if price > price_high:
            price_high = price
        if is_buy:
            buy_sol += sol
            buy_trades += 1
            buyers[user] = buyers.get(user, 0) + sol
        else:
            sell_sol += sol
            if sol >= BIG_SELL:
                big_sell = True
    return buy_sol, sell_sol, buyers, buy_trades, price_start, price_high, big_sell


def pending_mints(state, side):
    out = set()
    for p in state.pending.values():
        if p.order["side"] == side:
            out.add(p.order["mint"])
    return out


def on_batch(state, batch):
    global first_block_time, last_block_time, first_slot, peak_equity
    slot = batch["slot"]
    if first_slot is None:
        first_slot = slot

    # --- ingest events ---
    traded = []
    traded_seen = set()
    for e in batch["events"]:
        mint = e["mint"]
        bt = e.get("block_time")
        if bt is not None:
            if first_block_time is None:
                first_block_time = bt
            if last_block_time is None or bt > last_block_time:
                last_block_time = bt
        info = infos.get(mint)
        if info is None:
            info = MintInfo(e["slot"])
            infos[mint] = info
        if e["event"] == "CreateEvent":
            info.created_slot = e["slot"]
            info.creator = e.get("creator") or e.get("user")
        elif e["event"] == "TradeEvent":
            if info.creator is None:
                info.creator = e.get("creator")
            sol = int(e["sol_amount"])
            is_buy = bool(e["is_buy"])
            vt = int(e["virtual_token_reserves"])
            price = int(e["virtual_quote_reserves"]) / vt if vt > 0 else 0.0
            info.trades.append((e["slot"], is_buy, sol, e["user"], price))
            while info.trades and info.trades[0][0] <= slot - 300:
                info.trades.popleft()
            info.last_trade_slot = e["slot"]
            if not is_buy and info.creator is not None and e["user"] == info.creator:
                info.creator_sold += sol
                meta = metas.get(mint)
                if meta is not None and meta.kind == "main" and sol >= CREATOR_SELL_MAX:
                    meta.exit_intent = True
            if mint not in traded_seen:
                traded_seen.add(mint)
                traded.append(mint)

    # --- ingest fills into own ledgers ---
    for f in batch["fills"]:
        mint = f["mint"]
        if f["status"] != "filled":
            continue
        if f["side"] == "buy":
            quote = int(f["quote_lamports"])
            if quote >= MIN_ORDER:
                bought_big.add(mint)
            meta = metas.get(mint)
            if meta is not None:
                meta.buys += 1
                meta.cost += quote
                meta.last_buy_slot = f["slot"]
                if meta.kind == "main":
                    entered_filled.add(mint)
        else:
            sold_filled.add(mint)
            meta = metas.get(mint)
            if meta is not None and meta.partial_intent and not meta.exit_intent:
                meta.partial_done = True
                meta.partial_intent = False
                meta.cost //= 2       # half the tokens sold; halve remaining cost basis

    elapsed = 0
    if first_block_time is not None and last_block_time is not None:
        elapsed = last_block_time - first_block_time
    elapsed_slots = slot - first_slot
    flatten = elapsed >= FLATTEN_SEC or elapsed_slots >= FLATTEN_SLOTS
    stop_entry = flatten or elapsed >= STOP_ENTRY_SEC or elapsed_slots >= STOP_ENTRY_SLOTS

    # --- equity / sizing mode ---
    equity = state.cash
    for mint in sorted(state.positions):
        equity += liquidation_value(state.curves.get(mint),
                                    state.positions[mint].token_amount)
    if equity > peak_equity:
        peak_equity = equity
    protect = equity > PROTECT_EQUITY
    dd = peak_equity - equity
    size_mult = 0.5 if (protect or dd > DD_HALVE) else 1.0
    dd_stop = dd > DD_STOP

    pend_buy = pending_mints(state, "buy")
    pend_sell = pending_mints(state, "sell")
    orders = []
    free = state.free_cash_lamports()
    tx = state.tx_fee_lamports()

    # --- exits (and probe sell) first ---
    for mint in sorted(state.positions):
        meta = metas.get(mint)
        if meta is None:
            meta = PosMeta("main", slot)
            meta.cost = state.positions[mint].cost_lamports
            metas[mint] = meta
        if mint in pend_sell:
            continue
        tokens = state.positions[mint].token_amount
        curve = state.curves.get(mint)
        value = liquidation_value(curve, tokens)
        per_token = value / tokens if tokens > 0 else 0.0
        if per_token > meta.peak_per_token:
            meta.peak_per_token = per_token
        cost = meta.cost if meta.cost > 0 else state.positions[mint].cost_lamports

        sell_all = flatten or meta.exit_intent or meta.kind == "probe"
        if not sell_all and cost > 0:
            if value <= cost * STOP_LOSS:
                sell_all = True
            elif (meta.peak_per_token * tokens >= cost * TRAIL_ARM
                  and per_token <= meta.peak_per_token
                  * (1.0 - (TRAIL_DROP_PROTECT if protect else TRAIL_DROP))):
                sell_all = True
            else:
                info = infos.get(mint)
                if info is not None:
                    b30, s30 = 0, 0
                    for (s, is_buy, sol, _u, _p) in info.trades:
                        if s > slot - FLOW_EXIT_WINDOW:
                            if is_buy:
                                b30 += sol
                            else:
                                s30 += sol
                    if b30 - s30 < FLOW_EXIT_NET:
                        sell_all = True
                age = slot - meta.entry_slot
                if not sell_all and age >= TIME_STOP_SLOTS and value < cost * TIME_STOP_MIN_GAIN:
                    sell_all = True
                if not sell_all and age >= ABS_STOP_SLOTS:
                    rq = curve.real_quote_reserves if curve else 0
                    keep = False
                    if rq >= ABS_STOP_RQ and info is not None:
                        buy_sol, sell_sol, *_ = window_stats(info, slot, WINDOW)
                        keep = buy_sol - sell_sol > 0
                    if not keep:
                        sell_all = True
        if sell_all:
            meta.exit_intent = True
            meta.partial_intent = False
            orders.append({"side": "sell", "mint": mint, "token_amount": tokens,
                           "max_slippage_bps": SELL_SLIPPAGE_BPS})
            pend_sell.add(mint)
        elif (cost > 0 and not meta.partial_done and value >= cost * PARTIAL_TP):
            meta.partial_intent = True
            orders.append({"side": "sell", "mint": mint, "token_amount": tokens // 2,
                           "max_slippage_bps": SELL_SLIPPAGE_BPS})
            pend_sell.add(mint)

    # --- clean up finished metas ---
    for mint in sorted(list(metas)):
        if mint not in state.positions and mint not in pend_buy and mint not in pend_sell:
            del metas[mint]

    # --- main exposure / counts ---
    main_open = 0
    exposure = 0
    for mint, meta in metas.items():
        if meta.kind == "main" and not meta.exit_intent:
            main_open += 1
            exposure += meta.cost
    for p in state.pending.values():
        if p.order["side"] == "buy":
            m = metas.get(p.order["mint"])
            if m is not None and m.kind == "main":
                exposure += int(p.order["quote_lamports"])
    committed = state.committed_position_count() + sum(
        1 for o in orders if o["side"] == "buy" and o["mint"] not in state.positions)

    # --- pyramid adds ---
    if not stop_entry and not dd_stop:
        for mint in sorted(state.positions):
            meta = metas.get(mint)
            if meta is None or meta.kind != "main" or meta.exit_intent:
                continue
            if mint in pend_buy or mint in pend_sell:
                continue
            if meta.buys >= MAX_BUYS_PER_POSITION or meta.cost >= MAX_STAKE:
                continue
            if slot - meta.last_buy_slot < ADD_MIN_GAP_SLOTS:
                continue
            curve = state.curves.get(mint)
            if curve is None or curve.complete:
                continue
            price = price_of(curve)
            if meta.last_buy_price <= 0 or price < meta.last_buy_price * ADD_PRICE_RISE:
                continue
            tokens = state.positions[mint].token_amount
            if liquidation_value(curve, tokens) < meta.cost:
                continue
            info = infos.get(mint)
            if info is None:
                continue
            buy_sol, sell_sol, *_ = window_stats(info, slot, WINDOW)
            if buy_sol - sell_sol <= 0:
                continue
            cap90 = state.max_buy_lamports(mint) * 9 // 10
            amount = min(int(BUY_SIZE * size_mult), cap90,
                         MAX_STAKE - meta.cost, MAX_EXPOSURE - exposure)
            if amount < MIN_ORDER or free < amount + tx:
                continue
            orders.append({"side": "buy", "mint": mint, "quote_lamports": amount,
                           "max_slippage_bps": BUY_SLIPPAGE_BPS})
            meta.last_buy_price = price
            exposure += amount
            free -= amount + tx
            pend_buy.add(mint)

    # --- new main entries ---
    candidates = []
    if not stop_entry and not dd_stop and main_open < MAX_MAIN_POSITIONS:
        for mint in traded:
            if mint in entered_filled or mint in metas or mint in state.positions:
                continue
            if attempts.get(mint, 0) >= MAX_ATTEMPTS_PER_MINT:
                continue
            if slot - last_attempt.get(mint, -10**9) < RETRY_GAP_SLOTS:
                continue
            curve = state.curves.get(mint)
            info = infos.get(mint)
            if curve is None or info is None or curve.complete:
                continue
            age_ref = info.created_slot if info.created_slot is not None else info.first_seen_slot
            if slot - age_ref < MIN_AGE_SLOTS:
                continue
            rq = curve.real_quote_reserves
            if rq < MIN_RQ or rq > MAX_RQ:
                continue
            if len(info.trades) < MIN_TRADES_300:
                continue
            if info.creator_sold >= CREATOR_SELL_MAX:
                continue
            buy_sol, sell_sol, buyers, buy_trades, price_start, price_high, big_sell = \
                window_stats(info, slot, WINDOW)
            if big_sell:
                continue
            if buy_sol - sell_sol < NET_INFLOW_MIN:
                continue
            if buy_trades < MIN_BUYERS or len(buyers) < MIN_BUYERS:
                continue
            if max(buyers.values()) > buy_sol * MAX_BUYER_SHARE:
                continue
            if sell_sol > buy_sol * MAX_SELL_SHARE:
                continue
            price = price_of(curve)
            if not price_start or price <= 0:
                continue
            ratio = price / price_start
            if ratio < PRICE_UP_MIN or ratio > PRICE_UP_MAX:
                continue
            if price_high > 0 and price < price_high * NEAR_HIGH:
                continue
            score = (buy_sol - sell_sol) / rq
            candidates.append((-score, mint, price))
        candidates.sort()
        entered = 0
        for _neg_score, mint, price in candidates:
            if entered >= MAX_ENTRIES_PER_BATCH or main_open >= MAX_MAIN_POSITIONS:
                break
            if committed >= state.hello["caps"]["max_open_positions"]:
                break
            cap90 = state.max_buy_lamports(mint) * 9 // 10
            amount = min(int(BUY_SIZE * size_mult), cap90, MAX_EXPOSURE - exposure)
            if amount < MIN_ORDER or free < amount + tx:
                continue
            meta = PosMeta("main", slot)
            meta.last_buy_price = price
            meta.attempts = attempts.get(mint, 0) + 1
            metas[mint] = meta
            attempts[mint] = meta.attempts
            last_attempt[mint] = slot
            orders.append({"side": "buy", "mint": mint, "quote_lamports": amount,
                           "max_slippage_bps": BUY_SLIPPAGE_BPS})
            entered += 1
            main_open += 1
            committed += 1
            exposure += amount
            free -= amount + tx
            pend_buy.add(mint)

    # --- guardrail probe sleeve ---
    if not stop_entry:
        target = 0
        for checkpoint, goal in PACING:
            if elapsed >= checkpoint:
                target = goal
        round_trips = len(bought_big & sold_filled)
        in_flight = len([m for m in bought_big if m not in sold_filled])
        probe_open = any(m.kind == "probe" for m in metas.values())
        # probe must not take the last slot from a triggering main candidate
        main_wants_slot = bool(candidates) and main_open >= MAX_MAIN_POSITIONS
        if (target and round_trips + in_flight < target and not probe_open
                and not main_wants_slot
                and committed < state.hello["caps"]["max_open_positions"]
                and free >= PROBE_SIZE + tx):
            best = None
            for mint in sorted(state.curves):
                if mint in bought_big or mint in metas or mint in state.positions:
                    continue
                curve = state.curves[mint]
                info = infos.get(mint)
                if curve.complete or info is None or info.created_slot is None:
                    continue
                if curve.real_quote_reserves < PROBE_MIN_RQ:
                    continue
                if slot - info.created_slot < PROBE_MIN_AGE:
                    continue
                if slot - info.last_trade_slot > PROBE_RECENT_SLOTS:
                    continue
                key = (-curve.real_quote_reserves, mint)
                if best is None or key < best[0]:
                    best = (key, mint)
            if best is not None:
                mint = best[1]
                cap90 = state.max_buy_lamports(mint) * 9 // 10
                if PROBE_SIZE <= cap90:
                    metas[mint] = PosMeta("probe", slot)
                    orders.append({"side": "buy", "mint": mint,
                                   "quote_lamports": PROBE_SIZE,
                                   "max_slippage_bps": BUY_SLIPPAGE_BPS})
                    free -= PROBE_SIZE + tx

    return orders[: state.hello["caps"]["max_orders_per_batch"]]


if __name__ == "__main__":
    makefun_bot.run(on_batch)
