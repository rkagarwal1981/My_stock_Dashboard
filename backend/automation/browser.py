import os
import time
import json
import asyncio
from typing import Dict, List, Optional
from playwright.sync_api import sync_playwright

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
COOKIE_DIR = os.path.join(BASE_DIR, "database", "cookies")
os.makedirs(COOKIE_DIR, exist_ok=True)

# In-memory session state for interactive OTP input
# broker_name -> {'status': 'IDLE'|'AWAITING_OTP'|'SUCCESS'|'FAILED', 'otp': None, 'error': None}
automation_states: Dict[str, dict] = {
    "mstock": {"status": "IDLE", "otp": None, "error": None},
    "mstock_ka": {"status": "IDLE", "otp": None, "error": None},
    "zerodha": {"status": "IDLE", "otp": None, "error": None},
    "dhan": {"status": "IDLE", "otp": None, "error": None}
}

def get_cookie_path(broker: str) -> str:
    return os.path.join(COOKIE_DIR, f"{broker}_session.json")

def wait_for_otp(broker: str, timeout_sec: int = 120) -> str:
    """Blocks execution and polls the in-memory state until the user provides an OTP."""
    automation_states[broker]["status"] = "AWAITING_OTP"
    automation_states[broker]["otp"] = None
    
    start_time = time.time()
    while time.time() - start_time < timeout_sec:
        if automation_states[broker]["otp"] is not None:
            otp = automation_states[broker]["otp"]
            automation_states[broker]["status"] = "PROCESSING_OTP"
            return otp
        time.sleep(1)
        
    automation_states[broker]["status"] = "FAILED"
    automation_states[broker]["error"] = "OTP verification timed out."
    raise TimeoutError("Timed out waiting for OTP from user.")

def parse_generic_holding(item: dict, broker: str) -> Optional[dict]:
    # Resolve symbol/scrip name
    scrip = (
        item.get("tradingSymbol") or 
        item.get("tradingsymbol") or 
        item.get("symbol") or 
        item.get("scrip") or 
        item.get("script") or 
        item.get("scrip_name") or 
        item.get("instrument_name") or 
        ""
    ).strip()
    
    if not scrip:
        return None
        
    # Standardize script name with -EQ if it is a stock
    if not scrip.endswith("-EQ") and not any(x in scrip for x in [" FUT", " OPT", "-BE"]):
        scrip = f"{scrip}-EQ"
        
    # Resolve quantity
    if broker == "Zerodha":
        # Calculate total quantity for Zerodha (free + T1 + pledged + MTF)
        qty = float(
            item.get("quantity", 0) + 
            item.get("t1_quantity", 0) + 
            item.get("collateral_quantity", 0) + 
            item.get("mtf", {}).get("quantity", 0)
        )
    else:
        qty = float(
            item.get("quantity") or 
            item.get("qty") or 
            item.get("volume") or 
            item.get("total_qty") or 
            0.0
        )
    
    # Resolve average price
    avg_price = float(
        item.get("avg_price") or 
        item.get("averagePrice") or 
        item.get("average_price") or 
        item.get("avgPrice") or 
        item.get("buy_price") or 
        item.get("price") or 
        0.0
    )
    
    # Resolve last traded price (LTP)
    ltp = float(
        item.get("ltp") or 
        item.get("lastTradedPrice") or 
        item.get("lastPrice") or 
        item.get("last_price") or 
        item.get("closePrice") or 
        item.get("close_price") or 
        avg_price # default
    )
    
    current_value = qty * ltp
    pnl = current_value - (qty * avg_price)
    
    return {
        "broker": broker,
        "script": scrip,
        "quantity": qty,
        "avg_price": avg_price,
        "ltp": ltp,
        "current_value": current_value,
        "pnl": pnl
    }
def clean_numeric(val_str: str) -> float:
    if not val_str:
        return 0.0
    cleaned = val_str.replace(",", "").strip()
    import re
    match = re.search(r"[-+]?\d*\.\d+|\d+", cleaned)
    if match:
        return float(match.group(0))
    return 0.0

