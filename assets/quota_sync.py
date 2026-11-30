import base64
import ctypes
import json
import math
import os
import tempfile
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

STATS_URL = "https://www.kimi.com/apiv2/kimi.gateway.membership.v2.MembershipService/GetSubscriptionStats"
REFRESH_URL = "https://www.kimi.com/api/auth/token/refresh"
APPDATA = Path(os.environ.get("APPDATA", ""))
TOKEN_STORE = APPDATA / "kimi-desktop" / "bridge-store" / "token-store.json"
LOCAL_STATE = APPDATA / "kimi-desktop" / "Local State"
BASELINE_FILE = Path(__file__).with_name("quota-baseline.json")


class DATA_BLOB(ctypes.Structure):
    _fields_ = [("cbData", ctypes.c_uint32), ("pbData", ctypes.c_void_p)]


def dpapi_unprotect(data):
    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    crypt32.CryptUnprotectData.argtypes = [
        ctypes.POINTER(DATA_BLOB), ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
        ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER(DATA_BLOB),
    ]
    crypt32.CryptUnprotectData.restype = ctypes.c_int
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p
    source = ctypes.create_string_buffer(data)
    input_blob = DATA_BLOB(len(data), ctypes.cast(source, ctypes.c_void_p))
    output_blob = DATA_BLOB()
    if not crypt32.CryptUnprotectData(
        ctypes.byref(input_blob), None, None, None, None, 0, ctypes.byref(output_blob)
    ):
        raise ctypes.WinError()
    try:
        return ctypes.string_at(output_blob.pbData, output_blob.cbData)
    finally:
        kernel32.LocalFree(output_blob.pbData)


def oscrypt_key():
    state = json.loads(LOCAL_STATE.read_text(encoding="utf-8"))
    wrapped = base64.b64decode(state["os_crypt"]["encrypted_key"])
    if not wrapped.startswith(b"DPAPI"):
        raise RuntimeError("无法识别本机加密密钥格式")
    return dpapi_unprotect(wrapped[5:])


def load_token_store():
    if not TOKEN_STORE.exists():
        raise RuntimeError("未检测到 Kimi 桌面端登录状态，请先登录")
    outer = json.loads(TOKEN_STORE.read_text(encoding="utf-8"))
    if str(outer.get("encryption", "")).startswith("safeStorage"):
        blob = base64.b64decode(outer["data"])
        if len(blob) < 31 or not blob.startswith(b"v10"):
            raise RuntimeError("无法识别加密登录状态格式")
        nonce = blob[3:15]
        ciphertext_and_tag = blob[15:]
        plaintext = AESGCM(oscrypt_key()).decrypt(nonce, ciphertext_and_tag, None)
        return {"root": json.loads(plaintext.decode("utf-8")), "encrypted": True}
    return {"root": outer, "encrypted": False}


