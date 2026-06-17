#!/usr/bin/env python3
"""Aptos-only dashboard backend powered by DuckDB metrics."""

from __future__ import annotations

import json
import os
import socket
import shutil
import threading
import time
from contextlib import closing
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Tuple
from urllib import error as urlerror
from urllib import request as urlrequest

import duckdb
from flask import Flask, jsonify, render_template, request

app = Flask(__name__)

DEFAULT_DB_PATH = Path("/app/metrics/metrics.duckdb")
ALLOWED_HISTORY_DAYS = {30, 90, 365}
DEFAULT_HISTORY_DAYS = 30
APT_RATE_SOURCE_NAME = "binance"
APT_RATE_DEFAULT_SYMBOL = "APTUSDT"
APT_RATE_DEFAULT_TIMEOUT_SECONDS = 5.0
APT_RATE_DEFAULT_CACHE_TTL_SECONDS = 45.0
APT_RATE_CACHE: Dict[str, Any] = {"expires_at": 0.0, "payload": None}
APT_RATE_CACHE_LOCK = threading.Lock()


def utcnow_iso() -> str:
    return datetime.utcnow().isoformat() + "Z"


def get_db_path() -> Path:
    return Path(os.getenv("METRICS_DB_PATH", str(DEFAULT_DB_PATH)))


def get_db_connection() -> duckdb.DuckDBPyConnection:
    db_path = get_db_path()
    if not db_path.exists():
        raise FileNotFoundError(f"metrics database not found at {db_path}")
    try:
        return duckdb.connect(str(db_path), read_only=True)
    except duckdb.IOException as error:
        if "Conflicting lock is held" not in str(error):
            raise

        # Writer lock may block cross-process reads. Use a temporary snapshot copy.
        snapshot_path = Path(os.getenv("METRICS_SNAPSHOT_PATH", "/tmp/metrics_snapshot.duckdb"))
        snapshot_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(db_path, snapshot_path)
        return duckdb.connect(str(snapshot_path), read_only=True)


def db_error_response(error: Exception):
    return (
        jsonify(
            {
                "status": "error",
                "message": str(error),
                "db_path": str(get_db_path()),
                "timestamp": utcnow_iso(),
            }
        ),
        503,
    )


def parse_days(raw_days: str | None) -> Tuple[int, Dict[str, Any]]:
    requested_value: int | None = None
    try:
        if raw_days is not None:
            requested_value = int(raw_days)
    except (TypeError, ValueError):
        requested_value = None

    if requested_value in ALLOWED_HISTORY_DAYS:
        return requested_value, {
            "requested": requested_value,
            "applied": requested_value,
            "valid": True,
            "message": "Requested days value accepted.",
        }

    return DEFAULT_HISTORY_DAYS, {
        "requested": requested_value,
        "applied": DEFAULT_HISTORY_DAYS,
        "valid": False,
        "message": "Only 30, 90, 365 are allowed. Fallback applied.",
    }


def to_iso(value) -> str | None:
    return value.isoformat() if value else None


def parse_positive_float_env(name: str, default: float) -> float:
    raw_value = os.getenv(name)
    if raw_value is None:
        return default
    try:
        parsed_value = float(raw_value)
    except ValueError:
        return default
    return parsed_value if parsed_value > 0 else default


def get_apt_rate_settings() -> Dict[str, Any]:
    symbol = (os.getenv("APT_RATE_SYMBOL", APT_RATE_DEFAULT_SYMBOL).strip().upper()) or APT_RATE_DEFAULT_SYMBOL
    source_url = os.getenv("APT_RATE_SOURCE_URL", "").strip()
    if not source_url:
        source_url = f"https://api.binance.com/api/v3/ticker/price?symbol={symbol}"

    timeout_seconds = parse_positive_float_env(
        "APT_RATE_TIMEOUT_SECONDS", APT_RATE_DEFAULT_TIMEOUT_SECONDS
    )
    cache_ttl_seconds = parse_positive_float_env(
        "APT_RATE_CACHE_TTL_SECONDS", APT_RATE_DEFAULT_CACHE_TTL_SECONDS
    )

    return {
        "symbol": symbol,
        "source": f"{APT_RATE_SOURCE_NAME}:{symbol}",
        "source_url": source_url,
        "timeout_seconds": timeout_seconds,
        "cache_ttl_seconds": cache_ttl_seconds,
    }