def run_zerodha_scraper(username: str, password_decrypted: str, pin_decrypted: Optional[str] = None, totp_key: Optional[str] = None, api_key: Optional[str] = None, api_secret: Optional[str] = None) -> List[dict]:
    """Scrapes holdings from Zerodha Kite using KiteConnect API (and Playwright fallback)."""
    holdings = []
    
    # Attempt official KiteConnect API
    if api_key and api_secret:
        try:
            from kiteconnect import KiteConnect
            import pyotp
            from urllib.parse import urlparse, parse_qs
            
            print(f"Attempting Zerodha API connection for {username}...")
            kite = KiteConnect(api_key=api_key)
            cookie_path = get_cookie_path("zerodha_api")
            request_token = None
            captured_urls = []
            
            with sync_playwright() as p:
                browser = p.chromium.launch(headless=True)
                context_args = {}
                if os.path.exists(cookie_path):
                    context_args["storage_state"] = cookie_path
                context = browser.new_context(**context_args)
                page = context.new_page()
                
                # Listen to request URLs to extract request_token even if local callback is offline
                def handle_request(request):
                    captured_urls.append(request.url)
                    parsed = urlparse(request.url)
                    params = parse_qs(parsed.query)
                    if "request_token" in params:
                        nonlocal request_token
                        request_token = params["request_token"][0]
                
                page.on("request", handle_request)
                
                # Direct to the connect login URL
                connect_url = f"https://kite.zerodha.com/connect/login?api_key={api_key}&v=3"
                page.goto(connect_url, timeout=30000)
                time.sleep(2)
                
                if "login" in page.url or page.locator("input#userid").is_visible() or page.locator("input#password").is_visible():
                    if page.locator("input#userid").is_visible():
                        page.fill("input#userid", username)
                    elif page.locator("text=Change user").is_visible():
                        if not page.locator(f"text={username}").is_visible():
                            page.click("text=Change user")
                            page.wait_for_selector("input#userid", timeout=5000)
                            page.fill("input#userid", username)
                    page.fill("input#password", password_decrypted)
                    page.click("button[type='submit']")
                    
                    try:
                        page.wait_for_selector("input#password", state="detached", timeout=10000)
                    except:
                        pass
                    time.sleep(2)
                    
                    # Detect PIN/TOTP inputs on second screen (could use id=userid on second screen)
                    inputs = page.locator("input").all()
                    totp_or_pin_input = None
                    for inp in inputs:
                        inp_id = inp.get_attribute('id')
                        inp_type = inp.get_attribute('type')
                        inp_label = inp.get_attribute('label') or ""
                        inp_placeholder = inp.get_attribute('placeholder') or ""
                        
                        if inp_type != 'hidden' and inp_id != 'password' and inp.is_visible():
                            if "totp" in inp_label.lower() or "totp" in inp_placeholder.lower() or "totp" in inp_id.lower() or "external totp" in inp_label.lower():
                                totp_or_pin_input = inp
                            elif "pin" in inp_label.lower() or "pin" in inp_placeholder.lower() or "pin" in inp_id.lower():
                                totp_or_pin_input = inp
                            elif not totp_or_pin_input and inp_id == 'userid':
                                totp_or_pin_input = inp
                                
                    if totp_or_pin_input:
                        is_totp = False
                        inp_label = totp_or_pin_input.get_attribute('label') or ""
                        inp_placeholder = totp_or_pin_input.get_attribute('placeholder') or ""
                        if "totp" in inp_label.lower() or "totp" in inp_placeholder.lower() or totp_key:
                            is_totp = True
                            
                        if is_totp and totp_key:
                            otp = pyotp.TOTP(totp_key.strip()).now()
                            totp_or_pin_input.fill(otp)
                        elif pin_decrypted:
                            totp_or_pin_input.fill(pin_decrypted)
                        else:
                            # Try asking user if interactive session, otherwise fall back to wait_for_otp
                            otp = wait_for_otp("zerodha")
                            totp_or_pin_input.fill(otp)
                            
                        # Wait for redirect
                        for attempt in range(8):
                            time.sleep(1)
                            if request_token:
                                break
                                
                        if not request_token:
                            try:
                                page.click("button[type='submit']", timeout=3000)
                                for attempt in range(5):
                                    time.sleep(1)
                                    if request_token:
                                        break
                            except:
                                pass
                                
                # Check for request token in the query params of page URL as fallback
                if not request_token:
                    parsed = urlparse(page.url)
                    params = parse_qs(parsed.query)
                    if "request_token" in params:
                        request_token = params["request_token"][0]
                        
                if not request_token:
                    # Final check on all captured URLs
                    for url in captured_urls:
                        parsed = urlparse(url)
                        params = parse_qs(parsed.query)
                        if "request_token" in params:
                            request_token = params["request_token"][0]
                            break
                            
                if request_token:
                    context.storage_state(path=cookie_path)
                
                browser.close()
                
            if request_token:
                session = kite.generate_session(request_token, api_secret=api_secret)
                kite.set_access_token(session["access_token"])
                kite_holdings = kite.holdings()
                
                for item in kite_holdings:
                    h = parse_generic_holding(item, "Zerodha")
                    if h and h["quantity"] > 0:
                        holdings.append(h)
                
                if holdings:
                    automation_states["zerodha"]["status"] = "SUCCESS"
                    return holdings
        except Exception as e:
            print(f"Zerodha API flow failed: {e}. Falling back to browser scraping...")
 
    # Fallback to Playwright UI Scraper
    cookie_path = get_cookie_path("zerodha")
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context_args = {}
        if os.path.exists(cookie_path):
            context_args["storage_state"] = cookie_path
        context = browser.new_context(**context_args)
        page = context.new_page()
        
        try:
            page.goto("https://kite.zerodha.com/holdings/equity", timeout=30000)
            
            if page.url.startswith("https://kite.zerodha.com/login") or page.locator("input#userid").is_visible() or page.locator("input#password").is_visible():
                page.goto("https://kite.zerodha.com/")
                time.sleep(2)
                if page.locator("input#userid").is_visible():
                    page.fill("input#userid", username)
                elif page.locator("text=Change user").is_visible():
                    if not page.locator(f"text={username}").is_visible():
                        page.click("text=Change user")
                        page.wait_for_selector("input#userid", timeout=5000)
                        page.fill("input#userid", username)
                page.fill("input#password", password_decrypted)
                page.click("button[type='submit']")
                
                try:
                    page.wait_for_selector("input#password", state="detached", timeout=10000)
                except:
                    pass
                time.sleep(2)
                
                # Detect PIN/TOTP inputs on second screen
                inputs = page.locator("input").all()
                totp_or_pin_input = None
                for inp in inputs:
                    inp_id = inp.get_attribute('id')
                    inp_type = inp.get_attribute('type')
                    inp_label = inp.get_attribute('label') or ""
                    inp_placeholder = inp.get_attribute('placeholder') or ""
                    
                    if inp_type != 'hidden' and inp_id != 'password' and inp.is_visible():
                        if "totp" in inp_label.lower() or "totp" in inp_placeholder.lower() or "totp" in inp_id.lower() or "external totp" in inp_label.lower():
                            totp_or_pin_input = inp
                        elif "pin" in inp_label.lower() or "pin" in inp_placeholder.lower() or "pin" in inp_id.lower():
                            totp_or_pin_input = inp
                        elif not totp_or_pin_input and inp_id == 'userid':
                            totp_or_pin_input = inp
                            
                if totp_or_pin_input:
                    is_totp = False
                    inp_label = totp_or_pin_input.get_attribute('label') or ""
                    inp_placeholder = totp_or_pin_input.get_attribute('placeholder') or ""
                    if "totp" in inp_label.lower() or "totp" in inp_placeholder.lower() or totp_key:
                        is_totp = True
                        
                    if is_totp and totp_key:
                        try:
                            import pyotp
                            otp = pyotp.TOTP(totp_key.strip()).now()
                            totp_or_pin_input.fill(otp)
                        except Exception:
                            otp = wait_for_otp("zerodha")
                            totp_or_pin_input.fill(otp)
                    elif pin_decrypted:
                        totp_or_pin_input.fill(pin_decrypted)
                    else:
                        otp = wait_for_otp("zerodha")
                        totp_or_pin_input.fill(otp)
                        
                    for attempt in range(8):
                        time.sleep(1)
                        if "dashboard" in page.url:
                            break
                            
                    if "dashboard" not in page.url:
                        try:
                            page.click("button[type='submit']", timeout=3000)
                            time.sleep(3)
                        except Exception:
                            pass
                            
                page.wait_for_url("**/dashboard", timeout=20000)
                context.storage_state(path=cookie_path)
                page.goto("https://kite.zerodha.com/holdings/equity")
                
            page.wait_for_selector(".holdings-table", timeout=15000)
            time.sleep(2)
            
            rows = page.locator(".holdings-table tbody tr").all()
            for r in rows:
                cells = r.locator("td").all()
                if len(cells) >= 5:
                    script = cells[0].inner_text().split('\n')[0].strip()
                    qty = clean_numeric(cells[1].inner_text())
                    avg_price = clean_numeric(cells[2].inner_text())
                    ltp = clean_numeric(cells[3].inner_text())
                    
                    if len(cells) >= 7:
                        cur_val = clean_numeric(cells[5].inner_text())
                        pnl = clean_numeric(cells[6].inner_text())
                    else:
                        cur_val = clean_numeric(cells[4].inner_text())
                        pnl = cur_val - (qty * avg_price)
                    
                    holdings.append({
                        "broker": "Zerodha",
                        "script": f"{script}-EQ" if not script.endswith("-EQ") else script,
                        "quantity": qty,
                        "avg_price": avg_price,
                        "ltp": ltp,
                        "current_value": cur_val,
                        "pnl": pnl
                    })
                    
            automation_states["zerodha"]["status"] = "SUCCESS"
        except Exception as e:
            automation_states["zerodha"]["status"] = "FAILED"
            automation_states["zerodha"]["error"] = str(e)
            print(f"Error scraping Zerodha holdings: {e}")
        finally:
            browser.close()
            
    return holdings

