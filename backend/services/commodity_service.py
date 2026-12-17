import os
import json
import time
import requests
from datetime import datetime, date
from typing import Dict, List, Any, Optional
from sqlalchemy.orm import Session

from models.credentials import BrokerCredentials
from api.auth import decrypt_value
from automation.browser import generate_dhan_access_token

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB_DIR = os.path.join(BASE_DIR, "database")
os.makedirs(DB_DIR, exist_ok=True)
HIST_CACHE_FILE = os.path.join(DB_DIR, "dhan_commodity_hist_cache.json")
POS_CACHE_FILE = os.path.join(DB_DIR, "dhan_commodity_pos_cache.json")


def _parse_dt(val: Any) -> Optional[datetime]:
    if not val or val == "NA":
        return None
    s = str(val).strip()
    for fmt in [
        "%Y-%m-%dT%H:%M:%S",
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d",
        "%d-%m-%Y %H:%M:%S",
        "%d-%m-%Y",
    ]:
        try:
            return datetime.strptime(s[:19], fmt)
        except ValueError:
            continue
    return None


def _detect_commodity(symbol: str) -> Optional[str]:
    u = (symbol or "").upper()
    if "GOLD" in u:
        return "GOLD"
    if "SILVER" in u:
        return "SILVER"
    return None


def _detect_sub_type(symbol: str) -> str:
    u = (symbol or "").upper()
    if "GOLDGUINEA" in u:
        return "GOLDGUINEA"
    if "GOLDPETAL" in u:
        return "GOLDPETAL"
    if "GOLDM" in u:
        return "GOLDM"
    if "GOLD" in u:
        return "GOLD"
    if "SILVERMIC" in u:
        return "SILVERMIC"
    if "SILVERM" in u:
        return "SILVERM"
    if "SILVER" in u:
        return "SILVER"
    return "OTHER"


def _is_gold_silver_future(item: Dict[str, Any]) -> bool:
    sym = str(item.get("customSymbol") or item.get("tradingSymbol") or "").upper()
    inst = str(item.get("instrument") or "").upper()
    opt = str(item.get("drvOptionType") or "NA").upper()
    seg = str(item.get("exchangeSegment") or "").upper()

    commodity = _detect_commodity(sym)
    if not commodity:
        return False

    # Exclude options (CALL / PUT / CE / PE)
    if any(tok in sym for tok in [" CALL", " PUT", "-CE", "-PE"]):
        return False
    if opt not in ["NA", "NONE", "", "NULL"]:
        return False

    # Must be a Future contract
    if inst == "FUTCOM" or "FUT" in sym or (seg == "MCX_COMM" and "FUT" in sym):
        return True
    return False


def _format_pretty_contract(raw_sym: str, expiry_str: str) -> str:
    """Normalizes symbols like 'SILVERMIC-30Apr2027-FUT' or 'SILVERMIC APR FUT' into a clean uniform label."""
    sub = _detect_sub_type(raw_sym)
    exp_dt = _parse_dt(expiry_str)
    if exp_dt and exp_dt.year > 1975:
        return f"{sub} {exp_dt.strftime('%d %b %Y').upper()} FUT"
    return raw_sym.replace("-", " ").strip().upper()


def _get_dhan_token(db: Session) -> Optional[str]:
    cred = db.query(BrokerCredentials).filter_by(broker_name="dhan").first()
    if not cred:
        return None
    client_id = decrypt_value(cred.encrypted_username)
    password = decrypt_value(cred.encrypted_password) if cred.encrypted_password else ""
    pin = decrypt_value(cred.encrypted_pin) if cred.encrypted_pin else None
    totp_key = decrypt_value(cred.encrypted_totp_key) if cred.encrypted_totp_key else None
    return generate_dhan_access_token(
        client_id=client_id,
        pin=pin,
        totp_key=totp_key,
        existing_token=password,
    )