def unavailable_apt_rate(message: str, source: str, timestamp: str | None = None) -> Dict[str, Any]:
    return {
        "base": "APT",
        "quote": "USDT",
        "rate": None,
        "status": "unavailable",
        "message": message,
        "source": source,
        "timestamp": timestamp or utcnow_iso(),
    }


def fetch_apt_rate_from_source(settings: Dict[str, Any]) -> Dict[str, Any]:
    fetched_at = utcnow_iso()
    source = settings["source"]
    request = urlrequest.Request(
        settings["source_url"],
        headers={
            "Accept": "application/json",
            "User-Agent": "crypto-dashboard/apt-rate",
        },
    )

    try:
        with urlrequest.urlopen(request, timeout=settings["timeout_seconds"]) as response:
            if response.status != 200:
                return unavailable_apt_rate(
                    f"Rate provider returned HTTP {response.status}.",
                    source=source,
                    timestamp=fetched_at,
                )
            payload_bytes = response.read()
    except urlerror.HTTPError as error:
        return unavailable_apt_rate(
            f"Rate provider returned HTTP {error.code}.",
            source=source,
            timestamp=fetched_at,
        )
    except (urlerror.URLError, TimeoutError, socket.timeout) as error:
        reason = getattr(error, "reason", error)
        return unavailable_apt_rate(
            f"Rate provider is unreachable: {reason}.",
            source=source,
            timestamp=fetched_at,
        )
    except Exception as error:  # defensive fallback
        return unavailable_apt_rate(
            f"Unexpected rate provider error: {error}.",
            source=source,
            timestamp=fetched_at,
        )

    try:
        payload = json.loads(payload_bytes)
    except (TypeError, json.JSONDecodeError):
        return unavailable_apt_rate(
            "Rate provider returned invalid JSON.",
            source=source,
            timestamp=fetched_at,
        )

    if not isinstance(payload, dict):
        return unavailable_apt_rate(
            "Rate provider payload format is unsupported.",
            source=source,
            timestamp=fetched_at,
        )

    try:
        rate = float(payload["price"])
        if rate <= 0:
            raise ValueError("non-positive rate")
    except (KeyError, TypeError, ValueError):
        return unavailable_apt_rate(
            "Rate provider response does not contain a valid price.",
            source=source,
            timestamp=fetched_at,
        )

    return {
        "base": "APT",
        "quote": "USDT",
        "rate": round(rate, 8),
        "status": "ok",
        "message": "Rate fetched from Binance public API.",
        "source": source,
        "timestamp": fetched_at,
    }


def fetch_latest_balances(conn: duckdb.DuckDBPyConnection):
    rows = conn.execute(
        """
        SELECT network, token_symbol, balance, usd_value, timestamp
        FROM (
            SELECT
                network,
                token_symbol,
                balance,
                usd_value,
                timestamp,
                ROW_NUMBER() OVER (
                    PARTITION BY network, token_symbol
                    ORDER BY timestamp DESC
                ) AS rn
            FROM balance_history
        ) latest
        WHERE rn = 1
        ORDER BY network, token_symbol
        """
    ).fetchall()

    balances: List[Dict[str, Any]] = []
    total_apt = 0.0
    total_usd = 0.0
    updated_at = None

    for network, token_symbol, balance, usd_value, ts in rows:
        balance_value = float(balance or 0.0)
        usd_value_num = float(usd_value or 0.0)

        if (token_symbol or "").upper() == "APT":
            total_apt += balance_value
        total_usd += usd_value_num

        if ts and (updated_at is None or ts > updated_at):
            updated_at = ts

        balances.append(
            {
                "network": network,
                "token_symbol": token_symbol,
                "balance": round(balance_value, 8),
                "usd_value": round(usd_value_num, 4),
                "updated_at": to_iso(ts),
            }
        )

    return balances, total_apt, total_usd, to_iso(updated_at)


def fetch_history(conn: duckdb.DuckDBPyConnection, days: int) -> List[Dict[str, Any]]:
    rows = conn.execute(
        f"""
        SELECT
            CAST(DATE_TRUNC('day', timestamp) AS DATE) AS day,
            SUM(CASE WHEN UPPER(token_symbol) = 'APT' THEN balance ELSE 0 END) AS total_apt,
            SUM(COALESCE(usd_value, 0)) AS total_usd
        FROM balance_history
        WHERE timestamp >= CURRENT_TIMESTAMP - INTERVAL '{days} days'
        GROUP BY 1
        ORDER BY 1
        """
    ).fetchall()

    return [
        {
            "date": str(day),
            "total_apt": round(float(total_apt or 0.0), 8),
            "total_usd": round(float(total_usd or 0.0), 4),
        }
        for day, total_apt, total_usd in rows
    ]