def run_mstock_scraper(username: str, password_decrypted: str, pin_decrypted: Optional[str] = None, totp_key: Optional[str] = None, api_key: Optional[str] = None, api_secret: Optional[str] = None, broker: str = "mstock") -> List[dict]:
    """Scrapes holdings from MStock using Type A API client (and Playwright fallback)."""
    holdings = []
    db_broker = "Mstock_KA" if broker == "mstock_ka" else "MStock"
    
    # Attempt official MStock Type A API Connection
    if api_key:
        try:
            from tradingapi_a.mconnect import MConnect
            import pyotp
            
            print(f"Attempting MStock API connection for {username}...")
            mconnect = MConnect(timeout=30)
            
            # Step 1: Login (triggers OTP)
            login_resp = mconnect.login(username, password_decrypted)
            
            # Step 2: OTP/TOTP Verification
            otp_code = None
            if totp_key:
                try:
                    otp_code = pyotp.TOTP(totp_key.strip()).now()
                except Exception as et:
                    print(f"Error generating TOTP for MStock: {et}")
                    
            if not otp_code:
                otp_code = wait_for_otp(broker)
                
            # Step 3: Session verification
            try:
                # First try to verify totp endpoint directly
                verify_resp = mconnect.verify_totp(api_key, otp_code)
                if isinstance(verify_resp, dict) and verify_resp.get("status") == "error":
                    raise ValueError("TOTP verification endpoint returned error")
            except Exception:
                # Fallback to standard generate_session
                mconnect.generate_session(api_key, otp_code, "W")
                
            # Step 4: Retrieve Holdings directly from mStock Portfolio API
            data = []
            try:
                holdings_resp = mconnect.get_holdings()
                if hasattr(holdings_resp, "json"):
                    resp_json = holdings_resp.json()
                    if isinstance(resp_json, dict) and resp_json.get("data"):
                        h_data = resp_json.get("data")
                        if isinstance(h_data, list):
                            data.extend(h_data)
                        elif isinstance(h_data, dict):
                            data.extend(h_data.get("holdings") or h_data.get("portfolio") or [])
                        else:
                            data.extend(resp_json.get("holdings") or resp_json.get("portfolio") or [])
                    elif isinstance(resp_json, list):
                        data.extend(resp_json)
                elif isinstance(holdings_resp, list):
                    data.extend(holdings_resp)
            except Exception as eh:
                print(f"Error fetching MStock holdings via get_holdings: {eh}")
 
            print("Querying get_net_position() for MTF positions...")
            try:
                pos_resp = mconnect.get_net_position()
                if hasattr(pos_resp, "json"):
                    resp_json = pos_resp.json()
                    if isinstance(resp_json, dict) and resp_json.get("data"):
                        pos_data = resp_json.get("data")
                        if isinstance(pos_data, dict):
                            raw_positions = pos_data.get("net") or pos_data.get("position") or []
                        elif isinstance(pos_data, list):
                            raw_positions = pos_data
                        else:
                            raw_positions = []
                            
                        for pos in raw_positions:
                            # product "F" represents MTF positions
                            if pos.get("product") == "F" and float(pos.get("quantity") or 0) > 0:
                                data.append(pos)
            except Exception as ep:
                print(f"Error fetching MStock positions via get_net_position: {ep}")
 
            parsed_items = []
            for item in data:
                h = parse_generic_holding(item, db_broker)
                if h and h["quantity"] > 0:
                    parsed_items.append(h)
                    
            # Group by script to merge duplicate CNC and MTF positions
            grouped = {}
            for h in parsed_items:
                script = h["script"]
                if script not in grouped:
                    grouped[script] = []
                grouped[script].append(h)
                
            holdings = []
            for script, items in grouped.items():
                if len(items) == 1:
                    holdings.append(items[0])
                else:
                    total_qty = sum(x["quantity"] for x in items)
                    total_cost = sum(x["quantity"] * x["avg_price"] for x in items)
                    avg_price = round(total_cost / total_qty, 4) if total_qty > 0 else 0.0
                    first = items[0]
                    cur_val = total_qty * first["ltp"]
                    pnl = cur_val - (total_qty * avg_price)
                    holdings.append({
                        "broker": first["broker"],
                        "script": script,
                        "quantity": total_qty,
                        "avg_price": avg_price,
                        "ltp": first["ltp"],
                        "current_value": cur_val,
                        "pnl": pnl
                    })
 
            if holdings:
                automation_states[broker]["status"] = "SUCCESS"
                return holdings
        except Exception as e:
            print(f"MStock API flow failed: {e}. Falling back to browser scraping...")
 
    # Fallback to Playwright UI Scraper
    cookie_path = get_cookie_path(broker)
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context_args = {}
        if os.path.exists(cookie_path):
            context_args["storage_state"] = cookie_path
        context = browser.new_context(**context_args)
        page = context.new_page()
        
        try:
            page.goto("https://trade.mstock.com/#/index/watchlist/Portfolio", timeout=30000)
            time.sleep(2)
            
            if not os.path.exists(cookie_path) or "login" in page.url or page.locator("input#loginId").is_visible() or page.locator("#username").is_visible():
                page.goto("https://trade.mstock.com/#/login")
                time.sleep(2)
                
                # Click Login with Credentials if needed
                try:
                    page.wait_for_selector("text=Login with Credentials", timeout=5000)
                    page.click("text=Login with Credentials")
                except Exception:
                    pass
                
                # Wait for User ID and fill
                page.wait_for_selector("#username", timeout=15000)
                user_input = page.locator("#username").first
                user_input.fill(username)
                page.keyboard.press("Enter")
                time.sleep(1)
                
                # Wait for Password and fill
                page.wait_for_selector("#password-field", timeout=15000)
                pass_input = page.locator("#password-field").first
                pass_input.fill(password_decrypted)
                page.keyboard.press("Enter")
                time.sleep(2)
                
                # Wait for OTP/TOTP selector
                page.wait_for_selector("input[placeholder*='OTP'], input[type='tel']", timeout=15000)
                otp = wait_for_otp(broker)
                
                otp_fields = page.locator("input[type='tel']").all()
                if len(otp_fields) == 6:
                    print(f"Entering 6-digit OTP/TOTP...")
                    for idx, char in enumerate(otp):
                        otp_fields[idx].fill(char)
                else:
                    otp_input = page.locator("input[placeholder*='OTP']").first
                    otp_input.fill(otp)
                    
                page.keyboard.press("Enter")
                time.sleep(2)
                
                # Click Submit if visible
                submit_btn = page.locator("button:has-text('Submit'), .btn-primary").first
                if submit_btn.is_visible():
                    submit_btn.click()
                    time.sleep(2)
                
                page.wait_for_url("**/watchlist/Portfolio", timeout=30000)
                context.storage_state(path=cookie_path)
                
            page.wait_for_selector(".portfolio-grid, .portfolio-row, tr", timeout=15000)
            time.sleep(2)
            
            rows = page.locator("tr").all()
            for r in rows:
                cells = r.locator("td").all()
                if len(cells) >= 5:
                    cell_0_text = cells[0].inner_text().strip()
                    if not cell_0_text or any(x in cell_0_text.lower() for x in ["total", "scrip", "symbol"]):
                        continue
                    
                    try:
                        # Extract symbol name and details block
                        lines = [l.strip() for l in cell_0_text.split("\n") if l.strip()]
                        if len(lines) < 2:
                            continue
                        
                        scrip_text = lines[0]
                        details = lines[1]
                        
                        # Pattern to parse details block: "260 @ 1,532.34 | LTP : 1,393.80 (3.19%)"
                        import re
                        match = re.search(
                            r"([\d,.]+)\s*@\s*([\d,.]+)\s*\|\s*LTP\s*:\s*([\d,.]+)", 
                            details, 
                            re.IGNORECASE
                        )
                        if not match:
                            continue
                            
                        qty = float(match.group(1).replace(",", ""))
                        avg_price = float(match.group(2).replace(",", ""))
                        ltp = float(match.group(3).replace(",", ""))
                        
                        # Fetch Invested, Current Value, and P&L from table columns or calculate
                        # Columns are: 0: Symbol/details, 1: Invested, 2: Current, 3: Day's P/L, 4: Overall P/L
                        cur_val = float(cells[2].inner_text().replace(",", "").replace("₹", "").strip() or (qty * ltp))
                        pnl = float(cells[4].inner_text().split('(')[0].replace(",", "").replace("₹", "").strip() or (cur_val - qty * avg_price))
                        
                        holdings.append({
                            "broker": db_broker,
                            "script": f"{scrip_text}-EQ" if not scrip_text.endswith("-EQ") else scrip_text,
                            "quantity": qty,
                            "avg_price": avg_price,
                            "ltp": ltp,
                            "current_value": cur_val,
                            "pnl": pnl
                        })
                    except Exception as ex:
                        print(f"Error parsing MStock row: {ex}")
                        continue
                        
            automation_states[broker]["status"] = "SUCCESS"
        except Exception as e:
            automation_states[broker]["status"] = "FAILED"
            automation_states[broker]["error"] = str(e)
            print(f"Error scraping MStock holdings: {e}")
        finally:
            browser.close()
            
    return holdings