def _fetch_historical_trades_from_dhan(token: str, force_refresh: bool = False) -> List[Dict[str, Any]]:
    today_str = datetime.now().strftime("%Y-%m-%d")

    # Use cache if already fetched today and not force_refresh
    if not force_refresh and os.path.exists(HIST_CACHE_FILE):
        try:
            with open(HIST_CACHE_FILE, "r", encoding="utf-8") as f:
                cached = json.load(f)
            if cached.get("fetched_date") == today_str and isinstance(cached.get("trades"), list):
                return cached["trades"]
        except Exception:
            pass

    headers = {"access-token": token, "Accept": "application/json"}
    all_hist: List[Dict[str, Any]] = []
    for page in range(0, 40):
        try:
            url = f"https://api.dhan.co/v2/trades/2024-01-01/{today_str}/{page}"
            resp = requests.get(url, headers=headers, timeout=15)
            if resp.status_code != 200:
                break
            arr = resp.json()
            if not isinstance(arr, list) or len(arr) == 0:
                break
            all_hist.extend(arr)
        except Exception as e:
            print(f"[CommodityService] Error fetching hist page {page}: {e}")
            break

    if all_hist:
        try:
            with open(HIST_CACHE_FILE, "w", encoding="utf-8") as f:
                json.dump({"fetched_date": today_str, "trades": all_hist}, f)
        except Exception as e:
            print(f"[CommodityService] Error writing hist cache: {e}")
        return all_hist

    # Fallback to older cache if network failed
    if os.path.exists(HIST_CACHE_FILE):
        try:
            with open(HIST_CACHE_FILE, "r", encoding="utf-8") as f:
                return json.load(f).get("trades", [])
        except Exception:
            pass
    return []


def _fetch_today_trades_and_positions(token: str) -> tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    headers = {"access-token": token, "Accept": "application/json"}
    today_trades: List[Dict[str, Any]] = []
    positions: List[Dict[str, Any]] = []

    try:
        r_pos = requests.get("https://api.dhan.co/v2/positions", headers=headers, timeout=12)
        if r_pos.status_code == 200 and isinstance(r_pos.json(), list):
            positions = r_pos.json()
            try:
                with open(POS_CACHE_FILE, "w", encoding="utf-8") as f:
                    json.dump({"positions": positions, "updated_at": datetime.now().isoformat()}, f)
            except Exception:
                pass
    except Exception as e:
        print(f"[CommodityService] Error fetching live positions: {e}")

    if not positions and os.path.exists(POS_CACHE_FILE):
        try:
            with open(POS_CACHE_FILE, "r", encoding="utf-8") as f:
                positions = json.load(f).get("positions", [])
        except Exception:
            pass

    try:
        r_tr = requests.get("https://api.dhan.co/v2/trades", headers=headers, timeout=12)
        if r_tr.status_code == 200 and isinstance(r_tr.json(), list):
            today_trades = r_tr.json()
    except Exception as e:
        print(f"[CommodityService] Error fetching today trades: {e}")

    return today_trades, positions


