"""Read-only USDT verification on BNB Smart Chain mainnet."""

import json
import re
import urllib.request
from http.client import HTTPException

RPC = "https://bsc-dataseed-public.bnbchain.org"
USDT = "0x55d398326f99059ff775485246999027b3197955"
TRANSFER = "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"
WORD = r"0x[0-9a-f]{64}"


class PaymentError(ValueError):
    pass


def parse_hash(value):
    value = value.strip().lower()
    if re.fullmatch(r"(?:0x)?[0-9a-f]{64}", value):
        return "0x" + value.removeprefix("0x")
    match = re.fullmatch(
        r"(?:https?://)?(?:www\.)?bscscan\.com/tx/(" + WORD + r")/?(?:[?#][^\s]*)?",
        value,
    )
    if not match:
        raise PaymentError("format")
    return match[1]


def wallet(value):
    if (
        not re.fullmatch(r"0x[0-9a-fA-F]{40}", value)
        or not int(value, 16)
        or value.lower() == USDT
    ):
        raise PaymentError("address")
    return value.lower()


def rpc(method, params):
    req = urllib.request.Request(
        RPC,
        json.dumps(dict(jsonrpc="2.0", method=method, params=params, id=1)).encode(),
        {"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=12) as res:
        data = json.loads(res.read(4 * 1024 * 1024))
    if data.get("id") != 1 or data.get("error") or "result" not in data:
        raise PaymentError("offline")
    return data["result"]


def receipt(tx, call=rpc):
    tx = parse_hash(tx)
    try:
        if call("eth_chainId", []) != "0x38":
            raise PaymentError("offline")
        r = call("eth_getTransactionReceipt", [tx])
        if not r:
            raise PaymentError("pending")
        if r["transactionHash"].lower() != tx or r["status"] != "0x1":
            raise PaymentError("failed")
        height = r["blockNumber"]
        final = call("eth_getBlockByNumber", ["finalized", False])
        if not final or int(final["number"], 16) < int(height, 16):
            raise PaymentError("pending")
        block = call("eth_getBlockByNumber", [height, False])
        if (
            not block
            or block["number"] != height
            or not re.fullmatch(WORD, r["blockHash"])
            or block["hash"] != r["blockHash"]
            or tx not in block["transactions"]
        ):
            raise PaymentError("pending")
        return int(block["timestamp"], 16), r["logs"]
    except PaymentError:
        raise
    except (
        OSError,
        HTTPException,
        ValueError,
        TypeError,
        KeyError,
        AttributeError,
    ) as err:
        raise PaymentError("offline") from err


def amount(logs, tx, address):
    recipient = "0x" + wallet(address)[2:].zfill(64)
    found = []
    for log in logs:
        if (
            not isinstance(log, dict)
            or log.get("removed", False)
            or log.get("transactionHash") != tx
        ):
            continue
        if str(log.get("address")).lower() != USDT:
            continue
        topics = log.get("topics")
        if (
            not isinstance(topics, list)
            or len(topics) != 3
            or topics[0] != TRANSFER
            or topics[2] != recipient
        ):
            continue
        if (
            not re.fullmatch(r"0x0{24}[0-9a-f]{40}", str(topics[1]))
            or topics[1] == recipient
            or not int(topics[1], 16)
        ):
            continue
        if re.fullmatch(WORD, str(log.get("data"))):
            found.append(int(log["data"], 16))
    if len(found) != 1:
        raise PaymentError("destination")
    return found[0]
