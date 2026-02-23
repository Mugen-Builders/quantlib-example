from os import environ
import json
import logging
import traceback
import QuantLib as ql
import requests

logging.basicConfig(level="INFO")
logger = logging.getLogger(__name__)

rollup_server = environ["ROLLUP_HTTP_SERVER_URL"]
logger.info(f"HTTP rollup_server url is {rollup_server}")


def hex2str(hex_str: str) -> str:
    """Decode a 0x-prefixed hex string to a UTF-8 string."""
    return bytes.fromhex(hex_str[2:]).decode("utf-8")


def str2hex(s: str) -> str:
    """Encode a UTF-8 string as a 0x-prefixed hex string."""
    return "0x" + s.encode("utf-8").hex()


def emit_notice(payload: str) -> None:
    """Send a notice to the rollup server with a hex-encoded payload."""
    notice = {"payload": str2hex(payload)}
    response = requests.post(rollup_server + "/notice", json=notice)
    logger.info(f"Notice emitted, status: {response.status_code}, body: {response.text}")


def emit_report(payload: str) -> None:
    """Send a report to the rollup server with a hex-encoded payload."""
    report = {"payload": str2hex(payload)}
    requests.post(rollup_server + "/report", json=report)


def price_option(data: dict) -> dict:
    """
    Price a European vanilla option using the Black-Scholes-Merton analytical engine.

    Expected input keys:
      option_type   – "call" or "put"
      spot          – current underlying price
      strike        – option strike price
      risk_free_rate – continuously compounded risk-free rate (e.g. 0.05 for 5%)
      volatility    – annualised implied volatility (e.g. 0.20 for 20%)
      maturity_days – calendar days to expiry
      dividend_rate – (optional) continuous dividend yield, default 0.0

    Returns the input echoed back plus:
      price  – option fair value (NPV)
      delta  – ∂V/∂S
      gamma  – ∂²V/∂S²
      theta  – ∂V/∂t per calendar day
      vega   – ∂V/∂σ per 1 percentage-point move in vol
      rho    – ∂V/∂r per 1 percentage-point move in rate
    """
    option_type_str = data["option_type"].strip().lower()
    if option_type_str not in ("call", "put"):
        raise ValueError(f"option_type must be 'call' or 'put', got '{option_type_str}'")

    spot = float(data["spot"])
    strike = float(data["strike"])
    risk_free_rate = float(data["risk_free_rate"])
    dividend_rate = float(data.get("dividend_rate", 0.0))
    volatility = float(data["volatility"])
    maturity_days = int(data["maturity_days"])

    if maturity_days <= 0:
        raise ValueError("maturity_days must be a positive integer")
    if spot <= 0 or strike <= 0:
        raise ValueError("spot and strike must be positive")
    if volatility <= 0:
        raise ValueError("volatility must be positive")

    ql_option_type = ql.Option.Call if option_type_str == "call" else ql.Option.Put

    today = ql.Date.todaysDate()
    maturity_date = today + maturity_days
    ql.Settings.instance().evaluationDate = today

    spot_handle = ql.QuoteHandle(ql.SimpleQuote(spot))
    risk_free_ts = ql.YieldTermStructureHandle(
        ql.FlatForward(today, risk_free_rate, ql.Actual365Fixed())
    )
    dividend_ts = ql.YieldTermStructureHandle(
        ql.FlatForward(today, dividend_rate, ql.Actual365Fixed())
    )
    vol_ts = ql.BlackVolTermStructureHandle(
        ql.BlackConstantVol(today, ql.NullCalendar(), volatility, ql.Actual365Fixed())
    )

    bsm_process = ql.BlackScholesMertonProcess(
        spot_handle, dividend_ts, risk_free_ts, vol_ts
    )

    payoff = ql.PlainVanillaPayoff(ql_option_type, strike)
    exercise = ql.EuropeanExercise(maturity_date)
    option = ql.VanillaOption(payoff, exercise)
    option.setPricingEngine(ql.AnalyticEuropeanEngine(bsm_process))

    return {
        "option_type": option_type_str,
        "spot": spot,
        "strike": strike,
        "risk_free_rate": risk_free_rate,
        "dividend_rate": dividend_rate,
        "volatility": volatility,
        "maturity_days": maturity_days,
        "price": round(option.NPV(), 6),
        "delta": round(option.delta(), 6),
        "gamma": round(option.gamma(), 6),
        "theta": round(option.theta() / 365.0, 6),   # per calendar day
        "vega": round(option.vega() / 100.0, 6),     # per 1 pp vol move
        "rho": round(option.rho() / 100.0, 6),       # per 1 pp rate move
    }


def handle_advance(data):
    logger.info(f"Received advance request data {data}")
    try:
        payload_str = hex2str(data["payload"])
        logger.info(f"Decoded payload: {payload_str}")
        input_data = json.loads(payload_str)
        result = price_option(input_data)
        logger.info(f"Pricing result: {result}")
        emit_notice(json.dumps(result))
        return "accept"
    except (KeyError, ValueError, json.JSONDecodeError) as e:
        error_msg = f"Invalid input. {e}"
        logger.error(error_msg)
        emit_report(error_msg)
        return "reject"
    except Exception as e:
        error_msg = f"Unexpected error: {traceback.format_exc()}"
        logger.error(error_msg)
        emit_report(error_msg)
        return "reject"


def handle_inspect(data):
    logger.info(f"Received inspect request data {data}")
    try:
        payload_str = hex2str(data["payload"])
        logger.info(f"Decoded inspect payload: {payload_str}")
        input_data = json.loads(payload_str)
        result = price_option(input_data)
        logger.info(f"Pricing result: {result}")
        emit_report(json.dumps(result))
        return "accept"
    except (KeyError, ValueError, json.JSONDecodeError) as e:
        error_msg = f"Invalid input. {e}"
        logger.error(error_msg)
        emit_report(error_msg)
        return "reject"
    except Exception as e:
        error_msg = f"Unexpected error: {traceback.format_exc()}"
        logger.error(error_msg)
        emit_report(error_msg)
        return "reject"


handlers = {
    "advance_state": handle_advance,
    "inspect_state": handle_inspect,
}

finish = {"status": "accept"}

while True:
    logger.info("Sending finish")
    response = requests.post(rollup_server + "/finish", json=finish)
    logger.info(f"Received finish status {response.status_code}")
    if response.status_code == 202:
        logger.info("No pending rollup request, trying again")
    else:
        rollup_request = response.json()
        handler = handlers.get(rollup_request["request_type"])
        finish["status"] = handler(rollup_request["data"])