def fetch_transactions(conn: duckdb.DuckDBPyConnection, limit: int = 50):
    rows = conn.execute(
        """
        SELECT timestamp, tx_hash, network, type, amount, token_symbol, status, fee, metadata
        FROM transactions
        ORDER BY timestamp DESC
        LIMIT ?
        """,
        [limit],
    ).fetchall()

    transactions = []
    for ts, tx_hash, network, tx_type, amount, token_symbol, status, fee, metadata in rows:
        parsed_metadata = {}
        if isinstance(metadata, str):
            try:
                parsed_metadata = json.loads(metadata)
            except json.JSONDecodeError:
                parsed_metadata = {"raw": metadata}
        elif metadata is not None:
            parsed_metadata = {"raw": str(metadata)}

        transactions.append(
            {
                "timestamp": to_iso(ts),
                "hash": tx_hash,
                "network": network,
                "type": tx_type,
                "amount": round(float(amount or 0.0), 8),
                "token_symbol": token_symbol,
                "status": status,
                "fee": round(float(fee or 0.0), 8),
                "metadata": parsed_metadata,
            }
        )
    return transactions


def fetch_module_status(conn: duckdb.DuckDBPyConnection):
    modules = {
        "faucet": {
            "last_run": None,
            "success": False,
            "message": "No faucet claims recorded yet.",
            "details": {},
        },
        "activity": {
            "last_run": None,
            "success": False,
            "message": "No activity runs recorded yet.",
            "details": {},
        },
        "airdrop": {
            "last_run": None,
            "success": False,
            "message": "No airdrops recorded yet.",
            "details": {},
        },
        "dex": {
            "last_run": None,
            "success": False,
            "message": "No DEX swaps recorded yet.",
            "details": {},
        },
    }

    faucet_row = conn.execute(
        """
        SELECT timestamp, network, amount, status, tx_hash, error_message
        FROM faucet_claims
        ORDER BY timestamp DESC
        LIMIT 1
        """
    ).fetchone()
    if faucet_row:
        ts, network, amount, status, tx_hash, error_message = faucet_row
        success = (status or "").lower() == "success"
        modules["faucet"] = {
            "last_run": to_iso(ts),
            "success": success,
            "message": error_message or f"Last status: {status}",
            "details": {
                "network": network,
                "amount": round(float(amount or 0.0), 8),
                "tx_hash": tx_hash,
            },
        }

    activity_row = conn.execute(
        """
        SELECT timestamp, module_name, duration_seconds, actions_performed, success, error_message
        FROM activity_runs
        ORDER BY timestamp DESC
        LIMIT 1
        """
    ).fetchone()
    if activity_row:
        ts, module_name, duration_seconds, actions_performed, success, error_message = activity_row
        modules["activity"] = {
            "last_run": to_iso(ts),
            "success": bool(success),
            "message": error_message or "Last activity run completed.",
            "details": {
                "module_name": module_name,
                "duration_seconds": round(float(duration_seconds or 0.0), 3),
                "actions_performed": int(actions_performed or 0),
            },
        }

    airdrop_row = conn.execute(
        """
        SELECT timestamp, name, network, value_estimate, status
        FROM airdrops_found
        ORDER BY timestamp DESC
        LIMIT 1
        """
    ).fetchone()
    if airdrop_row:
        ts, name, network, value_estimate, status = airdrop_row
        is_good_status = (status or "").lower() in {"pending", "claimed"}
        modules["airdrop"] = {
            "last_run": to_iso(ts),
            "success": is_good_status,
            "message": f"Last airdrop status: {status}",
            "details": {
                "name": name,
                "network": network,
                "value_estimate": round(float(value_estimate or 0.0), 4),
            },
        }

    dex_row = conn.execute(
        """
        SELECT timestamp, tx_hash, from_token, to_token, amount_in, amount_out, success
        FROM dex_swaps
        ORDER BY timestamp DESC
        LIMIT 1
        """
    ).fetchone()
    if dex_row:
        ts, tx_hash, from_token, to_token, amount_in, amount_out, success = dex_row
        modules["dex"] = {
            "last_run": to_iso(ts),
            "success": bool(success),
            "message": "Last swap processed.",
            "details": {
                "tx_hash": tx_hash,
                "from_token": from_token,
                "to_token": to_token,
                "amount_in": round(float(amount_in or 0.0), 8),
                "amount_out": round(float(amount_out or 0.0), 8),
            },
        }

    return modules


