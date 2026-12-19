import math
import time
import threading
from datetime import datetime, date, timedelta, timezone
from typing import Dict, List, Optional, Any, Tuple
import requests

# In-memory cache for Yahoo Finance historical daily closes:
# (ticker, fetch_start_iso) -> (timestamp, [(date_str, close_float), ...])
_HIST_CACHE: Dict[Tuple[str, str], Tuple[float, List[Tuple[str, float]]]] = {}
_HIST_CACHE_LOCK = threading.Lock()
_HIST_CACHE_TTL = 900.0  # 15 minutes


def _clean_nse_symbol(scrip: str) -> str:
    s = (scrip or "").strip().upper()
    if s.endswith("-EQ"):
        s = s[:-3]
    elif s.endswith("-BE"):
        s = s[:-3]
    return s.strip()


def fetch_daily_close_history(scrip: str, fetch_from: date, fetch_to: date) -> Tuple[str, List[Tuple[str, float]]]:
    """
    Fetches daily closing prices from Yahoo Finance Chart API v8 for an Indian stock.
    Tries `.NS` (NSE) first, then falls back to `.BO` (BSE).
    Returns (resolved_ticker, sorted_list_of_(YYYY-MM-DD, close_price)).
    """
    clean = _clean_nse_symbol(scrip)
    candidates = [f"{clean}.NS", f"{clean}.BO"] if not (clean.endswith(".NS") or clean.endswith(".BO")) else [clean]
    fetch_start_iso = fetch_from.isoformat()
    now_ts = time.time()

    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
        )
    }

    p1 = int(datetime(fetch_from.year, fetch_from.month, fetch_from.day, tzinfo=timezone.utc).timestamp())
    # Add 1 day buffer to period2 so today's latest candle is always included
    p2_dt = fetch_to + timedelta(days=2)
    p2 = int(datetime(p2_dt.year, p2_dt.month, p2_dt.day, tzinfo=timezone.utc).timestamp())

    last_err = None
    for ticker in candidates:
        cache_key = (ticker, fetch_start_iso)
        with _HIST_CACHE_LOCK:
            cached = _HIST_CACHE.get(cache_key)
            if cached and (now_ts - cached[0]) < _HIST_CACHE_TTL and len(cached[1]) > 0:
                return ticker, cached[1]

        url = (
            f"https://query1.finance.yahoo.com/v8/finance/chart/{ticker}"
            f"?period1={p1}&period2={p2}&interval=1d&events=history"
        )
        try:
            resp = requests.get(url, headers=headers, timeout=12)
            if resp.status_code != 200:
                last_err = f"HTTP {resp.status_code} for {ticker}"
                continue
            payload = resp.json()
            results = payload.get("chart", {}).get("result")
            if not results:
                last_err = f"No chart result for {ticker}"
                continue
            res0 = results[0]
            timestamps = res0.get("timestamp") or []
            quotes = (res0.get("indicators", {}).get("quote") or [{}])[0]
            closes = quotes.get("close") or []

            # Deduplicate by YYYY-MM-DD (keep latest close for that trading day)
            by_date: Dict[str, float] = {}
            for ts, close in zip(timestamps, closes):
                if close is None:
                    continue
                try:
                    c_val = float(close)
                    if math.isnan(c_val) or c_val <= 0:
                        continue
                except (TypeError, ValueError):
                    continue
                # Convert UTC epoch to IST (+05:30) so NSE trading dates align cleanly
                dt_ist = datetime.fromtimestamp(ts, tz=timezone(timedelta(hours=5, minutes=30)))
                d_str = dt_ist.strftime("%Y-%m-%d")
                by_date[d_str] = round(c_val, 4)

            if len(by_date) >= 5:
                series = sorted(by_date.items(), key=lambda x: x[0])
                with _HIST_CACHE_LOCK:
                    _HIST_CACHE[cache_key] = (now_ts, series)
                return ticker, series
        except Exception as e:
            last_err = str(e)
            continue

    raise ValueError(f"Could not fetch historical daily prices for {scrip} ({last_err or 'no data'})")