def _persist_dhan_token_to_db(client_id: str, new_token: str) -> None:
    """Persists a newly generated or renewed Dhan access token directly to BrokerCredentials in SQLite."""
    try:
        from services.database import SessionLocal
        from models.credentials import BrokerCredentials
        from api.auth import encrypt_value
        db = SessionLocal()
        try:
            creds = db.query(BrokerCredentials).filter_by(broker_name="dhan").all()
            for c in creds:
                c.encrypted_password = encrypt_value(new_token)
            db.commit()
        finally:
            db.close()
    except Exception as e:
        print(f"[Dhan Auto-Auth] Could not persist new token to DB: {e}")


def _get_jwt_remaining_seconds(token: str) -> Optional[float]:
    """Returns remaining validity in seconds from a JWT's exp claim without external libraries."""
    try:
        import base64
        parts = token.strip().split(".")
        if len(parts) != 3:
            return None
        payload_b64 = parts[1]
        padding = "=" * (-len(payload_b64) % 4)
        payload = json.loads(base64.urlsafe_b64decode(payload_b64 + padding).decode("utf-8"))
        exp = payload.get("exp")
        if exp:
            return float(exp) - time.time()
    except Exception:
        pass
    return None


def generate_dhan_access_token(client_id: str, pin: Optional[str], totp_key: Optional[str], existing_token: Optional[str] = None) -> Optional[str]:
    """
    Automatically obtains a valid Dhan Access Token:
    1. If an existing token is valid and has > 2 hours remaining, use it directly.
    2. If an existing token is valid and has <= 2 hours remaining, renew it via https://api.dhan.co/v2/RenewToken and persist to DB.
    3. If no valid token (or expired) and PIN + TOTP Secret Key are provided, generate a brand-new 24h token via
       https://auth.dhan.co/app/generateAccessToken and persist to DB.
    """
    import requests
    import pyotp

    # Check existing token validity first via JWT exp claim
    if client_id and existing_token and len(existing_token.strip()) > 30:
        token = existing_token.strip()
        rem_sec = _get_jwt_remaining_seconds(token)
        if rem_sec is not None and rem_sec > 7200:
            # More than 2 hours remaining — use directly without rotating
            return token
        elif rem_sec is None or rem_sec > 60:
            # Still active but nearing expiry — renew it and persist new token immediately
            try:
                resp = requests.get(
                    "https://api.dhan.co/v2/RenewToken",
                    headers={
                        "access-token": token,
                        "dhanClientId": client_id.strip(),
                        "Accept": "application/json",
                    },
                    timeout=10,
                )
                if resp.status_code == 200:
                    data = resp.json() if resp.content else {}
                    renewed = data.get("accessToken") or data.get("access_token") or data.get("token")
                    if renewed:
                        print(f"[Dhan Auto-Auth] Renewed 24h access token for client {client_id}.")
                        _persist_dhan_token_to_db(client_id, renewed)
                        return renewed
            except Exception as e:
                print(f"[Dhan Auto-Auth] Token renewal check notice: {e}")
            if rem_sec and rem_sec > 0:
                return token

    # Auto-generate fresh token using Client ID + PIN + TOTP Secret Key
    if client_id and pin and totp_key:
        try:
            clean_totp_secret = totp_key.strip().replace(" ", "")
            totp_code = pyotp.TOTP(clean_totp_secret).now()
            resp = requests.post(
                "https://auth.dhan.co/app/generateAccessToken",
                params={
                    "dhanClientId": client_id.strip(),
                    "pin": pin.strip(),
                    "totp": totp_code,
                },
                headers={"Accept": "application/json"},
                timeout=15,
            )
            if resp.status_code == 200:
                data = resp.json() if resp.content else {}
                new_token = data.get("accessToken") or data.get("access_token")
                if new_token:
                    print(f"[Dhan Auto-Auth] Generated fresh 24h access token via TOTP for client {client_id}.")
                    _persist_dhan_token_to_db(client_id, new_token)
                    return new_token
            print(f"[Dhan Auto-Auth] TOTP token generation returned HTTP {resp.status_code}: {resp.text}")
        except Exception as e:
            print(f"[Dhan Auto-Auth] Failed to auto-generate token via TOTP: {e}")

    return existing_token.strip() if (existing_token and len(existing_token.strip()) > 30) else None