def fetch_faucet_summary(conn: duckdb.DuckDBPyConnection):
    latest_row = conn.execute(
        """
        SELECT timestamp, network, amount, status, tx_hash, error_message
        FROM faucet_claims
        ORDER BY timestamp DESC
        LIMIT 1
        """
    ).fetchone()

    agg_row = conn.execute(
        """
        SELECT
            COUNT(*) AS total_claims,
            SUM(CASE WHEN LOWER(status) = 'success' THEN 1 ELSE 0 END) AS success_claims,
            SUM(CASE WHEN LOWER(status) <> 'success' THEN 1 ELSE 0 END) AS failed_claims,
            SUM(COALESCE(amount, 0)) AS total_amount
        FROM faucet_claims
        """
    ).fetchone()

    total_claims, success_claims, failed_claims, total_amount = agg_row
    total_claims = int(total_claims or 0)
    success_claims = int(success_claims or 0)
    failed_claims = int(failed_claims or 0)
    total_amount = round(float(total_amount or 0.0), 8)
    success_rate = round((success_claims / total_claims) * 100, 2) if total_claims else 0.0

    latest_claim = None
    if latest_row:
        ts, network, amount, status, tx_hash, error_message = latest_row
        latest_claim = {
            "timestamp": to_iso(ts),
            "network": network,
            "amount": round(float(amount or 0.0), 8),
            "status": status,
            "tx_hash": tx_hash,
            "error_message": error_message,
        }

    status = "ok" if latest_claim else "no_data"
    message = "Faucet data available." if latest_claim else "No faucet claims in DuckDB yet."

    return {
        "latest_claim": latest_claim,
        "summary": {
            "total_claims": total_claims,
            "successful_claims": success_claims,
            "failed_claims": failed_claims,
            "total_amount_apt": total_amount,
            "success_rate_percent": success_rate,
        },
        "status": status,
        "message": message,
    }


def get_apt_usdt_rate():
    settings = get_apt_rate_settings()
    now_monotonic = time.monotonic()

    with APT_RATE_CACHE_LOCK:
        cached_payload = APT_RATE_CACHE.get("payload")
        expires_at = float(APT_RATE_CACHE.get("expires_at", 0.0))
        if isinstance(cached_payload, dict) and now_monotonic < expires_at:
            return dict(cached_payload)

    fetched_payload = fetch_apt_rate_from_source(settings)

    with APT_RATE_CACHE_LOCK:
        APT_RATE_CACHE["payload"] = fetched_payload
        APT_RATE_CACHE["expires_at"] = now_monotonic + settings["cache_ttl_seconds"]

    return dict(fetched_payload)


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/api/balances")
def api_balances():
    try:
        with closing(get_db_connection()) as conn:
            balances, total_apt, total_usd, updated_at = fetch_latest_balances(conn)
            return jsonify(
                {
                    "balances": balances,
                    "totals": {
                        "apt_balance": round(total_apt, 8),
                        "usd_value": round(total_usd, 4),
                    },
                    "updated_at": updated_at or utcnow_iso(),
                }
            )
    except Exception as error:
        return db_error_response(error)


@app.route("/api/history")
def api_history():
    days, days_meta = parse_days(request.args.get("days"))
    try:
        with closing(get_db_connection()) as conn:
            history = fetch_history(conn, days)
            return jsonify(
                {
                    "history": history,
                    "count": len(history),
                    "days": days,
                    "days_meta": days_meta,
                }
            )
    except Exception as error:
        return db_error_response(error)


@app.route("/api/transactions")
def api_transactions():
    try:
        with closing(get_db_connection()) as conn:
            transactions = fetch_transactions(conn, limit=50)
            return jsonify({"transactions": transactions, "count": len(transactions)})
    except Exception as error:
        return db_error_response(error)