def _compute_xirr(cash_flows: List[Tuple[date, float]]) -> Optional[float]:
    """
    Robust XIRR solver using damped Newton/Secant with bisection fallback.
    Input: list of (date, cash_flow_amount) where buys are negative and sells/terminal value are positive.
    Returns annualized return percentage (e.g., 14.52 for 14.52%), or None if undefined.
    """
    if len(cash_flows) < 2:
        return None

    cf = sorted(cash_flows, key=lambda x: x[0])
    has_pos = any(amt > 0 for _, amt in cf)
    has_neg = any(amt < 0 for _, amt in cf)
    if not (has_pos and has_neg):
        return None

    t0 = cf[0][0]
    span_days = (cf[-1][0] - t0).days
    if span_days <= 0:
        return None

    def npv(rate: float) -> float:
        if rate <= -0.9999:
            return float("inf")
        total = 0.0
        for dt, amt in cf:
            yrs = (dt - t0).days / 365.0
            try:
                total += amt / ((1.0 + rate) ** yrs)
            except (OverflowError, ZeroDivisionError, ValueError):
                return float("inf") if amt > 0 else float("-inf")
        return total

    # 1. Try Secant method from sensible guesses
    for r0, r1 in [(0.10, 0.15), (0.0, 0.05), (-0.10, -0.05), (0.30, 0.40)]:
        try:
            f0 = npv(r0)
            f1 = npv(r1)
            for _ in range(80):
                if abs(f1) < 1e-6:
                    if -0.99 < r1 < 10.0:
                        return round(r1 * 100.0, 2)
                    break
                if abs(f1 - f0) < 1e-12:
                    break
                r_next = r1 - f1 * (r1 - r0) / (f1 - f0)
                if r_next <= -0.99 or r_next > 15.0 or math.isnan(r_next):
                    break
                if abs(r_next - r1) < 1e-6:
                    return round(r_next * 100.0, 2)
                r0, r1 = r1, r_next
                f0, f1 = f1, npv(r1)
        except Exception:
            continue

    # 2. Fallback: bracketed bisection across [-0.95, 5.0]
    grid = [-0.95, -0.80, -0.50, -0.25, -0.10, 0.0, 0.05, 0.15, 0.30, 0.60, 1.0, 2.0, 5.0]
    for i in range(len(grid) - 1):
        lo, hi = grid[i], grid[i + 1]
        flo, fhi = npv(lo), npv(hi)
        if math.isfinite(flo) and math.isfinite(fhi) and flo * fhi <= 0:
            for _ in range(80):
                mid = (lo + hi) / 2.0
                fmid = npv(mid)
                if abs(fmid) < 1e-6 or (hi - lo) < 1e-7:
                    return round(mid * 100.0, 2)
                if flo * fmid <= 0:
                    hi, fhi = mid, fmid
                else:
                    lo, flo = mid, fmid
            return round(((lo + hi) / 2.0) * 100.0, 2)

    return None


