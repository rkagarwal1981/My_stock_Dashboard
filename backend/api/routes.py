import os
from fastapi import APIRouter, Depends, HTTPException, status, UploadFile, File
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session
from datetime import datetime
import io
import pandas as pd
from typing import List, Optional
from pydantic import BaseModel

from services.database import get_db, engine
from services.lifo_engine import compute_lifo_settlement, compute_fifo_settlement, calculate_xirr
from services.importer import scan_and_import_directory, import_file, SCAN_DIR, run_trade_pullers, reconcile_broker_holdings_snapshots
from services.market_data import fetch_live_prices, fetch_pe_info
from models.user import User
from models.credentials import BrokerCredentials
from models.transaction import Transaction
from models.holding import Holding
from models.import_history import ImportHistory
from models.audit_log import AuditLog
from models.comment import StockComment
from models.executed_order import ExecutedOrder
from models.target import TargetSetting
from models.target_category import TargetCategory
from models.sector_override import SectorAllocationOverride
from models.watchlist import WatchlistAction, WatchlistManualScript, WatchlistComment
from models.stock_research import StockNote, StockAttachment
from services.mutual_fund_engine import MutualFundEngine
import uuid
from fastapi.responses import FileResponse

from api.auth import (
    get_current_user,
    verify_password,
    get_password_hash,
    create_access_token,
    encrypt_value,
    decrypt_value
)

router = APIRouter()

mf_engine = MutualFundEngine()

# --- Auth Endpoints ---

class LoginRequest(BaseModel):
    username: str
    password: str

class RegisterRequest(BaseModel):
    username: str
    password: str

@router.post("/auth/login")
def login(req: LoginRequest, db: Session = Depends(get_db)):
    user = db.query(User).filter(User.username == req.username).first()
    if not user or not verify_password(req.password, user.hashed_password):
        # Log failed login attempt
        audit = AuditLog(
            category="LOGIN",
            description=f"Failed login attempt for username: {req.username}."
        )
        db.add(audit)
        db.commit()
        raise HTTPException(status_code=401, detail="Invalid username or password")
        
    # Log successful login
    audit = AuditLog(
        category="LOGIN",
        description=f"User {req.username} logged in successfully."
    )
    db.add(audit)
    db.commit()
    
    access_token = create_access_token(data={"sub": user.username})
    return {"access_token": access_token, "token_type": "bearer"}

@router.post("/auth/register")
def register(req: RegisterRequest, db: Session = Depends(get_db)):
    existing = db.query(User).filter(User.username == req.username).first()
    if existing:
        raise HTTPException(status_code=400, detail="Username already exists")
    
    hashed = get_password_hash(req.password)
    user = User(username=req.username, hashed_password=hashed)
    db.add(user)
    db.commit()
    return {"message": "User registered successfully"}

# --- Broker Credentials Endpoints ---

class CredentialsRequest(BaseModel):
    broker_name: str  # 'mstock', 'zerodha', 'dhan'
    username: str
    password: str
    pin: Optional[str] = None
    totp_key: Optional[str] = None
    api_key: Optional[str] = None
    api_secret: Optional[str] = None