def get_commodity_futures_data(db: Session, force_refresh: bool = False) -> Dict[str, Any]:
    token = _get_dhan_token(db)
    hist_raw: List[Dict[str, Any]] = []
    today_raw: List[Dict[str, Any]] = []
    positions_raw: List[Dict[str, Any]] = []

    if token:
        hist_raw = _fetch_historical_trades_from_dhan(token, force_refresh=force_refresh)
        today_raw, positions_raw = _fetch_today_trades_and_positions(token)
    else:
        if os.path.exists(HIST_CACHE_FILE):
            try:
                with open(HIST_CACHE_FILE, "r", encoding="utf-8") as f:
                    hist_raw = json.load(f).get("trades", [])
            except Exception:
                pass
        if os.path.exists(POS_CACHE_FILE):
            try:
                with open(POS_CACHE_FILE, "r", encoding="utf-8") as f:
                    positions_raw = json.load(f).get("positions", [])
            except Exception:
                pass

    # Merge historical and today's Gold/Silver Future trades without duplicates (dedup by orderId + exchangeOrderId + tradedQuantity + tradedPrice)
    seen_keys = set()
    normalized_trades: List[Dict[str, Any]] = []

    for src_list in [hist_raw, today_raw]:
        for t in src_list:
            if not _is_gold_silver_future(t):
                continue
            order_id = str(t.get("orderId") or "")
            exch_order_id = str(t.get("exchangeOrderId") or "")
            qty = float(t.get("tradedQuantity") or 0)
            price = float(t.get("tradedPrice") or 0)
            tx_type = str(t.get("transactionType") or "").upper()
            sec_id = str(t.get("securityId") or "")
            dt_obj = _parse_dt(t.get("exchangeTime") or t.get("updateTime") or t.get("createTime"))
            if not dt_obj or qty <= 0:
                continue

            dedup_key = (order_id, exch_order_id, sec_id, tx_type, qty, price, dt_obj.strftime("%Y-%m-%d %H:%M"))
            if dedup_key in seen_keys:
                continue
            seen_keys.add(dedup_key)

            raw_sym = str(t.get("customSymbol") or t.get("tradingSymbol") or "").strip()
            expiry_str = str(t.get("drvExpiryDate") or "")[:10]
            commodity = _detect_commodity(raw_sym) or "GOLD"
            sub_type = _detect_sub_type(raw_sym)
            contract_label = _format_pretty_contract(raw_sym, expiry_str)

            charges = sum(
                float(t.get(k) or 0.0)
                for k in [
                    "sebiTax",
                    "stt",
                    "brokerageCharges",
                    "serviceTax",
                    "exchangeTransactionCharges",
                    "stampDuty",
                ]
            )
            # If today's trade object doesn't include charges yet, estimate standard Dhan MCX brokerage (~₹28.5 per trade)
            if charges == 0.0:
                charges = 20.0 + (qty * price * 0.00005)

            normalized_trades.append(
                {
                    "order_id": order_id,
                    "security_id": sec_id,
                    "commodity": commodity,
                    "sub_type": sub_type,
                    "contract": contract_label,
                    "raw_symbol": raw_sym,
                    "expiry_date": expiry_str,
                    "trade_datetime": dt_obj,
                    "trade_date": dt_obj.strftime("%Y-%m-%d %H:%M:%S"),
                    "transaction_type": tx_type,
                    "qty": qty,
                    "price": price,
                    "value": round(qty * price, 2),
                    "charges": round(charges, 2),
                }
            )

    # Sort chronologically oldest -> newest
    normalized_trades.sort(key=lambda x: x["trade_datetime"])

    # Group by contract (security_id) and match trades FIFO/LIFO to produce Settled Trades & Open Lots
    by_sec: Dict[str, List[Dict[str, Any]]] = {}
    for tr in normalized_trades:
        by_sec.setdefault(tr["security_id"], []).append(tr)

    settled_trades: List[Dict[str, Any]] = []
    open_lots_by_sec: Dict[str, List[Dict[str, Any]]] = {}

    for sec_id, tr_list in by_sec.items():
        open_queue: List[Dict[str, Any]] = []  # each item has side ('BUY' or 'SELL'), rem_qty, price, trade_datetime, charges_per_unit, etc.

        for tr in tr_list:
            side = tr["transaction_type"]
            rem = tr["qty"]
            chg_per_unit = tr["charges"] / tr["qty"] if tr["qty"] > 0 else 0.0

            # Match against opposite side in open_queue (FIFO within the specific contract)
            while rem > 1e-6 and open_queue and open_queue[0]["side"] != side:
                head = open_queue[0]
                matched = min(rem, head["rem_qty"])

                if head["side"] == "BUY":
                    # Long trade settled by SELL
                    direction = "LONG"
                    buy_dt = head["trade_datetime"]
                    sell_dt = tr["trade_datetime"]
                    buy_price = head["price"]
                    sell_price = tr["price"]
                else:
                    # Short trade settled by BUY
                    direction = "SHORT"
                    buy_dt = tr["trade_datetime"]
                    sell_dt = head["trade_datetime"]
                    buy_price = tr["price"]
                    sell_price = head["price"]

                gross_pnl = (sell_price - buy_price) * matched
                matched_charges = (head["chg_per_unit"] + chg_per_unit) * matched
                net_pnl = gross_pnl - matched_charges
                buy_val = buy_price * matched
                pnl_pct = (gross_pnl / buy_val * 100.0) if buy_val > 0 else 0.0
                entry_dt = min(buy_dt, sell_dt)
                exit_dt = max(buy_dt, sell_dt)
                holding_days = max(0, (exit_dt.date() - entry_dt.date()).days)

                settled_trades.append(
                    {
                        "security_id": sec_id,
                        "commodity": tr["commodity"],
                        "sub_type": tr["sub_type"],
                        "contract": tr["contract"],
                        "expiry_date": tr["expiry_date"],
                        "direction": direction,
                        "entry_date": entry_dt.strftime("%Y-%m-%d %H:%M:%S"),
                        "exit_date": exit_dt.strftime("%Y-%m-%d %H:%M:%S"),
                        "buy_date": buy_dt.strftime("%Y-%m-%d %H:%M:%S"),
                        "sell_date": sell_dt.strftime("%Y-%m-%d %H:%M:%S"),
                        "holding_days": holding_days,
                        "qty": matched,
                        "buy_price": round(buy_price, 2),
                        "sell_price": round(sell_price, 2),
                        "buy_value": round(buy_val, 2),
                        "sell_value": round(sell_price * matched, 2),
                        "gross_pnl": round(gross_pnl, 2),
                        "charges": round(matched_charges, 2),
                        "net_pnl": round(net_pnl, 2),
                        "pnl_pct": round(pnl_pct, 2),
                    }
                )

                head["rem_qty"] -= matched
                rem -= matched
                if head["rem_qty"] <= 1e-6:
                    open_queue.pop(0)

            if rem > 1e-6:
                open_queue.append(
                    {
                        "side": side,
                        "rem_qty": rem,
                        "price": tr["price"],
                        "trade_datetime": tr["trade_datetime"],
                        "chg_per_unit": chg_per_unit,
                        "contract": tr["contract"],
                        "commodity": tr["commodity"],
                        "sub_type": tr["sub_type"],
                        "expiry_date": tr["expiry_date"],
                    }
                )

        if open_queue:
            open_lots_by_sec[sec_id] = open_queue

    # Sort settled trades chronologically by exit_date to compute running cumulative P&L
    settled_trades.sort(key=lambda x: x["exit_date"])
    cum_all = 0.0
    cum_gold = 0.0
    cum_silver = 0.0
    for idx, st in enumerate(settled_trades):
        st["id"] = idx + 1
        cum_all += st["gross_pnl"]
        if st["commodity"] == "GOLD":
            cum_gold += st["gross_pnl"]
            st["commodity_cumulative_pnl"] = round(cum_gold, 2)
        else:
            cum_silver += st["gross_pnl"]
            st["commodity_cumulative_pnl"] = round(cum_silver, 2)
        st["cumulative_pnl"] = round(cum_all, 2)

    # Build Open Positions list from Dhan /v2/positions (enriched with entry dates from open_lots_by_sec)
    today_date = date.today()
    open_positions: List[Dict[str, Any]] = []

    for p in positions_raw:
        if not _is_gold_silver_future(p):
            continue
        net_qty = float(p.get("netQty") or 0)
        pos_type = str(p.get("positionType") or "").upper()
        if net_qty == 0 or pos_type == "CLOSED":
            continue

        sec_id = str(p.get("securityId") or "")
        raw_sym = str(p.get("tradingSymbol") or p.get("customSymbol") or "")
        expiry_str = str(p.get("drvExpiryDate") or "")[:10]
        commodity = _detect_commodity(raw_sym) or "GOLD"
        sub_type = _detect_sub_type(raw_sym)
        contract_label = _format_pretty_contract(raw_sym, expiry_str)

        buy_avg = float(p.get("buyAvg") or p.get("costPrice") or 0.0)
        unrealized = float(p.get("unrealizedProfit") or 0.0)
        abs_qty = abs(net_qty)
        # Implied live LTP from Dhan's exact unrealizedProfit
        if net_qty > 0:
            ltp = buy_avg + (unrealized / abs_qty) if abs_qty > 0 else buy_avg
        else:
            sell_avg = float(p.get("sellAvg") or p.get("costPrice") or 0.0)
            ltp = sell_avg - (unrealized / abs_qty) if abs_qty > 0 else sell_avg

        invested_val = abs_qty * buy_avg
        current_val = abs_qty * ltp
        pnl_pct = (unrealized / invested_val * 100.0) if invested_val > 0 else 0.0

        # Entry date & individual lots from open_lots_by_sec
        lots = open_lots_by_sec.get(sec_id, [])
        if lots:
            earliest_dt = min(l["trade_datetime"] for l in lots)
            latest_dt = max(l["trade_datetime"] for l in lots)
            entry_date_str = earliest_dt.strftime("%Y-%m-%d")
            latest_entry_str = latest_dt.strftime("%Y-%m-%d")
            holding_days = max(0, (today_date - earliest_dt.date()).days)
            lot_breakdown = [
                {
                    "date": l["trade_datetime"].strftime("%Y-%m-%d %H:%M"),
                    "qty": l["rem_qty"],
                    "price": round(l["price"], 2),
                    "ltp": round(ltp, 2),
                    "pnl": round((ltp - l["price"]) * l["rem_qty"], 2),
                    "pnl_pct": round(((ltp - l["price"]) / l["price"] * 100.0) if l["price"] > 0 else 0.0, 2),
                }
                for l in lots
            ]
        else:
            entry_date_str = "—"
            latest_entry_str = "—"
            holding_days = 0
            lot_breakdown = []

        exp_dt = _parse_dt(expiry_str)
        days_to_expiry = max(0, (exp_dt.date() - today_date).days) if exp_dt else None

        open_positions.append(
            {
                "security_id": sec_id,
                "commodity": commodity,
                "sub_type": sub_type,
                "contract": contract_label,
                "raw_symbol": raw_sym,
                "position_type": pos_type,
                "expiry_date": expiry_str,
                "days_to_expiry": days_to_expiry,
                "entry_date": entry_date_str,
                "latest_entry_date": latest_entry_str,
                "holding_days": holding_days,
                "net_qty": abs_qty,
                "buy_avg": round(buy_avg, 2),
                "ltp": round(ltp, 2),
                "invested_value": round(invested_val, 2),
                "current_value": round(current_val, 2),
                "unrealized_pnl": round(unrealized, 2),
                "unrealized_pnl_pct": round(pnl_pct, 2),
                "points_to_breakeven": round(buy_avg - ltp, 2),
                "lots": lot_breakdown,
            }
        )

    # Sort open positions by expiry_date asc
    open_positions.sort(key=lambda x: (x["commodity"], x["expiry_date"]))

    # Compute Summary Scorecards for GOLD, SILVER, and TOTAL
    def _build_scorecard(comm_filter: Optional[str]) -> Dict[str, Any]:
        st_list = [s for s in settled_trades if (comm_filter is None or s["commodity"] == comm_filter)]
        op_list = [o for o in open_positions if (comm_filter is None or o["commodity"] == comm_filter)]

        booked_gross = sum(s["gross_pnl"] for s in st_list)
        booked_charges = sum(s["charges"] for s in st_list)
        booked_net = sum(s["net_pnl"] for s in st_list)

        wins = [s for s in st_list if s["gross_pnl"] > 0]
        losses = [s for s in st_list if s["gross_pnl"] <= 0]
        win_rate = (len(wins) / len(st_list) * 100.0) if st_list else 0.0

        total_profit_booked = sum(s["gross_pnl"] for s in wins)
        total_loss_booked = sum(s["gross_pnl"] for s in losses)  # negative number

        open_qty = sum(o["net_qty"] for o in op_list)
        open_invested = sum(o["invested_value"] for o in op_list)
        open_current = sum(o["current_value"] for o in op_list)
        running_pnl = sum(o["unrealized_pnl"] for o in op_list)
        running_pnl_pct = (running_pnl / open_invested * 100.0) if open_invested > 0 else 0.0

        open_avg_buy = (open_invested / open_qty) if open_qty > 0 else 0.0
        open_avg_ltp = (open_current / open_qty) if open_qty > 0 else 0.0

        # Net lifetime P&L = Booked Gross P&L + Running Unrealized P&L
        net_lifetime_pnl = booked_gross + running_pnl
        net_lifetime_after_charges = booked_net + running_pnl

        # Recovery breakeven price per unit on open lots to make (Booked Gross + Open P&L) == 0
        # We need open_qty * (target_price - open_avg_buy) + booked_gross = 0
        # => target_price = open_avg_buy - (booked_gross / open_qty)
        overall_breakeven_price = max(0.0, open_avg_buy - (booked_gross / open_qty)) if open_qty > 0 else 0.0

        return {
            "total_trades": len(st_list),
            "win_trades": len(wins),
            "loss_trades": len(losses),
            "win_rate_pct": round(win_rate, 1),
            "total_profit_booked": round(total_profit_booked, 2),
            "total_loss_booked": round(total_loss_booked, 2),
            "booked_gross_pnl": round(booked_gross, 2),
            "booked_charges": round(booked_charges, 2),
            "booked_net_pnl": round(booked_net, 2),
            "open_contracts_count": len(op_list),
            "open_lots_qty": open_qty,
            "open_invested_value": round(open_invested, 2),
            "open_current_value": round(open_current, 2),
            "open_avg_buy_price": round(open_avg_buy, 2),
            "open_avg_ltp": round(open_avg_ltp, 2),
            "running_unrealized_pnl": round(running_pnl, 2),
            "running_unrealized_pnl_pct": round(running_pnl_pct, 2),
            "net_lifetime_pnl": round(net_lifetime_pnl, 2),
            "net_lifetime_after_charges": round(net_lifetime_after_charges, 2),
            "overall_breakeven_price": round(overall_breakeven_price, 2),
        }

    # Return newest settled trades first for the table, and chronological for charts
    settled_desc = list(reversed(settled_trades))
    raw_desc = [
        {k: v for k, v in tr.items() if k != "trade_datetime"}
        for tr in reversed(normalized_trades)
    ]

    return {
        "broker": "Dhan",
        "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "summary": {
            "all": _build_scorecard(None),
            "gold": _build_scorecard("GOLD"),
            "silver": _build_scorecard("SILVER"),
        },
        "open_positions": open_positions,
        "settled_trades": settled_desc,
        "chart_series": settled_trades,
        "raw_trades": raw_desc,
    }