def run_lifo_grid_backtest(
    scrip: str,
    start_date: str = "2025-01-01",
    end_date: Optional[str] = None,
    tranche_amount: float = 25000.0,
    dip_pct: float = 5.0,
    target_pct: float = 5.0,
    max_tranches: int = 5,
    dma_period: int = 50,
) -> Dict[str, Any]:
    """
    Runs the LIFO Grid / Dip-Buying Backtest on daily closing prices for `scrip`.

    Rules:
      1. Compute rolling `dma_period`-day Simple Moving Average (default 50-DMA) using history prior to `start_date`.
      2. When stack is empty: BUY Tranche #1 (`tranche_amount`) on first day where Close < DMA.
      3. When stack is non-empty (top tranche buy price = `ref_price`):
         - LIFO Profit Booking: If Close >= ref_price * (1 + target_pct/100), SELL only the top tranche,
           book profit, and pop it from stack. Reference price reverts to previous remaining tranche (or DMA if empty).
         - Else Averaging Down: If len(stack) < max_tranches and Close <= ref_price * (1 - dip_pct/100),
           BUY next tranche (`tranche_amount`) and push onto stack.
      4. Fractional shares are allowed throughout.
    """
    # Validate / clamp inputs safely
    tranche_amount = max(1000.0, float(tranche_amount))
    dip_pct = max(0.5, min(50.0, float(dip_pct)))
    target_pct = max(0.5, min(100.0, float(target_pct)))
    max_tranches = max(1, min(25, int(max_tranches)))
    dma_period = max(5, min(250, int(dma_period)))

    start_dt = date.fromisoformat(start_date[:10])
    end_dt = date.fromisoformat(end_date[:10]) if end_date else date.today()
    if end_dt < start_dt:
        raise ValueError("End date must be on or after start date.")

    # Fetch extra history prior to start_date so dma_period SMA is ready on day 1
    lookback_calendar_days = max(140, int(dma_period * 2.2) + 45)
    fetch_from = start_dt - timedelta(days=lookback_calendar_days)

    resolved_ticker, full_series = fetch_daily_close_history(scrip, fetch_from, end_dt)

    # Filter series up to end_dt and compute rolling SMA
    filtered_all = [(d_str, c) for d_str, c in full_series if d_str <= end_dt.isoformat()]
    if not filtered_all:
        raise ValueError(f"No historical price data available for {scrip} up to {end_dt.isoformat()}.")

    closes_all = [c for _, c in filtered_all]
    dma_all: List[Optional[float]] = []
    running_sum = 0.0
    for idx, c in enumerate(closes_all):
        running_sum += c
        if idx >= dma_period:
            running_sum -= closes_all[idx - dma_period]
        if idx >= dma_period - 1:
            dma_all.append(round(running_sum / dma_period, 4))
        else:
            dma_all.append(None)

    # Slice to simulation window [start_date, end_date]
    start_iso = start_dt.isoformat()
    sim_days: List[Tuple[str, date, float, Optional[float]]] = []
    for (d_str, c), sma in zip(filtered_all, dma_all):
        if d_str >= start_iso:
            sim_days.append((d_str, date.fromisoformat(d_str), c, sma))

    if not sim_days:
        raise ValueError(f"No trading days found for {scrip} starting from {start_iso}.")

    # ── Simulation State ──────────────────────────────────────────────────────
    stack: List[Dict[str, Any]] = []
    trades: List[Dict[str, Any]] = []
    cash_flows: List[Tuple[date, float]] = []

    realized_profit = 0.0
    total_buy_orders = 0
    total_sell_orders = 0
    max_open_tranches = 0
    max_capital_deployed = 0.0
    active_trading_days = 0
    closed_holding_days: List[int] = []
    trade_seq = 0

    first_date_str, first_dt_obj, first_close, _ = sim_days[0]
    last_date_str, last_dt_obj, last_close, _ = sim_days[-1]

    # Track daily snapshots first; we'll finalize equity drawdown once max_capital_deployed is known
    daily_snapshots: List[Dict[str, Any]] = []

    for d_str, dt_obj, close, dma in sim_days:
        day_buy_price = None
        day_sell_price = None
        day_buy_tranche = None
        day_sell_tranche = None
        day_sell_pnl = None

        if len(stack) == 0:
            # Rule 2: Initial entry / re-entry when Close < 50-DMA
            if dma is not None and close < dma:
                qty = tranche_amount / close
                tranche_num = 1
                tranche = {
                    "tranche_num": tranche_num,
                    "buy_date": d_str,
                    "buy_date_obj": dt_obj,
                    "buy_price": close,
                    "qty": qty,
                    "cost": tranche_amount,
                }
                stack.append(tranche)
                total_buy_orders += 1
                trade_seq += 1
                cash_flows.append((dt_obj, -tranche_amount))
                day_buy_price = round(close, 2)
                day_buy_tranche = tranche_num

                trades.append({
                    "id": trade_seq,
                    "date": d_str,
                    "action": "BUY",
                    "price": round(close, 2),
                    "qty": round(qty, 4),
                    "value": round(tranche_amount, 2),
                    "tranche_num": tranche_num,
                    "days_held": None,
                    "realized_pnl": None,
                    "return_pct": None,
                    "open_tranches_after": len(stack),
                    "reason": f"Close ({close:.2f}) < {dma_period}-DMA ({dma:.2f})",
                })
        else:
            top = stack[-1]
            ref_price = top["buy_price"]
            target_price = ref_price * (1.0 + target_pct / 100.0)
            dip_price = ref_price * (1.0 - dip_pct / 100.0)

            # Rule 4: Profit Booking (LIFO Exit)
            if close >= target_price:
                popped = stack.pop()
                proceeds = popped["qty"] * close
                pnl = proceeds - popped["cost"]
                ret_pct = (pnl / popped["cost"]) * 100.0 if popped["cost"] > 0 else 0.0
                days_held = max((dt_obj - popped["buy_date_obj"]).days, 0)

                realized_profit += pnl
                total_sell_orders += 1
                closed_holding_days.append(days_held)
                trade_seq += 1
                cash_flows.append((dt_obj, proceeds))

                day_sell_price = round(close, 2)
                day_sell_tranche = popped["tranche_num"]
                day_sell_pnl = round(pnl, 2)

                trades.append({
                    "id": trade_seq,
                    "date": d_str,
                    "action": "SELL",
                    "price": round(close, 2),
                    "qty": round(popped["qty"], 4),
                    "value": round(proceeds, 2),
                    "tranche_num": popped["tranche_num"],
                    "buy_date": popped["buy_date"],
                    "buy_price": round(popped["buy_price"], 2),
                    "days_held": days_held,
                    "realized_pnl": round(pnl, 2),
                    "return_pct": round(ret_pct, 2),
                    "open_tranches_after": len(stack),
                    "reason": f"Target +{target_pct:g}% hit vs T#{popped['tranche_num']} ({ref_price:.2f})",
                })

            # Rule 3: Averaging Down (Max concurrent tranches cap)
            elif len(stack) < max_tranches and close <= dip_price:
                qty = tranche_amount / close
                tranche_num = len(stack) + 1
                tranche = {
                    "tranche_num": tranche_num,
                    "buy_date": d_str,
                    "buy_date_obj": dt_obj,
                    "buy_price": close,
                    "qty": qty,
                    "cost": tranche_amount,
                }
                stack.append(tranche)
                total_buy_orders += 1
                trade_seq += 1
                cash_flows.append((dt_obj, -tranche_amount))
                day_buy_price = round(close, 2)
                day_buy_tranche = tranche_num

                trades.append({
                    "id": trade_seq,
                    "date": d_str,
                    "action": "BUY",
                    "price": round(close, 2),
                    "qty": round(qty, 4),
                    "value": round(tranche_amount, 2),
                    "tranche_num": tranche_num,
                    "days_held": None,
                    "realized_pnl": None,
                    "return_pct": None,
                    "open_tranches_after": len(stack),
                    "reason": f"Dip -{dip_pct:g}% hit vs T#{top['tranche_num']} ({ref_price:.2f})",
                })

        # End-of-day mark-to-market snapshot
        open_cost_today = sum(t["cost"] for t in stack)
        open_val_today = sum(t["qty"] * close for t in stack)
        unreal_today = open_val_today - open_cost_today
        if len(stack) > 0:
            active_trading_days += 1
        if len(stack) > max_open_tranches:
            max_open_tranches = len(stack)
        if open_cost_today > max_capital_deployed:
            max_capital_deployed = open_cost_today

        daily_snapshots.append({
            "date": d_str,
            "close": round(close, 2),
            "dma50": round(dma, 2) if dma is not None else None,
            "open_tranches": len(stack),
            "capital_deployed": round(open_cost_today, 2),
            "realized_pnl": round(realized_profit, 2),
            "unrealized_pnl": round(unreal_today, 2),
            "strategy_pnl": round(realized_profit + unreal_today, 2),
            "buy_price": day_buy_price,
            "sell_price": day_sell_price,
            "buy_tranche": day_buy_tranche,
            "sell_tranche": day_sell_tranche,
            "sell_pnl": day_sell_pnl,
        })

    # ── Final Valuation, XIRR, Max Drawdown, Buy & Hold Benchmark ────────────
    open_cost = sum(t["cost"] for t in stack)
    open_market_value = sum(t["qty"] * last_close for t in stack)
    unrealized_pnl = open_market_value - open_cost
    total_net_pnl = realized_profit + unrealized_pnl

    # Terminal valuation cash flow for XIRR if tranches are still held today
    xirr_flows = list(cash_flows)
    if open_market_value > 0:
        xirr_flows.append((last_dt_obj, open_market_value))
    xirr_pct = _compute_xirr(xirr_flows)

    # Active calendar days (union of holding intervals of closed + open tranches)
    intervals: List[Tuple[date, date]] = []
    for tr in trades:
        if tr["action"] == "SELL" and tr.get("buy_date"):
            intervals.append((date.fromisoformat(tr["buy_date"]), date.fromisoformat(tr["date"])))
    for t in stack:
        intervals.append((t["buy_date_obj"], last_dt_obj))
    active_calendar_days = 0
    if intervals:
        intervals.sort(key=lambda x: x[0])
        merged_start, merged_end = intervals[0]
        for s_d, e_d in intervals[1:]:
            if s_d <= merged_end:
                if e_d > merged_end:
                    merged_end = e_d
            else:
                active_calendar_days += max((merged_end - merged_start).days, 1)
                merged_start, merged_end = s_d, e_d
        active_calendar_days += max((merged_end - merged_start).days, 1)

    total_calendar_days = max((last_dt_obj - first_dt_obj).days, 1)

    # Strategy Max Drawdown (%) on committed max_capital_deployed pool
    base_cap = max_capital_deployed if max_capital_deployed > 0 else tranche_amount
    strat_peak_eq = base_cap
    max_dd_pct = 0.0
    max_dd_amount = 0.0
    max_dd_date = None

    # Buy & Hold benchmark (same max capital invested on first trading day of window)
    bh_shares = base_cap / first_close if first_close > 0 else 0.0
    bh_peak_val = base_cap
    bh_max_dd_pct = 0.0

    for snap in daily_snapshots:
        eq = base_cap + snap["strategy_pnl"]
        if eq > strat_peak_eq:
            strat_peak_eq = eq
        dd_amt = eq - strat_peak_eq
        dd_pct = (dd_amt / strat_peak_eq) * 100.0 if strat_peak_eq > 0 else 0.0
        if dd_pct < max_dd_pct:
            max_dd_pct = dd_pct
            max_dd_amount = dd_amt
            max_dd_date = snap["date"]

        bh_val = bh_shares * snap["close"]
        bh_pnl_today = bh_val - base_cap
        if bh_val > bh_peak_val:
            bh_peak_val = bh_val
        bh_dd = ((bh_val - bh_peak_val) / bh_peak_val) * 100.0 if bh_peak_val > 0 else 0.0
        if bh_dd < bh_max_dd_pct:
            bh_max_dd_pct = bh_dd

        snap["bh_pnl"] = round(bh_pnl_today, 2)
        snap["drawdown_pct"] = round(dd_pct, 2)

    bh_final_value = bh_shares * last_close
    bh_pnl = bh_final_value - base_cap
    bh_return_pct = ((last_close - first_close) / first_close) * 100.0 if first_close > 0 else 0.0
    years_elapsed = total_calendar_days / 365.0
    if years_elapsed > 0 and first_close > 0 and last_close > 0:
        bh_cagr_pct = (((last_close / first_close) ** (1.0 / years_elapsed)) - 1.0) * 100.0
    else:
        bh_cagr_pct = 0.0

    return_on_max_cap = (total_net_pnl / max_capital_deployed) * 100.0 if max_capital_deployed > 0 else 0.0
    realized_return_on_max_cap = (realized_profit / max_capital_deployed) * 100.0 if max_capital_deployed > 0 else 0.0
    avg_holding_days = (
        round(sum(closed_holding_days) / len(closed_holding_days), 1)
        if closed_holding_days
        else None
    )

    # Format remaining open tranches for inspection
    open_tranches_out = []
    for t in stack:
        mv = t["qty"] * last_close
        upnl = mv - t["cost"]
        upct = (upnl / t["cost"]) * 100.0 if t["cost"] > 0 else 0.0
        open_tranches_out.append({
            "tranche_num": t["tranche_num"],
            "buy_date": t["buy_date"],
            "buy_price": round(t["buy_price"], 2),
            "qty": round(t["qty"], 4),
            "cost": round(t["cost"], 2),
            "current_value": round(mv, 2),
            "unrealized_pnl": round(upnl, 2),
            "unrealized_pct": round(upct, 2),
            "days_held": max((last_dt_obj - t["buy_date_obj"]).days, 0),
            "next_target_price": round(t["buy_price"] * (1.0 + target_pct / 100.0), 2),
            "next_dip_price": round(t["buy_price"] * (1.0 - dip_pct / 100.0), 2),
        })

    return {
        "scrip": scrip,
        "display_name": _clean_nse_symbol(scrip),
        "yahoo_ticker": resolved_ticker,
        "params": {
            "start_date": start_iso,
            "end_date": last_date_str,
            "tranche_amount": round(tranche_amount, 2),
            "dip_pct": dip_pct,
            "target_pct": target_pct,
            "max_tranches": max_tranches,
            "dma_period": dma_period,
        },
        "summary": {
            "first_trading_date": first_date_str,
            "last_trading_date": last_date_str,
            "first_close": round(first_close, 2),
            "last_close": round(last_close, 2),
            "total_trading_days": len(sim_days),
            "total_calendar_days": total_calendar_days,
            "total_buy_orders": total_buy_orders,
            "total_sell_orders": total_sell_orders,
            "open_tranches_count": len(stack),
            "max_open_tranches": max_open_tranches,
            "realized_profit": round(realized_profit, 2),
            "open_cost": round(open_cost, 2),
            "open_market_value": round(open_market_value, 2),
            "unrealized_pnl": round(unrealized_pnl, 2),
            "total_net_pnl": round(total_net_pnl, 2),
            "max_capital_deployed": round(max_capital_deployed, 2),
            "return_on_max_capital_pct": round(return_on_max_cap, 2),
            "realized_return_on_max_capital_pct": round(realized_return_on_max_cap, 2),
            "avg_holding_days": avg_holding_days,
            "active_trading_days": active_trading_days,
            "active_calendar_days": active_calendar_days,
            "capital_utilization_pct": round((active_trading_days / len(sim_days)) * 100.0, 1) if sim_days else 0.0,
            "xirr_pct": xirr_pct,
            "max_drawdown_pct": round(max_dd_pct, 2),
            "max_drawdown_amount": round(max_dd_amount, 2),
            "max_drawdown_date": max_dd_date,
        },
        "benchmark": {
            "capital": round(base_cap, 2),
            "buy_date": first_date_str,
            "buy_price": round(first_close, 2),
            "last_price": round(last_close, 2),
            "shares": round(bh_shares, 4),
            "final_value": round(bh_final_value, 2),
            "pnl": round(bh_pnl, 2),
            "return_pct": round(bh_return_pct, 2),
            "cagr_pct": round(bh_cagr_pct, 2),
            "max_drawdown_pct": round(bh_max_dd_pct, 2),
            "alpha_pnl": round(total_net_pnl - bh_pnl, 2),
            "alpha_return_pct": round(return_on_max_cap - bh_return_pct, 2),
            "strategy_beats_bh": total_net_pnl >= bh_pnl,
        },
        "open_tranches": open_tranches_out,
        "price_series": daily_snapshots,
        "trades": trades,
    }