def run_dhan_scraper(username: str, password_decrypted: str, pin_decrypted: Optional[str] = None, totp_key: Optional[str] = None, api_key: Optional[str] = None, api_secret: Optional[str] = None) -> List[dict]:
    """Scrapes holdings from Dhan using TOTP auto-token generation, official REST API / SDK, and Playwright fallback."""
    holdings = []

    access_token = generate_dhan_access_token(
        client_id=username,
        pin=pin_decrypted,
        totp_key=totp_key,
        existing_token=password_decrypted,
    )

    # Attempt official DhanHQ API v2 / SDK Connection
    if username and access_token and len(access_token) > 30:
        try:
            import requests
            from services.market_data import fetch_live_prices

            print(f"Attempting Dhan API v2 holdings fetch for client: {username}...")
            resp = requests.get(
                "https://api.dhan.co/v2/holdings",
                headers={
                    "access-token": access_token,
                    "Content-Type": "application/json",
                    "Accept": "application/json",
                },
                timeout=15,
            )
            data = []
            if resp.status_code == 200:
                payload = resp.json()
                data = payload.get("data", payload) if isinstance(payload, dict) else payload
            else:
                # Fallback to dhanhq SDK if installed
                from dhanhq import dhanhq, DhanContext
                dhan = dhanhq(DhanContext(username, access_token))
                sdk_resp = dhan.get_holdings()
                data = sdk_resp.get("data", sdk_resp) if isinstance(sdk_resp, dict) else sdk_resp

            if isinstance(data, list):
                for item in data:
                    # Normalize Dhan specific fields (totalQty, avgCostPrice, tradingSymbol)
                    norm_item = dict(item)
                    if "totalQty" in item and "quantity" not in norm_item:
                        norm_item["quantity"] = item.get("totalQty", 0)
                    if "avgCostPrice" in item and "avg_price" not in norm_item:
                        norm_item["avg_price"] = item.get("avgCostPrice", 0)
                    h = parse_generic_holding(norm_item, "Dhan")
                    if h and h["quantity"] > 0:
                        holdings.append(h)

                if holdings:
                    # Enrich with live LTPs from Yahoo Finance if Dhan holdings endpoint doesn't include live LTP
                    try:
                        live_map = fetch_live_prices([h["script"] for h in holdings])
                        for h in holdings:
                            lp = live_map.get(h["script"], {}).get("price", 0.0)
                            if lp and lp > 0:
                                h["ltp"] = lp
                                h["current_value"] = h["quantity"] * lp
                                h["pnl"] = h["current_value"] - (h["quantity"] * h["avg_price"])
                    except Exception:
                        pass
                    # Save Dhan_Holdings_Snapshot.csv in workspace root so Scan Local Imports preserves Dhan holdings
                    try:
                        import pandas as pd
                        workspace_root = os.path.dirname(BASE_DIR)
                        snap_rows = [
                            {
                                "Broker": "Dhan",
                                "Scrip": h["script"],
                                "Quantity": h["quantity"],
                                "Avg Price": h["avg_price"],
                                "LTP": h["ltp"],
                                "Current Value": h["current_value"],
                                "P&L": h["pnl"],
                            }
                            for h in holdings
                        ]
                        pd.DataFrame(snap_rows).to_csv(
                            os.path.join(workspace_root, "Dhan_Holdings_Snapshot.csv"), index=False
                        )
                    except Exception as e_csv:
                        print(f"Error saving Dhan_Holdings_Snapshot.csv: {e_csv}")

                    automation_states["dhan"]["status"] = "SUCCESS"
                    return holdings
        except Exception as e:
            print(f"Dhan API flow failed: {e}. Falling back to browser scraping...")

    # Fallback to Playwright UI Scraper
    cookie_path = get_cookie_path("dhan")
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context_args = {}
        if os.path.exists(cookie_path):
            context_args["storage_state"] = cookie_path
        context = browser.new_context(**context_args)
        page = context.new_page()
        
        try:
            page.goto("https://web.dhan.co/index/portfolio", timeout=30000)
            time.sleep(2)
            
            if "login" in page.url or page.locator("input[placeholder*='Mobile']").is_visible():
                page.goto("https://login.dhan.co/")
                time.sleep(2)
                
                page.fill("input[placeholder*='Mobile']", username)
                page.click("button[type='submit']")
                time.sleep(1)
                
                page.fill("input[type='password']", password_decrypted)
                page.click("button[type='submit']")
                time.sleep(2)
                
                otp = wait_for_otp("dhan")
                otp_input = page.locator("input[placeholder*='OTP']").first
                if otp_input.is_visible():
                    otp_input.fill(otp)
                    page.click("button[type='submit']")
                    time.sleep(3)
                    
                page.wait_for_url("**/portfolio", timeout=20000)
                context.storage_state(path=cookie_path)
                
            page.wait_for_selector(".holding-item, tr", timeout=15000)
            time.sleep(2)
            
            rows = page.locator("tr").all()
            for r in rows:
                cells = r.locator("td").all()
                if len(cells) >= 6:
                    scrip_text = cells[0].inner_text().strip()
                    if not scrip_text or scrip_text.lower() in ["total", "scrip", "symbol"]:
                        continue
                    try:
                        qty = float(cells[1].inner_text().replace(",", "").strip() or 0)
                        avg_price = float(cells[2].inner_text().replace(",", "").strip() or 0)
                        ltp = float(cells[3].inner_text().replace(",", "").strip() or 0)
                        cur_val = float(cells[4].inner_text().replace(",", "").strip() or 0)
                        pnl = float(cells[5].inner_text().replace(",", "").strip() or 0)
                        
                        holdings.append({
                            "broker": "Dhan",
                            "script": f"{scrip_text}-EQ" if not scrip_text.endswith("-EQ") else scrip_text,
                            "quantity": qty,
                            "avg_price": avg_price,
                            "ltp": ltp,
                            "current_value": cur_val,
                            "pnl": pnl
                        })
                    except Exception:
                        continue
                        
            automation_states["dhan"]["status"] = "SUCCESS"
        except Exception as e:
            automation_states["dhan"]["status"] = "FAILED"
            automation_states["dhan"]["error"] = str(e)
            print(f"Error scraping Dhan holdings: {e}")
        finally:
            browser.close()
            
    return holdings