@app.route("/api/stats")
def api_stats():
    days, days_meta = parse_days(request.args.get("days"))
    try:
        with closing(get_db_connection()) as conn:
            history = fetch_history(conn, days)
            _, total_apt, total_usd, _ = fetch_latest_balances(conn)

            if history:
                latest_apt = history[-1]["total_apt"]
                previous_apt = history[-2]["total_apt"] if len(history) > 1 else latest_apt
                period_start_apt = history[0]["total_apt"]
            else:
                latest_apt = round(total_apt, 8)
                previous_apt = latest_apt
                period_start_apt = latest_apt

            daily_change_apt = round(latest_apt - previous_apt, 8)
            period_change_apt = round(latest_apt - period_start_apt, 8)

            tx_count_row = conn.execute(
                f"""
                SELECT COUNT(*)
                FROM transactions
                WHERE timestamp >= CURRENT_TIMESTAMP - INTERVAL '{days} days'
                """
            ).fetchone()
            transactions_count = int(tx_count_row[0] or 0)

            faucet_row = conn.execute(
                f"""
                SELECT
                    COUNT(*) AS total_claims,
                    SUM(CASE WHEN LOWER(status) = 'success' THEN 1 ELSE 0 END) AS successful_claims
                FROM faucet_claims
                WHERE timestamp >= CURRENT_TIMESTAMP - INTERVAL '{days} days'
                """
            ).fetchone()
            faucet_total = int(faucet_row[0] or 0)
            faucet_successful = int(faucet_row[1] or 0)

            activity_row = conn.execute(
                f"""
                SELECT
                    COUNT(*) AS runs,
                    SUM(CASE WHEN success THEN 1 ELSE 0 END) AS successful_runs
                FROM activity_runs
                WHERE timestamp >= CURRENT_TIMESTAMP - INTERVAL '{days} days'
                """
            ).fetchone()
            activity_runs = int(activity_row[0] or 0)
            activity_successful = int(activity_row[1] or 0)
            activity_success_rate = (
                round((activity_successful / activity_runs) * 100, 2) if activity_runs else 0.0
            )

            airdrop_row = conn.execute(
                f"""
                SELECT
                    COUNT(*) AS found,
                    SUM(CASE WHEN LOWER(status) = 'claimed' THEN 1 ELSE 0 END) AS claimed
                FROM airdrops_found
                WHERE timestamp >= CURRENT_TIMESTAMP - INTERVAL '{days} days'
                """
            ).fetchone()
            airdrops_found = int(airdrop_row[0] or 0)
            airdrops_claimed = int(airdrop_row[1] or 0)

            return jsonify(
                {
                    "days": days,
                    "days_meta": days_meta,
                    "current_apt": round(float(total_apt), 8),
                    "current_usd": round(float(total_usd), 4),
                    "daily_change_apt": daily_change_apt,
                    "period_change_apt": period_change_apt,
                    "transactions_count": transactions_count,
                    "faucet": {
                        "total_claims": faucet_total,
                        "successful_claims": faucet_successful,
                    },
                    "activity": {
                        "runs": activity_runs,
                        "successful_runs": activity_successful,
                        "success_rate_percent": activity_success_rate,
                    },
                    "airdrops": {
                        "found": airdrops_found,
                        "claimed": airdrops_claimed,
                    },
                    "apt_usdt_rate": get_apt_usdt_rate(),
                    "updated_at": utcnow_iso(),
                }
            )
    except Exception as error:
        return db_error_response(error)


@app.route("/api/status")
def api_status():
    try:
        with closing(get_db_connection()) as conn:
            return jsonify({"modules": fetch_module_status(conn), "updated_at": utcnow_iso()})
    except Exception as error:
        return db_error_response(error)


@app.route("/api/faucet")
def api_faucet():
    try:
        with closing(get_db_connection()) as conn:
            data = fetch_faucet_summary(conn)
            data["updated_at"] = utcnow_iso()
            return jsonify(data)
    except Exception as error:
        return db_error_response(error)


@app.route("/api/apt-rate")
def api_apt_rate():
    return jsonify(get_apt_usdt_rate())


@app.route("/api/update", methods=["GET", "POST"])
@app.route("/api/faucet-state", methods=["GET"])
def legacy_endpoints_disabled():
    return (
        jsonify(
            {
                "error": "not_found",
                "message": "Legacy auto_crypto_earn endpoint is disabled in Aptos-only dashboard.",
            }
        ),
        404,
    )


@app.route("/health")
def health():
    db_path = get_db_path()
    try:
        with closing(get_db_connection()) as conn:
            conn.execute("SELECT 1").fetchone()
        return jsonify(
            {
                "status": "healthy",
                "db_path": str(db_path),
                "timestamp": utcnow_iso(),
            }
        )
    except Exception as error:
        return jsonify(
            {
                "status": "unhealthy",
                "message": str(error),
                "db_path": str(db_path),
                "timestamp": utcnow_iso(),
            }
        )


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=9999, debug=False)