def save_token_store(store):
    if store["encrypted"]:
        nonce = os.urandom(12)
        plaintext = json.dumps(store["root"], ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        encrypted = AESGCM(oscrypt_key()).encrypt(nonce, plaintext, None)
        outer = {
            "encryption": "safeStorage.v1",
            "data": base64.b64encode(b"v10" + nonce + encrypted).decode("ascii"),
        }
    else:
        # 不创建额外备份：旧版明文存储中同时含有访问令牌和刷新令牌。
        outer = store["root"]

    fd, temp_name = tempfile.mkstemp(prefix="token-store-", dir=str(TOKEN_STORE.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(outer, handle, ensure_ascii=False, separators=(",", ":"))
        os.replace(temp_name, TOKEN_STORE)
    finally:
        if os.path.exists(temp_name):
            os.unlink(temp_name)


def jwt_exp(token):
    try:
        payload = token.split(".")[1]
        payload += "=" * (-len(payload) % 4)
        claims = json.loads(base64.urlsafe_b64decode(payload).decode("utf-8"))
        return int(claims.get("exp", 0))
    except Exception:
        return 0


def http_json(method, url, bearer, body=None):
    # 令牌只允许发往两个固定接口；禁用重定向，避免 Authorization 被带到其他主机。
    if url not in {STATS_URL, REFRESH_URL}:
        raise RuntimeError("拒绝向非白名单接口发送登录凭据")

    class NoRedirectHandler(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            return None

    headers = {"Authorization": "Bearer " + bearer, "User-Agent": "kimi-quota-widget/0.2"}
    data = None
    if body is not None:
        data = body.encode("utf-8")
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=data, headers=headers, method=method)
    opener = urllib.request.build_opener(NoRedirectHandler())
    try:
        with opener.open(request, timeout=15) as response:
            if response.status != 200:
                raise RuntimeError("额度接口返回 HTTP " + str(response.status))
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise RuntimeError("额度接口返回 HTTP " + str(exc.code)) from None
    except urllib.error.URLError as exc:
        raise RuntimeError("额度接口连接失败：" + str(exc.reason)) from None


def get_access_token():
    store = load_token_store()
    tokens = store["root"].get("tokens") or {}
    access_token = tokens.get("access_token")
    refresh_token = tokens.get("refresh_token")
    if not access_token or not refresh_token:
        raise RuntimeError("登录状态不完整，请重新登录 Kimi 桌面端")
    if jwt_exp(access_token) > int(time.time()) + 60:
        return access_token

    refreshed = http_json("GET", REFRESH_URL, refresh_token)
    new_access_token = refreshed.get("access_token")
    if not new_access_token:
        raise RuntimeError("登录状态刷新失败，请重新登录 Kimi 桌面端")

    try:
        current = load_token_store()
        current_tokens = current["root"].get("tokens") or {}
        if current_tokens.get("refresh_token") == refresh_token:
            current_tokens["access_token"] = new_access_token
            if refreshed.get("refresh_token"):
                current_tokens["refresh_token"] = refreshed["refresh_token"]
            current["root"]["tokens"] = current_tokens
            save_token_store(current)
    except Exception:
        # 即使写回失败，本次仍可使用刚刷新的令牌查询，不输出任何令牌。
        pass
    return new_access_token


def finite_number(value, name):
    number = float(value)
    if not math.isfinite(number):
        raise RuntimeError(name + "不是有效数值")
    return number


def read_baseline():
    if not BASELINE_FILE.exists():
        return None
    try:
        value = json.loads(BASELINE_FILE.read_text(encoding="utf-8"))
        used = finite_number(value["usedRatioPct"], "历史额度比例")
        booster = finite_number(value["boosterLeftYuan"], "历史加油包余额")
        if booster < 0:
            return None
        return {"usedRatioPct": used, "boosterLeftYuan": booster}
    except Exception:
        return None


def write_baseline(used_ratio_pct, booster_left_yuan):
    value = {"usedRatioPct": used_ratio_pct, "boosterLeftYuan": booster_left_yuan}
    fd, temp_name = tempfile.mkstemp(prefix="quota-baseline-", dir=str(BASELINE_FILE.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(value, handle, ensure_ascii=False, separators=(",", ":"))
        os.replace(temp_name, BASELINE_FILE)
    finally:
        if os.path.exists(temp_name):
            os.unlink(temp_name)


def rounded(value, digits):
    result = round(float(value), digits)
    return 0.0 if result == 0 else result


def run(ctx):
    response = http_json("POST", STATS_URL, get_access_token(), "{}")
    balance = response.get("subscriptionBalance") or {}
    used_ratio = finite_number(balance.get("amountUsedRatio"), "订阅额度比例")

    wallets = response.get("boosterWallets") or []
    if not wallets:
        raise RuntimeError("接口未返回加油包余额")
    money_left = (wallets[0] or {}).get("moneyLeft") or {}
    booster_cents = finite_number(money_left.get("priceInCents"), "加油包余额")
    if booster_cents < 0:
        raise RuntimeError("加油包余额不能为负数")

    used_ratio_pct = rounded(used_ratio * 100, 4)
    booster_left_yuan = rounded(booster_cents / 100, 2)
    baseline = read_baseline()
    has_baseline = baseline is not None
    if has_baseline:
        delta_ratio_pct = rounded(used_ratio_pct - baseline["usedRatioPct"], 4)
        delta_booster_yuan = rounded(baseline["boosterLeftYuan"] - booster_left_yuan, 2)
    else:
        delta_ratio_pct = 0.0
        delta_booster_yuan = 0.0

    write_baseline(used_ratio_pct, booster_left_yuan)
    return {
        "artifact": {
            "usedRatioPct": used_ratio_pct,
            "deltaRatioPct": delta_ratio_pct,
            "boosterLeftYuan": booster_left_yuan,
            "deltaBoosterYuan": delta_booster_yuan,
            "syncedAt": datetime.now().astimezone().isoformat(timespec="seconds"),
            "hasBaseline": has_baseline,
        }
    }