@router.post("/credentials")
def save_credentials(req: CredentialsRequest, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    broker = req.broker_name.lower()
    if broker not in ["mstock", "mstock_ka", "zerodha", "dhan"]:
        raise HTTPException(status_code=400, detail="Invalid broker name")
        
    encrypted_user = encrypt_value(req.username)
    encrypted_pass = encrypt_value(req.password)
    encrypted_pin = encrypt_value(req.pin) if req.pin else None
    encrypted_totp = encrypt_value(req.totp_key) if req.totp_key else None
    encrypted_api_key = encrypt_value(req.api_key) if req.api_key else None
    encrypted_api_secret = encrypt_value(req.api_secret) if req.api_secret else None
    
    existing = db.query(BrokerCredentials).filter_by(user_id=current_user.id, broker_name=broker).first()
    
    if existing:
        existing.encrypted_username = encrypted_user
        existing.encrypted_password = encrypted_pass
        existing.encrypted_pin = encrypted_pin
        existing.encrypted_totp_key = encrypted_totp
        existing.encrypted_api_key = encrypted_api_key
        existing.encrypted_api_secret = encrypted_api_secret
    else:
        cred = BrokerCredentials(
            user_id=current_user.id,
            broker_name=broker,
            encrypted_username=encrypted_user,
            encrypted_password=encrypted_pass,
            encrypted_pin=encrypted_pin,
            encrypted_totp_key=encrypted_totp,
            encrypted_api_key=encrypted_api_key,
            encrypted_api_secret=encrypted_api_secret
        )
        db.add(cred)
        
    db.commit()
    
    audit = AuditLog(
        category="LOGIN",
        description=f"Credentials updated for broker: {broker}."
    )
    db.add(audit)
    db.commit()
    
    return {"message": f"Credentials saved for {broker}."}

@router.get("/credentials")
def get_credentials(current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    creds = db.query(BrokerCredentials).filter_by(user_id=current_user.id).all()
    # Decrypt only usernames, api_key to display, keep password/secret hidden/encrypted
    return [
        {
            "broker_name": c.broker_name,
            "username": decrypt_value(c.encrypted_username),
            "has_password": bool(c.encrypted_password),
            "has_pin": bool(c.encrypted_pin),
            "has_totp": bool(c.encrypted_totp_key),
            "api_key": decrypt_value(c.encrypted_api_key) if c.encrypted_api_key else "",
            "api_secret": "********" if c.encrypted_api_secret else "",
            "updated_at": c.updated_at
        } for c in creds
    ]

@router.post("/credentials/test")
def test_broker_credentials(req: CredentialsRequest, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    broker = req.broker_name.lower()
    if broker not in ["mstock", "mstock_ka", "dhan"]:
        raise HTTPException(status_code=400, detail="Only MStock, Mstock KA, and Dhan credentials testing is supported currently.")
        
    username = req.username
    password = req.password
    pin = req.pin
    totp_key = req.totp_key
    api_key = req.api_key
    
    # Resolve masked fields from DB if needed
    existing = db.query(BrokerCredentials).filter_by(user_id=current_user.id, broker_name=broker).first()
    
    if username == "********" or not username:
        if existing and existing.encrypted_username:
            username = decrypt_value(existing.encrypted_username)
        else:
            raise HTTPException(status_code=400, detail="Username / Client ID is required.")

    if broker == "dhan":
        if password == "********" or not password:
            password = decrypt_value(existing.encrypted_password) if (existing and existing.encrypted_password) else ""
        if pin == "********" or not pin:
            pin = decrypt_value(existing.encrypted_pin) if (existing and existing.encrypted_pin) else ""
        if totp_key == "********" or not totp_key:
            totp_key = decrypt_value(existing.encrypted_totp_key) if (existing and existing.encrypted_totp_key) else ""

        if not (pin and totp_key) and not password:
            raise HTTPException(
                status_code=400,
                detail="Provide either (6-Digit PIN + TOTP Secret Key) for automatic daily token generation, or an Access Token."
            )

        from automation.browser import generate_dhan_access_token
        import requests

        token = generate_dhan_access_token(
            client_id=username,
            pin=pin,
            totp_key=totp_key,
            existing_token=password
        )
        if not token:
            return {
                "status": "AUTH_ERROR",
                "message": "Dhan Token Generation FAILED: Please check your Client ID, 6-Digit PIN, and TOTP Secret Key."
            }

        # Verify token against Dhan v2 API
        try:
            resp = requests.get(
                "https://api.dhan.co/v2/holdings",
                headers={"access-token": token, "Accept": "application/json"},
                timeout=12
            )
            if resp.status_code in [200, 404]:
                # Persist the freshly generated token if existing record exists
                if existing:
                    existing.encrypted_password = encrypt_value(token)
                    db.commit()
                mode_msg = "Auto-generated fresh 24h token via PIN + TOTP" if (pin and totp_key) else "Verified active Access Token"
                return {
                    "status": "SUCCESS",
                    "message": f"Dhan Connection SUCCESSFUL! ({mode_msg})"
                }
            return {
                "status": "TOKEN_ERROR",
                "message": f"Dhan API rejected token (HTTP {resp.status_code}): {resp.text}"
            }
        except Exception as e:
            return {
                "status": "UNKNOWN_ERROR",
                "message": f"Error verifying Dhan token: {str(e)}"
            }
            
    if password == "********" or not password:
        if existing and existing.encrypted_password:
            password = decrypt_value(existing.encrypted_password)
        else:
            raise HTTPException(status_code=400, detail="Password is required.")
            
    if api_key == "********" or not api_key:
        if existing and existing.encrypted_api_key:
            api_key = decrypt_value(existing.encrypted_api_key)
        else:
            raise HTTPException(status_code=400, detail="API Key is required.")
            
    if totp_key == "********" or not totp_key:
        if existing and existing.encrypted_totp_key:
            totp_key = decrypt_value(existing.encrypted_totp_key)
        else:
            raise HTTPException(status_code=400, detail="TOTP Secret Key is required.")
            
    if not all([username, password, api_key, totp_key]):
        raise HTTPException(status_code=400, detail="All credential fields (Username, Password, API Key, TOTP Secret Key) are required to test connection.")
        
    try:
        import pyotp
        from tradingapi_a.mconnect import MConnect
        import tradingapi_a.exceptions as m_exceptions
        
        mconnect = MConnect(timeout=15)
        
        # 1. Login with username/password
        try:
            mconnect.login(username, password)
        except m_exceptions.MiraeException as e_login:
            msg = str(e_login)
            if "blocked" in msg.lower():
                return {
                    "status": "BLOCKED_ERROR",
                    "message": "Verification FAILED: Your account has been temporarily blocked due to multiple incorrect OTP attempts. Please wait 1 minute and try again."
                }
            elif "credentials" in msg.lower() or "invalid" in msg.lower() or "password" in msg.lower():
                return {
                    "status": "CREDENTIALS_ERROR",
                    "message": "Verification FAILED: Invalid Username or Password."
                }
            return {
                "status": "LOGIN_ERROR",
                "message": f"Verification FAILED (Login Error): {msg}"
            }
            
        # 2. Verify TOTP / Generate Session
        try:
            totp_code = pyotp.TOTP(totp_key.strip()).now()
        except Exception as e_totp_gen:
            return {
                "status": "TOTP_ERROR",
                "message": f"Verification FAILED: Invalid TOTP Secret Key format. Please ensure it is a valid base32 key. ({str(e_totp_gen)})"
            }
        try:
            mconnect.verify_totp(api_key, totp_code)
        except m_exceptions.MiraeException as e_totp:
            msg = str(e_totp)
            if "expired" in msg.lower() or "otp" in msg.lower():
                return {
                    "status": "TOTP_ERROR",
                    "message": "Verification FAILED: Invalid or expired TOTP code. Verify that the TOTP Secret Key is correct."
                }
            elif "api key" in msg.lower():
                return {
                    "status": "API_KEY_ERROR",
                    "message": "Verification FAILED: Invalid API Key."
                }
            return {
                "status": "TOTP_VERIFY_ERROR",
                "message": f"Verification FAILED (TOTP Verify): {msg}"
            }
        except m_exceptions.APIKeyException as e_ip:
            msg = str(e_ip)
            if "address" in msg.lower() or "ip" in msg.lower():
                return {
                    "status": "IP_ERROR",
                    "message": "API & TOTP Verified but IP Restricted: The public IP of this system is not matching the primary/secondary IP registered on your mStock Developer portal."
                }
            return {
                "status": "API_KEY_ERROR",
                "message": f"Verification FAILED (API Key Error): {msg}"
            }
        except Exception as e_verify:
            msg = str(e_verify)
            if "ip address" in msg.lower() or "matching" in msg.lower():
                return {
                    "status": "IP_ERROR",
                    "message": "API & TOTP Verified but IP Restricted: The public IP of this system is not matching the primary/secondary IP registered on your mStock Developer portal."
                }
            return {
                "status": "VERIFY_ERROR",
                "message": f"Verification FAILED during 2FA session handshake: {msg}"
            }
            
        # Try a quick test API call to ensure full access
        try:
            from datetime import datetime
            today = datetime.now().strftime("%Y-%m-%d")
            mconnect.get_trade_history(today, today)
        except m_exceptions.APIKeyException as e_ip:
            return {
                "status": "IP_ERROR",
                "message": "API & TOTP Verified but IP Restricted: The public IP of this system is not matching the primary/secondary IP registered on your mStock Developer portal."
            }
        except Exception:
            pass
            
        return {
            "status": "SUCCESS",
            "message": "API & TOTP verification SUCCESSFUL! Connection works perfectly."
        }
        
    except Exception as e:
        return {
            "status": "UNKNOWN_ERROR",
            "message": f"Unexpected error during connection test: {str(e)}"
        }

# --- Transaction Endpoints ---

@router.get("/transactions")
def get_transactions(
    broker: Optional[str] = None, 
    script: Optional[str] = None,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    query = db.query(Transaction)
    if broker:
        query = query.filter(Transaction.broker.ilike(broker))
    if script:
        query = query.filter(Transaction.script.ilike(f"%{script}%"))
        
    txs = query.order_by(Transaction.script, Transaction.transaction_date).all()
    return txs

@router.post("/transactions/scan")
def scan_directory(current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    try:
        # Load credentials, decrypt them, and pass to subprocess via environment variables
        creds = db.query(BrokerCredentials).filter_by(user_id=current_user.id).all()
        for c in creds:
            bname = c.broker_name.upper()
            os.environ[f"{bname}_USERNAME"] = decrypt_value(c.encrypted_username) or ""
            os.environ[f"{bname}_PASSWORD"] = decrypt_value(c.encrypted_password) or ""
            if c.encrypted_pin:
                os.environ[f"{bname}_PIN"] = decrypt_value(c.encrypted_pin) or ""
            if c.encrypted_totp_key:
                os.environ[f"{bname}_TOTP_KEY"] = decrypt_value(c.encrypted_totp_key) or ""
            if c.encrypted_api_key:
                os.environ[f"{bname}_API_KEY"] = decrypt_value(c.encrypted_api_key) or ""
            if c.encrypted_api_secret:
                os.environ[f"{bname}_API_SECRET"] = decrypt_value(c.encrypted_api_secret) or ""
                
        # Pull current executed orders from all brokers (MStock, Mstock_KA, Zerodha, Dhan)
        synced_orders = 0
        try:
            from services.order_book_tracker import sync_executed_orders
            synced_orders = sync_executed_orders(force=True)
        except Exception as ep:
            print("Error syncing current executed orders during scan:", ep)
            
        res = scan_and_import_directory(db)
        if isinstance(res, dict):
            res["synced_orders"] = synced_orders
        return res
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@router.post("/transactions/import-file")
async def import_uploaded_file(
    broker: str, 
    file: UploadFile = File(...), 
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    # Save the upload file temporarily
    temp_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "uploads")
    os.makedirs(temp_dir, exist_ok=True)
    temp_path = os.path.join(temp_dir, file.filename)
    
    with open(temp_path, "wb") as f:
        f.write(await file.read())
        
    try:
        count = import_file(db, temp_path, broker)
        return {"message": f"Successfully imported {count} transactions.", "filename": file.filename}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        # Clean up temporary file
        if os.path.exists(temp_path):
            os.remove(temp_path)

@router.get("/transactions/history")
def get_import_history(current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return db.query(ImportHistory).order_by(ImportHistory.import_date.desc()).all()

# --- LIFO Settlement Endpoints ---

@router.get("/settlement")
def get_settlement(current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    txs = db.query(Transaction).all()
    settlement = compute_lifo_settlement(txs)
    return settlement

@router.get("/settlement/export")
def export_settlement(
    format: str = "excel", 
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    txs = db.query(Transaction).all()
    settlement = compute_lifo_settlement(txs)
    
    # Format datetime objects to string dates to prevent pandas/numpy from crashing on datetime objects
    formatted_settlement = []
    for row in settlement:
        new_row = dict(row)
        if new_row.get("buy_date"):
            new_row["buy_date"] = new_row["buy_date"].strftime("%Y-%m-%d")
        if new_row.get("sell_date"):
            new_row["sell_date"] = new_row["sell_date"].strftime("%Y-%m-%d")
        formatted_settlement.append(new_row)
        
    df = pd.DataFrame(formatted_settlement)
    
    # Rename columns to match template headers
    if not df.empty:
        # Columns in dataframe: scrip, broker, buy_date, type, qty, price, sell_date, sum_of_qty, average_of_price, comment, pnl, holding_days, return_pct
        col_mapping = {
            "scrip": "Scrip",
            "buy_date": "Buy Date",
            "type": "Type",
            "qty": "Qty",
            "price": "Price",
            "sell_date": "Sell Date",
            "sum_of_qty": "Sum of Qty",
            "average_of_price": "Average of Price",
            "comment": "Comments",
            "pnl": "P&L",
            "holding_days": "Holding Days",
            "return_pct": "Return %"
        }
        df = df.rename(columns=col_mapping)
        # Reorder columns to match template
        cols_to_keep = ["Scrip", "Buy Date", "Type", "Qty", "Price", "Sell Date", "Sum of Qty", "Average of Price", "Comments", "P&L", "Holding Days", "Return %"]
        df = df[[c for c in cols_to_keep if c in df.columns]]
        
    if format.lower() == "csv":
        stream = io.StringIO()
        df.to_csv(stream, index=False)
        response = StreamingResponse(iter([stream.getvalue()]), media_type="text/csv")
        response.headers["Content-Disposition"] = "attachment; filename=LIFO_Settlement.csv"
        return response
    else:
        # Default to Excel
        output = io.BytesIO()
        with pd.ExcelWriter(output, engine='openpyxl') as writer:
            df.to_excel(writer, sheet_name='Output', index=False)
        output.seek(0)
        
        response = StreamingResponse(output, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        response.headers["Content-Disposition"] = "attachment; filename=LIFO_Settlement.xlsx"
        return response

@router.get("/holdings/export")
def export_holdings(
    format: str = "excel", 
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    holdings = db.query(Holding).all()

    def _norm_scrip(s: str) -> str:
        raw = str(s or "").strip().upper()
        return raw[:-3].strip() if raw.endswith("-EQ") else raw

    scrip_counts = {}
    for h in holdings:
        k = _norm_scrip(h.script)
        scrip_counts[k] = scrip_counts.get(k, 0) + 1

    # Format data for export
    export_data = []
    for h in holdings:
        # calculate P&L %
        cost = h.quantity * h.avg_price
        pnl_pct = (h.pnl / cost) * 100 if cost else 0.0

        # fetch latest tx
        latest_tx = db.query(Transaction).filter(
            Transaction.script == h.script,
            Transaction.broker == h.broker
        ).order_by(Transaction.transaction_date.desc(), Transaction.id.desc()).first()

        dip_pct = None
        latest_tx_date = None
        latest_tx_days = None
        latest_tx_type = None

        if latest_tx:
            tx_price = latest_tx.price
            if tx_price and tx_price > 0 and h.ltp is not None:
                dip_pct = ((h.ltp - tx_price) / tx_price) * 100
            
            latest_tx_date = latest_tx.transaction_date
            if latest_tx_date:
                today = datetime.now().date()
                tx_date = latest_tx_date.date()
                latest_tx_days = (today - tx_date).days
            
            latest_tx_type = "Buy" if latest_tx.buy_sell.upper() == "BUY" else "Sell"

        # format date for export
        date_str = latest_tx_date.strftime("%Y-%m-%d") if latest_tx_date else None

        export_data.append({
            "Broker": h.broker,
            "Script": h.script,
            "Count": scrip_counts.get(_norm_scrip(h.script), 1),
            "Quantity": h.quantity,
            "Avg Price": h.avg_price,
            "LTP": h.ltp,
            "Current Value": h.current_value,
            "P&L": h.pnl,
            "P&L %": pnl_pct,
            "Dip %age": dip_pct,
            "Date": date_str,
            "# of Days": latest_tx_days,
            "Type": latest_tx_type
        })
        
    df = pd.DataFrame(export_data)
    
    if format.lower() == "csv":
        stream = io.StringIO()
        df.to_csv(stream, index=False)
        response = StreamingResponse(iter([stream.getvalue()]), media_type="text/csv")
        response.headers["Content-Disposition"] = "attachment; filename=Live_Holdings.csv"
        return response
    else:
        # Default to Excel
        output = io.BytesIO()
        with pd.ExcelWriter(output, engine='openpyxl') as writer:
            df.to_excel(writer, sheet_name='Holdings', index=False)
        output.seek(0)
        
        response = StreamingResponse(output, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        response.headers["Content-Disposition"] = "attachment; filename=Live_Holdings.xlsx"
        return response

# --- Holdings Dashboard Endpoints ---

@router.get("/holdings")
def get_holdings(refresh_prices: bool = False, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    holdings = db.query(Holding).all()
    if not holdings:
        try:
            reconcile_broker_holdings_snapshots(db)
            holdings = db.query(Holding).all()
        except Exception as e:
            print(f"Error auto-syncing holdings on get_holdings: {e}")
        
    live_prices = {}
    if refresh_prices and holdings:
        # Fetch live prices from Yahoo Finance
        scrips = list(set(h.script for h in holdings))
        live_prices = fetch_live_prices(scrips)
        
        for h in holdings:
            if h.script in live_prices and live_prices[h.script]["price"] > 0:
                h.ltp = live_prices[h.script]["price"]
                h.current_value = h.quantity * h.ltp
                h.pnl = h.current_value - (h.quantity * h.avg_price)
        db.commit()
        
    # For each holding, fetch matching mutual funds details
    live_holdings_dicts = []
    for h in holdings:
        live_holdings_dicts.append({
            "script": h.script,
            "broker": h.broker,
            "quantity": h.quantity,
            "avg_price": h.avg_price,
            "ltp": h.ltp
        })
    mf_matches = mf_engine.get_matching_funds_for_holdings(live_holdings_dicts)

    # Pre-fetch all comments, targets, and transactions in bulk to eliminate N+1 query overhead
    scrips = list(set(h.script for h in holdings))
    
    # 1. Bulk load comments for active scrips
    all_comments = db.query(StockComment).filter(StockComment.script.in_(scrips)).order_by(StockComment.comment_date.desc()).all()
    comments_by_script = {}
    target_comments_by_script = {}
    for c in all_comments:
        if c.script not in comments_by_script:
            comments_by_script[c.script] = c
        if c.target_price is not None and c.script not in target_comments_by_script:
            target_comments_by_script[c.script] = c

    # 2. Bulk load target settings for active scrips
    all_targets = db.query(TargetSetting).filter(TargetSetting.script.in_(scrips)).order_by(TargetSetting.date.desc()).all()
    targets_by_script = {}
    for t in all_targets:
        if t.script not in targets_by_script:
            targets_by_script[t.script] = t

    # 3. Bulk load latest transactions for (script, broker)
    all_txs = db.query(Transaction).filter(Transaction.script.in_(scrips)).order_by(Transaction.transaction_date.desc(), Transaction.id.desc()).all()
    latest_tx_by_key = {}
    for tx in all_txs:
        key = (tx.script, tx.broker)
        if key not in latest_tx_by_key:
            latest_tx_by_key[key] = tx

    today = datetime.now().date()
    order_map = {"H": 0, "P": 1, "Q": 2, "J": 3, "HV": 4, "HS": 5, "IC": 6}

    result = []
    for h in holdings:
        latest_comment = comments_by_script.get(h.script)
        latest_target_setting = targets_by_script.get(h.script)
        
        tp = None
        target_type = None
        target_category = None
        target_comment = None
        target_bookmark = None
        
        if latest_target_setting:
            tp = latest_target_setting.target_price
            target_type = latest_target_setting.type
            target_category = latest_target_setting.category
            target_comment = latest_target_setting.comment
            target_bookmark = latest_target_setting.bookmark
        else:
            latest_target_comment = target_comments_by_script.get(h.script)
            tp = latest_target_comment.target_price if latest_target_comment else None
        
        dist = None
        if tp and h.ltp and h.ltp > 0 and tp > 0:
            if target_type == "Buy":
                dist = ((tp - h.ltp) / h.ltp) * 100
            elif target_type == "Sell":
                dist = ((h.ltp - tp) / tp) * 100
            else:
                dist = ((tp - h.ltp) / h.ltp) * 100
            
        latest_tx = latest_tx_by_key.get((h.script, h.broker))
        dip_pct = None
        latest_tx_date = None
        latest_tx_days = None
        latest_tx_type = None

        if latest_tx:
            tx_price = latest_tx.price
            if tx_price and tx_price > 0 and h.ltp is not None:
                dip_pct = ((h.ltp - tx_price) / tx_price) * 100
            
            latest_tx_date = latest_tx.transaction_date
            if latest_tx_date:
                tx_date = latest_tx_date.date()
                latest_tx_days = (today - tx_date).days
            
            latest_tx_type = "Buy" if latest_tx.buy_sell.upper() == "BUY" else "Sell"

        scrip_matches = mf_matches.get(h.script, [])
        scrip_matches.sort(key=lambda x: order_map.get(x["fund_code"], 99))
        
        cleaned_matches = []
        for m in scrip_matches:
            cleaned_matches.append({
                "fund_code": m["fund_code"],
                "fund_name": m["fund_name"],
                "mf_category": m.get("mf_category") or ("Value" if m["fund_code"] in ["HV", "HS", "IC"] else "Flexicap"),
                "latest_value": float(m["latest_value"]) if (pd.notna(m["latest_value"]) and m["latest_value"] == m["latest_value"]) else 0.0,
                "change_1m": float(m["change_1m"]) if (pd.notna(m["change_1m"]) and m["change_1m"] == m["change_1m"]) else 0.0,
                "change_1m_pct": float(m["change_1m_pct"]) if (pd.notna(m["change_1m_pct"]) and m["change_1m_pct"] == m["change_1m_pct"]) else 0.0,
                "change_2m": float(m["change_2m"]) if (pd.notna(m["change_2m"]) and m["change_2m"] == m["change_2m"]) else 0.0,
                "change_2m_pct": float(m["change_2m_pct"]) if (pd.notna(m["change_2m_pct"]) and m["change_2m_pct"] == m["change_2m_pct"]) else 0.0,
                "change_3m": float(m["change_3m"]) if (pd.notna(m["change_3m"]) and m["change_3m"] == m["change_3m"]) else 0.0,
                "change_3m_pct": float(m["change_3m_pct"]) if (pd.notna(m["change_3m_pct"]) and m["change_3m_pct"] == m["change_3m_pct"]) else 0.0,
                "trend_3m": m["trend_3m"],
                "portfolio_signal": m.get("portfolio_signal", "Active")
            })

        flexi_count = len(set(m["fund_code"] for m in cleaned_matches if m.get("mf_category") == "Flexicap" or m["fund_code"] in ["H", "P", "Q", "J"]))
        value_count = len(set(m["fund_code"] for m in cleaned_matches if m.get("mf_category") == "Value" or m["fund_code"] in ["HV", "HS", "IC"]))
        badge_parts = []
        if flexi_count > 0:
            badge_parts.append(f"F{flexi_count}")
        if value_count > 0:
            badge_parts.append(f"V{value_count}")
        mf_badge = "|".join(badge_parts) if badge_parts else None

        result.append({
            "id": h.id,
            "broker": h.broker,
            "script": h.script,
            "quantity": h.quantity,
            "avg_price": h.avg_price,
            "ltp": h.ltp,
            "current_value": h.current_value,
            "pnl": h.pnl,
            "last_updated": h.last_updated,
            "latest_comment_date": latest_comment.comment_date if latest_comment else None,
            "latest_comment_category": target_category or (latest_comment.category if latest_comment else None),
            "target_price": tp,
            "target_type": target_type,
            "target_comment": target_comment,
            "target_bookmark": target_bookmark,
            "distance_from_target": dist,
            "change_in_ltp_pct": live_prices[h.script]["change_pct"] if h.script in live_prices else 0.0,
            "dip_pct": dip_pct,
            "latest_tx_date": latest_tx_date,
            "latest_tx_days": latest_tx_days,
            "latest_tx_type": latest_tx_type,
            "mf_badge": mf_badge,
            "mf_flexi_count": flexi_count,
            "mf_value_count": value_count,
            "mutual_funds": cleaned_matches
        })
    return result


# --- Stock Summary Endpoint ---

@router.get("/stock/{scrip}")
def get_stock_summary(scrip: str, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    txs = db.query(Transaction).filter(Transaction.script == scrip).all()
    
    # Fetch live price & PE info
    live_prices = {}
    try:
        live_prices = fetch_live_prices([scrip])
    except Exception as e:
        print(f"Error fetching live prices: {e}")
        
    current_pe = None
    avg_pe_3y = None
    try:
        current_pe, avg_pe_3y = fetch_pe_info(scrip)
    except Exception as e:
        print(f"Error fetching PE info for {scrip}: {e}")

    # Helper function to sanitize float values (preventing NaN/Inf JSON issues)
    def clean_val(v):
        if v is None:
            return None
        import math
        import pandas as pd
        try:
            if pd.isna(v) or math.isnan(v) or math.isinf(v) or v != v:
                return None
            return float(v)
        except Exception:
            return None

    current_pe = clean_val(current_pe)
    avg_pe_3y = clean_val(avg_pe_3y)

    if not txs:
        # Fallback to holdings table data if no transaction history is found
        holding = db.query(Holding).filter(Holding.script == scrip).first()
        if not holding:
            raise HTTPException(status_code=404, detail="Stock not found in transactions or holdings")
            
        ltp = holding.avg_price
        if scrip in live_prices and live_prices[scrip]["price"] > 0:
            ltp = live_prices[scrip]["price"]
            
        current_value = holding.quantity * ltp
        unrealized_pnl = current_value - (holding.quantity * holding.avg_price)
        
        return {
            "scrip": scrip,
            "current_quantity": clean_val(holding.quantity) or 0.0,
            "avg_price": clean_val(holding.avg_price) or 0.0,
            "current_value": clean_val(current_value) or 0.0,
            "ltp": clean_val(ltp) or 0.0,
            "change_in_ltp_pct": clean_val(live_prices[scrip].get("change_pct")) if scrip in live_prices else 0.0,
            "unrealized_pnl": clean_val(unrealized_pnl) or 0.0,
            "realized_profit": 0.0,
            "realized_loss": 0.0,
            "broker_holdings": [{
                "broker": holding.broker,
                "quantity": clean_val(holding.quantity) or 0.0,
                "avg_price": clean_val(holding.avg_price) or 0.0,
                "current_value": clean_val(current_value) or 0.0,
                "pnl": clean_val(unrealized_pnl) or 0.0
            }],
            "timeline": [],
            "settlement_history": [],
            "xirr": 0.0,
            "current_pe": current_pe,
            "avg_pe_3y": avg_pe_3y,
            "highlight_date": None,
            "action_checked": False
        }
        
    settlement = compute_lifo_settlement(txs)
    
    # Calculate stats
    total_qty = 0.0
    total_cost = 0.0
    
    # Live holdings (unsettled buys)
    unsettled_buys = [r for r in settlement if r["comment"] == "Unsettled" and r["buy_date"] is not None]
    for b in unsettled_buys:
        total_qty += b["qty"]
        total_cost += b["qty"] * b["price"]
        
    avg_price = total_cost / total_qty if total_qty > 0 else 0.0
    
    # Fetch live price (fallback to Holding.ltp, then avg_price)
    holding_row = db.query(Holding).filter(Holding.script == scrip, Holding.ltp.isnot(None), Holding.ltp > 0).first()
    ltp = holding_row.ltp if holding_row else avg_price
    if scrip in live_prices and live_prices[scrip]["price"] > 0:
        ltp = live_prices[scrip]["price"]
    
    current_value = total_qty * ltp
    unrealized_pnl = current_value - total_cost
    
    # Realized profits/losses from settled matches
    realized_profit = 0.0
    realized_loss = 0.0
    for row in settlement:
        if row["pnl"] is not None:
            if row["pnl"] > 0:
                realized_profit += row["pnl"]
            else:
                realized_loss += abs(row["pnl"])
                
    # Broker-wise holdings
    broker_holdings = {}
    for b in unsettled_buys:
        br = b["broker"]
        if br not in broker_holdings:
            broker_holdings[br] = {"qty": 0.0, "cost": 0.0}
        broker_holdings[br]["qty"] += b["qty"]
        broker_holdings[br]["cost"] += b["qty"] * b["price"]
        
    broker_stats = []
    for br, data in broker_holdings.items():
        br_avg = data["cost"] / data["qty"] if data["qty"] > 0 else 0.0
        br_val = data["qty"] * ltp
        broker_stats.append({
            "broker": br,
            "quantity": clean_val(data["qty"]) or 0.0,
            "avg_price": clean_val(br_avg) or 0.0,
            "current_value": clean_val(br_val) or 0.0,
            "pnl": clean_val(br_val - data["cost"]) or 0.0
        })
        
    # Transaction timeline (grouped by date, buy_sell, broker)
    grouped_timeline = {}
    for t in txs:
        date_only = t.transaction_date.date()
        key = (date_only, t.buy_sell.upper(), t.broker)
        if key not in grouped_timeline:
            grouped_timeline[key] = {
                "date": datetime.combine(date_only, datetime.min.time()),
                "broker": t.broker,
                "buy_sell": t.buy_sell.upper(),
                "quantity": 0.0,
                "total_cost": 0.0,
                "exchanges": set(),
                "order_numbers": set()
            }
        g = grouped_timeline[key]
        g["quantity"] += t.quantity
        g["total_cost"] += t.price * t.quantity
        if t.exchange:
            g["exchanges"].add(t.exchange)
        if t.order_number:
            g["order_numbers"].add(t.order_number)

    timeline = []
    for key, g in grouped_timeline.items():
        qty = g["quantity"]
        price = g["total_cost"] / qty if qty > 0 else 0.0
        exchange_str = ", ".join(sorted(list(g["exchanges"]))) if g["exchanges"] else None
        order_str = ", ".join(sorted(list(g["order_numbers"]))) if g["order_numbers"] else ""
        timeline.append({
            "date": g["date"],
            "broker": g["broker"],
            "buy_sell": g["buy_sell"],
            "quantity": clean_val(qty) or 0.0,
            "price": clean_val(price) or 0.0,
            "exchange": exchange_str,
            "order_number": order_str
        })
    # Sort timeline by date desc
    timeline.sort(key=lambda x: x["date"], reverse=True)

    # Calculate XIRR cash flows
    cash_flows = []
    for t in txs:
        val = t.price * t.quantity
        if t.buy_sell.upper() == "BUY":
            cash_flows.append({"date": t.transaction_date, "amount": -val})
        elif t.buy_sell.upper() == "SELL":
            cash_flows.append({"date": t.transaction_date, "amount": val})
            
    if total_qty > 0:
        cash_flows.append({"date": datetime.now(), "amount": total_qty * ltp})
        
    xirr_val = calculate_xirr(cash_flows) * 100.0
    xirr_val = clean_val(xirr_val) or 0.0

    # Calculate highlight date for most recent open buy transaction using unified LIFO settlement (ignoring broker split)
    highlight_date = None
    highlight_broker = None
    highlight_price = None
    if unsettled_buys:
        most_recent_open_buy = max(unsettled_buys, key=lambda x: x["buy_date"])
        highlight_date = most_recent_open_buy["buy_date"].isoformat() if most_recent_open_buy["buy_date"] else None
        highlight_broker = most_recent_open_buy.get("broker")
        highlight_price = most_recent_open_buy.get("price")

    # Check action checked (expires in 24 hours)
    action_record = db.query(WatchlistAction).filter(
        WatchlistAction.script == scrip,
        WatchlistAction.section == 'section1'
    ).first()
    
    action_checked = False
    if action_record:
        time_diff = datetime.now() - action_record.checked_at.replace(tzinfo=None)
        if time_diff.total_seconds() < 24 * 60 * 60:
            action_checked = True
        else:
            db.delete(action_record)
            db.commit()

    # Mutual funds holding this stock + monthly holding history
    try:
        mf_matches = mf_engine.get_matching_funds_for_holdings([{"script": scrip}])
        stock_mf_funds = mf_matches.get(scrip, [])
        if any("month_values" not in f for f in stock_mf_funds):
            mf_engine._cached_match_index = None
            mf_matches = mf_engine.get_matching_funds_for_holdings([{"script": scrip}])
            stock_mf_funds = mf_matches.get(scrip, [])
        mf_months = mf_engine.get_available_months()
    except Exception:
        stock_mf_funds = []
        mf_months = []

    return {
        "scrip": scrip,
        "current_quantity": clean_val(total_qty) or 0.0,
        "avg_price": clean_val(avg_price) or 0.0,
        "highlight_date": highlight_date,
        "highlight_broker": highlight_broker,
        "highlight_price": clean_val(highlight_price),
        "action_checked": action_checked,
        "current_value": clean_val(current_value) or 0.0,
        "ltp": clean_val(ltp) or 0.0,
        "change_in_ltp_pct": clean_val(live_prices[scrip].get("change_pct")) if scrip in live_prices else 0.0,
        "unrealized_pnl": clean_val(unrealized_pnl) or 0.0,
        "realized_profit": clean_val(realized_profit) or 0.0,
        "realized_loss": clean_val(realized_loss) or 0.0,
        "broker_holdings": broker_stats,
        "timeline": timeline,
        "settlement_history": [
            {
                "scrip": r["scrip"],
                "broker": r["broker"],
                "buy_date": r["buy_date"],
                "type": r["type"],
                "qty": clean_val(r["qty"]),
                "price": clean_val(r["price"]),
                "sell_date": r["sell_date"],
                "sum_of_qty": clean_val(r["sum_of_qty"]),
                "average_of_price": clean_val(r["average_of_price"]),
                "comment": r["comment"],
                "pnl": clean_val(r["pnl"]),
                "holding_days": r["holding_days"],
                "return_pct": clean_val(r["return_pct"])
            }
            for r in settlement if r["pnl"] is not None
        ],
        "xirr": xirr_val,
        "current_pe": current_pe,
        "avg_pe_3y": avg_pe_3y,
        "mutual_funds": {
            "months": mf_months,
            "funds": stock_mf_funds
        }
    }


@router.get("/stock-summary-overview")
def get_stock_summary_overview(
    broker: Optional[str] = None,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Aggregated Stock Summary across all traded equity stocks till date.
    Supports Broker and Date Range filtering.
    LIFO settlement is computed on full broker history first so cost-basis matching
    remains accurate when a date range filter is applied to realized sells & txns.
    """
    from datetime import date as date_cls

    # Available brokers & global date bounds (unfiltered by broker/date for UI dropdowns)
    all_tx_meta = _apply_analytics_filters(db.query(Transaction.broker, Transaction.transaction_date), Transaction).all()
    all_hold_brokers = _apply_analytics_filters(db.query(Holding.broker), Holding).all()
    brokers_available = sorted(
        list(set([b for b, _ in all_tx_meta if b] + [b for (b,) in all_hold_brokers if b]))
    )
    all_dates = [d.date() for _, d in all_tx_meta if d is not None]
    global_min_date = min(all_dates).isoformat() if all_dates else None
    global_max_date = max(all_dates).isoformat() if all_dates else None

    # Parse optional date filters
    sd_filter = None
    ed_filter = None
    if start_date:
        try:
            sd_filter = date_cls.fromisoformat(start_date[:10])
        except Exception:
            sd_filter = None
    if end_date:
        try:
            ed_filter = date_cls.fromisoformat(end_date[:10])
        except Exception:
            ed_filter = None
    has_date_filter = (sd_filter is not None) or (ed_filter is not None)

    # 1. Fetch broker-filtered transactions (full history for accurate LIFO)
    tx_query = _apply_analytics_filters(db.query(Transaction), Transaction)
    if broker and broker.lower() not in ("all", ""):
        tx_query = tx_query.filter(Transaction.broker.ilike(broker))
    txs = tx_query.all()

    # 2. Fetch broker-filtered live holdings (for Active status, Current Value, Unrealized P&L)
    hold_query = _apply_analytics_filters(db.query(Holding), Holding)
    if broker and broker.lower() not in ("all", ""):
        hold_query = hold_query.filter(Holding.broker.ilike(broker))
    holdings = hold_query.all()

    holding_map: Dict[str, dict] = {}
    for h in holdings:
        qty = float(h.quantity or 0.0)
        if qty <= 0:
            continue
        scrip = h.script
        avg_p = float(h.avg_price or 0.0)
        ltp = float(h.ltp or 0.0)
        invested = qty * avg_p
        curr_val = float(h.current_value) if (h.current_value and float(h.current_value) > 0) else (qty * (ltp if ltp > 0 else avg_p))
        unreal = curr_val - invested

        if scrip not in holding_map:
            holding_map[scrip] = {
                "current_qty": 0.0,
                "invested_value": 0.0,
                "current_value": 0.0,
                "unrealized_pnl": 0.0,
                "ltp": 0.0,
                "brokers": set(),
            }
        hm = holding_map[scrip]
        hm["current_qty"] += qty
        hm["invested_value"] += invested
        hm["current_value"] += curr_val
        hm["unrealized_pnl"] += unreal
        if ltp > 0:
            hm["ltp"] = ltp
        if h.broker:
            hm["brokers"].add(h.broker)

    # 3. Compute LIFO settlement on full broker history, then aggregate settled rows within date range
    #    and unsettled buys (for LIFO Unrealized P&L matching /api/stock-summary/{scrip})
    settlement = compute_lifo_settlement(txs)
    settled_map: Dict[str, dict] = {}
    unsettled_buys_map: Dict[str, dict] = {}
    for row in settlement:
        if row.get("comment") == "Unsettled" and row.get("buy_date") is not None:
            scrip = row["scrip"]
            u_qty = float(row.get("qty") or 0.0)
            u_price = float(row.get("price") or 0.0)
            if u_qty > 0:
                if scrip not in unsettled_buys_map:
                    unsettled_buys_map[scrip] = {"qty": 0.0, "cost": 0.0}
                unsettled_buys_map[scrip]["qty"] += u_qty
                unsettled_buys_map[scrip]["cost"] += u_qty * u_price
            continue

        if row.get("pnl") is None or row.get("sell_date") is None:
            continue
        s_dt = row["sell_date"]
        if isinstance(s_dt, str):
            s_dt = datetime.fromisoformat(s_dt)
        s_date = s_dt.date() if isinstance(s_dt, datetime) else s_dt

        if sd_filter and s_date < sd_filter:
            continue
        if ed_filter and s_date > ed_filter:
            continue

        scrip = row["scrip"]
        if scrip not in settled_map:
            settled_map[scrip] = {
                "realized_pnl": 0.0,
                "settled_buy_cost": 0.0,
                "settled_cycles": 0,
                "win_cycles": 0,
                "holding_days_sum": 0.0,
                "holding_days_count": 0,
                "brokers": set(),
            }
        sm = settled_map[scrip]
        pnl_val = float(row["pnl"])
        qty_val = float(row.get("qty") or row.get("sum_of_qty") or 0.0)
        buy_p = float(row.get("price") or 0.0)

        sm["realized_pnl"] += pnl_val
        sm["settled_buy_cost"] += buy_p * qty_val
        sm["settled_cycles"] += 1
        if pnl_val > 0:
            sm["win_cycles"] += 1
        if row.get("holding_days") is not None:
            sm["holding_days_sum"] += float(row["holding_days"])
            sm["holding_days_count"] += 1
        if row.get("broker"):
            sm["brokers"].add(row["broker"])

    # 4. Aggregate transaction counts & buy/sell volumes within date range
    tx_map: Dict[str, dict] = {}
    for t in txs:
        if not t.transaction_date:
            continue
        t_date = t.transaction_date.date()
        if sd_filter and t_date < sd_filter:
            continue
        if ed_filter and t_date > ed_filter:
            continue

        scrip = t.script
        bs = (t.buy_sell or "").upper()
        if bs not in ("BUY", "SELL"):
            continue

        if scrip not in tx_map:
            tx_map[scrip] = {
                "buy_sessions": set(),
                "sell_sessions": set(),
                "raw_buy_count": 0,
                "raw_sell_count": 0,
                "buy_value": 0.0,
                "sell_value": 0.0,
                "first_date": t_date,
                "last_date": t_date,
                "brokers": set(),
            }
        tm = tx_map[scrip]
        val = float(t.quantity or 0.0) * float(t.price or 0.0)
        session_key = (t.broker or "", t_date)
        if bs == "BUY":
            tm["buy_sessions"].add(session_key)
            tm["raw_buy_count"] += 1
            tm["buy_value"] += val
        else:
            tm["sell_sessions"].add(session_key)
            tm["raw_sell_count"] += 1
            tm["sell_value"] += val

        if t_date < tm["first_date"]:
            tm["first_date"] = t_date
        if t_date > tm["last_date"]:
            tm["last_date"] = t_date
        if t.broker:
            tm["brokers"].add(t.broker)

    # 5. Build stock universe
    if has_date_filter:
        all_scrips = sorted(list(set(tx_map.keys()) | set(settled_map.keys())))
    else:
        all_scrips = sorted(list(set(tx_map.keys()) | set(settled_map.keys()) | set(holding_map.keys())))

    stocks = []
    tot_active = 0
    tot_inactive = 0
    tot_buy_txns = 0
    tot_sell_txns = 0
    tot_curr_val = 0.0
    tot_inv_val = 0.0
    tot_realized = 0.0
    tot_settled_cost = 0.0
    tot_unrealized = 0.0
    profitable_stocks = 0
    settled_stocks = 0

    for scrip in all_scrips:
        hm = holding_map.get(scrip)
        sm = settled_map.get(scrip)
        tm = tx_map.get(scrip)

        is_active = hm is not None and hm["current_qty"] > 0
        if is_active:
            tot_active += 1
        else:
            tot_inactive += 1

        if is_active:
            ub = unsettled_buys_map.get(scrip)
            if ub and ub["qty"] > 0:
                # Match Stock Detail page (/api/stock-summary/{scrip}) LIFO Unrealized P&L
                ltp_val = hm["ltp"] if hm["ltp"] > 0 else (hm["current_value"] / hm["current_qty"] if hm["current_qty"] > 0 else 0.0)
                curr_qty = round(ub["qty"], 2)
                inv_val = round(ub["cost"], 2)
                curr_val = round(ub["qty"] * ltp_val, 2)
                unreal_pnl = round(curr_val - inv_val, 2)
            else:
                # Fallback to broker live holding if no imported LIFO buy history exists (e.g. pre-2025 lots)
                curr_qty = round(hm["current_qty"], 2)
                inv_val = round(hm["invested_value"], 2)
                curr_val = round(hm["current_value"], 2)
                unreal_pnl = round(hm["unrealized_pnl"], 2)
            unreal_pct = round((unreal_pnl / inv_val) * 100.0, 2) if inv_val > 0 else None
        else:
            curr_val = 0.0
            inv_val = 0.0
            curr_qty = 0.0
            unreal_pnl = 0.0
            unreal_pct = None

        buy_txns = len(tm["buy_sessions"]) if tm else 0
        sell_txns = len(tm["sell_sessions"]) if tm else 0
        total_txns = buy_txns + sell_txns
        raw_txns = (tm["raw_buy_count"] + tm["raw_sell_count"]) if tm else 0
        buy_val = round(tm["buy_value"], 2) if tm else 0.0
        sell_val = round(tm["sell_value"], 2) if tm else 0.0

        real_pnl = round(sm["realized_pnl"], 2) if sm else 0.0
        settled_cost = round(sm["settled_buy_cost"], 2) if sm else 0.0
        settled_cycles = sm["settled_cycles"] if sm else 0
        win_cycles = sm["win_cycles"] if sm else 0
        ret_pct = round((real_pnl / settled_cost) * 100.0, 2) if settled_cost > 0 else None
        win_rate = round((win_cycles / settled_cycles) * 100.0, 1) if settled_cycles > 0 else None
        avg_hold = (
            round(sm["holding_days_sum"] / sm["holding_days_count"], 1)
            if (sm and sm["holding_days_count"] > 0)
            else None
        )

        brokers_set = set()
        if hm:
            brokers_set.update(hm["brokers"])
        if sm:
            brokers_set.update(sm["brokers"])
        if tm:
            brokers_set.update(tm["brokers"])

        tot_buy_txns += buy_txns
        tot_sell_txns += sell_txns
        tot_curr_val += curr_val
        tot_inv_val += inv_val
        tot_realized += real_pnl
        tot_settled_cost += settled_cost
        tot_unrealized += unreal_pnl
        if settled_cycles > 0:
            settled_stocks += 1
            if real_pnl > 0:
                profitable_stocks += 1

        display_name = scrip[:-3] if scrip.upper().endswith("-EQ") else scrip

        stocks.append({
            "script": scrip,
            "display_name": display_name,
            "status": "Active" if is_active else "Inactive",
            "brokers": sorted(list(brokers_set)),
            "current_qty": curr_qty,
            "current_value": curr_val,
            "invested_value": inv_val,
            "buy_txn_count": buy_txns,
            "sell_txn_count": sell_txns,
            "total_txn_count": total_txns,
            "raw_txn_count": raw_txns,
            "buy_value": buy_val,
            "sell_value": sell_val,
            "realized_pnl": real_pnl,
            "settled_buy_cost": settled_cost,
            "return_pct": ret_pct,
            "settled_cycles": settled_cycles,
            "win_cycles": win_cycles,
            "win_rate_pct": win_rate,
            "avg_holding_days": avg_hold,
            "unrealized_pnl": unreal_pnl,
            "unrealized_pnl_pct": unreal_pct,
            "total_pnl": round(real_pnl + unreal_pnl, 2),
            "first_trade_date": tm["first_date"].isoformat() if tm else None,
            "last_trade_date": tm["last_date"].isoformat() if tm else None,
        })

    # Default sort: most actively traded stocks first, then highest absolute realized P&L
    stocks.sort(key=lambda r: (r["total_txn_count"], abs(r["realized_pnl"]), r["current_value"]), reverse=True)

    weighted_ret_pct = round((tot_realized / tot_settled_cost) * 100.0, 2) if tot_settled_cost > 0 else 0.0
    unreal_total_pct = round((tot_unrealized / tot_inv_val) * 100.0, 2) if tot_inv_val > 0 else 0.0

    return {
        "stocks": stocks,
        "summary": {
            "total_stocks": len(stocks),
            "active_stocks": tot_active,
            "inactive_stocks": tot_inactive,
            "total_txns": tot_buy_txns + tot_sell_txns,
            "total_buy_txns": tot_buy_txns,
            "total_sell_txns": tot_sell_txns,
            "total_current_value": round(tot_curr_val, 2),
            "total_invested_value": round(tot_inv_val, 2),
            "total_realized_pnl": round(tot_realized, 2),
            "total_settled_buy_cost": round(tot_settled_cost, 2),
            "weighted_return_pct": weighted_ret_pct,
            "total_unrealized_pnl": round(tot_unrealized, 2),
            "unrealized_pnl_pct": unreal_total_pct,
            "combined_pnl": round(tot_realized + tot_unrealized, 2),
            "profitable_stocks": profitable_stocks,
            "settled_stocks": settled_stocks,
            "stock_win_rate_pct": round((profitable_stocks / settled_stocks) * 100.0, 1) if settled_stocks > 0 else 0.0,
        },
        "brokers_available": brokers_available,
        "min_date": global_min_date,
        "max_date": global_max_date,
    }


# --- Analytics Dashboard Endpoint ---

@router.get("/analytics")
def get_analytics(current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    txs = db.query(Transaction).all()
    settlement = compute_lifo_settlement(txs)
    holdings = db.query(Holding).all()
    
    # 1. Portfolio Allocation
    allocation = []
    total_val = sum(h.current_value for h in holdings)
    for h in holdings:
        if h.quantity > 0:
            allocation.append({
                "name": h.script,
                "value": h.current_value,
                "pct": (h.current_value / total_val * 100) if total_val > 0 else 0.0
            })
            
    # Sort allocation by value desc
    allocation.sort(key=lambda x: x["value"], reverse=True)
    
    # 2. Broker Allocation
    broker_alloc = {}
    for h in holdings:
        broker_alloc[h.broker] = broker_alloc.get(h.broker, 0.0) + h.current_value
    broker_allocation = [{"name": k, "value": v} for k, v in broker_alloc.items()]
    
    # 3. Monthly Profit/Loss (Realized)
    monthly_pnl = {}
    for row in settlement:
        if row["pnl"] is not None and row["sell_date"] is not None:
            # key as 'YYYY-MM'
            month_key = row["sell_date"].strftime("%Y-%m")
            monthly_pnl[month_key] = monthly_pnl.get(month_key, 0.0) + row["pnl"]
            
    monthly_stats = [{"month": k, "pnl": v} for k, v in sorted(monthly_pnl.items())]
    
    # 4. Top Gainers & Losers (Unrealized P&L)
    gainers_losers = []
    for h in holdings:
        gainers_losers.append({
            "scrip": h.script,
            "pnl": h.pnl,
            "pnl_pct": (h.pnl / (h.quantity * h.avg_price) * 100) if h.avg_price > 0 else 0.0
        })
        
    gainers = sorted([x for x in gainers_losers if x["pnl"] > 0], key=lambda x: x["pnl"], reverse=True)[:5]
    losers = sorted([x for x in gainers_losers if x["pnl"] < 0], key=lambda x: x["pnl"])[:5]
    
    # 5. Holding Duration Analysis
    duration_stats = {"1-30 days": 0, "31-90 days": 0, "91-180 days": 0, "180+ days": 0}
    for row in settlement:
        if row["holding_days"] is not None:
            d = row["holding_days"]
            if d <= 30:
                duration_stats["1-30 days"] += 1
            elif d <= 90:
                duration_stats["31-90 days"] += 1
            elif d <= 180:
                duration_stats["91-180 days"] += 1
            else:
                duration_stats["180+ days"] += 1
                
    holding_duration = [{"range": k, "count": v} for k, v in duration_stats.items()]
    
    # Summary Cards
    total_investment = sum(h.quantity * h.avg_price for h in holdings)
    total_market_value = total_val
    unrealized_pnl = total_market_value - total_investment
    realized_pnl = sum(r["pnl"] for r in settlement if r["pnl"] is not None)
    
    return {
        "summary": {
            "total_investment": total_investment,
            "total_market_value": total_market_value,
            "unrealized_pnl": unrealized_pnl,
            "realized_pnl": realized_pnl
        },
        "portfolio_allocation": allocation,
        "broker_allocation": broker_allocation,
        "monthly_pnl": monthly_stats,
        "gainers": gainers,
        "losers": losers,
        "holding_duration": holding_duration
    }

# --- Audit Logs Endpoint ---

@router.get("/logs")
def get_audit_logs(category: Optional[str] = None, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    query = db.query(AuditLog)
    if category:
        query = query.filter_by(category=category)
    return query.order_by(AuditLog.timestamp.desc()).all()

# --- Interactive Automation Endpoints ---

from fastapi import BackgroundTasks
from automation.browser import automation_states, run_zerodha_scraper, run_mstock_scraper, run_dhan_scraper

class OtpRequest(BaseModel):
    otp: str

def bg_scrape(broker: str, cred_id: int, db_session_factory):
    db = db_session_factory()
    try:
        automation_states[broker]["status"] = "SCRAPING"
        automation_states[broker]["error"] = None
        
        cred = db.query(BrokerCredentials).filter_by(id=cred_id).first()
        if not cred:
            raise ValueError("Credentials not found")
            
        username = decrypt_value(cred.encrypted_username)
        password = decrypt_value(cred.encrypted_password)
        pin = decrypt_value(cred.encrypted_pin) if cred.encrypted_pin else None
        totp_key = decrypt_value(cred.encrypted_totp_key) if cred.encrypted_totp_key else None
        api_key = decrypt_value(cred.encrypted_api_key) if cred.encrypted_api_key else None
        api_secret = decrypt_value(cred.encrypted_api_secret) if cred.encrypted_api_secret else None
        
        if broker == "zerodha":
            holdings = run_zerodha_scraper(username, password, pin, totp_key, api_key, api_secret)
        elif broker in ["mstock", "mstock_ka"]:
            holdings = run_mstock_scraper(username, password, pin, totp_key, api_key, api_secret, broker=broker)
        elif broker == "dhan":
            from automation.browser import generate_dhan_access_token
            fresh_token = generate_dhan_access_token(
                client_id=username,
                pin=pin,
                totp_key=totp_key,
                existing_token=password,
            )
            if fresh_token and fresh_token != password:
                cred.encrypted_password = encrypt_value(fresh_token)
                db.commit()
                password = fresh_token
            holdings = run_dhan_scraper(username, password, pin, totp_key, api_key, api_secret)
        else:
            holdings = []

        # Sync current executed orders and local directory imports without running historical Console scrapers
        try:
            from services.order_book_tracker import sync_executed_orders
            sync_executed_orders(force=True)
            scan_and_import_directory(db)
        except Exception as e_tr:
            print(f"Error syncing current orders during {broker} scrape: {e_tr}")
            
        if automation_states[broker]["status"] == "SUCCESS" and holdings:
            # Clear previous holdings for this broker (using exact database capitalization)
            broker_mapping = {"mstock": "MStock", "mstock_ka": "Mstock_KA", "zerodha": "Zerodha", "dhan": "Dhan"}
            db_broker = broker_mapping.get(broker.lower(), broker.capitalize())
            db.query(Holding).filter(Holding.broker == db_broker).delete()
            for h in holdings:
                db_holding = Holding(
                    broker=h["broker"],
                    script=h["script"],
                    quantity=h["quantity"],
                    avg_price=h["avg_price"],
                    ltp=h["ltp"],
                    current_value=h["current_value"],
                    pnl=h["pnl"]
                )
                db.add(db_holding)
            db.commit()
            
            audit = AuditLog(
                category="REFRESH",
                description=f"Successfully synchronized holdings for {broker.capitalize()}. Total rows: {len(holdings)}."
            )
            db.add(audit)
            db.commit()
    except Exception as e:
        automation_states[broker]["status"] = "FAILED"
        automation_states[broker]["error"] = str(e)
        
        audit = AuditLog(
            category="SYSTEM_ERROR",
            description=f"Holdings synchronization failed for {broker.capitalize()}: {str(e)}"
        )
        db.add(audit)
        db.commit()
    finally:
        db.close()

@router.post("/automation/scrape/{broker}")
def trigger_scrape(
    broker: str, 
    background_tasks: BackgroundTasks, 
    current_user: User = Depends(get_current_user), 
    db: Session = Depends(get_db)
):
    broker = broker.lower()
    if broker not in ["mstock", "mstock_ka", "zerodha", "dhan"]:
        raise HTTPException(status_code=400, detail="Invalid broker")
        
    cred = db.query(BrokerCredentials).filter_by(user_id=current_user.id, broker_name=broker).first()
    if not cred:
        raise HTTPException(status_code=400, detail=f"No credentials configured for {broker}")
        
    # Run in background task to avoid blocking API thread
    from services.database import SessionLocal
    background_tasks.add_task(bg_scrape, broker, cred.id, SessionLocal)
    return {"message": f"Scrape triggered for {broker}."}

@router.get("/automation/status/{broker}")
def get_automation_status(broker: str, current_user: User = Depends(get_current_user)):
    broker = broker.lower()
    if broker not in automation_states:
        raise HTTPException(status_code=400, detail="Invalid broker")
    return automation_states[broker]

@router.post("/automation/otp/{broker}")
def submit_otp(broker: str, req: OtpRequest, current_user: User = Depends(get_current_user)):
    broker = broker.lower()
    if broker not in automation_states:
        raise HTTPException(status_code=400, detail="Invalid broker")
    
    automation_states[broker]["otp"] = req.otp
    return {"message": f"OTP submitted for {broker}."}


# --- Comments Endpoints ---

class CommentCreateRequest(BaseModel):
    script: str
    category: str
    comment_text: str
    target_price: Optional[float] = None

@router.get("/comments/{scrip}")
def get_comments(scrip: str, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    comments = db.query(StockComment).filter(StockComment.script == scrip).order_by(StockComment.comment_date.desc()).all()
    return comments

@router.post("/comments")
def add_comment(req: CommentCreateRequest, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    comment = StockComment(
        script=req.script,
        category=req.category,
        comment_text=req.comment_text,
        target_price=req.target_price
    )
    db.add(comment)
    db.commit()
    db.refresh(comment)
    
    # Audit log entry for adding comment
    audit = AuditLog(
        category="COMMENT",
        description=f"Added comment for {req.script} (Category: {req.category}, Target Price: {req.target_price or 'N/A'})."
    )
    db.add(audit)
    db.commit()
    return comment

@router.delete("/comments/{comment_id}")
def delete_comment(comment_id: int, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    comment = db.query(StockComment).filter(StockComment.id == comment_id).first()
    if not comment:
        raise HTTPException(status_code=404, detail="Comment not found")
    
    # Audit log entry for deleting comment
    audit = AuditLog(
        category="COMMENT",
        description=f"Deleted comment ID {comment_id} for {comment.script}."
    )
    db.delete(comment)
    db.add(audit)
    db.commit()
    return {"message": "Comment deleted successfully"}


# --- Executed Orders Endpoints ---

@router.get("/executed-orders")
def get_executed_orders(current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    from datetime import datetime, time
    today_start = datetime.combine(datetime.now().date(), time.min)
    orders = db.query(ExecutedOrder).filter(ExecutedOrder.execution_time >= today_start).order_by(ExecutedOrder.execution_time.desc()).all()
    if not orders:
        return []
        
    # Batch update LTPs on the fly
    scrips = list(set(o.script for o in orders))
    live_prices = {}
    try:
        live_prices = fetch_live_prices(scrips)
    except Exception as ep:
        print(f"Error fetching live prices in routes.py: {ep}")

    # Commit updates to database so that they are saved
    for o in orders:
        if o.script in live_prices and live_prices[o.script]["price"] > 0:
            o.ltp = live_prices[o.script]["price"]
            if o.buy_sell == "BUY":
                o.pnl = (o.ltp - o.price) * o.quantity
                o.pnl_pct = ((o.ltp - o.price) / o.price * 100) if o.price > 0 else 0.0
            else:
                o.pnl = (o.price - o.ltp) * o.quantity
                o.pnl_pct = ((o.price - o.ltp) / o.price * 100) if o.price > 0 else 0.0
    db.commit()

    return [
        {
            "id": o.id,
            "broker": o.broker,
            "script": o.script,
            "buy_sell": o.buy_sell,
            "quantity": o.quantity,
            "price": o.price,
            "ltp": o.ltp,
            "amount": o.amount,
            "pnl": o.pnl,
            "pnl_pct": o.pnl_pct,
            "order_id": o.order_id,
            "execution_time": o.execution_time,
            "last_updated": o.last_updated
        }
        for o in orders
    ]


# --- Mutual Fund Endpoints ---

def safe_float(v) -> float:
    if pd.isna(v) or v is None:
        return 0.0
    try:
        s = str(v).strip().replace('%', '')
        return float(s)
    except ValueError:
        return 0.0

@router.get("/mutual-funds/summary")
def get_mutual_funds_summary(
    current_user: User = Depends(get_current_user)
):
    try:
        return mf_engine.get_summary()
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@router.get("/mutual-funds/data")
def get_mutual_funds_data(
    fund_code: Optional[str] = None,
    category: Optional[str] = None,
    month: Optional[str] = None,
    stock: Optional[str] = None,
    current_user: User = Depends(get_current_user)
):
    try:
        df = mf_engine.get_raw_dataframe()
        if fund_code and fund_code != "ALL":
            df = df[df["Fund Code"] == fund_code]
        if category and category != "ALL":
            df = df[df["MF Category"] == category]
        if month:
            df = df[df["Month"] == month]
        if stock:
            df = df[df["Stock Name"].str.contains(stock, case=False) | df["Stock Name.1"].str.contains(stock, case=False)]
        
        # Convert df to dictionary to return
        records = []
        for _, r in df.iterrows():
            records.append({
                "mutual_fund": r.get("Mutual Fund"),
                "fund_code": r.get("Fund Code"),
                "mf_category": r.get("MF Category"),
                "month": r.get("Month"),
                "isin": r.get("ISIN"),
                "stock_name": r.get("Stock Name"),
                "industry": r.get("Industry"),
                "quantity": int(r.get("Quantity")) if pd.notna(r.get("Quantity")) else 0,
                "pct_nav": safe_float(r.get("% to NAV")),
                "symbol": r.get("Stock Name.1") if pd.notna(r.get("Stock Name.1")) else None,
                "ltp": float(r.get("LTP")) if pd.notna(r.get("LTP")) else 0.0,
                "value_crore": float(r.get("Holding Value Crore")) if pd.notna(r.get("Holding Value Crore")) else 0.0
            })
        return records
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@router.get("/mutual-funds/analytics")
def get_mutual_funds_analytics(
    fund_code: Optional[str] = None,
    category: Optional[str] = None,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    try:
        analytics = mf_engine.compute_analytics(fund_code, category=category)
        
        # Load live holdings to map current holding value
        live_holdings = db.query(Holding).all()
        live_by_isin = {}
        live_by_symbol = {}
        live_by_name = {}

        for h in live_holdings:
            val = float(h.current_value) if (h.current_value is not None and h.current_value > 0) else (float(h.quantity) * float(h.ltp or h.avg_price or 0.0))
            scrip = h.script[:-3] if h.script.endswith("-EQ") else h.script
            clean_scrip = scrip.strip().upper()
            live_by_symbol[clean_scrip] = live_by_symbol.get(clean_scrip, 0.0) + val
            live_by_symbol[h.script.strip().upper()] = live_by_symbol.get(h.script.strip().upper(), 0.0) + val
            norm_name = mf_engine._normalize_name(clean_scrip)
            if norm_name:
                live_by_name[norm_name] = live_by_name.get(norm_name, 0.0) + val

        # Handle NaN values and attach live current_value and count
        for a in analytics:
            if isinstance(a["pct_nav"], list):
                a["pct_nav"] = [safe_float(v) for v in a["pct_nav"]]
            else:
                a["pct_nav"] = safe_float(a["pct_nav"])
            
            # Helper check function for pandas nan values
            def check_val(x) -> float:
                if pd.isna(x) or x != x:
                    return 0.0
                return float(x)

            def clean_str(s) -> Optional[str]:
                if pd.isna(s) or s is None or s != s:
                    return None
                return str(s)

            sym_str = clean_str(a.get("symbol"))
            isin_str = clean_str(a.get("isin"))
            stock_str = clean_str(a.get("stock_name"))
            
            a["symbol"] = sym_str
            a["isin"] = isin_str
            a["stock_name"] = stock_str
            a["industry"] = clean_str(a.get("industry"))
            a["mf_category"] = clean_str(a.get("mf_category"))
            a["count"] = int(a.get("count", 1))

            # Match live holding value
            sym_key = sym_str.upper().strip() if sym_str else ""
            isin_key = isin_str.upper().strip() if isin_str else ""
            name_norm = mf_engine._normalize_name(stock_str or "")
            
            matched_live_val = 0.0
            if isin_key and isin_key in live_by_isin:
                matched_live_val = live_by_isin[isin_key]
            elif sym_key and sym_key in live_by_symbol:
                matched_live_val = live_by_symbol[sym_key]
            elif name_norm and name_norm in live_by_name:
                matched_live_val = live_by_name[name_norm]
                
            a["current_value"] = round(matched_live_val, 2)

            a["latest_quantity"] = check_val(a["latest_quantity"])
            a["latest_value_crore"] = check_val(a["latest_value_crore"])
            a["latest_ltp"] = check_val(a["latest_ltp"])
            
            a["change_1m_crore"] = check_val(a["change_1m_crore"])
            a["change_1m_pct"] = check_val(a["change_1m_pct"])
            a["change_2m_crore"] = check_val(a["change_2m_crore"])
            a["change_2m_pct"] = check_val(a["change_2m_pct"])
            a["change_3m_crore"] = check_val(a["change_3m_crore"])
            a["change_3m_pct"] = check_val(a["change_3m_pct"])
            
            for m in a["month_values"]:
                mv = a["month_values"][m]
                mv["quantity"] = check_val(mv.get("quantity"))
                mv["value_crore"] = check_val(mv.get("value_crore"))
                mv["ltp"] = check_val(mv.get("ltp"))
                if isinstance(mv["pct_nav"], list):
                    mv["pct_nav"] = [safe_float(v) for v in mv["pct_nav"]]
                else:
                    mv["pct_nav"] = safe_float(mv["pct_nav"])
                    
        return analytics
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

class MutualFundsExportRequest(BaseModel):
    rows: Optional[List[dict]] = None
    fund_code: Optional[str] = "ALL"
    category: Optional[str] = "ALL"
    filter: Optional[str] = "ALL"
    format: Optional[str] = "excel"

@router.post("/mutual-funds/export")
@router.get("/mutual-funds/export")
def export_mutual_funds(
    req: Optional[MutualFundsExportRequest] = None,
    fund_code: Optional[str] = None,
    category: Optional[str] = None,
    format: str = "excel",
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    try:
        months = mf_engine.get_available_months()
        
        rows_data = None
        export_format = format
        target_fund_code = fund_code
        target_category = category

        if req:
            if req.rows is not None:
                rows_data = req.rows
            if req.format:
                export_format = req.format
            if req.fund_code:
                target_fund_code = req.fund_code
            if req.category:
                target_category = req.category

        if rows_data is None:
            rows_data = mf_engine.compute_analytics(target_fund_code, category=target_category)

        export_data = []
        for a in rows_data:
            m_vals = a.get("month_values", {})
            mf_name = a.get("mutual_fund")

            row = {
                "Portfolio Signal": a.get("portfolio_signal"),
                "MF Category": a.get("mf_category") or "",
                "Mutual Fund": mf_name or "",
                "Symbol": a.get("symbol") or "",
                "Current Value": round(float(a.get("current_value", 0.0)), 2) if a.get("current_value") else 0.0,
                "Count": a.get("count", 1),
                "Stock Name": a.get("stock_name") or "",
                "Industry": a.get("industry") or "",
                "Status": a.get("status") or "",
            }

            for m in months:
                mv = m_vals.get(m, {}) if isinstance(m_vals, dict) else {}
                val = mv.get("value_crore", 0.0) if isinstance(mv, dict) else 0.0
                row[m] = round(val, 2) if val else 0.0

            row["1M Change (Cr)"] = round(a.get("change_1m_crore", 0.0), 2)
            row["1M Change (%)"] = round(a.get("change_1m_pct", 0.0), 2)
            row["2M Change (Cr)"] = round(a.get("change_2m_crore", 0.0), 2)
            row["2M Change (%)"] = round(a.get("change_2m_pct", 0.0), 2)
            row["3M Change (Cr)"] = round(a.get("change_3m_crore", 0.0), 2)
            row["3M Change (%)"] = round(a.get("change_3m_pct", 0.0), 2)

            export_data.append(row)

        df = pd.DataFrame(export_data)

        if (export_format or "excel").lower() == "csv":
            stream = io.StringIO()
            df.to_csv(stream, index=False)
            response = StreamingResponse(iter([stream.getvalue()]), media_type="text/csv")
            response.headers["Content-Disposition"] = "attachment; filename=Mutual_Funds_Holdings_Filtered.csv"
            return response
        else:
            output = io.BytesIO()
            with pd.ExcelWriter(output, engine='openpyxl') as writer:
                df.to_excel(writer, sheet_name='Mutual_Funds_Holdings', index=False)
            output.seek(0)
            response = StreamingResponse(output, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
            response.headers["Content-Disposition"] = "attachment; filename=Mutual_Funds_Holdings_Filtered.xlsx"
            return response
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@router.get("/mutual-funds/unmatched")
def get_mutual_funds_unmatched(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    try:
        live_holdings = db.query(Holding).all()
        # Convert model instances to dictionary for the engine
        live_holdings_dicts = []
        for h in live_holdings:
            live_holdings_dicts.append({
                "script": h.script,
                "broker": h.broker,
                "quantity": h.quantity,
                "avg_price": h.avg_price,
                "ltp": h.ltp
            })
        return mf_engine.get_unmatched_stocks_report(live_holdings_dicts)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# --- Target Setting Endpoints ---

class TargetCreateRequest(BaseModel):
    script: str
    type: str  # 'Buy' or 'Sell'
    target_price: float
    category: Optional[str] = None
    comment: Optional[str] = None
    bookmark: Optional[str] = None
    date: Optional[str] = None  # ISO format string, defaults to now


class TargetUpdateRequest(BaseModel):
    type: Optional[str] = None
    target_price: Optional[float] = None
    category: Optional[str] = None
    comment: Optional[str] = None
    bookmark: Optional[str] = None
    triggered: Optional[int] = None
    date: Optional[str] = None


_TARGET_TRIGGERED_AT_CHECKED = False


def _ensure_target_triggered_at_column(db: Session):
    global _TARGET_TRIGGERED_AT_CHECKED
    if _TARGET_TRIGGERED_AT_CHECKED:
        return
    try:
        from sqlalchemy import text
        db.execute(text("ALTER TABLE target_settings ADD COLUMN triggered_at TIMESTAMP"))
        db.commit()
    except Exception:
        db.rollback()
    try:
        from sqlalchemy import text
        db.execute(
            text(
                "UPDATE target_settings SET triggered_at = COALESCE(updated_at, date) "
                "WHERE triggered = 1 AND triggered_at IS NULL"
            )
        )
        db.commit()
    except Exception:
        db.rollback()
    _TARGET_TRIGGERED_AT_CHECKED = True


@router.get("/targets")
def get_targets(current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """List all targets with live LTP, distance %, and triggered status computed on the fly."""
    _ensure_target_triggered_at_column(db)
    targets = db.query(TargetSetting).order_by(TargetSetting.date.desc()).all()
    if not targets:
        return []

    # Batch-fetch LTPs for all unique scrips
    scrips = list(set(t.script for t in targets))
    live_prices = {}
    try:
        live_prices = fetch_live_prices(scrips)
    except Exception as e:
        print(f"Error fetching live prices for targets: {e}")

    # Batch-fetch mutual fund matches for target scrips
    mf_matches = {}
    try:
        mf_matches = mf_engine.get_matching_funds_for_holdings([{"script": s} for s in scrips])
    except Exception as e:
        print(f"Error fetching MF matches for targets: {e}")

    order_map = {"H": 0, "P": 1, "Q": 2, "J": 3, "HV": 4, "HS": 5, "IC": 6}

    import math

    def safe_float(v):
        if v is None:
            return None
        try:
            f = float(v)
            if math.isnan(f) or math.isinf(f):
                return None
            return f
        except Exception:
            return None

    result = []
    for t in targets:
        ltp = None
        if t.script in live_prices and live_prices[t.script]["price"] > 0:
            ltp = live_prices[t.script]["price"]

        # Compute distance %
        distance_pct = None
        if ltp is not None and t.target_price is not None and t.target_price > 0:
            if t.type == "Buy":
                distance_pct = ((t.target_price - ltp) / ltp) * 100
            elif t.type == "Sell":
                distance_pct = ((ltp - t.target_price) / t.target_price) * 100

        # Compute live triggered status
        is_triggered_live = False
        if ltp is not None and t.target_price is not None:
            if t.type == "Buy" and ltp <= t.target_price:
                is_triggered_live = True
            elif t.type == "Sell" and ltp >= t.target_price:
                is_triggered_live = True

        scrip_matches = mf_matches.get(t.script, [])
        scrip_matches.sort(key=lambda x: order_map.get(x["fund_code"], 99))

        cleaned_matches = []
        for m in scrip_matches:
            cleaned_matches.append({
                "fund_code": m["fund_code"],
                "fund_name": m["fund_name"],
                "mf_category": m.get("mf_category") or ("Value" if m["fund_code"] in ["HV", "HS", "IC"] else "Flexicap"),
                "latest_value": float(m["latest_value"]) if (pd.notna(m["latest_value"]) and m["latest_value"] == m["latest_value"]) else 0.0,
                "change_1m": float(m["change_1m"]) if (pd.notna(m["change_1m"]) and m["change_1m"] == m["change_1m"]) else 0.0,
                "change_1m_pct": float(m["change_1m_pct"]) if (pd.notna(m["change_1m_pct"]) and m["change_1m_pct"] == m["change_1m_pct"]) else 0.0,
                "change_2m": float(m["change_2m"]) if (pd.notna(m["change_2m"]) and m["change_2m"] == m["change_2m"]) else 0.0,
                "change_2m_pct": float(m["change_2m_pct"]) if (pd.notna(m["change_2m_pct"]) and m["change_2m_pct"] == m["change_2m_pct"]) else 0.0,
                "change_3m": float(m["change_3m"]) if (pd.notna(m["change_3m"]) and m["change_3m"] == m["change_3m"]) else 0.0,
                "change_3m_pct": float(m["change_3m_pct"]) if (pd.notna(m["change_3m_pct"]) and m["change_3m_pct"] == m["change_3m_pct"]) else 0.0,
                "trend_3m": m["trend_3m"],
                "portfolio_signal": m.get("portfolio_signal", "Active")
            })

        flexi_count = len(set(m["fund_code"] for m in cleaned_matches if m.get("mf_category") == "Flexicap" or m["fund_code"] in ["H", "P", "Q", "J"]))
        value_count = len(set(m["fund_code"] for m in cleaned_matches if m.get("mf_category") == "Value" or m["fund_code"] in ["HV", "HS", "IC"]))
        badge_parts = []
        if flexi_count > 0:
            badge_parts.append(f"F{flexi_count}")
        if value_count > 0:
            badge_parts.append(f"V{value_count}")
        mf_badge = "|".join(badge_parts) if badge_parts else None

        result.append({
            "id": t.id,
            "date": t.date,
            "script": t.script,
            "type": t.type,
            "target_price": safe_float(t.target_price),
            "ltp": safe_float(ltp),
            "distance_pct": safe_float(distance_pct),
            "category": t.category,
            "comment": t.comment,
            "triggered": bool(t.triggered),
            "triggered_at": (t.triggered_at or t.updated_at or t.date) if t.triggered else None,
            "is_triggered_live": is_triggered_live,
            "bookmark": t.bookmark,
            "created_at": t.created_at,
            "updated_at": t.updated_at,
            "mf_badge": mf_badge,
            "mf_flexi_count": flexi_count,
            "mf_value_count": value_count,
            "mutual_funds": cleaned_matches
        })

    return result


@router.post("/targets")
def create_target(req: TargetCreateRequest, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Create a new target setting row."""
    if req.type not in ("Buy", "Sell"):
        raise HTTPException(status_code=400, detail="Type must be 'Buy' or 'Sell'")

    target_date = datetime.now()
    if req.date:
        try:
            target_date = datetime.fromisoformat(req.date.replace("Z", "+00:00"))
        except Exception:
            target_date = datetime.now()

    target = TargetSetting(
        date=target_date,
        script=req.script,
        type=req.type,
        target_price=req.target_price,
        category=req.category,
        comment=req.comment,
        bookmark=req.bookmark,
        triggered=0
    )
    db.add(target)
    db.commit()
    db.refresh(target)

    # Two-way sync: also upsert a StockComment entry
    if req.comment or req.target_price:
        comment = StockComment(
            script=req.script,
            category=req.category or "General",
            comment_text=req.comment or f"Target {req.type} @ ₹{req.target_price}",
            target_price=req.target_price
        )
        db.add(comment)
        db.commit()

    # Audit log
    audit = AuditLog(
        category="TARGET",
        description=f"Created {req.type} target for {req.script} @ ₹{req.target_price} (Category: {req.category or 'N/A'})."
    )
    db.add(audit)
    db.commit()

    return {
        "id": target.id,
        "date": target.date,
        "script": target.script,
        "type": target.type,
        "target_price": target.target_price,
        "category": target.category,
        "comment": target.comment,
        "triggered": False,
        "bookmark": target.bookmark,
        "created_at": target.created_at,
        "updated_at": target.updated_at
    }


@router.put("/targets/{target_id}")
def update_target(target_id: int, req: TargetUpdateRequest, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Update an existing target setting row."""
    target = db.query(TargetSetting).filter(TargetSetting.id == target_id).first()
    if not target:
        raise HTTPException(status_code=404, detail="Target not found")

    # Track whether any substantive field is being edited
    substantive_update = False

    if req.type is not None:
        if req.type not in ("Buy", "Sell"):
            raise HTTPException(status_code=400, detail="Type must be 'Buy' or 'Sell'")
        target.type = req.type
        substantive_update = True
    if req.target_price is not None:
        target.target_price = req.target_price
        substantive_update = True
    if req.category is not None:
        target.category = req.category
        substantive_update = True
    if req.comment is not None:
        target.comment = req.comment
        substantive_update = True
    if req.bookmark is not None:
        target.bookmark = req.bookmark
    if req.triggered is not None:
        if req.triggered and not target.triggered:
            target.triggered_at = datetime.now()
        elif not req.triggered:
            target.triggered_at = None
        elif req.triggered and target.triggered_at is None:
            target.triggered_at = datetime.now()
        target.triggered = req.triggered
    if req.date is not None:
        try:
            target.date = datetime.fromisoformat(req.date.replace("Z", "+00:00"))
        except Exception:
            pass
    elif substantive_update:
        # Auto-overwrite creation_date with modification timestamp on edit
        target.date = datetime.now()

    db.commit()
    db.refresh(target)

    # Audit log
    audit = AuditLog(
        category="TARGET",
        description=f"Updated target ID {target_id} for {target.script}."
    )
    db.add(audit)
    db.commit()

    return {
        "id": target.id,
        "date": target.date,
        "script": target.script,
        "type": target.type,
        "target_price": target.target_price,
        "category": target.category,
        "comment": target.comment,
        "triggered": bool(target.triggered),
        "triggered_at": target.triggered_at if target.triggered else None,
        "bookmark": target.bookmark,
        "created_at": target.created_at,
        "updated_at": target.updated_at
    }


@router.delete("/targets/{target_id}")
def delete_target(target_id: int, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Delete a target setting row."""
    target = db.query(TargetSetting).filter(TargetSetting.id == target_id).first()
    if not target:
        raise HTTPException(status_code=404, detail="Target not found")

    script_name = target.script
    db.delete(target)

    # Audit log
    audit = AuditLog(
        category="TARGET",
        description=f"Deleted target ID {target_id} for {script_name}."
    )
    db.add(audit)
    db.commit()
    return {"message": "Target deleted successfully"}


@router.get("/targets/scrips")
def get_target_scrips(current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Return all unique scrip names from holdings + transactions for autocomplete."""
    holding_scrips = db.query(Holding.script).distinct().all()
    tx_scrips = db.query(Transaction.script).distinct().all()

    all_scrips = set()
    for (s,) in holding_scrips:
        if s:
            all_scrips.add(s)
    for (s,) in tx_scrips:
        if s:
            all_scrips.add(s)

    return sorted(list(all_scrips))


# --- Target Category Endpoints ---

@router.get("/target-categories")
def get_target_categories(current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """List all target categories."""
    cats = db.query(TargetCategory).order_by(TargetCategory.id).all()
    return [c.name for c in cats]


@router.post("/target-categories")
def add_target_category(req: dict, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Add a new custom category."""
    name = req.get("name", "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="Category name is required")

    existing = db.query(TargetCategory).filter_by(name=name).first()
    if existing:
        raise HTTPException(status_code=400, detail="Category already exists")

    cat = TargetCategory(name=name)
    db.add(cat)
    db.commit()
    return {"name": cat.name, "id": cat.id}


# ════════════════════════════════════════════════════════════════════════════
# --- Analytics Endpoints ---
# All endpoints accept an optional ?broker= query param for global filtering.
# ════════════════════════════════════════════════════════════════════════════

import math as _math
import statistics as _statistics

# NSE sector classification map (script suffix stripped to base ticker)
_SECTOR_MAP = {
    # Financials
    "HDFCBANK": "Financials", "ICICIBANK": "Financials", "SBIN": "Financials",
    "AXISBANK": "Financials", "KOTAKBANK": "Financials", "BAJFINANCE": "Financials",
    "BAJAJFINSV": "Financials", "HDFC": "Financials", "SHRIRAMFIN": "Financials",
    "CHOLAFIN": "Financials", "MUTHOOTFIN": "Financials", "LTFH": "Financials",
    "MANAPPURAM": "Financials", "FEDERALBNK": "Financials", "IDFCFIRSTB": "Financials",
    "BANDHANBNK": "Financials", "RBLBANK": "Financials", "CANBK": "Financials",
    "BANKBARODA": "Financials", "PNB": "Financials", "UNIONBANK": "Financials",
    # IT
    "TCS": "Information Technology", "INFY": "Information Technology",
    "WIPRO": "Information Technology", "HCLTECH": "Information Technology",
    "TECHM": "Information Technology", "LTIM": "Information Technology",
    "MPHASIS": "Information Technology", "PERSISTENT": "Information Technology",
    "COFORGE": "Information Technology", "KPITTECH": "Information Technology",
    # Energy
    "RELIANCE": "Energy", "ONGC": "Energy", "IOC": "Energy", "BPCL": "Energy",
    "HINDPETRO": "Energy", "GAIL": "Energy", "MGL": "Energy", "IGL": "Energy",
    "ATGL": "Energy", "PETRONET": "Energy", "ADANIGREEN": "Energy",
    "TATAPOWER": "Energy", "NTPC": "Energy", "POWERGRID": "Energy",
    # Auto
    "MARUTI": "Automobile", "TATAMOTORS": "Automobile", "M&M": "Automobile",
    "HEROMOTOCO": "Automobile", "BAJAJ-AUTO": "Automobile", "EICHERMOT": "Automobile",
    "TVSMOTOR": "Automobile", "ASHOKLEY": "Automobile", "MOTHERSON": "Automobile",
    "UNOMINDA": "Automobile", "BOSCHLTD": "Automobile",
    # FMCG
    "HINDUNILVR": "FMCG", "ITC": "FMCG", "NESTLEIND": "FMCG", "BRITANNIA": "FMCG",
    "DABUR": "FMCG", "MARICO": "FMCG", "COLPAL": "FMCG", "GODREJCP": "FMCG",
    "EMAMILTD": "FMCG", "TATACONSUM": "FMCG", "VBL": "FMCG",
    # Pharma
    "SUNPHARMA": "Pharma", "DRREDDY": "Pharma", "CIPLA": "Pharma",
    "DIVISLAB": "Pharma", "BIOCON": "Pharma", "LUPIN": "Pharma",
    "AUROPHARMA": "Pharma", "ALKEM": "Pharma", "TORNTPHARM": "Pharma",
    "IPCALAB": "Pharma", "ABBOTINDIA": "Pharma",
    # Metals
    "TATASTEEL": "Metals & Mining", "JSWSTEEL": "Metals & Mining",
    "HINDALCO": "Metals & Mining", "VEDL": "Metals & Mining",
    "COALINDIA": "Metals & Mining", "NMDC": "Metals & Mining",
    "SAIL": "Metals & Mining", "JINDALSTEL": "Metals & Mining",
    # Infra/Construction
    "LT": "Infrastructure", "ULTRACEMCO": "Infrastructure", "SHREECEM": "Infrastructure",
    "ACC": "Infrastructure", "AMBUJACEMENT": "Infrastructure", "DLF": "Infrastructure",
    "GODREJPROP": "Infrastructure", "PRESTIGE": "Infrastructure",
    "OBEROIRLTY": "Infrastructure", "PHOENIXLTD": "Infrastructure",
    # Telecom
    "BHARTIARTL": "Telecom", "IDEA": "Telecom",
    # Consumer Discretionary
    "TITAN": "Consumer Discretionary", "DMART": "Consumer Discretionary",
    "ZOMATO": "Consumer Discretionary", "NYKAA": "Consumer Discretionary",
    "TRENT": "Consumer Discretionary", "ABFRL": "Consumer Discretionary",
    "PAGEIND": "Consumer Discretionary", "VEDANT": "Consumer Discretionary",
    # Chemicals
    "PIDILITIND": "Chemicals", "ASIANPAINT": "Chemicals", "BERGERPAINTS": "Chemicals",
    "SRF": "Chemicals", "AAVAS": "Chemicals", "DEEPAKNITRITE": "Chemicals",
    # Healthcare Services
    "APOLLOHOSP": "Healthcare", "MAXHEALTH": "Healthcare", "FORTIS": "Healthcare",
    "NARAYANNHC": "Healthcare", "METROPOLIS": "Healthcare", "THYROCARE": "Healthcare",
    # Capital Goods
    "SIEMENS": "Capital Goods", "ABB": "Capital Goods", "BHEL": "Capital Goods",
    "HAVELLS": "Capital Goods", "CUMMINSIND": "Capital Goods", "THERMAX": "Capital Goods",
    "BEL": "Capital Goods", "HAL": "Capital Goods",
}

def _get_sector(script: str) -> str:
    """Map a script name (e.g. 'BHARTIARTL-EQ') to its NSE sector."""
    base = script.replace("-EQ", "").replace("-BE", "").replace("-BL", "").upper()
    return _SECTOR_MAP.get(base, "Others")


def _apply_broker_filter(query, broker: Optional[str]):
    if broker and broker.lower() != "all":
        return query.filter(Transaction.broker.ilike(broker))
    return query


def _apply_analytics_filters(query, model=Transaction):
    from sqlalchemy import not_, or_
    return query.filter(
        not_(model.script.ilike('%PE-EQ')),
        or_(not_(model.script.ilike('%CE-EQ')), model.script.in_(['BAJFINANCE-EQ', 'RELIANCE-EQ'])),
        not_(model.script.ilike('%ETF-EQ')),
        not_(model.script.ilike('%FUT')),
        not_(model.script.ilike('%BEES-EQ')),
        not_(model.script.ilike('SGB%')),
        not_(model.script.ilike('%CALL')),
        not_(model.script.ilike('%PUT')),
        not_(model.script.ilike('SMALLCAP-EQ')),
        not_(model.script.ilike('ICICIB22-EQ')),
        not_(model.script.ilike('%-A-EQ')),
    )


@router.get("/analytics/monthly-pnl")
def analytics_monthly_pnl(
    broker: Optional[str] = None,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Monthly Realized P&L using LIFO settlement.
    Returns: [{month: 'YYYY-MM', gains: float, losses: float, net: float}]
    """
    query = db.query(Transaction)
    if broker and broker.lower() != "all":
        query = query.filter(Transaction.broker.ilike(broker))
    query = _apply_analytics_filters(query, Transaction)
    txs = query.all()

    settlement = compute_lifo_settlement(txs)

    month_map: dict = {}
    for row in settlement:
        if row.get("pnl") is None or row.get("sell_date") is None:
            continue
        sd = row["sell_date"]
        if isinstance(sd, str):
            sd = datetime.fromisoformat(sd)
        month_key = sd.strftime("%Y-%m")
        if month_key not in month_map:
            month_map[month_key] = {"gains": 0.0, "losses": 0.0}
        pnl = float(row["pnl"])
        if pnl >= 0:
            month_map[month_key]["gains"] += pnl
        else:
            month_map[month_key]["losses"] += pnl

    result = sorted([
        {
            "month": k,
            "gains": round(v["gains"], 2),
            "losses": round(v["losses"], 2),
            "net": round(v["gains"] + v["losses"], 2)
        }
        for k, v in month_map.items()
    ], key=lambda x: x["month"])

    return result


@router.get("/analytics/churn")
def analytics_churn(
    broker: Optional[str] = None,
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Stock Churn / Holding Period Histogram.
    Returns binned holding_days frequencies from LIFO-settled closed positions.
    [{bin_label: str, count: int, min_days: int, max_days: int}]
    """
    bins = [
        ("0-7d",    0,    7),
        ("8-15d",   8,   15),
        ("16-30d", 16,   30),
        ("1m",     31,   60),
        ("2m",     61,   90),
        ("3m",     91,  120),
        ("4m",    121,  150),
        ("5m",    151,  170),
        (">6mnth", 171, 99999),
    ]

    dt_from = None
    dt_to = None
    if date_from:
        try:
            dt_from = datetime.fromisoformat(date_from)
        except Exception:
            pass
    if date_to:
        try:
            dt_to = datetime.fromisoformat(date_to)
        except Exception:
            pass

    # 1. Fetch only the unique scripts that have SELL transactions in the date range [dt_from, dt_to] and broker
    sell_query = db.query(Transaction.script).filter(Transaction.buy_sell == "SELL")
    if broker and broker.lower() != "all":
        sell_query = sell_query.filter(Transaction.broker.ilike(broker))
    if dt_from:
        sell_query = sell_query.filter(Transaction.transaction_date >= dt_from)
    if dt_to:
        sell_query = sell_query.filter(Transaction.transaction_date <= dt_to)
    sell_query = _apply_analytics_filters(sell_query, Transaction)

    scripts = [r[0] for r in sell_query.distinct().all()]

    if not scripts:
        return {
            "bins": [{"bin_label": label, "count": 0, "min_days": lo, "max_days": hi if hi < 99999 else None} for label, lo, hi in bins],
            "total": 0
        }

    # 2. Fetch all transactions for these scripts up to dt_to, using with_entities to avoid ORM instantiation overhead
    query = db.query(Transaction).filter(Transaction.script.in_(scripts))
    if broker and broker.lower() != "all":
        query = query.filter(Transaction.broker.ilike(broker))
    if dt_to:
        query = query.filter(Transaction.transaction_date <= dt_to)
    query = _apply_analytics_filters(query, Transaction)
    
    txs = query.with_entities(
        Transaction.id,
        Transaction.script,
        Transaction.broker,
        Transaction.transaction_date,
        Transaction.buy_sell,
        Transaction.quantity,
        Transaction.price,
        Transaction.charges,
        Transaction.net_amount,
        Transaction.order_number,
        Transaction.exchange
    ).all()

    # 3. Compute LIFO settlement for these transactions
    settlement = compute_lifo_settlement(txs)

    # 4. Filter settlement rows to match the sell date range
    positions_list = []  # list of (holding_days, sell_value)
    for row in settlement:
        if row.get("holding_days") is None:
            continue
        sd = row.get("sell_date")
        if sd:
            if isinstance(sd, str):
                sd = datetime.fromisoformat(sd)
            if dt_from and sd < dt_from:
                continue
            if dt_to and sd > dt_to:
                continue
        days = int(row["holding_days"])
        qty        = float(row.get("qty") or 0)
        sell_price = float(row.get("average_of_price") or 0)
        positions_list.append((days, qty * sell_price))

    result = []
    for label, lo, hi in bins:
        bucket     = [(d, v) for d, v in positions_list if lo <= d <= hi]
        count      = len(bucket)
        total_val  = round(sum(v for _, v in bucket), 2)
        result.append({
            "bin_label":   label,
            "count":       count,
            "total_value": total_val,
            "min_days":    lo,
            "max_days":    hi if hi < 99999 else None,
        })

    all_val = round(sum(v for _, v in positions_list), 2)
    return {"bins": result, "total": len(positions_list), "total_value": all_val}


@router.get("/analytics/unsettled-ageing")
def analytics_unsettled_ageing(
    broker: Optional[str] = None,
    date_to: Optional[str] = None,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Returns binned ageing frequencies of LIFO-unsettled BUY positions.
    [{bin_label: str, count: int, min_days: int, max_days: int}]
    """
    bins = [
        ("0-7d",    0,    7),
        ("8-15d",   8,   15),
        ("16-30d", 16,   30),
        ("1m",     31,   60),
        ("2m",     61,   90),
        ("3m",     91,  120),
        ("4m",    121,  150),
        ("5m",    151,  170),
        (">6mnth", 171, 99999),
    ]

    dt_to = None
    if date_to:
        try:
            dt_to = datetime.fromisoformat(date_to)
        except Exception:
            pass
    if not dt_to:
        dt_to = datetime.now()

    # 1. Fetch all unique scripts that have BUY transactions up to dt_to and broker
    buy_query = db.query(Transaction.script).filter(Transaction.buy_sell == "BUY")
    if broker and broker.lower() != "all":
        buy_query = buy_query.filter(Transaction.broker.ilike(broker))
    if dt_to:
        buy_query = buy_query.filter(Transaction.transaction_date <= dt_to)
    buy_query = _apply_analytics_filters(buy_query, Transaction)

    scripts = [r[0] for r in buy_query.distinct().all()]

    if not scripts:
        return {
            "bins": [{"bin_label": label, "count": 0, "min_days": lo, "max_days": hi if hi < 99999 else None} for label, lo, hi in bins],
            "total": 0
        }

    # 2. Fetch all transactions for these scripts up to dt_to
    query = db.query(Transaction).filter(Transaction.script.in_(scripts))
    if broker and broker.lower() != "all":
        query = query.filter(Transaction.broker.ilike(broker))
    if dt_to:
        query = query.filter(Transaction.transaction_date <= dt_to)
    query = _apply_analytics_filters(query, Transaction)

    txs = query.with_entities(
        Transaction.id,
        Transaction.script,
        Transaction.broker,
        Transaction.transaction_date,
        Transaction.buy_sell,
        Transaction.quantity,
        Transaction.price,
        Transaction.charges,
        Transaction.net_amount,
        Transaction.order_number,
        Transaction.exchange
    ).all()

    # 3. Compute LIFO settlement
    settlement = compute_lifo_settlement(txs)

    # 4. Filter for unsettled BUYs and compute ageing
    ageing_list = []  # list of (age_days, buy_value)
    for row in settlement:
        if row.get("comment") == "Unsettled" and row.get("buy_date") is not None:
            bd = row["buy_date"]
            if isinstance(bd, str):
                bd = datetime.fromisoformat(bd)
            age_days = (dt_to - bd).days
            if age_days < 0:
                age_days = 0
            qty       = float(row.get("qty") or 0)
            buy_price = float(row.get("price") or 0)
            ageing_list.append((age_days, qty * buy_price))

    result = []
    for label, lo, hi in bins:
        bucket    = [(d, v) for d, v in ageing_list if lo <= d <= hi]
        count     = len(bucket)
        total_val = round(sum(v for _, v in bucket), 2)
        result.append({
            "bin_label":   label,
            "count":       count,
            "total_value": total_val,
            "min_days":    lo,
            "max_days":    hi if hi < 99999 else None,
        })

    all_val = round(sum(v for _, v in ageing_list), 2)
    return {"bins": result, "total": len(ageing_list), "total_value": all_val}


@router.get("/analytics/unsettled-ageing/export")
def export_unsettled_ageing(
    broker: Optional[str] = None,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Generate and download an Excel report with full detail behind the
    Unsettled Transaction Ageing chart.

    Sheets:
      1. Raw Transactions       – included transactions (after exception filters)
      2. Excluded (Exceptions)  – transactions excluded by exception filters
      3. Full LIFO Settlement   – complete LIFO output
      4. All Unsettled BUYs     – unsettled BUY lots with age/bucket
      5. Pivot – All Brokers    – Stock × Bucket pivot (Buy Value)
      6+. Pivot – <broker>      – one pivot per broker
      N-2. Top 20 Concentration – largest unsettled positions
      N-1. Broker Summary       – broker-wise totals
      N.   Bucket Summary       – bin counts & values (matches the chart)
    """
    from sqlalchemy import not_, or_ as sa_or
    from openpyxl.chart import BarChart as OpxBarChart, Reference
    from openpyxl.chart.label import DataLabelList
    from openpyxl.utils import get_column_letter

    BINS = [
        ("0-7d",    0,    7),
        ("8-15d",   8,   15),
        ("16-30d", 16,   30),
        ("1m",     31,   60),
        ("2m",     61,   90),
        ("3m",     91,  120),
        ("4m",    121,  150),
        ("5m",    151,  170),
        (">6mnth", 171, 999_999),
    ]

    EXCEPTION_PATTERNS = [
        ("%PE-EQ",       "Put Option (Equity)"),
        ("%CE-EQ",       "Call Option (Equity)"),
        ("%ETF-EQ",      "Exchange Traded Fund"),
        ("%FUT",         "Futures contract"),
        ("%BEES-EQ",     "Gold/Silver BEES ETF"),
        ("SGB%",         "Sovereign Gold Bond"),
        ("%CALL",        "Call Option"),
        ("%PUT",         "Put Option"),
        ("SMALLCAP-EQ",  "Specific exclusion (SMALLCAP)"),
        ("ICICIB22-EQ",  "Specific exclusion (ICICIB22)"),
        ("%-A-EQ",       "Auction stock"),
    ]
    WHITELIST = {"bajfinance-eq", "reliance-eq"}

    def _matches_exception(script: str):
        script_lower = (script or "").lower()
        if script_lower in WHITELIST:
            return None, None
        for pat, reason in EXCEPTION_PATTERNS:
            pat_lower = pat.lower()
            if pat_lower.startswith("%") and pat_lower.endswith("%"):
                if pat_lower[1:-1] in script_lower:
                    return pat, reason
            elif pat_lower.startswith("%"):
                if script_lower.endswith(pat_lower[1:]):
                    return pat, reason
            elif pat_lower.endswith("%"):
                if script_lower.startswith(pat_lower[:-1]):
                    return pat, reason
            else:
                if script_lower == pat_lower:
                    return pat, reason
        return None, None

    def _safe_date(d):
        if d is None:
            return ""
        try:
            return str(d.date()) if hasattr(d, "date") else str(d)
        except Exception:
            return str(d)

    def _age_bin(age: int) -> str:
        for label, lo, hi in BINS:
            if lo <= age <= hi:
                return label
        return ">6mnth"

    # ── 1. Load all transactions ────────────────────────────────────────────
    all_txs = db.query(Transaction).order_by(
        Transaction.transaction_date.asc(), Transaction.id.asc()
    ).all()

    if not all_txs:
        output = io.BytesIO()
        with pd.ExcelWriter(output, engine="openpyxl") as writer:
            pd.DataFrame([{"Note": "No transactions found."}]).to_excel(
                writer, sheet_name="Info", index=False)
        output.seek(0)
        resp = StreamingResponse(output, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        resp.headers["Content-Disposition"] = "attachment; filename=Unsettled_Ageing_Report.xlsx"
        return resp

    # ── 2. Split included vs excluded ────────────────────────────────────
    included_txs = []
    excluded_rows = []
    for t in all_txs:
        pat, reason = _matches_exception(t.script)
        if pat:
            excluded_rows.append({
                "ID": t.id, "Date": _safe_date(t.transaction_date), "Broker": t.broker,
                "Script": t.script, "Buy/Sell": t.buy_sell, "Quantity": float(t.quantity),
                "Price": float(t.price), "Net Amount": float(t.net_amount),
                "Excluded By Rule": pat, "Reason": reason,
            })
        else:
            included_txs.append(t)

    # Build raw-transactions DataFrame (included only)
    raw_data = [{
        "ID": t.id, "Date": _safe_date(t.transaction_date), "Broker": t.broker,
        "Script": t.script, "Buy/Sell": t.buy_sell, "Quantity": float(t.quantity),
        "Price": float(t.price), "Charges": float(t.charges or 0.0),
        "Net Amount": float(t.net_amount), "Exchange": t.exchange or "",
        "Order Number": t.order_number or "",
    } for t in included_txs]
    df_raw = pd.DataFrame(raw_data)
    df_excluded = pd.DataFrame(excluded_rows)

    # ── 3. LIFO Settlement ──────────────────────────────────────────────
    settlement = compute_lifo_settlement(included_txs)

    settlement_data = []
    for row in settlement:
        rp = row.get("return_pct")
        settlement_data.append({
            "Script": str(row.get("scrip", "")), "Broker": str(row.get("broker", "")),
            "Type": str(row.get("type", "")), "Buy Date": _safe_date(row.get("buy_date")),
            "Buy Price": row.get("price"), "Quantity": row.get("qty"),
            "Sell Date": _safe_date(row.get("sell_date")),
            "Sell Price": row.get("average_of_price"), "Sell Qty": row.get("sum_of_qty"),
            "Comment": row.get("comment", ""), "P&L": row.get("pnl"),
            "Holding Days": row.get("holding_days"),
            "Return %": round(float(rp) * 100, 2) if rp is not None else None,
        })
    df_settlement = pd.DataFrame(settlement_data)

    # ── 4. Unsettled BUYs ───────────────────────────────────────────────
    evaluation_date = datetime.now()
    unsettled_data = []
    for row in settlement:
        if row.get("comment") == "Unsettled" and row.get("buy_date") is not None:
            bd = row["buy_date"]
            if isinstance(bd, str):
                bd = datetime.fromisoformat(bd)
            age = max((evaluation_date - bd).days, 0)
            qty = float(row["qty"]) if row["qty"] is not None else 0.0
            buy_price = float(row["price"]) if row["price"] is not None else 0.0
            unsettled_data.append({
                "Script": str(row["scrip"]), "Broker": str(row["broker"]),
                "Buy Date": _safe_date(bd), "Quantity": qty,
                "Buy Price": buy_price, "Buy Value": round(qty * buy_price, 2),
                "Evaluation Date": _safe_date(evaluation_date),
                "Age (Days)": int(age), "Age Bucket": _age_bin(age),
            })
    df_unsettled = pd.DataFrame(unsettled_data)

    # ── 5. Build pivot table ────────────────────────────────────────────
    bin_labels = [b[0] for b in BINS]

    def _make_pivot(df):
        if df.empty:
            return pd.DataFrame()
        pt = pd.pivot_table(df, values="Buy Value", index="Script",
                            columns="Age Bucket", aggfunc="sum", fill_value=0,
                            margins=True, margins_name="Grand Total")
        # Reorder columns to match bin sequence
        ordered = [c for c in bin_labels if c in pt.columns]
        if "Grand Total" in pt.columns:
            ordered.append("Grand Total")
        remaining = [c for c in pt.columns if c not in ordered]
        pt = pt[ordered + remaining]
        pt = pt.sort_values("Grand Total", ascending=False)
        return pt.round(2)

    pivot_all = _make_pivot(df_unsettled)

    # Per-broker pivots
    brokers_in_data = sorted(df_unsettled["Broker"].unique()) if not df_unsettled.empty else []
    broker_pivots = {}
    for br in brokers_in_data:
        br_df = df_unsettled[df_unsettled["Broker"] == br]
        broker_pivots[br] = _make_pivot(br_df)

    # ── 6. Top 20 concentration ─────────────────────────────────────────
    if not df_unsettled.empty:
        top20 = df_unsettled.groupby("Script").agg(
            Total_Buy_Value=("Buy Value", "sum"),
            Lots=("Buy Value", "count"),
            Avg_Age=("Age (Days)", "mean"),
            Max_Age=("Age (Days)", "max"),
            Min_Age=("Age (Days)", "min"),
        ).sort_values("Total_Buy_Value", ascending=False).head(20).round(2)
        total_all = df_unsettled["Buy Value"].sum()
        top20["% of Total"] = (top20["Total_Buy_Value"] / total_all * 100).round(1)
        top20["Cumul %"] = top20["% of Total"].cumsum().round(1)
        top20 = top20.reset_index()
    else:
        top20 = pd.DataFrame()

    # ── 7. Broker summary ──────────────────────────────────────────────
    if not df_unsettled.empty:
        broker_summary = df_unsettled.groupby("Broker").agg(
            Total_Buy_Value=("Buy Value", "sum"),
            Lots=("Buy Value", "count"),
            Avg_Age=("Age (Days)", "mean"),
        ).sort_values("Total_Buy_Value", ascending=False).round(2).reset_index()
    else:
        broker_summary = pd.DataFrame()

    # ── 8. Bucket summary ──────────────────────────────────────────────
    total_lots = len(unsettled_data)
    summary_rows = []
    for label, lo, hi in BINS:
        if not df_unsettled.empty:
            mask = (df_unsettled["Age (Days)"] >= lo) & (df_unsettled["Age (Days)"] <= hi)
            count = mask.sum()
            value = round(df_unsettled.loc[mask, "Buy Value"].sum(), 2)
        else:
            count = 0
            value = 0.0
        pct = (count / total_lots * 100) if total_lots > 0 else 0.0
        summary_rows.append({
            "Age Bucket": label, "Min Days": lo,
            "Max Days": hi if hi < 999_999 else "Infinity",
            "Count (Lots)": count, "Total Buy Value": value,
            "Percentage": round(pct, 1),
        })
    df_summary = pd.DataFrame(summary_rows)

    # ── 9. Write Excel workbook ────────────────────────────────────────
    output = io.BytesIO()
    with pd.ExcelWriter(output, engine="openpyxl") as writer:
        # Sheet 1 – Raw Transactions
        df_raw.to_excel(writer, sheet_name="1. Raw Transactions", index=False)

        # Sheet 2 – Excluded
        if not df_excluded.empty:
            df_excluded.to_excel(writer, sheet_name="2. Excluded (Exceptions)", index=False)
        else:
            pd.DataFrame([{"Note": "No transactions excluded."}]).to_excel(
                writer, sheet_name="2. Excluded (Exceptions)", index=False)

        # Sheet 3 – Full LIFO Settlement
        df_settlement.to_excel(writer, sheet_name="3. Full LIFO Settlement", index=False)

        # Sheet 4 – All Unsettled BUYs
        if not df_unsettled.empty:
            df_unsettled.to_excel(writer, sheet_name="4. All Unsettled BUYs", index=False)

        # Sheet 5 – Pivot (All Brokers)
        if not pivot_all.empty:
            pivot_all.to_excel(writer, sheet_name="5. Pivot - All Brokers")

        # Sheets 6+ – Per-broker pivots
        sheet_idx = 6
        for br, pv in broker_pivots.items():
            if not pv.empty:
                name = f"{sheet_idx}. Pivot - {br}"[:31]  # Excel 31-char limit
                pv.to_excel(writer, sheet_name=name)
                sheet_idx += 1

        # Top 20 concentration
        if not top20.empty:
            top20.to_excel(writer, sheet_name=f"{sheet_idx}. Top 20 Concentration", index=False)
            sheet_idx += 1

        # Broker summary
        if not broker_summary.empty:
            broker_summary.to_excel(writer, sheet_name=f"{sheet_idx}. Broker Summary", index=False)
            sheet_idx += 1

        # Bucket summary
        df_summary.to_excel(writer, sheet_name=f"{sheet_idx}. Bucket Summary", index=False)
        summary_sheet_name = f"{sheet_idx}. Bucket Summary"

        # ── Add charts ──────────────────────────────────────────────────
        wb = writer.book

        # Chart 1: Bucket distribution bar chart on Bucket Summary sheet
        ws_summary = wb[summary_sheet_name]

        chart1 = OpxBarChart()
        chart1.type = "col"
        chart1.title = "Unsettled Ageing – Lot Count by Bucket"
        chart1.y_axis.title = "Number of Lots"
        chart1.x_axis.title = "Age Bucket"
        chart1.style = 10
        chart1.width = 22
        chart1.height = 14

        nrows = len(summary_rows)
        cats = Reference(ws_summary, min_col=1, min_row=2, max_row=nrows + 1)  # bucket labels
        vals_count = Reference(ws_summary, min_col=4, min_row=1, max_row=nrows + 1)  # Count col
        chart1.add_data(vals_count, titles_from_data=True)
        chart1.set_categories(cats)
        chart1.shape = 4
        ws_summary.add_chart(chart1, f"A{nrows + 4}")

        # Chart 2: Bucket distribution by value
        chart2 = OpxBarChart()
        chart2.type = "col"
        chart2.title = "Unsettled Ageing – Buy Value by Bucket (₹)"
        chart2.y_axis.title = "Buy Value (₹)"
        chart2.x_axis.title = "Age Bucket"
        chart2.style = 10
        chart2.width = 22
        chart2.height = 14

        vals_value = Reference(ws_summary, min_col=5, min_row=1, max_row=nrows + 1)  # Value col
        chart2.add_data(vals_value, titles_from_data=True)
        chart2.set_categories(cats)
        chart2.shape = 4
        ws_summary.add_chart(chart2, f"A{nrows + 20}")

        # Chart 3: Top 20 concentration bar chart
        if not top20.empty:
            top_sheet_name = [s for s in wb.sheetnames if "Top 20" in s][0]
            ws_top = wb[top_sheet_name]
            n_top = len(top20)

            chart3 = OpxBarChart()
            chart3.type = "bar"  # horizontal bar
            chart3.title = "Top 20 Stocks by Unsettled Buy Value"
            chart3.x_axis.title = "Buy Value (₹)"
            chart3.y_axis.title = "Stock"
            chart3.style = 10
            chart3.width = 24
            chart3.height = max(14, n_top * 0.8)

            top_cats = Reference(ws_top, min_col=1, min_row=2, max_row=n_top + 1)
            top_vals = Reference(ws_top, min_col=2, min_row=1, max_row=n_top + 1)
            chart3.add_data(top_vals, titles_from_data=True)
            chart3.set_categories(top_cats)
            chart3.shape = 4
            ws_top.add_chart(chart3, f"A{n_top + 4}")

    output.seek(0)
    ts = evaluation_date.strftime("%Y%m%d_%H%M")
    resp = StreamingResponse(output, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    resp.headers["Content-Disposition"] = f'attachment; filename="Unsettled_Ageing_Report_{ts}.xlsx"'
    return resp


@router.get("/analytics/monthly-return")
def analytics_monthly_return(
    broker: Optional[str] = None,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Monthly Weighted Portfolio Return.
    Uses same formula as Details page weightedAverageReturn:
      rowReturn = ((sellPrice - buyPrice) / buyPrice) * (30 / holdingDays) * 100
      monthReturn = sum(rowReturn * buyAmount) / sum(buyAmount)
    Returns: [{month: 'YYYY-MM', weighted_return: float}]
    """
    query = db.query(Transaction)
    if broker and broker.lower() != "all":
        query = query.filter(Transaction.broker.ilike(broker))
    query = _apply_analytics_filters(query, Transaction)
    txs = query.all()

    settlement = compute_lifo_settlement(txs)

    month_map: dict = {}
    for row in settlement:
        if (
            row.get("pnl") is None
            or row.get("sell_date") is None
            or row.get("holding_days") is None
            or not row.get("price")
            or not row.get("qty")
        ):
            continue
        hd = float(row["holding_days"])
        if hd <= 0:
            continue
        buy_price = float(row["price"])
        sell_price = float(row.get("average_of_price") or 0.0)
        qty = float(row["qty"])
        if buy_price <= 0:
            continue
        row_return = ((sell_price - buy_price) / buy_price) * (30.0 / hd) * 100.0
        buy_amount = buy_price * qty

        sd = row["sell_date"]
        if isinstance(sd, str):
            sd = datetime.fromisoformat(sd)
        month_key = sd.strftime("%Y-%m")
        if month_key not in month_map:
            month_map[month_key] = {"weighted_sum": 0.0, "total_amount": 0.0, "total_profit": 0.0}
        month_map[month_key]["weighted_sum"] += row_return * buy_amount
        month_map[month_key]["total_amount"] += buy_amount
        month_map[month_key]["total_profit"] += (sell_price - buy_price) * qty

    result = sorted([
        {
            "month": k,
            "weighted_return": round(v["weighted_sum"] / v["total_amount"], 4) if v["total_amount"] > 0 else 0.0,
            "normal_return": round(v["total_profit"] / v["total_amount"] * 100.0, 4) if v["total_amount"] > 0 else 0.0
        }
        for k, v in month_map.items()
    ], key=lambda x: x["month"])

    return result


@router.get("/analytics/expenses-interest")
def analytics_expenses_interest(
    broker: Optional[str] = None,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Monthly Expenses & Interest metrics, including MTF interest, DP charges, Pledge charges,
    Brokerage, and Taxes & STT. Calculates Actual Net Realized Profit after deducting expenses.
    Supports MStock (ledger + tax P&L) and Zerodha (taxpnl xlsx + Interest Statement CSV).
    """
    import os
    from services.expenses_parser import (
        parse_mstock_ledger, parse_mstock_tax_pnl,
        parse_zerodha_other_debits, parse_zerodha_tradewise,
        parse_zerodha_interest_statement_details, parse_dividend_files
    )

    root_dir = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    expense_dir = os.path.join(root_dir, "Manual Data", "Expense")
    if not os.path.exists(expense_dir):
        expense_dir = os.path.join(root_dir, "Expense")
        
    dividend_dir = os.path.join(root_dir, "Manual Data", "Dividend")
    if not os.path.exists(dividend_dir):
        dividend_dir = os.path.join(expense_dir, "Dividend")

    # ── Dividend files ─────────────────────────────────────────
    parsed_dividends = parse_dividend_files(dividend_dir)

    # ── MStock files ───────────────────────────────────────────
    # Moved to Expense directory
    ledger_path       = os.path.join(expense_dir, "MA108170_Ledger_Report.xlsx")
    tax_pnl_path      = os.path.join(expense_dir, "Tax_PNL_mstock.xlsx")
    ledger_2526_path  = os.path.join(expense_dir, "MA108170_Ledger_Report (25-26).xlsx")
    tax_pnl_2526_path = os.path.join(expense_dir, "Tax_PNL_Mstock (25-26).xlsx")
    ledger_2627_path  = os.path.join(expense_dir, "MA108170_Ledger_Report (26-27).xlsx")
    tax_pnl_2627_path = os.path.join(expense_dir, "Tax_PNL_Mstock (26-27).xlsx")

    ledger_exists      = os.path.exists(ledger_path)
    tax_pnl_exists     = os.path.exists(tax_pnl_path)
    ledger_2526_exists = os.path.exists(ledger_2526_path)
    tax_pnl_2526_exists = os.path.exists(tax_pnl_2526_path)
    ledger_2627_exists = os.path.exists(ledger_2627_path)
    tax_pnl_2627_exists = os.path.exists(tax_pnl_2627_path)

    mstock_ledger     = parse_mstock_ledger(ledger_path)      if ledger_exists      else {}
    mstock_tax        = parse_mstock_tax_pnl(tax_pnl_path)    if tax_pnl_exists     else {}
    mstock_ledger_2526 = parse_mstock_ledger(ledger_2526_path) if ledger_2526_exists else {}
    mstock_tax_2526   = parse_mstock_tax_pnl(tax_pnl_2526_path) if tax_pnl_2526_exists else {}
    mstock_ledger_2627 = parse_mstock_ledger(ledger_2627_path) if ledger_2627_exists else {}
    mstock_tax_2627   = parse_mstock_tax_pnl(tax_pnl_2627_path) if tax_pnl_2627_exists else {}

    for m, entry in mstock_ledger_2526.items():
        mstock_ledger[m] = dict(entry)

    for m, entry in mstock_ledger_2627.items():
        mstock_ledger[m] = dict(entry)

    for m, entry in mstock_tax_2526.items():
        mstock_tax[m] = dict(entry)

    for m, entry in mstock_tax_2627.items():
        mstock_tax[m] = dict(entry)

    # ── Mstock_KA files ────────────────────────────────────────
    # Updated to read (2025-26) and (2026-27) formats from Expense folder
    ka_ledger_2526_path  = os.path.join(expense_dir, "MA135204_Ledger_Report (2025-26).xlsx")
    ka_tax_pnl_2526_path = os.path.join(expense_dir, "Tax_PNL Mstock_KA (2025-26).xlsx")
    ka_ledger_2627_path  = os.path.join(expense_dir, "MA135204_Ledger_Report (2026-27).xlsx")
    ka_tax_pnl_2627_path = os.path.join(expense_dir, "Tax_PNL Mstock_KA (2026-27).xlsx")

    ka_ledger_2526_exists  = os.path.exists(ka_ledger_2526_path)
    ka_tax_pnl_2526_exists = os.path.exists(ka_tax_pnl_2526_path)
    ka_ledger_2627_exists  = os.path.exists(ka_ledger_2627_path)
    ka_tax_pnl_2627_exists = os.path.exists(ka_tax_pnl_2627_path)

    ka_ledger_exists  = ka_ledger_2627_exists and ka_ledger_2526_exists
    ka_tax_pnl_exists = ka_tax_pnl_2627_exists and ka_tax_pnl_2526_exists

    ka_mstock_ledger_2526 = parse_mstock_ledger(ka_ledger_2526_path) if ka_ledger_2526_exists else {}
    ka_mstock_tax_2526   = parse_mstock_tax_pnl(ka_tax_pnl_2526_path) if ka_tax_pnl_2526_exists else {}
    ka_mstock_ledger_2627 = parse_mstock_ledger(ka_ledger_2627_path) if ka_ledger_2627_exists else {}
    ka_mstock_tax_2627   = parse_mstock_tax_pnl(ka_tax_pnl_2627_path) if ka_tax_pnl_2627_exists else {}

    # Merge 25-26 and 26-27 into final ka_mstock_ledger & ka_mstock_tax
    ka_mstock_ledger = {}
    for m, entry in ka_mstock_ledger_2526.items():
        ka_mstock_ledger[m] = dict(entry)
    for m, entry in ka_mstock_ledger_2627.items():
        if m in ka_mstock_ledger:
            ka_mstock_ledger[m]["mtf_interest"] = round(ka_mstock_ledger[m]["mtf_interest"] + entry.get("mtf_interest", 0.0), 2)
            ka_mstock_ledger[m]["dp_charges"]   = round(ka_mstock_ledger[m]["dp_charges"]   + entry.get("dp_charges",   0.0), 2)
            ka_mstock_ledger[m]["mtf_position"] = max(ka_mstock_ledger[m]["mtf_position"], entry.get("mtf_position", 0.0))
        else:
            ka_mstock_ledger[m] = dict(entry)

    ka_mstock_tax = {}
    for m, entry in ka_mstock_tax_2526.items():
        ka_mstock_tax[m] = dict(entry)
    for m, entry in ka_mstock_tax_2627.items():
        if m in ka_mstock_tax:
            ka_mstock_tax[m]["brokerage"]    = round(ka_mstock_tax[m]["brokerage"]    + entry.get("brokerage",    0.0), 2)
            ka_mstock_tax[m]["tax_other_stt"] = round(ka_mstock_tax[m]["tax_other_stt"] + entry.get("tax_other_stt", 0.0), 2)
        else:
            ka_mstock_tax[m] = dict(entry)

    # ── Zerodha files ──────────────────────────────────────────
    z_taxpnl_2526 = os.path.join(expense_dir, "taxpnl-RIM544-2025_2026.xlsx")
    z_taxpnl_2627 = os.path.join(expense_dir, "taxpnl-RIM544-2026_2027.xlsx")

    # Dynamically discover all Zerodha Interest Statement CSVs in expense_dir (e.g. 2025-2026, 2026-2027, ...)
    z_int_files = []
    if os.path.exists(expense_dir):
        for fname in sorted(os.listdir(expense_dir)):
            fl = fname.lower()
            if fl.endswith(".csv") and "interest statement" in fl and ("rim544" in fl or "zerodha" in fl):
                z_int_files.append(os.path.join(expense_dir, fname))

    zerodha_int_files_exist = len(z_int_files) > 0
    zerodha_files_exist = os.path.exists(z_taxpnl_2526) or os.path.exists(z_taxpnl_2627) or zerodha_int_files_exist

    # Parse Other Debits (DP charges, pledge charges; MTF interest fallback only if no Interest Statement CSVs)
    def _merge_other_debits(base, overlay):
        for m, entry in overlay.items():
            if m in base:
                base[m]["mtf_interest"]   = round(base[m]["mtf_interest"]   + entry.get("mtf_interest",   0.0), 2)
                base[m]["dp_charges"]     = round(base[m]["dp_charges"]     + entry.get("dp_charges",     0.0), 2)
                base[m]["pledge_charges"] = round(base[m]["pledge_charges"] + entry.get("pledge_charges", 0.0), 2)
            else:
                base[m] = dict(entry)
        return base

    zerodha_other = {}
    zerodha_other = _merge_other_debits(zerodha_other, parse_zerodha_other_debits(z_taxpnl_2526))
    zerodha_other = _merge_other_debits(zerodha_other, parse_zerodha_other_debits(z_taxpnl_2627))

    # Parse Tradewise Exits (brokerage + STT) from both FY files
    def _merge_tradewise(base, overlay):
        for m, entry in overlay.items():
            if m in base:
                base[m]["brokerage"] = round(base[m]["brokerage"] + entry.get("brokerage", 0.0), 2)
                base[m]["tax_stt"]   = round(base[m]["tax_stt"]   + entry.get("tax_stt",   0.0), 2)
            else:
                base[m] = dict(entry)
        return base

    zerodha_trade = {}
    zerodha_trade = _merge_tradewise(zerodha_trade, parse_zerodha_tradewise(z_taxpnl_2526))
    zerodha_trade = _merge_tradewise(zerodha_trade, parse_zerodha_tradewise(z_taxpnl_2627))

    # Parse Interest Statements (Authoritative monthly MTF Interest + month-end MTF Loan Position)
    zerodha_mtf_interest = {}
    zerodha_mtf_position = {}
    for z_int_path in z_int_files:
        parsed_int = parse_zerodha_interest_statement_details(z_int_path)
        for m, entry in parsed_int.items():
            zerodha_mtf_interest[m] = max(zerodha_mtf_interest.get(m, 0.0), entry.get("mtf_interest", 0.0))
            zerodha_mtf_position[m] = max(zerodha_mtf_position.get(m, 0.0), entry.get("mtf_position", 0.0))

    selected_broker = broker or "All"

    # ── LIFO realized P&L ─────────────────────────────────────
    query = db.query(Transaction)
    if selected_broker.lower() != "all":
        query = query.filter(Transaction.broker.ilike(selected_broker))
    query = _apply_analytics_filters(query, Transaction)
    txs = query.all()

    settlement = compute_lifo_settlement(txs)

    lifo_pnl_map = {}
    for row in settlement:
        if row.get("pnl") is None or row.get("sell_date") is None:
            continue
        sd = row["sell_date"]
        if isinstance(sd, str):
            sd = datetime.fromisoformat(sd)
        month_key = sd.strftime("%Y-%m")
        lifo_pnl_map[month_key] = lifo_pnl_map.get(month_key, 0.0) + float(row["pnl"])

    # Collect all month keys including dividend months
    zerodha_months = (
        set(zerodha_other.keys()) |
        set(zerodha_trade.keys()) |
        set(zerodha_mtf_interest.keys()) |
        set(zerodha_mtf_position.keys())
    )

    dividend_months = set()
    for b_key, b_dict in parsed_dividends.items():
        if selected_broker.lower() == "all" or selected_broker.lower() == b_key:
            dividend_months.update(b_dict.keys())

    all_months = sorted(list(
        set(lifo_pnl_map.keys()) |
        set(mstock_ledger.keys()) |
        set(mstock_tax.keys()) |
        set(ka_mstock_ledger.keys()) |
        set(ka_mstock_tax.keys()) |
        zerodha_months |
        dividend_months
    ))
    
    months_list = []
    for m in all_months:
        pnl = round(lifo_pnl_map.get(m, 0.0), 2)

        # ── Dividend ──────────────────────────────────────────
        if selected_broker.lower() == "all":
            dividend_val = round(sum(b_dict.get(m, 0.0) for b_dict in parsed_dividends.values()), 2)
        else:
            b_dict = parsed_dividends.get(selected_broker.lower(), {})
            dividend_val = round(b_dict.get(m, 0.0), 2)

        # ── MStock expenses ───────────────────────────────────
        if selected_broker.lower() in ("all", "mstock"):
            ms_ledger = mstock_ledger.get(m, {"mtf_interest": 0.0, "dp_charges": 0.0, "mtf_position": 0.0})
            ms_tax    = mstock_tax.get(m, {"brokerage": 0.0, "tax_other_stt": 0.0})
        else:
            ms_ledger = {"mtf_interest": 0.0, "dp_charges": 0.0, "mtf_position": 0.0}
            ms_tax    = {"brokerage": 0.0, "tax_other_stt": 0.0}

        ms_mtf_int    = ms_ledger.get("mtf_interest", 0.0)
        ms_dp         = ms_ledger.get("dp_charges",   0.0)
        ms_brokerage  = ms_tax.get("brokerage",       0.0)
        ms_tax_stt    = ms_tax.get("tax_other_stt",   0.0)
        ms_mtf_pos    = ms_ledger.get("mtf_position", 0.0)

        # ── Mstock_KA expenses ────────────────────────────────
        if selected_broker.lower() in ("all", "mstock_ka"):
            ka_ms_ledger = ka_mstock_ledger.get(m, {"mtf_interest": 0.0, "dp_charges": 0.0, "mtf_position": 0.0})
            ka_ms_tax    = ka_mstock_tax.get(m, {"brokerage": 0.0, "tax_other_stt": 0.0})
        else:
            ka_ms_ledger = {"mtf_interest": 0.0, "dp_charges": 0.0, "mtf_position": 0.0}
            ka_ms_tax    = {"brokerage": 0.0, "tax_other_stt": 0.0}

        ka_ms_mtf_int    = ka_ms_ledger.get("mtf_interest", 0.0)
        ka_ms_dp         = ka_ms_ledger.get("dp_charges",   0.0)
        ka_ms_brokerage  = ka_ms_tax.get("brokerage",       0.0)
        ka_ms_tax_stt    = ka_ms_tax.get("tax_other_stt",   0.0)
        ka_ms_mtf_pos    = ka_ms_ledger.get("mtf_position", 0.0)

        # ── Zerodha expenses ──────────────────────────────────
        if selected_broker.lower() in ("all", "zerodha"):
            z_other = zerodha_other.get(m, {"mtf_interest": 0.0, "dp_charges": 0.0, "pledge_charges": 0.0})
            z_trade = zerodha_trade.get(m, {"brokerage": 0.0, "tax_stt": 0.0})
            z_pos   = zerodha_mtf_position.get(m, 0.0)
            # Authoritative MTF Interest from 'RIM544 - Interest Statement' CSVs when available
            z_mtf_int = zerodha_mtf_interest.get(m, 0.0) if zerodha_int_files_exist else z_other.get("mtf_interest", 0.0)
        else:
            z_other = {"mtf_interest": 0.0, "dp_charges": 0.0, "pledge_charges": 0.0}
            z_trade = {"brokerage": 0.0, "tax_stt": 0.0}
            z_pos   = 0.0
            z_mtf_int = 0.0

        z_dp            = z_other.get("dp_charges",      0.0)
        z_pledge        = z_other.get("pledge_charges",  0.0)
        z_brokerage     = z_trade.get("brokerage",       0.0)
        z_tax_stt       = z_trade.get("tax_stt",         0.0)

        # ── Combined ──────────────────────────────────────────
        total_mtf_int    = round(ms_mtf_int   + ka_ms_mtf_int   + z_mtf_int,    2)
        total_dp         = round(ms_dp        + ka_ms_dp        + z_dp,         2)
        total_pledge     = round(z_pledge,                                      2)
        total_brokerage  = round(ms_brokerage + ka_ms_brokerage + z_brokerage,  2)
        total_tax_stt    = round(ms_tax_stt   + ka_ms_tax_stt   + z_tax_stt,    2)
        total_mtf_pos    = max(ms_mtf_pos, ka_ms_mtf_pos, z_pos)

        actual_pnl = round(
            pnl + dividend_val - total_mtf_int - total_dp - total_pledge - total_brokerage - total_tax_stt,
            2
        )

        months_list.append({
            "month":          m,
            "realized_pnl":   pnl,
            "dividend":       dividend_val,
            "mtf_interest":   total_mtf_int,
            "dp_charges":     total_dp,
            "pledge_charges": total_pledge,
            "brokerage":      total_brokerage,
            "tax_other_stt":  total_tax_stt,
            "actual_net_pnl": actual_pnl,
            "mtf_position":   total_mtf_pos,
        })

    return {
        "months": months_list,
        "mstock_files_missing": not (ledger_exists and tax_pnl_exists),
        "ledger_exists": ledger_exists,
        "tax_pnl_exists": tax_pnl_exists,
        "zerodha_files_exist": zerodha_files_exist,
        "mstock_ka_files_missing": not (ka_ledger_exists and ka_tax_pnl_exists),
        "mstock_ka_ledger_exists": ka_ledger_exists,
        "mstock_ka_tax_pnl_exists": ka_tax_pnl_exists,
    }


class InitiatePullExpensesPayload(BaseModel):
    broker: str


class PullExpensesPayload(BaseModel):
    broker: str
    otp: Optional[str] = ""


active_pull_sessions = {}


def parse_mstock_credentials(filepath: str) -> dict:
    if not os.path.exists(filepath):
        raise FileNotFoundError(f"Credentials file not found: {filepath}")
    import re
    creds = {}
    with open(filepath, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            if ":" in line:
                key, val = line.split(":", 1)
                key_norm = re.sub(r"\s+", "_", key.strip().lower())
                creds[key_norm] = val.strip()
                
    mapped = {}
    for k, v in creds.items():
        if "username" in k:
            mapped["username"] = v
        elif "password" in k:
            mapped["password"] = v
        elif "api_key" in k:
            mapped["api_key"] = v
        elif "totp" in k or "2_a" in k or "2a" in k:
            mapped["totp_key"] = v
    return mapped


@router.post("/analytics/pull-expenses/initiate")
def initiate_pull_expenses(
    payload: InitiatePullExpensesPayload,
    current_user: User = Depends(get_current_user)
):
    import os
    from playwright.sync_api import sync_playwright
    
    broker = payload.broker.lower()
    if broker not in ("mstock", "mstock_ka"):
        raise HTTPException(status_code=400, detail="Invalid broker. Supported: mstock, mstock_ka")
        
    root_dir = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    expense_dir = os.path.join(root_dir, "Manual Data", "Expense")
    os.makedirs(expense_dir, exist_ok=True)
    
    is_ka = (broker == "mstock_ka")
    
    # 1. Resolve Credentials
    if is_ka:
        creds_file = os.path.join(root_dir, "mstock_credentials_KA.txt")
        mobile_no = "9910302667"
        ledger_filename = "MA135204_Ledger_Report (2026-27).xlsx"
        tax_pnl_filename = "Tax_PNL Mstock_KA (2026-27).xlsx"
    else:
        creds_file = os.path.join(root_dir, "mstock_credentials.txt")
        mobile_no = "9910100289"
        ledger_filename = "MA108170_Ledger_Report (26-27).xlsx"
        tax_pnl_filename = "Tax_PNL_Mstock (26-27).xlsx"
        
    try:
        creds = parse_mstock_credentials(creds_file)
        password = creds.get("password")
        if not password:
            raise ValueError("Password not found in credentials file.")
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to read credentials: {str(e)}")
        
    # Clean up any existing active session for this broker
    if broker in active_pull_sessions:
        try:
            sess = active_pull_sessions[broker]
            sess["page"].close()
            sess["context"].close()
            sess["browser"].close()
            sess["playwright"].stop()
        except Exception:
            pass
        del active_pull_sessions[broker]
        
    p = sync_playwright().start()
    try:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
            viewport={"width": 1280, "height": 720}
        )
        page = context.new_page()
        
        # Go to login
        page.goto("https://trade.mstock.com/#/login")
        page.get_by_role("button", name="Login with Credentials").click()
        page.get_by_role("textbox", name="Enter Mobile Number / Client").fill(mobile_no)
        page.get_by_role("textbox", name="Enter Mobile Number / Client").press("Tab")
        page.get_by_role("textbox", name="Enter Password").fill(password)
        page.get_by_role("button", name="Login").click()
        
        # Wait for OTP input boxes to render (triggers OTP SMS/email)
        page.wait_for_selector("input", timeout=20000)
        
        active_pull_sessions[broker] = {
            "playwright": p,
            "browser": browser,
            "context": context,
            "page": page,
            "ledger_filename": ledger_filename,
            "tax_pnl_filename": tax_pnl_filename,
            "expense_dir": expense_dir
        }
        
        return {
            "status": "otp_required",
            "message": "OTP has been triggered on your registered mobile/email. Please enter it to proceed."
        }
        
    except Exception as e:
        try:
            page.close()
            context.close()
            browser.close()
        except Exception:
            pass
        try:
            p.stop()
        except Exception:
            pass
        raise HTTPException(status_code=500, detail=f"Failed to initiate login and trigger OTP: {str(e)}")


@router.post("/analytics/pull-expenses")
def pull_expenses(
    payload: PullExpensesPayload,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    import os
    
    broker = payload.broker.lower()
    otp = payload.otp.strip() if payload.otp else ""
    
    if broker not in active_pull_sessions:
        raise HTTPException(status_code=400, detail="No active session found for this broker. Please initiate login first.")
        
    if not otp or len(otp) != 6 or not otp.isdigit():
        raise HTTPException(status_code=400, detail="OTP must be a 6-digit number")
        
    session = active_pull_sessions[broker]
    page = session["page"]
    context = session["context"]
    browser = session["browser"]
    playwright_inst = session["playwright"]
    ledger_filename = session["ledger_filename"]
    tax_pnl_filename = session["tax_pnl_filename"]
    expense_dir = session["expense_dir"]
    
    try:
        # Fill OTP
        for idx, digit in enumerate(otp):
            page.get_by_role("textbox").nth(idx).fill(digit)
            
        # Wait for dashboard to load (Hamburger Menu is a good indicator)
        page.wait_for_selector('button[name="Hamburger Menu"]', timeout=30000)
        
        # Click hamburger menu and go to Ledger
        page.get_by_role("button", name="Hamburger Menu").click()
        page.locator("a").filter(has_text="Ledger").click()
        page.get_by_role("tab", name="Current F.Y.").click()
        page.get_by_role("button", name="Download").click()
        
        # Download Ledger
        with page.expect_download(timeout=30000) as download_info:
            page.get_by_role("button", name="EXCEL").click()
        download = download_info.value
        ledger_path = os.path.join(expense_dir, ledger_filename)
        download.save_as(ledger_path)
        
        # Close Ledger dialog
        page.get_by_role("button", name="Close").first.click()
        
        # Go to P/L Report -> Tax P/L
        page.get_by_role("tab", name="P/L Report").click()
        page.get_by_role("tab", name="Tax P/L").click()
        page.locator(".mat-mdc-select-arrow-wrapper").first.click()
        
        page.wait_for_selector("mat-option", timeout=5000)
        try:
            page.locator("mat-option").filter(has_text="-2027").click()
        except Exception:
            page.locator("#mat-option-1").get_by_text("-2027").click()
            
        page.get_by_role("button", name="Submit").click()
        page.get_by_role("button", name="Download").click()
        
        # Download Tax P&L
        with page.expect_download(timeout=30000) as download1_info:
            page.get_by_role("button", name="EXCELExcel format").click()
        download1 = download1_info.value
        tax_pnl_path = os.path.join(expense_dir, tax_pnl_filename)
        download1.save_as(tax_pnl_path)
        
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Playwright execution failed: {str(e)}")
    finally:
        # Clean up session
        try:
            page.close()
            context.close()
            browser.close()
        except Exception:
            pass
        try:
            playwright_inst.stop()
        except Exception:
            pass
        del active_pull_sessions[broker]
        
    # 3. Auto-run code behind "Scan Local Import"
    scan_result = None
    try:
        creds = db.query(BrokerCredentials).filter_by(user_id=current_user.id).all()
        for c in creds:
            bname = c.broker_name.upper()
            os.environ[f"{bname}_USERNAME"] = decrypt_value(c.encrypted_username) or ""
            os.environ[f"{bname}_PASSWORD"] = decrypt_value(c.encrypted_password) or ""
            if c.encrypted_pin:
                os.environ[f"{bname}_PIN"] = decrypt_value(c.encrypted_pin) or ""
            if c.encrypted_totp_key:
                os.environ[f"{bname}_TOTP_KEY"] = decrypt_value(c.encrypted_totp_key) or ""
            if c.encrypted_api_key:
                os.environ[f"{bname}_API_KEY"] = decrypt_value(c.encrypted_api_key) or ""
            if c.encrypted_api_secret:
                os.environ[f"{bname}_API_SECRET"] = decrypt_value(c.encrypted_api_secret) or ""
                
        try:
            run_trade_pullers()
        except Exception as ep:
            print("Error running trade pullers during auto-scan:", ep)
            
        scan_result = scan_and_import_directory(db)
    except Exception as es:
        print("Error running auto-scan:", es)
        
    return {
        "status": "success",
        "message": f"Successfully pulled expenses for {broker.upper()}.",
        "scan_result": scan_result
    }



class SectorOverridePayload(BaseModel):
    stock_symbol: str
    is_excluded: bool
    custom_category: Optional[str] = None


@router.get("/analytics/sector-overrides")
def get_sector_overrides(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    overrides = db.query(SectorAllocationOverride).all()
    return [
        {
            "stock_symbol": o.stock_symbol,
            "is_excluded": o.is_excluded,
            "custom_category": o.custom_category
        }
        for o in overrides
    ]


@router.post("/analytics/sector-overrides")
def save_sector_override(
    payload: SectorOverridePayload,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    override = db.query(SectorAllocationOverride).filter(
        SectorAllocationOverride.stock_symbol == payload.stock_symbol
    ).first()
    
    if override:
        override.is_excluded = payload.is_excluded
        override.custom_category = payload.custom_category
    else:
        override = SectorAllocationOverride(
            stock_symbol=payload.stock_symbol,
            is_excluded=payload.is_excluded,
            custom_category=payload.custom_category
        )
        db.add(override)
    
    db.commit()
    db.refresh(override)
    return {
        "stock_symbol": override.stock_symbol,
        "is_excluded": override.is_excluded,
        "custom_category": override.custom_category
    }


@router.get("/analytics/sector-allocation")
def analytics_sector_allocation(
    broker: Optional[str] = None,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Sector Allocation Treemap data.
    Groups active holdings by sector with total value and allocation %.
    Returns: [{sector: str, value: float, pct: float, stocks: [{script, value}]}]
    """
    query = db.query(Holding)
    if broker and broker.lower() != "all":
        query = query.filter(Holding.broker.ilike(broker))
    query = _apply_analytics_filters(query, Holding)
    holdings = query.all()

    # Fetch all overrides
    overrides = db.query(SectorAllocationOverride).all()
    overrides_dict = {o.stock_symbol: o for o in overrides}

    sector_map: dict = {}
    total_value = 0.0

    # Ensure "Others" is always present in the map
    sector_map["Others"] = {"value": 0.0, "stocks": []}

    for h in holdings:
        cv = float(h.current_value or 0.0)
        if cv <= 0:
            continue

        base_symbol = h.script.replace("-EQ", "").replace("-BE", "").replace("-BL", "").upper()
        override = overrides_dict.get(h.script) or overrides_dict.get(base_symbol)

        std_sector = _get_sector(h.script)
        target_sector = std_sector
        is_excluded = False

        if override:
            is_excluded = override.is_excluded
            if override.custom_category:
                target_sector = override.custom_category

        # Add to total value if not excluded
        if not is_excluded:
            if target_sector not in sector_map:
                sector_map[target_sector] = {"value": 0.0, "stocks": []}
            sector_map[target_sector]["value"] += cv
            total_value += cv
            
            # If not standard "Others", add to target sector's stock list
            if std_sector != "Others":
                sector_map[target_sector]["stocks"].append({"script": h.script, "value": round(cv, 2)})

        # If standard sector is "Others", always add to "Others" stocks list for drill-down management
        if std_sector == "Others":
            sector_map["Others"]["stocks"].append({
                "script": h.script,
                "value": round(cv, 2),
                "is_excluded": is_excluded,
                "custom_category": override.custom_category if override else None
            })

    result = []
    for sector, data in sorted(sector_map.items(), key=lambda x: x[1]["value"], reverse=True):
        if data["value"] <= 0 and sector != "Others":
            continue
        pct = (data["value"] / total_value * 100) if total_value > 0 else 0.0
        result.append({
            "sector": sector,
            "value": round(data["value"], 2),
            "pct": round(pct, 2),
            "stocks": sorted(data["stocks"], key=lambda s: s.get("value", 0), reverse=True)
        })

    return {"sectors": result, "total_value": round(total_value, 2)}


@router.get("/holdings-analysis")
def get_holdings_analysis(
    broker: Optional[str] = None,
    force_refresh: bool = False,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    from services.metadata_service import get_or_fetch_stock_metadata
    from models.stock_metadata import StockMetadata as SM

    # 1. Fetch current holdings
    query = db.query(Holding)
    if broker and broker.lower() != "all":
        query = query.filter(Holding.broker.ilike(broker))
    holdings = query.all()
    
    if not holdings:
        return {
            "holdings": [],
            "market_cap_summary": {
                "Large": {"value": 0.0, "pct": 0.0, "stock_count": 0, "stocks": []},
                "Mid": {"value": 0.0, "pct": 0.0, "stock_count": 0, "stocks": []},
                "Small": {"value": 0.0, "pct": 0.0, "stock_count": 0, "stocks": []}
            },
            "sector_summary": [],
            "portfolio_beta": 1.0,
            "nifty100_beta": 1.0,
            "beta_coverage_pct": 0.0
        }
        
    # Get active scrip symbols
    scrips = list(set(h.script for h in holdings))
    
    # Fetch/caching metadata
    metadata_map = get_or_fetch_stock_metadata(db, scrips, force_refresh=force_refresh)
    
    # Load Excel metadata mapping with in-memory mtime caching
    excel_map = {}
    excel_path = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "Market Cap & Beta Value.xlsx")
    if not os.path.exists(excel_path):
        excel_path = r"C:\My_work_RA\Antigravity\Market Cap & Beta Value.xlsx"

    global _EXCEL_BETA_CACHE
    if "_EXCEL_BETA_CACHE" not in globals():
        _EXCEL_BETA_CACHE = {"mtime": 0.0, "data": {}}

    if os.path.exists(excel_path):
        try:
            curr_mtime = os.path.getmtime(excel_path)
            if _EXCEL_BETA_CACHE["mtime"] == curr_mtime and _EXCEL_BETA_CACHE["data"]:
                excel_map = _EXCEL_BETA_CACHE["data"]
            else:
                def normalize_excel_cat(val) -> str:
                    if pd.isna(val) or not str(val).strip():
                        return None
                    v = str(val).strip().title()
                    if "Large" in v:
                        return "Large"
                    elif "Mid" in v:
                        return "Mid"
                    elif "Small" in v:
                        return "Small"
                    return None

                df = pd.read_excel(excel_path)
                df.columns = [c.strip() for c in df.columns]
                parsed_map = {}
                for _, row in df.iterrows():
                    symbol = str(row['Script']).strip().upper()
                    parsed_map[symbol] = {
                        'market_cap': float(row['Market Cap in Cr']) * 10_000_000 if not pd.isna(row['Market Cap in Cr']) else 0.0,
                        'beta': float(row['Beta']) if not pd.isna(row['Beta']) else None,
                        'pe': float(row['P/E']) if not pd.isna(row['P/E']) else None,
                        'industry': str(row['Industry']).strip() if not pd.isna(row['Industry']) else None,
                        'category': normalize_excel_cat(row.get('Category')) if 'Category' in df.columns else None
                    }
                _EXCEL_BETA_CACHE["mtime"] = curr_mtime
                _EXCEL_BETA_CACHE["data"] = parsed_map
                excel_map = parsed_map
        except Exception as e:
            print(f"Error loading Market Cap & Beta Value Excel mapping: {e}")

    def local_classify_market_cap(mcap: float) -> str:
        if mcap >= 200_000_000_000:   # >= 20,000 Cr
            return "Large"
        elif mcap >= 50_000_000_000:  # >= 5,000 Cr
            return "Mid"
        return "Small"

    # Detailed list of holdings with metadata
    holdings_list = []
    
    # Summaries maps (only include non-excluded stocks)
    cap_summary = {
        "Large": {"value": 0.0, "pct": 0.0, "stock_count": 0, "stocks": []},
        "Mid": {"value": 0.0, "pct": 0.0, "stock_count": 0, "stocks": []},
        "Small": {"value": 0.0, "pct": 0.0, "stock_count": 0, "stocks": []}
    }
    sector_summary = {}

    # Calculate total value for ALL stocks (for table display and contribution_pct)
    total_val_all = sum(float(h.current_value or 0.0) for h in holdings)

    # Calculate total value for INCLUDED stocks (for chart percentages)
    total_val_included = 0.0
    for h in holdings:
        cv = float(h.current_value or 0.0)
        if cv <= 0:
            continue
        meta = metadata_map.get(h.script)
        is_excluded = getattr(meta, 'is_excluded', False) if meta else False
        if not is_excluded:
            total_val_included += cv
    
    for h in holdings:
        cv = float(h.current_value or 0.0)
        if cv <= 0:
            continue
            
        meta = metadata_map.get(h.script)
        
        # Metadata values — sector_override takes priority
        comp_name = meta.company_name if meta else h.script
        raw_sector = meta.sector if meta else "Others"
        sector_override = getattr(meta, 'sector_override', None) if meta else None
        sector = sector_override or raw_sector
        
        # Override fields from excel if present
        script_key = h.script.strip().upper()
        excel_data = excel_map.get(script_key)
        
        if excel_data:
            market_cap_val = excel_data['market_cap']
            excel_cat = excel_data.get('category')
            if excel_cat:
                market_cap_cat = excel_cat
            else:
                market_cap_cat = local_classify_market_cap(market_cap_val)
            beta = excel_data['beta']
            pe_val = excel_data['pe']
            industry = excel_data['industry'] or (meta.industry if meta else "Others")
        else:
            market_cap_val = meta.market_cap if meta else 0.0
            market_cap_cat = meta.market_cap_category if meta else "Small"
            beta = meta.beta if meta else None
            pe_val = None
            industry = meta.industry if meta else "Others"
            
        is_excluded = getattr(meta, 'is_excluded', False) if meta else False
        
        # Contribution percentage relative to total portfolio (all stocks)
        contribution_pct = (cv / total_val_all * 100.0) if total_val_all > 0 else 0.0
        
        # Weighted beta value: stock contribution %age x Beta
        actual_beta = beta if beta is not None else 1.0
        weighted_beta = (contribution_pct / 100.0) * actual_beta
        
        # Build holding object (always included in table)
        holding_obj = {
            "script": h.script,
            "broker": h.broker,
            "quantity": h.quantity,
            "avg_price": h.avg_price,
            "ltp": h.ltp,
            "current_value": cv,
            "pnl": h.pnl,
            "company_name": comp_name,
            "sector": sector,
            "sector_override": sector_override,
            "raw_sector": raw_sector,
            "industry": industry,
            "market_cap": market_cap_val,
            "market_cap_category": market_cap_cat,
            "beta": actual_beta,
            "beta_is_actual": beta is not None,
            "contribution_pct": round(contribution_pct, 2),
            "is_excluded": is_excluded,
            "pe": pe_val,
            "weighted_beta": round(weighted_beta, 4)
        }
        holdings_list.append(holding_obj)
        
        # Skip excluded stocks from chart aggregations and beta
        if is_excluded:
            continue
        
        # Chart contribution percentage (relative to included stocks only)
        chart_pct = (cv / total_val_included * 100.0) if total_val_included > 0 else 0.0

        # 1. Cap summary aggregation
        if market_cap_cat not in cap_summary:
            cap_summary[market_cap_cat] = {"value": 0.0, "pct": 0.0, "stock_count": 0, "stocks": []}
        cap_summary[market_cap_cat]["value"] += cv
        cap_summary[market_cap_cat]["stock_count"] += 1
        cap_summary[market_cap_cat]["stocks"].append({
            "script": h.script,
            "company_name": comp_name,
            "value": cv,
            "contribution_pct": round(chart_pct, 2)
        })
        
        # 2. Sector summary aggregation
        if sector not in sector_summary:
            sector_summary[sector] = {"value": 0.0, "pct": 0.0, "stock_count": 0, "stocks": []}
        sector_summary[sector]["value"] += cv
        sector_summary[sector]["stock_count"] += 1
        sector_summary[sector]["stocks"].append({
            "script": h.script,
            "company_name": comp_name,
            "value": cv,
            "industry": industry,
            "beta": actual_beta,
            "beta_is_actual": beta is not None,
            "contribution_pct": round(chart_pct, 2)
        })
            
    # Normalize percentages
    for cat, cat_data in cap_summary.items():
        cat_data["pct"] = round((cat_data["value"] / total_val_included * 100.0) if total_val_included > 0 else 0.0, 2)
        cat_data["value"] = round(cat_data["value"], 2)
        cat_data["stocks"] = sorted(cat_data["stocks"], key=lambda x: x["value"], reverse=True)
        cat_total = cat_data["value"]
        for s in cat_data["stocks"]:
            s["category_contribution_pct"] = round((s["value"] / cat_total * 100.0) if cat_total > 0 else 0.0, 2)
            
    sector_list = []
    for s_name, s_data in sector_summary.items():
        pct = (s_data["value"] / total_val_included * 100.0) if total_val_included > 0 else 0.0
        s_data["stocks"] = sorted(s_data["stocks"], key=lambda x: x["value"], reverse=True)
        sect_total = s_data["value"]
        for s in s_data["stocks"]:
            s["sector_contribution_pct"] = round((s["value"] / sect_total * 100.0) if sect_total > 0 else 0.0, 2)
            
        sector_list.append({
            "sector": s_name,
            "value": round(s_data["value"], 2),
            "pct": round(pct, 2),
            "stock_count": s_data["stock_count"],
            "stocks": s_data["stocks"]
        })
        
    sector_list = sorted(sector_list, key=lambda x: x["value"], reverse=True)
    
    # Calculate portfolio beta and coverage of actual betas
    # Portfolio beta = sum of (contribution_pct / 100 * beta) for non-excluded positions
    portfolio_beta = sum(((h_obj["current_value"] / total_val_all) * h_obj["beta"]) for h_obj in holdings_list if not h_obj["is_excluded"]) if total_val_all > 0 else 1.0

    actual_beta_value_sum = 0.0
    for h in holdings:
        cv = float(h.current_value or 0.0)
        if cv <= 0:
            continue
        meta = metadata_map.get(h.script)
        is_ex = getattr(meta, 'is_excluded', False) if meta else False
        if is_ex:
            continue
        
        script_key = h.script.strip().upper()
        in_excel = script_key in excel_map and excel_map[script_key]['beta'] is not None
        in_db = meta is not None and meta.beta is not None
        if in_excel or in_db:
            actual_beta_value_sum += cv
            
    beta_coverage_pct = (actual_beta_value_sum / total_val_included * 100.0) if total_val_included > 0 else 0.0

    return {
        "holdings": holdings_list,
        "market_cap_summary": cap_summary,
        "sector_summary": sector_list,
        "portfolio_beta": round(portfolio_beta, 3),
        "nifty100_beta": 1.0,
        "beta_coverage_pct": round(beta_coverage_pct, 2)
    }


class ExcludeRequest(BaseModel):
    symbol: str
    is_excluded: bool

@router.put("/holdings-analysis/exclude")
def toggle_holding_exclusion(
    req: ExcludeRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Toggle a stock's exclusion from Market Cap / Sector charts."""
    from models.stock_metadata import StockMetadata as SM
    meta = db.query(SM).filter(SM.symbol == req.symbol).first()
    if not meta:
        raise HTTPException(status_code=404, detail=f"Metadata not found for {req.symbol}")
    meta.is_excluded = req.is_excluded
    db.commit()
    return {"symbol": req.symbol, "is_excluded": req.is_excluded}


class SectorOverrideRequest(BaseModel):
    symbol: str
    sector_override: str

@router.put("/holdings-analysis/sector-override")
def update_sector_override(
    req: SectorOverrideRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Override the sector classification for a stock."""
    from models.stock_metadata import StockMetadata as SM
    meta = db.query(SM).filter(SM.symbol == req.symbol).first()
    if not meta:
        raise HTTPException(status_code=404, detail=f"Metadata not found for {req.symbol}")
    # Empty string means clear the override
    meta.sector_override = req.sector_override.strip() if req.sector_override.strip() else None
    db.commit()
    return {"symbol": req.symbol, "sector_override": meta.sector_override}


@router.get("/analytics/capital-efficiency")
def analytics_capital_efficiency(
    broker: Optional[str] = None,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Historical Capital Deployed & Efficiency Metrics.
    Returns monthly data from Jan 2025 to current month:
    [{month, opening_balance, total_buys, total_sells, realized_profit,
      capital_deployed, trading_eff, rotation_eff, capital_return}]
    """
    from services.capital_analytics import compute_capital_efficiency
    return compute_capital_efficiency(db, broker)


@router.get("/analytics/stock-value-buckets")
def analytics_stock_value_buckets(
    broker: Optional[str] = None,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Returns stock count and percentage distribution by current holding value buckets.
    Buckets:
      - 0 - 50,000
      - 50,001 - 1,00,000
      - 1,00,001 - 2,00,000
      - 2,00,001 - 3,00,000
      - 3,00,001 - 4,00,000
      - Above 4 Lacs
    """
    query = db.query(Holding)
    if broker and broker.lower() != "all":
        query = query.filter(Holding.broker.ilike(broker))
    query = _apply_analytics_filters(query, Holding)
    holdings = query.all()

    # Aggregate current value per stock script
    stock_values: Dict[str, float] = {}
    for h in holdings:
        cv = float(h.current_value or (h.quantity * (h.ltp or h.avg_price or 0.0)) or 0.0)
        if cv <= 0 and (h.quantity or 0) <= 0:
            continue
        script = h.script
        stock_values[script] = stock_values.get(script, 0.0) + cv

    # Only consider stocks with current_value > 0
    active_stocks = [(script, val) for script, val in stock_values.items() if val > 0]
    total_stocks = len(active_stocks)
    total_portfolio_value = sum(val for _, val in active_stocks)

    bucket_defs = [
        ("0-50K", "0 - 50,000", 0, 50000),
        ("50K-1L", "50,001 - 1,00,000", 50000, 100000),
        ("1L-2L", "1,00,001 - 2,00,000", 100000, 200000),
        ("2L-3L", "2,00,001 - 3,00,000", 200000, 300000),
        ("3L-4L", "3,00,001 - 4,00,000", 300000, 400000),
        (">4L", "Above 4 Lacs", 400000, float("inf")),
    ]

    bins = []
    for label, full_label, lo, hi in bucket_defs:
        if hi == float("inf"):
            matching = [(s, v) for s, v in active_stocks if v > lo]
        elif lo == 0:
            matching = [(s, v) for s, v in active_stocks if 0 < v <= hi]
        else:
            matching = [(s, v) for s, v in active_stocks if lo < v <= hi]

        count = len(matching)
        pct = round((count / total_stocks * 100), 2) if total_stocks > 0 else 0.0
        bucket_val = round(sum(v for _, v in matching), 2)
        stocks_sample = sorted(matching, key=lambda x: x[1], reverse=True)

        bins.append({
            "bin_label": label,
            "full_label": full_label,
            "count": count,
            "pct": pct,
            "total_value": bucket_val,
            "min_val": lo,
            "max_val": None if hi == float("inf") else hi,
            "stocks": [{"script": s, "value": round(v, 2)} for s, v in stocks_sample]
        })

    return {
        "bins": bins,
        "total_stocks": total_stocks,
        "total_value": round(total_portfolio_value, 2)
    }



@router.get("/analytics/tax-drag")
def analytics_tax_drag(
    broker: Optional[str] = None,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    LIFO vs FIFO Tax Drag Delta.
    Applies Indian equity tax rates: 15% STCG (<365 days), 10% LTCG (>=365 days).
    Returns: [{month, lifo_tax, fifo_tax, delta}]
    """
    query = db.query(Transaction)
    if broker and broker.lower() != "all":
        query = query.filter(Transaction.broker.ilike(broker))
    query = _apply_analytics_filters(query, Transaction)
    txs = query.all()

    def _tax(pnl: float, holding_days: int) -> float:
        if pnl <= 0:
            return 0.0
        rate = 0.10 if holding_days >= 365 else 0.15
        return round(pnl * rate, 2)

    def _monthly_taxes(settlement):
        month_map: dict = {}
        for row in settlement:
            if row.get("pnl") is None or row.get("sell_date") is None:
                continue
            hd = row.get("holding_days") or 0
            sd = row["sell_date"]
            if isinstance(sd, str):
                sd = datetime.fromisoformat(sd)
            month_key = sd.strftime("%Y-%m")
            tax = _tax(float(row["pnl"]), int(hd))
            month_map[month_key] = month_map.get(month_key, 0.0) + tax
        return month_map

    lifo_settlement = compute_lifo_settlement(txs)
    fifo_settlement = compute_fifo_settlement(txs)

    lifo_taxes = _monthly_taxes(lifo_settlement)
    fifo_taxes = _monthly_taxes(fifo_settlement)

    all_months = sorted(set(list(lifo_taxes.keys()) + list(fifo_taxes.keys())))
    result = [
        {
            "month": m,
            "lifo_tax": round(lifo_taxes.get(m, 0.0), 2),
            "fifo_tax": round(fifo_taxes.get(m, 0.0), 2),
            "delta": round(fifo_taxes.get(m, 0.0) - lifo_taxes.get(m, 0.0), 2)
        }
        for m in all_months
    ]
    return result


@router.get("/analytics/volatility")
def analytics_volatility(
    broker: Optional[str] = None,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Portfolio Volatility Metrics: Beta and Sharpe Ratio.
    Beta = cov(port, nifty) / var(nifty) approximated from monthly return series.
    Sharpe = (mean_monthly_return / std_monthly_return) * sqrt(12)
    Uses LIFO monthly-return series as portfolio return proxy.
    Returns: {beta: float, sharpe: float, monthly_returns: [{month, portfolio_return}],
              data_months: int, sufficient_data: bool}
    """
    # Get LIFO monthly returns for portfolio
    query = db.query(Transaction)
    if broker and broker.lower() != "all":
        query = query.filter(Transaction.broker.ilike(broker))
    query = _apply_analytics_filters(query, Transaction)
    txs = query.all()
    settlement = compute_lifo_settlement(txs)

    month_map: dict = {}
    for row in settlement:
        if (
            row.get("pnl") is None
            or row.get("sell_date") is None
            or not row.get("holding_days")
            or not row.get("price")
            or not row.get("qty")
        ):
            continue
        hd = float(row["holding_days"])
        if hd <= 0:
            continue
        buy_price = float(row["price"])
        sell_price = float(row.get("average_of_price") or 0.0)
        qty = float(row["qty"])
        if buy_price <= 0:
            continue
        row_return = ((sell_price - buy_price) / buy_price) * (30.0 / hd) * 100.0
        buy_amount = buy_price * qty

        sd = row["sell_date"]
        if isinstance(sd, str):
            sd = datetime.fromisoformat(sd)
        mk = sd.strftime("%Y-%m")
        if mk not in month_map:
            month_map[mk] = {"ws": 0.0, "ta": 0.0}
        month_map[mk]["ws"] += row_return * buy_amount
        month_map[mk]["ta"] += buy_amount

    monthly_series = sorted([
        {"month": k, "portfolio_return": round(v["ws"] / v["ta"], 4) if v["ta"] > 0 else 0.0}
        for k, v in month_map.items()
    ], key=lambda x: x["month"])

    port_returns = [r["portfolio_return"] for r in monthly_series]

    sufficient = len(port_returns) >= 3

    sharpe = 0.0
    beta = 1.0  # default neutral beta

    if sufficient:
        mean_r = sum(port_returns) / len(port_returns)
        if len(port_returns) >= 2:
            std_r = _statistics.stdev(port_returns)
            sharpe = round((mean_r / std_r) * _math.sqrt(12), 4) if std_r > 0 else 0.0

        # Approximate beta: use Nifty50 long-run monthly return ~1.0% as benchmark
        # beta = cov(port, bench) / var(bench)
        # Simplified: use correlation-based proxy since we don't pull live Nifty data
        # beta = mean(port_returns) / 1.0 (normalised to Nifty ~1%/month baseline)
        nifty_monthly_baseline = 1.0  # %
        try:
            port_variance = _statistics.variance(port_returns) if len(port_returns) >= 2 else 1.0
            # Rough beta: how much does this portfolio move vs a 1% Nifty baseline
            beta = round(mean_r / nifty_monthly_baseline, 4) if nifty_monthly_baseline != 0 else 1.0
            beta = max(-5.0, min(5.0, beta))  # clamp to reasonable range
        except Exception:
            beta = 1.0

    return {
        "beta": beta,
        "sharpe": sharpe,
        "monthly_returns": monthly_series,
        "data_months": len(port_returns),
        "sufficient_data": sufficient
    }


# --- Watchlist Feature Module Endpoints ---

class WatchlistActionToggleRequest(BaseModel):
    script: str
    section: str
    checked: bool

class WatchlistManualAddRequest(BaseModel):
    script: str

@router.post("/watchlist/action")
def toggle_watchlist_action(
    req: WatchlistActionToggleRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    existing = db.query(WatchlistAction).filter(
        WatchlistAction.script == req.script,
        WatchlistAction.section == req.section
    ).first()
    
    if req.checked:
        if existing:
            existing.checked_at = datetime.now()
        else:
            action = WatchlistAction(
                script=req.script,
                section=req.section,
                checked_at=datetime.now()
            )
            db.add(action)
    else:
        if existing:
            db.delete(existing)
    
    db.commit()
    return {"success": True, "checked": req.checked}

@router.post("/watchlist/manual")
def add_watchlist_manual(
    req: WatchlistManualAddRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    existing = db.query(WatchlistManualScript).filter(
        WatchlistManualScript.script == req.script
    ).first()
    
    if not existing:
        manual = WatchlistManualScript(
            script=req.script,
            tag_type="MANUAL",
            created_at=datetime.now()
        )
        db.add(manual)
        db.commit()
        
        audit = AuditLog(
            category="WATCHLIST",
            description=f"Script {req.script} manually moved to Watchlist."
        )
        db.add(audit)
        db.commit()
        
    return {"success": True, "script": req.script}

@router.delete("/watchlist/manual/{script}")
def delete_watchlist_manual(
    script: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    existing = db.query(WatchlistManualScript).filter(
        WatchlistManualScript.script == script
    ).first()
    
    if existing:
        db.delete(existing)
        db.commit()
        
        audit = AuditLog(
            category="WATCHLIST",
            description=f"Script {script} removed from manual Watchlist."
        )
        db.add(audit)
        db.commit()
        
        return {"success": True, "deleted": True}
    return {"success": True, "deleted": False}

def get_today_latest_orders_by_script(db: Session):
    from datetime import datetime, time
    from sqlalchemy import desc
    today_start = datetime.combine(datetime.now().date(), time.min)
    orders = db.query(ExecutedOrder).filter(
        ExecutedOrder.execution_time >= today_start
    ).order_by(
        desc(ExecutedOrder.execution_time),
        desc(ExecutedOrder.id)
    ).all()
    
    latest_orders = {}
    for o in orders:
        script = o.script
        if script not in latest_orders:
            latest_orders[script] = o
    return latest_orders

def resolve_watchlist_action(script: str, section: str, latest_orders: dict, db: Session):
    order = latest_orders.get(script)
    if order:
        return True, order.buy_sell.upper()
        
    action_record = db.query(WatchlistAction).filter(
        WatchlistAction.script == script,
        WatchlistAction.section == section
    ).first()
    
    if action_record:
        time_diff = datetime.now() - action_record.checked_at.replace(tzinfo=None)
        if time_diff.total_seconds() < 24 * 60 * 60:
            return True, "MANUAL"
        else:
            db.delete(action_record)
            db.commit()
    return False, None

@router.get("/watchlist/section1")
def get_watchlist_section1(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    WatchlistComment.__table__.create(bind=engine, checkfirst=True)
    comments_map = {c.script: c.comment for c in db.query(WatchlistComment).all()}

    latest_orders = get_today_latest_orders_by_script(db)
    holdings = db.query(Holding).all()
    if not holdings:
        return []
        
    manual_scripts = {m.script for m in db.query(WatchlistManualScript).all()}
    
    scrips = [h.script for h in holdings]
    live_prices = {}
    try:
        live_prices = fetch_live_prices(scrips)
    except Exception as e:
        print(f"Error fetching live prices for section1 watchlist: {e}")
        
    # Bulk-load all transactions for active holdings, grouped by script (unified LIFO across brokers)
    unique_scrips = list(dict.fromkeys(scrips))
    all_txs = db.query(Transaction).filter(Transaction.script.in_(unique_scrips)).all()
    txs_by_script = {}
    for t in all_txs:
        if t.script not in txs_by_script:
            txs_by_script[t.script] = []
        txs_by_script[t.script].append(t)

    holdings_by_script = {}
    for h in holdings:
        if h.script not in holdings_by_script:
            holdings_by_script[h.script] = []
        holdings_by_script[h.script].append(h)

    # Compute Mutual Funds matches for all holdings scripts
    mf_matches = {}
    try:
        live_holdings_dicts = [
            {
                "script": h.script,
                "broker": h.broker,
                "quantity": h.quantity,
                "avg_price": h.avg_price,
                "ltp": h.ltp,
            }
            for h in holdings
        ]
        mf_matches = mf_engine.get_matching_funds_for_holdings(live_holdings_dicts)
    except Exception as e_mf:
        print(f"Error computing MF matches for watchlist section1: {e_mf}")
    order_map = {"H": 0, "P": 1, "Q": 2, "J": 3, "HV": 4, "HS": 5, "IC": 6}

    results = []
    for script, script_holdings in holdings_by_script.items():
        is_manual = script in manual_scripts
        active_holdings = [h for h in script_holdings if h.quantity is not None and h.quantity > 0]
        if not active_holdings and not is_manual:
            continue

        ref_h = active_holdings[0] if active_holdings else script_holdings[0]
        ltp = live_prices[script]["price"] if (script in live_prices and live_prices[script]["price"] > 0) else ref_h.ltp
        change_pct = live_prices[script]["change_pct"] if (script in live_prices) else 0.0
        if ltp is None or ltp == 0:
            ltp = ref_h.avg_price

        txs = txs_by_script.get(script, [])

        open_buys = []
        if txs:
            settlement = compute_lifo_settlement(txs)
            open_buys = [r for r in settlement if r.get("comment") == "Unsettled" and r.get("type") == "Buy" and r.get("buy_date") is not None]

        if not open_buys:
            if not is_manual:
                continue
            buying_date = None
            buying_price = ref_h.avg_price
            remaining_qty = ref_h.quantity
            broker = ref_h.broker
            is_partial = False
        else:
            most_recent_open_buy = max(open_buys, key=lambda x: x["buy_date"])
            buying_date = most_recent_open_buy["buy_date"]
            buying_price = most_recent_open_buy["price"]
            remaining_qty = most_recent_open_buy["qty"]
            broker = most_recent_open_buy.get("broker") or ref_h.broker

            orig_lot_qty = sum(
                t.quantity for t in txs
                if t.buy_sell.upper() == 'BUY'
                and t.transaction_date.date() == buying_date.date()
                and (t.broker or "").strip().lower() == (broker or "").strip().lower()
            )

            is_partial = False
            if orig_lot_qty > 0 and remaining_qty < orig_lot_qty:
                is_partial = True

        gain = 0.0
        if buying_price and buying_price > 0:
            gain = ((ltp - buying_price) / buying_price) * 100.0

        if gain >= 4.0 or is_manual:
            value = remaining_qty * ltp
            total_script_qty = (
                sum(b["qty"] for b in open_buys)
                if open_buys
                else sum(h.quantity for h in active_holdings if h.quantity)
            )
            total_market_value = int(total_script_qty * ltp) if total_script_qty > 0 else 0
            lot_value_pct = round((value / (total_script_qty * ltp)) * 100.0, 1) if (total_script_qty * ltp) > 0 else 0.0
            potential_profit = remaining_qty * (ltp - buying_price) if buying_price else 0.0

            action_checked, action_type = resolve_watchlist_action(script, 'section1', latest_orders, db)

            scrip_matches = list(mf_matches.get(script, []))
            scrip_matches.sort(key=lambda x: order_map.get(x["fund_code"], 99))
            cleaned_matches = []
            for m in scrip_matches:
                cleaned_matches.append({
                    "fund_code": m["fund_code"],
                    "fund_name": m["fund_name"],
                    "mf_category": m.get("mf_category") or ("Value" if m["fund_code"] in ["HV", "HS", "IC"] else "Flexicap"),
                    "latest_value": float(m["latest_value"]) if (pd.notna(m["latest_value"]) and m["latest_value"] == m["latest_value"]) else 0.0,
                    "change_1m": float(m["change_1m"]) if (pd.notna(m["change_1m"]) and m["change_1m"] == m["change_1m"]) else 0.0,
                    "change_1m_pct": float(m["change_1m_pct"]) if (pd.notna(m["change_1m_pct"]) and m["change_1m_pct"] == m["change_1m_pct"]) else 0.0,
                    "change_2m": float(m["change_2m"]) if (pd.notna(m["change_2m"]) and m["change_2m"] == m["change_2m"]) else 0.0,
                    "change_2m_pct": float(m["change_2m_pct"]) if (pd.notna(m["change_2m_pct"]) and m["change_2m_pct"] == m["change_2m_pct"]) else 0.0,
                    "change_3m": float(m["change_3m"]) if (pd.notna(m["change_3m"]) and m["change_3m"] == m["change_3m"]) else 0.0,
                    "change_3m_pct": float(m["change_3m_pct"]) if (pd.notna(m["change_3m_pct"]) and m["change_3m_pct"] == m["change_3m_pct"]) else 0.0,
                    "trend_3m": m["trend_3m"],
                    "portfolio_signal": m.get("portfolio_signal", "Active")
                })

            flexi_count = len(set(m["fund_code"] for m in cleaned_matches if m.get("mf_category") == "Flexicap" or m["fund_code"] in ["H", "P", "Q", "J"]))
            value_count = len(set(m["fund_code"] for m in cleaned_matches if m.get("mf_category") == "Value" or m["fund_code"] in ["HV", "HS", "IC"]))
            badge_parts = []
            if flexi_count > 0:
                badge_parts.append(f"F{flexi_count}")
            if value_count > 0:
                badge_parts.append(f"V{value_count}")
            mf_badge = "|".join(badge_parts) if badge_parts else None

            results.append({
                "buying_date": buying_date,
                "script": script,
                "broker": broker,
                "mf_badge": mf_badge,
                "mf_flexi_count": flexi_count,
                "mf_value_count": value_count,
                "mutual_funds": cleaned_matches,
                "total_market_value": total_market_value,
                "lot_value_pct": lot_value_pct,
                "buying_price": buying_price,
                "change_in_ltp_pct": change_pct,
                "ltp": ltp,
                "gain_pct": gain,
                "quantity": remaining_qty,
                "value": value,
                "potential_profit": potential_profit,
                "action_checked": action_checked,
                "action_type": action_type,
                "tag_type": "MANUAL" if is_manual else "AUTOMATED",
                "is_partial": is_partial,
                "comment": comments_map.get(script, "")
            })

    results.sort(key=lambda x: x["gain_pct"], reverse=True)
    return _annotate_added_after_10am(results, "section1")


WATCHLIST_10AM_BASELINE_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "database",
    "watchlist_10am_baseline.json"
)


def _annotate_added_after_10am(results: List[dict], section_key: str, force_reset_baseline: bool = False) -> List[dict]:
    """
    Tracks the 10:00 AM daily baseline of scripts for `section1` and `section1_loser`.
    - Before 10:00 AM: continuously records the current list as today's morning baseline; `added_after_10am` is False.
    - At/after 10:00 AM: locks the 10:00 AM baseline (or initializes it on first access at/after 10:00 AM)
      and marks any newly entering script not in that baseline with `added_after_10am = True`.
    """
    import json

    now = datetime.now()
    today_str = now.strftime("%Y-%m-%d")
    is_after_10am = now.hour >= 10

    baseline_data = {}
    if os.path.exists(WATCHLIST_10AM_BASELINE_PATH):
        try:
            with open(WATCHLIST_10AM_BASELINE_PATH, "r", encoding="utf-8") as f:
                baseline_data = json.load(f)
        except Exception:
            baseline_data = {}

    if today_str not in baseline_data or not isinstance(baseline_data.get(today_str), dict):
        # Keep only today's entry to keep file small
        baseline_data = {today_str: {}}

    today_entry = baseline_data[today_str]
    curr_scripts = [str(r.get("script") or "") for r in results if r.get("script")]

    sec_entry = today_entry.get(section_key)
    changed = False

    if not is_after_10am or force_reset_baseline or not sec_entry:
        today_entry[section_key] = {
            "scripts": curr_scripts,
            "locked_after_10am": is_after_10am,
            "updated_at": now.strftime("%Y-%m-%d %H:%M:%S")
        }
        changed = True
    elif not sec_entry.get("locked_after_10am"):
        sec_entry["locked_after_10am"] = True
        sec_entry["locked_at"] = now.strftime("%Y-%m-%d %H:%M:%S")
        changed = True

    if changed:
        try:
            os.makedirs(os.path.dirname(WATCHLIST_10AM_BASELINE_PATH), exist_ok=True)
            with open(WATCHLIST_10AM_BASELINE_PATH, "w", encoding="utf-8") as f:
                json.dump(baseline_data, f, indent=2)
        except Exception as e:
            print(f"Error saving watchlist 10AM baseline: {e}")

    baseline_scripts = set(today_entry.get(section_key, {}).get("scripts", []))
    for r in results:
        r["added_after_10am"] = bool(is_after_10am and r.get("script") not in baseline_scripts)

    return results


@router.get("/watchlist/section1-loser")
def get_watchlist_section1_loser(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    WatchlistComment.__table__.create(bind=engine, checkfirst=True)
    comments_map = {c.script: c.comment for c in db.query(WatchlistComment).all()}

    latest_orders = get_today_latest_orders_by_script(db)
    holdings = db.query(Holding).all()
    if not holdings:
        return []

    scrips = [h.script for h in holdings]
    live_prices = {}
    try:
        live_prices = fetch_live_prices(scrips)
    except Exception as e:
        print(f"Error fetching live prices for section1_loser watchlist: {e}")

    unique_scrips = list(dict.fromkeys(scrips))
    all_txs = db.query(Transaction).filter(Transaction.script.in_(unique_scrips)).all()
    txs_by_script = {}
    for t in all_txs:
        if t.script not in txs_by_script:
            txs_by_script[t.script] = []
        txs_by_script[t.script].append(t)

    holdings_by_script = {}
    for h in holdings:
        if h.script not in holdings_by_script:
            holdings_by_script[h.script] = []
        holdings_by_script[h.script].append(h)

    mf_matches = {}
    try:
        live_holdings_dicts = [
            {
                "script": h.script,
                "broker": h.broker,
                "quantity": h.quantity,
                "avg_price": h.avg_price,
                "ltp": h.ltp,
            }
            for h in holdings
        ]
        mf_matches = mf_engine.get_matching_funds_for_holdings(live_holdings_dicts)
    except Exception as e_mf:
        print(f"Error computing MF matches for watchlist section1_loser: {e_mf}")
    order_map = {"H": 0, "P": 1, "Q": 2, "J": 3, "HV": 4, "HS": 5, "IC": 6}

    results = []
    for script, script_holdings in holdings_by_script.items():
        active_holdings = [h for h in script_holdings if h.quantity is not None and h.quantity > 0]
        if not active_holdings:
            continue

        ref_h = active_holdings[0]
        ltp = live_prices[script]["price"] if (script in live_prices and live_prices[script]["price"] > 0) else ref_h.ltp
        change_pct = live_prices[script]["change_pct"] if (script in live_prices) else 0.0
        if ltp is None or ltp == 0:
            ltp = ref_h.avg_price

        txs = txs_by_script.get(script, [])
        open_buys = []
        if txs:
            settlement = compute_lifo_settlement(txs)
            open_buys = [r for r in settlement if r.get("comment") == "Unsettled" and r.get("type") == "Buy" and r.get("buy_date") is not None]

        latest_tx_type = "BUY"
        if not txs:
            buying_date = None
            buying_price = ref_h.avg_price
            remaining_qty = ref_h.quantity
            broker = ref_h.broker
            is_partial = False
        else:
            latest_date = max(t.transaction_date.date() for t in txs)
            same_date_txs = [t for t in txs if t.transaction_date.date() == latest_date]
            latest_tx = max(same_date_txs, key=lambda t: t.transaction_date)
            latest_tx_type = latest_tx.buy_sell.upper()

            most_recent_open_buy = max(open_buys, key=lambda x: x["buy_date"]) if open_buys else None
            if (
                latest_tx_type == "BUY"
                and most_recent_open_buy is not None
                and most_recent_open_buy["buy_date"].date() == latest_date
            ):
                buying_date = most_recent_open_buy["buy_date"]
                buying_price = most_recent_open_buy["price"]
                remaining_qty = most_recent_open_buy["qty"]
                broker = most_recent_open_buy.get("broker") or ref_h.broker

                orig_lot_qty = sum(
                    t.quantity for t in txs
                    if t.buy_sell.upper() == "BUY"
                    and t.transaction_date.date() == buying_date.date()
                    and (t.broker or "").strip().lower() == (broker or "").strip().lower()
                )
                is_partial = bool(orig_lot_qty > 0 and remaining_qty < orig_lot_qty)
            else:
                type_txs = [t for t in same_date_txs if t.buy_sell.upper() == latest_tx_type]
                lot_qty = sum(t.quantity for t in type_txs)
                lot_val = sum(t.quantity * t.price for t in type_txs)
                buying_date = latest_tx.transaction_date
                buying_price = (lot_val / lot_qty) if lot_qty > 0 else latest_tx.price
                remaining_qty = lot_qty
                broker = latest_tx.broker or ref_h.broker
                is_partial = False

        gain = 0.0
        if buying_price and buying_price > 0:
            gain = ((ltp - buying_price) / buying_price) * 100.0

        # Show stocks that are 4% or more down from latest Buy or Sell
        if gain <= -4.0:
            value = remaining_qty * ltp
            total_script_qty = (
                sum(b["qty"] for b in open_buys)
                if open_buys
                else sum(h.quantity for h in active_holdings if h.quantity)
            )
            total_market_value = int(total_script_qty * ltp) if total_script_qty > 0 else 0
            lot_value_pct = round((value / (total_script_qty * ltp)) * 100.0, 1) if (total_script_qty * ltp) > 0 else 0.0
            potential_profit = remaining_qty * (ltp - buying_price) if buying_price else 0.0

            action_checked, action_type = resolve_watchlist_action(script, 'section1_loser', latest_orders, db)

            scrip_matches = list(mf_matches.get(script, []))
            scrip_matches.sort(key=lambda x: order_map.get(x["fund_code"], 99))
            cleaned_matches = []
            for m in scrip_matches:
                cleaned_matches.append({
                    "fund_code": m["fund_code"],
                    "fund_name": m["fund_name"],
                    "mf_category": m.get("mf_category") or ("Value" if m["fund_code"] in ["HV", "HS", "IC"] else "Flexicap"),
                    "latest_value": float(m["latest_value"]) if (pd.notna(m["latest_value"]) and m["latest_value"] == m["latest_value"]) else 0.0,
                    "change_1m": float(m["change_1m"]) if (pd.notna(m["change_1m"]) and m["change_1m"] == m["change_1m"]) else 0.0,
                    "change_1m_pct": float(m["change_1m_pct"]) if (pd.notna(m["change_1m_pct"]) and m["change_1m_pct"] == m["change_1m_pct"]) else 0.0,
                    "change_2m": float(m["change_2m"]) if (pd.notna(m["change_2m"]) and m["change_2m"] == m["change_2m"]) else 0.0,
                    "change_2m_pct": float(m["change_2m_pct"]) if (pd.notna(m["change_2m_pct"]) and m["change_2m_pct"] == m["change_2m_pct"]) else 0.0,
                    "change_3m": float(m["change_3m"]) if (pd.notna(m["change_3m"]) and m["change_3m"] == m["change_3m"]) else 0.0,
                    "change_3m_pct": float(m["change_3m_pct"]) if (pd.notna(m["change_3m_pct"]) and m["change_3m_pct"] == m["change_3m_pct"]) else 0.0,
                    "trend_3m": m["trend_3m"],
                    "portfolio_signal": m.get("portfolio_signal", "Active")
                })

            flexi_count = len(set(m["fund_code"] for m in cleaned_matches if m.get("mf_category") == "Flexicap" or m["fund_code"] in ["H", "P", "Q", "J"]))
            value_count = len(set(m["fund_code"] for m in cleaned_matches if m.get("mf_category") == "Value" or m["fund_code"] in ["HV", "HS", "IC"]))
            badge_parts = []
            if flexi_count > 0:
                badge_parts.append(f"F{flexi_count}")
            if value_count > 0:
                badge_parts.append(f"V{value_count}")
            mf_badge = "|".join(badge_parts) if badge_parts else None

            results.append({
                "buying_date": buying_date,
                "latest_tx_type": latest_tx_type,
                "script": script,
                "broker": broker,
                "mf_badge": mf_badge,
                "mf_flexi_count": flexi_count,
                "mf_value_count": value_count,
                "mutual_funds": cleaned_matches,
                "total_market_value": total_market_value,
                "lot_value_pct": lot_value_pct,
                "buying_price": buying_price,
                "change_in_ltp_pct": change_pct,
                "ltp": ltp,
                "gain_pct": gain,
                "quantity": remaining_qty,
                "value": value,
                "potential_profit": potential_profit,
                "action_checked": action_checked,
                "action_type": action_type,
                "tag_type": "AUTOMATED",
                "is_partial": is_partial,
                "comment": comments_map.get(script, "")
            })

    # Sort ascending by gain_pct so the biggest dippers (e.g. -12%, -8%, -4%) appear at the top
    results.sort(key=lambda x: x["gain_pct"])
    return _annotate_added_after_10am(results, "section1_loser")


class WatchlistCommentRequest(BaseModel):
    script: str
    comment: str


@router.put("/watchlist/comment")
@router.post("/watchlist/comment")
def save_watchlist_comment(
    req: WatchlistCommentRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    WatchlistComment.__table__.create(bind=engine, checkfirst=True)
    script_clean = (req.script or "").strip()
    comment_clean = (req.comment or "").strip()
    existing = db.query(WatchlistComment).filter(
        WatchlistComment.script == script_clean
    ).first()
    if comment_clean:
        if existing:
            existing.comment = comment_clean
        else:
            db.add(WatchlistComment(script=script_clean, comment=comment_clean))
    else:
        if existing:
            db.delete(existing)
    db.commit()
    return {"success": True, "script": script_clean, "comment": comment_clean}


class WatchlistSection1ExportRequest(BaseModel):
    rows: Optional[List[dict]] = None


@router.post("/watchlist/section1/export")
@router.get("/watchlist/section1/export")
def export_watchlist_section1(
    req: Optional[WatchlistSection1ExportRequest] = None,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    try:
        rows_data = req.rows if (req and req.rows is not None) else get_watchlist_section1(current_user=current_user, db=db)
        export_data = []
        for r in rows_data:
            raw_script = str(r.get("script") or "").split("|")[0].strip()
            clean_ticker = raw_script[:-3] if raw_script.upper().endswith("-EQ") else raw_script
            base_display = f"{clean_ticker} | Partially Settled" if r.get("is_partial") else clean_ticker
            stock_display = f"🆕 {base_display}" if r.get("added_after_10am") else base_display
            b_date = r.get("buying_date")
            if b_date:
                b_date_str = str(b_date)[:10]
            else:
                b_date_str = ""
            export_data.append({
                "Broker": r.get("broker") or "",
                "Mutual Funds": r.get("mf_badge") or "—",
                "Stock Name": stock_display,
                "Total Market Value": int(float(r.get("total_market_value") or 0)),
                "Lot Value %age": round(float(r.get("lot_value_pct") or 0.0), 1),
                "TradingView Symbol": clean_ticker,
                "Buying Date": b_date_str,
                "Target Lot Buying Price": round(float(r.get("buying_price") or 0.0), 2),
                "LTP chg %": round(float(r.get("change_in_ltp_pct") or 0.0), 2),
                "LTP": round(float(r.get("ltp") or 0.0), 2),
                "%age Gain": round(float(r.get("gain_pct") or 0.0), 2),
                "Remaining Lot Qty": r.get("quantity") or 0,
                "Remaining Lot Value": round(float(r.get("value") or 0.0), 2),
                "Potential Profit (for this lot only)": round(float(r.get("potential_profit") or 0.0), 2),
                "Action (24h)": "Checked" if r.get("action_checked") else "Pending",
                "Options": "MANUAL" if r.get("tag_type") == "MANUAL" else "Auto",
                "Comments": r.get("comment") or ""
            })

        df = pd.DataFrame(export_data)
        output = io.BytesIO()
        with pd.ExcelWriter(output, engine="openpyxl") as writer:
            df.to_excel(writer, sheet_name="LIFO_Profit_Booker", index=False)
        output.seek(0)
        response = StreamingResponse(
            output,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        )
        response.headers["Content-Disposition"] = "attachment; filename=Watchlist_LIFO_Profit_Booker.xlsx"
        return response
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# --- Screener.in Valuation Snapshot & Link Endpoints ---
SCREENER_SNAPSHOT_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "uploads",
    "screener_snapshots"
)
os.makedirs(SCREENER_SNAPSHOT_DIR, exist_ok=True)
SCREENER_CACHE_MAX_AGE_SECONDS = 90 * 86400  # 90 days (~3 months)


def _clean_screener_symbol(script: str) -> str:
    sym = str(script or "").split("|")[0].strip().upper()
    if sym.endswith("-EQ"):
        sym = sym[:-3].strip()
    # Keep only safe ticker characters
    sym = "".join(ch for ch in sym if ch.isalnum() or ch in ("-", "&", "_"))
    return sym


def _get_screener_snapshot_meta(sym: str) -> dict:
    chart_file = f"{sym}_chart.png"
    peers_file = f"{sym}_peers.png"
    chart_path = os.path.join(SCREENER_SNAPSHOT_DIR, chart_file)
    peers_path = os.path.join(SCREENER_SNAPSHOT_DIR, peers_file)
    screener_url = f"https://www.screener.in/company/{sym}/consolidated/"

    if os.path.exists(chart_path) and os.path.exists(peers_path):
        mtime = min(os.path.getmtime(chart_path), os.path.getmtime(peers_path))
        age_sec = max(0.0, datetime.now().timestamp() - mtime)
        age_days = round(age_sec / 86400.0, 1)
        is_fresh = age_sec < SCREENER_CACHE_MAX_AGE_SECONDS
        captured_at = datetime.fromtimestamp(mtime).strftime("%d %b %Y, %I:%M %p")
        ts = int(mtime)
        return {
            "exists": True,
            "is_fresh": is_fresh,
            "symbol": sym,
            "screener_url": screener_url,
            "chart_url": f"/api/watchlist/screener/image/{chart_file}?t={ts}",
            "peers_url": f"/api/watchlist/screener/image/{peers_file}?t={ts}",
            "captured_at": captured_at,
            "age_days": age_days,
        }
    return {
        "exists": False,
        "is_fresh": False,
        "symbol": sym,
        "screener_url": screener_url,
        "chart_url": None,
        "peers_url": None,
        "captured_at": None,
        "age_days": None,
    }


def _capture_screener_for_symbol(page, sym: str) -> dict:
    screener_url = f"https://www.screener.in/company/{sym}/consolidated/"
    chart_path = os.path.join(SCREENER_SNAPSHOT_DIR, f"{sym}_chart.png")
    peers_path = os.path.join(SCREENER_SNAPSHOT_DIR, f"{sym}_peers.png")

    page.goto(screener_url, wait_until="domcontentloaded", timeout=30000)
    page.wait_for_selector("#chart", timeout=15000)
    page.wait_for_timeout(800)

    # Switch chart to PE Ratio (shows Quarterly/TTM EPS bars + PE line) and 3Yr view
    try:
        pe_btn = page.get_by_role("button", name="PE Ratio").first
        if pe_btn.is_visible():
            pe_btn.click()
            page.wait_for_timeout(700)
    except Exception:
        pass

    try:
        yr3_btn = page.get_by_role("button", name="3Yr").first
        if yr3_btn.is_visible():
            yr3_btn.click()
            page.wait_for_timeout(900)
    except Exception:
        pass

    # Dismiss any floating cookie/login banner if present so screenshot is clean
    try:
        page.evaluate("""() => {
            const modals = document.querySelectorAll('.modal, .cookie-banner, [data-Automatic]');
            modals.forEach(el => el.remove());
        }""")
    except Exception:
        pass

    chart_loc = page.locator("#chart").first
    chart_loc.scroll_into_view_if_needed()
    page.wait_for_timeout(500)
    chart_loc.screenshot(path=chart_path)

    peers_loc = page.locator("#peers").first
    if peers_loc.count() > 0:
        peers_loc.scroll_into_view_if_needed()
        page.wait_for_timeout(600)
        peers_loc.screenshot(path=peers_path)

    return _get_screener_snapshot_meta(sym)


@router.get("/watchlist/screener/image/{filename}")
def get_screener_snapshot_image(filename: str):
    safe_name = os.path.basename(filename)
    if not safe_name.endswith(".png"):
        raise HTTPException(status_code=400, detail="Invalid image filename")
    full_path = os.path.join(SCREENER_SNAPSHOT_DIR, safe_name)
    if not os.path.exists(full_path):
        raise HTTPException(status_code=404, detail="Snapshot image not found")
    return FileResponse(full_path, media_type="image/png")


class ScreenerBatchRequest(BaseModel):
    scripts: List[str]
    force: bool = False


@router.post("/watchlist/screener/batch")
def capture_screener_snapshots_batch(
    req: ScreenerBatchRequest,
    current_user: User = Depends(get_current_user)
):
    import sys
    import asyncio
    from playwright.sync_api import sync_playwright

    symbols = []
    for s in (req.scripts or []):
        clean = _clean_screener_symbol(s)
        if clean and clean not in symbols:
            symbols.append(clean)

    to_capture = []
    results = {}
    for sym in symbols:
        meta = _get_screener_snapshot_meta(sym)
        if not req.force and meta["exists"] and meta["is_fresh"]:
            results[sym] = {**meta, "status": "cached"}
        else:
            to_capture.append(sym)

    if to_capture:
        if sys.platform == "win32":
            asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            with sync_playwright() as p:
                browser = p.chromium.launch(headless=True)
                context = browser.new_context(viewport={"width": 1440, "height": 1000})
                page = context.new_page()
                for sym in to_capture:
                    try:
                        meta = _capture_screener_for_symbol(page, sym)
                        results[sym] = {**meta, "status": "captured"}
                    except Exception as e:
                        results[sym] = {
                            "exists": False,
                            "symbol": sym,
                            "screener_url": f"https://www.screener.in/company/{sym}/consolidated/",
                            "status": "error",
                            "error": str(e),
                        }
                browser.close()
        finally:
            loop.close()

    return {
        "total": len(symbols),
        "captured_count": sum(1 for v in results.values() if v.get("status") == "captured"),
        "cached_count": sum(1 for v in results.values() if v.get("status") == "cached"),
        "results": results,
    }


@router.get("/watchlist/screener/{script}")
def get_or_capture_screener_snapshot(
    script: str,
    force: bool = False,
    current_user: User = Depends(get_current_user)
):
    import sys
    import asyncio
    from playwright.sync_api import sync_playwright

    sym = _clean_screener_symbol(script)
    if not sym:
        raise HTTPException(status_code=400, detail="Invalid stock symbol")

    meta = _get_screener_snapshot_meta(sym)
    if not force and meta["exists"] and meta["is_fresh"]:
        return {**meta, "status": "cached"}

    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            context = browser.new_context(viewport={"width": 1440, "height": 1000})
            page = context.new_page()
            meta = _capture_screener_for_symbol(page, sym)
            browser.close()
        if not meta["exists"]:
            raise HTTPException(
                status_code=404,
                detail=f"Could not capture Screener.in sections for {sym}. Check if {sym} is listed on Screener.in."
            )
        return {**meta, "status": "captured"}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(
            status_code=500,
            detail=f"Failed to capture Screener.in snapshot for {sym}: {str(e)}"
        )
    finally:
        loop.close()

@router.get("/watchlist/section2")
def get_watchlist_section2(
    N: int = 5,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    latest_orders = get_today_latest_orders_by_script(db)
    holdings = db.query(Holding).all()
    if not holdings:
        return {"top_movers": [], "bottom_movers": []}
        
    scrips = [h.script for h in holdings]
    live_prices = {}
    try:
        live_prices = fetch_live_prices(scrips)
    except Exception as e:
        print(f"Error fetching live prices for section2 watchlist: {e}")
        
    # Bulk-load latest transactions for all (script, broker) pairs
    all_txs = db.query(Transaction).filter(Transaction.script.in_(scrips)).order_by(Transaction.transaction_date.desc(), Transaction.id.desc()).all()
    latest_tx_map = {}
    for tx in all_txs:
        key = (tx.script, (tx.broker or "").strip().lower())
        if key not in latest_tx_map:
            latest_tx_map[key] = tx

    today = datetime.now().date()
    best_by_script = {}
    for h in holdings:
        if h.quantity <= 0:
            continue
        script = h.script
        ltp = live_prices[script]["price"] if (script in live_prices and live_prices[script]["price"] > 0) else h.ltp
        change_pct = live_prices[script]["change_pct"] if (script in live_prices) else 0.0
        
        latest_tx = latest_tx_map.get((h.script, (h.broker or "").strip().lower()))

        dip_pct = None
        latest_tx_date = None
        latest_tx_days = None
        latest_tx_type = None

        if latest_tx:
            tx_price = latest_tx.price
            if tx_price and tx_price > 0 and ltp is not None:
                dip_pct = ((ltp - tx_price) / tx_price) * 100
            
            latest_tx_date = latest_tx.transaction_date
            if latest_tx_date:
                tx_date = latest_tx_date.date()
                latest_tx_days = (today - tx_date).days
            
            latest_tx_type = "Buy" if latest_tx.buy_sell.upper() == "BUY" else "Sell"

        cost = h.quantity * h.avg_price
        pnl_val = (ltp * h.quantity) - cost
        pnl_pct = (pnl_val / cost) * 100 if cost else 0.0
        
        action_checked, action_type = resolve_watchlist_action(script, 'section2', latest_orders, db)
                
        candidate = {
            "id": h.id,
            "broker": h.broker,
            "script": script,
            "quantity": h.quantity,
            "avg_price": h.avg_price,
            "ltp": ltp,
            "current_value": h.quantity * ltp,
            "pnl": pnl_val,
            "pnl_pct": pnl_pct,
            "change_in_ltp_pct": change_pct,
            "dip_pct": dip_pct,
            "latest_tx_date": latest_tx_date,
            "latest_tx_days": latest_tx_days,
            "latest_tx_type": latest_tx_type,
            "action_checked": action_checked,
            "action_type": action_type,
            "last_updated": h.last_updated
        }
        if script not in best_by_script or (candidate["pnl_pct"], candidate["pnl"]) > (best_by_script[script]["pnl_pct"], best_by_script[script]["pnl"]):
            best_by_script[script] = candidate

    movers = list(best_by_script.values())
        
    pos_movers = [m for m in movers if m["change_in_ltp_pct"] > 0]
    pos_movers.sort(key=lambda x: x["change_in_ltp_pct"], reverse=True)
    
    neg_movers = [m for m in movers if m["change_in_ltp_pct"] < 0]
    neg_movers.sort(key=lambda x: x["change_in_ltp_pct"])
    
    top_n = pos_movers[:N]
    bottom_n = neg_movers[:N]
    
    return {
        "top_movers": top_n,
        "bottom_movers": bottom_n
    }

@router.get("/watchlist/section3")
def get_watchlist_section3(
    N: int = 10,
    tx_type: Optional[str] = None,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    latest_orders = get_today_latest_orders_by_script(db)
    holdings = db.query(Holding).all()
    if not holdings:
        return {"top_movers": [], "bottom_movers": []}
        
    scrips = [h.script for h in holdings]
    live_prices = {}
    try:
        live_prices = fetch_live_prices(scrips)
    except Exception as e:
        print(f"Error fetching live prices for section3 watchlist: {e}")
        
    # Bulk-load latest transactions
    all_txs = db.query(Transaction).filter(Transaction.script.in_(scrips)).order_by(Transaction.transaction_date.desc(), Transaction.id.desc()).all()
    latest_tx_map = {}
    for tx in all_txs:
        key = (tx.script, (tx.broker or "").strip().lower())
        if key not in latest_tx_map:
            latest_tx_map[key] = tx

    today = datetime.now().date()
    movers = []
    for h in holdings:
        if h.quantity <= 0:
            continue
        script = h.script
        ltp = live_prices[script]["price"] if (script in live_prices and live_prices[script]["price"] > 0) else h.ltp
        change_pct = live_prices[script]["change_pct"] if (script in live_prices) else 0.0
        
        latest_tx = latest_tx_map.get((h.script, (h.broker or "").strip().lower()))

        dip_pct = None
        latest_tx_date = None
        latest_tx_days = None
        latest_tx_type = None

        if latest_tx:
            tx_price = latest_tx.price
            if tx_price and tx_price > 0 and ltp is not None:
                dip_pct = ((ltp - tx_price) / tx_price) * 100
            
            latest_tx_date = latest_tx.transaction_date
            if latest_tx_date:
                tx_date = latest_tx_date.date()
                latest_tx_days = (today - tx_date).days
            
            latest_tx_type = "Buy" if latest_tx.buy_sell.upper() == "BUY" else "Sell"

        if dip_pct is None:
            continue

        cost = h.quantity * h.avg_price
        pnl_val = (ltp * h.quantity) - cost
        pnl_pct = (pnl_val / cost) * 100 if cost else 0.0
        
        action_checked, action_type = resolve_watchlist_action(script, 'section3', latest_orders, db)
                
        movers.append({
            "id": h.id,
            "broker": h.broker,
            "script": script,
            "quantity": h.quantity,
            "avg_price": h.avg_price,
            "ltp": ltp,
            "current_value": h.quantity * ltp,
            "pnl": pnl_val,
            "pnl_pct": pnl_pct,
            "change_in_ltp_pct": change_pct,
            "dip_pct": dip_pct,
            "latest_tx_date": latest_tx_date,
            "latest_tx_days": latest_tx_days,
            "latest_tx_type": latest_tx_type,
            "action_checked": action_checked,
            "action_type": action_type,
            "last_updated": h.last_updated
        })

    if tx_type:
        movers = [m for m in movers if m.get("latest_tx_type") and m["latest_tx_type"].lower() == tx_type.lower()]

    # Deduplicate by script, picking the broker with the highest %age Gain (pnl_pct, tie-broken by pnl)
    best_by_script = {}
    for m in movers:
        s = m["script"]
        if s not in best_by_script or (m["pnl_pct"], m["pnl"]) > (best_by_script[s]["pnl_pct"], best_by_script[s]["pnl"]):
            best_by_script[s] = m
    movers = list(best_by_script.values())

    pos_movers = sorted(movers, key=lambda x: x["dip_pct"], reverse=True)
    neg_movers = sorted(movers, key=lambda x: x["dip_pct"])
    
    top_n = pos_movers[:N]
    bottom_n = neg_movers[:N]
    
    return {
        "top_movers": top_n,
        "bottom_movers": bottom_n
    }


# --- Section 4: Re-entry Opportunities ---

@router.get("/watchlist/section4")
def get_watchlist_section4(
    N: int = 10,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    latest_orders = get_today_latest_orders_by_script(db)
    """
    Surfaces stocks that were completely exited within the last 6 months
    and are NOT currently in live holdings — ranked by largest price drop
    from the exit (sell) price, so cheap re-entry candidates bubble to the top.

    Algorithm:
    1. Query all SELL transactions in the past 6 months.
    2. Build a set of unique scripts that had sells in this window.
    3. Exclude any script that is currently in live holdings (still open position).
    4. For each fully-exited script, find the most-recent sell transaction in the
       window → that gives us the "exit price" and "exit date".
    5. Fetch live prices and compute drop_from_exit_pct = (LTP - exit_price) / exit_price * 100.
       A large negative value = stock has dropped a lot since we exited → potential re-entry.
    6. Sort ascending by drop_from_exit_pct (most negative first) and return top N.
    """
    from datetime import timedelta
    from sqlalchemy import func as sqlfunc

    six_months_ago = datetime.now() - timedelta(days=182)

    # Step 1 & 2: SELL transactions in the last 6 months → unique scripts
    sell_txs = (
        db.query(Transaction)
        .filter(
            Transaction.buy_sell.in_(["SELL", "Sell", "sell"]),
            Transaction.transaction_date >= six_months_ago
        )
        .order_by(Transaction.script, Transaction.transaction_date.desc())
        .all()
    )

    if not sell_txs:
        return {"reentry_candidates": []}

    # Step 3: Build set of scripts currently in live holdings
    live_holding_scripts = {h.script for h in db.query(Holding).all()}

    # Step 4: For each sold script NOT in live holdings, pick most-recent sell tx
    # Group by (script) → keep latest sell tx per script
    seen_scripts: set = set()
    candidate_txs: list = []
    for tx in sell_txs:
        script = tx.script
        if script in seen_scripts:
            continue
        seen_scripts.add(script)
        # Exclude if still actively held
        if script in live_holding_scripts:
            continue
        candidate_txs.append(tx)

    if not candidate_txs:
        return {"reentry_candidates": []}

    # Step 5: Fetch live prices for all candidate scripts
    scrip_list = [tx.script for tx in candidate_txs]
    live_prices: dict = {}
    try:
        live_prices = fetch_live_prices(scrip_list)
    except Exception as e:
        print(f"Error fetching live prices for section4 watchlist: {e}")

    results = []
    for tx in candidate_txs:
        script = tx.script
        exit_price = tx.price
        exit_date = tx.transaction_date
        broker = tx.broker

        if not exit_price or exit_price <= 0:
            continue

        ltp = None
        change_pct = 0.0
        if script in live_prices and live_prices[script]["price"] > 0:
            ltp = live_prices[script]["price"]
            change_pct = live_prices[script].get("change_pct", 0.0)

        if ltp is None or ltp <= 0:
            continue  # skip if no live price available

        drop_from_exit_pct = ((ltp - exit_price) / exit_price) * 100

        # Days since exit
        days_since_exit = None
        if exit_date:
            days_since_exit = (datetime.now().date() - exit_date.date()).days

        action_checked, action_type = resolve_watchlist_action(script, 'section4', latest_orders, db)

        results.append({
            "script": script,
            "broker": broker,
            "exit_price": exit_price,
            "exit_date": exit_date,
            "days_since_exit": days_since_exit,
            "ltp": ltp,
            "change_in_ltp_pct": change_pct,
            "drop_from_exit_pct": drop_from_exit_pct,
            "action_checked": action_checked,
            "action_type": action_type,
        })

    # Step 6: Sort by drop_from_exit_pct ascending (most negative = biggest drop = best re-entry)
    results.sort(key=lambda x: x["drop_from_exit_pct"])

    return {"reentry_candidates": results[:N]}


# ══════════════════════════════════════════════════════════════════════════════
#  Research Attachments & Notes  (Stock Detail Panel)
# ══════════════════════════════════════════════════════════════════════════════

# Directory where uploaded PDFs are stored (relative to the backend working dir)
_UPLOAD_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "uploads", "stock_research")
os.makedirs(_UPLOAD_DIR, exist_ok=True)

MAX_ATTACHMENTS = 3


class NoteUpsertRequest(BaseModel):
    note_text: str


# ── Bulk research status (used by Holdings grid for paperclip indicator) ───────

@router.get("/research/status")
def get_research_status(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Returns a dict mapping each script that has research data to its status:
      { "SCRIPT": { "attachment_count": int, "has_note": bool } }
    Scripts with no research data at all are omitted to keep the payload small.
    """
    # Scripts with at least one attachment
    attachments = db.query(StockAttachment.script, StockAttachment.id).all()
    attachment_map: dict[str, int] = {}
    for a_script, _ in attachments:
        attachment_map[a_script] = attachment_map.get(a_script, 0) + 1

    # Scripts with a non-empty note
    notes = db.query(StockNote.script, StockNote.note_text).filter(
        StockNote.note_text != None,
        StockNote.note_text != ""
    ).all()
    note_scripts: set[str] = {n_script for n_script, n_text in notes if n_text and n_text.strip()}

    # Merge both sets
    all_scripts = set(attachment_map.keys()) | note_scripts
    result = {
        s: {
            "attachment_count": attachment_map.get(s, 0),
            "has_note": s in note_scripts,
        }
        for s in all_scripts
    }
    return result


# ── Notes ─────────────────────────────────────────────────────────────────────

@router.get("/research/note/{script}")
def get_note(
    script: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Return the persisted research note for a stock."""
    note = db.query(StockNote).filter(StockNote.script == script).first()
    return {"script": script, "note_text": note.note_text if note else ""}


@router.put("/research/note/{script}")
def upsert_note(
    script: str,
    req: NoteUpsertRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Create or update the research note for a stock."""
    note = db.query(StockNote).filter(StockNote.script == script).first()
    if note:
        note.note_text = req.note_text
    else:
        note = StockNote(script=script, note_text=req.note_text)
        db.add(note)
    db.commit()
    return {"message": "Note saved.", "script": script}


# ── Attachments ───────────────────────────────────────────────────────────────

@router.get("/research/attachments/{script}")
def list_attachments(
    script: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """List all PDF attachments for a stock."""
    attachments = db.query(StockAttachment).filter(StockAttachment.script == script).all()
    return [
        {"id": a.id, "filename": a.filename, "stored_filename": a.stored_filename, "uploaded_at": a.uploaded_at}
        for a in attachments
    ]


@router.post("/research/attachments/{script}")
def upload_attachment(
    script: str,
    file: UploadFile = File(...),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Upload a PDF research paper for a stock (max 3)."""
    existing = db.query(StockAttachment).filter(StockAttachment.script == script).count()
    if existing >= MAX_ATTACHMENTS:
        raise HTTPException(
            status_code=400,
            detail=f"Maximum of {MAX_ATTACHMENTS} attachments allowed per stock. Please remove one first."
        )

    # Validate PDF
    if not file.filename or not file.filename.lower().endswith(".pdf"):
        raise HTTPException(status_code=400, detail="Only PDF files are allowed.")

    # Save file with a unique stored name to avoid collisions
    stored_name = f"{uuid.uuid4().hex}_{file.filename}"
    dest_path = os.path.join(_UPLOAD_DIR, stored_name)
    with open(dest_path, "wb") as f_out:
        f_out.write(file.file.read())

    attachment = StockAttachment(
        script=script,
        filename=file.filename,
        stored_filename=stored_name
    )
    db.add(attachment)
    db.commit()
    db.refresh(attachment)

    return {"id": attachment.id, "filename": attachment.filename, "uploaded_at": attachment.uploaded_at}


@router.get("/research/attachments/{script}/{attachment_id}/download")
def download_attachment(
    script: str,
    attachment_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Stream-download a PDF attachment."""
    attachment = db.query(StockAttachment).filter(
        StockAttachment.id == attachment_id,
        StockAttachment.script == script
    ).first()
    if not attachment:
        raise HTTPException(status_code=404, detail="Attachment not found.")

    file_path = os.path.join(_UPLOAD_DIR, attachment.stored_filename)
    if not os.path.exists(file_path):
        raise HTTPException(status_code=404, detail="File not found on disk.")

    return FileResponse(
        path=file_path,
        media_type="application/pdf",
        filename=attachment.filename
    )


@router.delete("/research/attachments/{script}/{attachment_id}")
def delete_attachment(
    script: str,
    attachment_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Delete a PDF attachment by ID."""
    attachment = db.query(StockAttachment).filter(
        StockAttachment.id == attachment_id,
        StockAttachment.script == script
    ).first()
    if not attachment:
        raise HTTPException(status_code=404, detail="Attachment not found.")

    # Remove from disk
    file_path = os.path.join(_UPLOAD_DIR, attachment.stored_filename)
    if os.path.exists(file_path):
        os.remove(file_path)

    db.delete(attachment)
    db.commit()
    return {"message": "Attachment deleted."}


# ════════════════════════════════════════════════════════════════════════════
# --- F&O Trading (Zerodha - Nifty) Endpoints ---
# ════════════════════════════════════════════════════════════════════════════

from services.fo_service import (
    get_nifty_fo_dashboard_data,
    get_nifty_contract_history,
    get_nifty_fo_spread_closing_trends,
    sync_zerodha_fo_console_tradebook,
)


@router.get("/fo/nifty/spread-trends")
def get_nifty_fo_spread_trends_endpoint(
    refresh: bool = False,
    current_user: User = Depends(get_current_user),
):
    """
    Returns last 12 months daily closing price Net Credit series for each open Nifty F&O spread
    (e.g., DEC 2026 PE, MAR 2027 PE, DEC 2027 CE).
    """
    try:
        return get_nifty_fo_spread_closing_trends(refresh=refresh)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to load Nifty F&O spread trends: {str(e)}")


@router.get("/fo/nifty")
def get_nifty_fo_analysis(
    refresh: bool = False,
    current_user: User = Depends(get_current_user),
):
    """
    Returns live/cached Zerodha Nifty F&O positions divided by PE and CE,
    expiry-wise Iron Condor balance breakdown, and historical contract catalog.
    """
    try:
        return get_nifty_fo_dashboard_data(refresh=refresh)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to load Nifty F&O analysis: {str(e)}")


@router.get("/fo/nifty/history/{symbol}")
def get_nifty_fo_instrument_history(
    symbol: str,
    current_user: User = Depends(get_current_user),
):
    """
    Returns historical transactions, daily summary, and Buy/Sell Qty bar chart data
    for a specific Nifty F&O instrument.
    """
    try:
        return get_nifty_contract_history(symbol)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to load F&O instrument history: {str(e)}")


@router.post("/fo/nifty/sync")
def sync_nifty_fo_data(
    sync_tradebook: bool = False,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    Pulls latest Nifty positions and intraday trades from Zerodha Kite,
    and optionally syncs the Console F&O tradebook Excel.
    """
    try:
        tradebook_synced = False
        if sync_tradebook:
            tradebook_synced = sync_zerodha_fo_console_tradebook()

        data = get_nifty_fo_dashboard_data(refresh=True)
        audit = AuditLog(
            category="SYNC",
            description=f"Synced Zerodha Nifty F&O positions (Tradebook sync: {tradebook_synced})."
        )
        db.add(audit)
        db.commit()
        return {
            "status": "SUCCESS",
            "tradebook_synced": tradebook_synced,
            "data": data,
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to sync Zerodha Nifty F&O data: {str(e)}")


# ---------------------------------------------------------------------------
# LATEST NEWS (7-Day Share-Price-Moving News & Free LLM Summarizer for Held Stocks)
# ---------------------------------------------------------------------------
from services.news_service import (
    get_cached_holdings_news,
    pull_latest_holdings_news,
)


@router.get("/news/latest")
def get_latest_news_report(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    Returns the latest stock news parsed from Manual Data/News enriched with Live Holdings.
    """
    try:
        holdings = db.query(Holding).filter(Holding.quantity > 0).all()
        holdings_rows = [
            {
                "script": h.script,
                "broker": h.broker,
                "quantity": h.quantity,
                "avg_price": h.avg_price,
                "ltp": h.ltp,
                "ltp_change_pct": getattr(h, "ltp_change_pct", 0.0) or 0.0,
            }
            for h in holdings
        ]
        return pull_latest_holdings_news(holdings_rows=holdings_rows)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to load latest news report: {str(e)}")


@router.post("/news/pull")
def pull_latest_news_report(
    days: int = 7,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    Pulls fresh news (not older than `days` days, default 7) for all stocks currently held in
    Live Holdings, filters to share-price-moving catalysts, and summarizes them via Free LLM.
    """
    try:
        holdings = db.query(Holding).filter(Holding.quantity > 0).all()
        holdings_rows = [
            {
                "script": h.script,
                "broker": h.broker,
                "quantity": h.quantity,
                "avg_price": h.avg_price,
                "ltp": h.ltp,
                "ltp_change_pct": getattr(h, "ltp_change_pct", 0.0) or 0.0,
            }
            for h in holdings
        ]
        max_days = max(1, min(int(days or 7), 7))
        report = pull_latest_holdings_news(holdings_rows=holdings_rows, max_days=max_days)

        audit = AuditLog(
            category="SYNC",
            description=(
                f"Pulled latest {max_days}-day price-impacting news for "
                f"{report['summary']['total_held_stocks_scanned']} held stocks "
                f"({report['summary']['stocks_with_impact_news']} stocks with active catalysts)."
            ),
        )
        db.add(audit)
        db.commit()
        return report
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to pull latest news: {str(e)}")


# --- Commodity (Dhan Gold & Silver Futures) Endpoints ---

@router.get("/commodity/summary")
def get_commodity_summary(
    refresh: bool = False,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    Returns live open positions, historical settled future trades, and Gold vs Silver
    booked/running P&L analytics for Dhan MCX Futures.
    """
    try:
        from services.commodity_service import get_commodity_futures_data
        return get_commodity_futures_data(db=db, force_refresh=refresh)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to load commodity summary: {str(e)}")


# --- Stock Backtesting (LIFO Grid / Dip-Buying Simulation) ---

@router.get("/backtest/{scrip}")
def run_stock_backtest(
    scrip: str,
    start_date: str = "2025-01-01",
    end_date: Optional[str] = None,
    tranche_amount: float = 25000.0,
    dip_pct: float = 5.0,
    target_pct: float = 5.0,
    max_tranches: int = 5,
    dma_period: int = 50,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    Runs a daily-close LIFO Grid / Dip-Buying backtest for the selected stock
    using Yahoo Finance historical daily closing prices, and overlays the user's
    actual historical Buy/Sell trades from the database for variance analysis.
    """
    try:
        from datetime import date as date_cls
        from services.backtest_engine import run_lifo_grid_backtest

        result = run_lifo_grid_backtest(
            scrip=scrip,
            start_date=start_date,
            end_date=end_date,
            tranche_amount=tranche_amount,
            dip_pct=dip_pct,
            target_pct=target_pct,
            max_tranches=max_tranches,
            dma_period=dma_period,
        )

        # Fetch user's actual transactions for this stock to overlay & compute variance
        txs = db.query(Transaction).filter(Transaction.script == scrip).all()
        price_series = result.get("price_series") or []
        sim_start_iso = result["params"]["start_date"]
        sim_end_iso = result["params"]["end_date"]

        # Map dates in price_series -> index
        date_to_idx = {pt["date"]: idx for idx, pt in enumerate(price_series)}
        series_dates_obj = [date_cls.fromisoformat(pt["date"]) for pt in price_series]

        def _snap_date_idx(d_iso: str) -> int:
            if d_iso in date_to_idx:
                return date_to_idx[d_iso]
            try:
                target_d = date_cls.fromisoformat(d_iso)
            except Exception:
                return -1
            best_i = -1
            best_diff = 999
            for i, sd in enumerate(series_dates_obj):
                diff = abs((sd - target_d).days)
                if diff <= 2 and diff < best_diff:
                    best_diff = diff
                    best_i = i
            return best_i

        # Initialize actual trade fields on every daily point
        for pt in price_series:
            pt["actual_buy_qty"] = 0.0
            pt["actual_buy_val"] = 0.0
            pt["actual_buy_avg_price"] = None
            pt["actual_buy_brokers"] = []
            pt["actual_sell_qty"] = 0.0
            pt["actual_sell_val"] = 0.0
            pt["actual_sell_avg_price"] = None
            pt["actual_sell_brokers"] = []

        actual_buy_val_total = 0.0
        actual_sell_val_total = 0.0
        for t in txs:
            if not t.transaction_date:
                continue
            d_iso = t.transaction_date.date().isoformat()
            if d_iso < sim_start_iso or d_iso > sim_end_iso:
                continue
            idx = _snap_date_idx(d_iso)
            if idx == -1:
                continue
            pt = price_series[idx]
            qty = float(t.quantity or 0.0)
            price = float(t.price or 0.0)
            val = qty * price
            bs = (t.buy_sell or "").upper()
            if bs == "BUY" and qty > 0:
                pt["actual_buy_qty"] += qty
                pt["actual_buy_val"] += val
                actual_buy_val_total += val
                if t.broker and t.broker not in pt["actual_buy_brokers"]:
                    pt["actual_buy_brokers"].append(t.broker)
            elif bs == "SELL" and qty > 0:
                pt["actual_sell_qty"] += qty
                pt["actual_sell_val"] += val
                actual_sell_val_total += val
                if t.broker and t.broker not in pt["actual_sell_brokers"]:
                    pt["actual_sell_brokers"].append(t.broker)

        # Finalize actual averages & collect signal/actual date lists for ±3-day variance matching
        MATCH_WINDOW_DAYS = 3
        bt_buy_dates = []
        bt_sell_dates = []
        actual_buy_dates = []
        actual_sell_dates = []

        for pt, d_obj in zip(price_series, series_dates_obj):
            if pt["actual_buy_qty"] > 0:
                pt["actual_buy_avg_price"] = round(pt["actual_buy_val"] / pt["actual_buy_qty"], 2)
                pt["actual_buy_qty"] = round(pt["actual_buy_qty"], 2)
                pt["actual_buy_val"] = round(pt["actual_buy_val"], 2)
                actual_buy_dates.append(d_obj)
            if pt["actual_sell_qty"] > 0:
                pt["actual_sell_avg_price"] = round(pt["actual_sell_val"] / pt["actual_sell_qty"], 2)
                pt["actual_sell_qty"] = round(pt["actual_sell_qty"], 2)
                pt["actual_sell_val"] = round(pt["actual_sell_val"], 2)
                actual_sell_dates.append(d_obj)
            if pt.get("buy_price") is not None:
                bt_buy_dates.append(d_obj)
            if pt.get("sell_price") is not None:
                bt_sell_dates.append(d_obj)

        def _has_near(target_d, date_list):
            return any(abs((d - target_d).days) <= MATCH_WINDOW_DAYS for d in date_list)

        bt_buys_matched = 0
        bt_buys_missed = 0
        bt_sells_matched = 0
        bt_sells_missed = 0
        actual_buys_matched = 0
        actual_buys_extra = 0
        actual_sells_matched = 0
        actual_sells_extra = 0

        for pt, d_obj in zip(price_series, series_dates_obj):
            if pt.get("buy_price") is not None:
                matched = _has_near(d_obj, actual_buy_dates)
                pt["bt_buy_matched"] = matched
                if matched:
                    bt_buys_matched += 1
                else:
                    bt_buys_missed += 1
            else:
                pt["bt_buy_matched"] = None

            if pt.get("sell_price") is not None:
                matched = _has_near(d_obj, actual_sell_dates)
                pt["bt_sell_matched"] = matched
                if matched:
                    bt_sells_matched += 1
                else:
                    bt_sells_missed += 1
            else:
                pt["bt_sell_matched"] = None

            if pt["actual_buy_qty"] > 0:
                matched = _has_near(d_obj, bt_buy_dates)
                pt["actual_buy_matched"] = matched
                if matched:
                    actual_buys_matched += 1
                else:
                    actual_buys_extra += 1
            else:
                pt["actual_buy_matched"] = None

            if pt["actual_sell_qty"] > 0:
                matched = _has_near(d_obj, bt_sell_dates)
                pt["actual_sell_matched"] = matched
                if matched:
                    actual_sells_matched += 1
                else:
                    actual_sells_extra += 1
            else:
                pt["actual_sell_matched"] = None

        # Compute actual LIFO realized P&L in the same simulation date window
        actual_realized_pnl = 0.0
        actual_settled_cost = 0.0
        if txs:
            sett = compute_lifo_settlement(txs)
            for r in sett:
                if r.get("pnl") is None or r.get("sell_date") is None:
                    continue
                sd = r["sell_date"]
                sd_iso = sd.date().isoformat() if isinstance(sd, datetime) else str(sd)[:10]
                if sim_start_iso <= sd_iso <= sim_end_iso:
                    actual_realized_pnl += float(r["pnl"])
                    actual_settled_cost += float(r.get("price") or 0.0) * float(r.get("qty") or 0.0)

        actual_return_pct = (
            round((actual_realized_pnl / actual_settled_cost) * 100.0, 2)
            if actual_settled_cost > 0
            else None
        )

        result["actual_variance"] = {
            "match_window_days": MATCH_WINDOW_DAYS,
            "bt_buys": len(bt_buy_dates),
            "bt_buys_matched": bt_buys_matched,
            "bt_buys_missed": bt_buys_missed,
            "bt_sells": len(bt_sell_dates),
            "bt_sells_matched": bt_sells_matched,
            "bt_sells_missed": bt_sells_missed,
            "actual_buys": len(actual_buy_dates),
            "actual_buys_matched": actual_buys_matched,
            "actual_buys_extra": actual_buys_extra,
            "actual_sells": len(actual_sell_dates),
            "actual_sells_matched": actual_sells_matched,
            "actual_sells_extra": actual_sells_extra,
            "actual_buy_value": round(actual_buy_val_total, 2),
            "actual_sell_value": round(actual_sell_val_total, 2),
            "actual_realized_pnl": round(actual_realized_pnl, 2),
            "actual_return_pct": actual_return_pct,
        }

        return result
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=str(ve))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Backtest failed for {scrip}: {str(e)}")


@router.get("/stock-summary/{scrip}/daily-trend")
def get_stock_daily_trend(
    scrip: str,
    start_date: Optional[str] = None,
    dma_period: int = 50,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    Returns daily closing prices and rolling 50-DMA for `scrip` from `start_date`
    (defaulting to the earlier of 2025-01-01 or the stock's first transaction date)
    to today, for plotting the Daily Trend chart with actual Buy/Sell overlays.
    """
    from datetime import date as date_cls, timedelta
    from services.backtest_engine import fetch_daily_close_history

    dma_period = max(5, min(250, int(dma_period)))
    today_dt = date_cls.today()

    if start_date:
        start_dt = date_cls.fromisoformat(start_date[:10])
    else:
        default_start = date_cls(2025, 1, 1)
        earliest_tx = (
            db.query(Transaction.transaction_date)
            .filter(Transaction.script == scrip)
            .order_by(Transaction.transaction_date.asc())
            .first()
        )
        if earliest_tx and earliest_tx[0]:
            tx_dt = earliest_tx[0].date()
            start_dt = min(default_start, tx_dt)
        else:
            start_dt = default_start

    lookback_days = max(140, int(dma_period * 2.2) + 45)
    fetch_from = start_dt - timedelta(days=lookback_days)

    try:
        resolved_ticker, full_series = fetch_daily_close_history(scrip, fetch_from, today_dt)
    except ValueError as ve:
        raise HTTPException(status_code=404, detail=str(ve))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to fetch daily trend for {scrip}: {str(e)}")

    closes = [c for _, c in full_series]
    dma_vals = []
    running_sum = 0.0
    for idx, c in enumerate(closes):
        running_sum += c
        if idx >= dma_period:
            running_sum -= closes[idx - dma_period]
        dma_vals.append(round(running_sum / dma_period, 2) if idx >= dma_period - 1 else None)

    start_iso = start_dt.isoformat()
    series = [
        {
            "date": d_str,
            "close": round(c, 2),
            "dma50": dma,
        }
        for (d_str, c), dma in zip(full_series, dma_vals)
        if d_str >= start_iso
    ]

    return {
        "scrip": scrip,
        "yahoo_ticker": resolved_ticker,
        "dma_period": dma_period,
        "start_date": start_iso,
        "series": series,
    }





