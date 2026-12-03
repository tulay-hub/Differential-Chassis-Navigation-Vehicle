#!/usr/bin/env python3
"""Restore the two AX6 SSIDs through its authenticated vendor management API."""

import argparse
import base64
import copy
import hashlib
import hmac
import http.client
import http.cookiejar
import ipaddress
import json
import os
from pathlib import Path
import re
import secrets
import ssl
import time
import urllib.error
import urllib.request


class RouterError(RuntimeError):
    pass


class PinnedConnection(http.client.HTTPSConnection):
    def __init__(self, host, *, fingerprint, **kwargs):
        self.fingerprint = fingerprint
        super().__init__(host, **kwargs)

    def connect(self):
        super().connect()
        actual = hashlib.sha256(self.sock.getpeercert(binary_form=True)).hexdigest()
        if not hmac.compare_digest(actual, self.fingerprint):
            self.close()
            raise RouterError("router TLS fingerprint changed")


class PinnedHTTPS(urllib.request.HTTPSHandler):
    def __init__(self, fingerprint):
        self.fingerprint = fingerprint
        super().__init__(context=ssl._create_unverified_context())

    def https_open(self, request):
        return self.do_open(
            lambda host, **kwargs: PinnedConnection(
                host, fingerprint=self.fingerprint, **kwargs
            ),
            request, context=self._context,
        )


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, response, code, message, headers, new_url):
        raise RouterError("unexpected management redirect")


def signature(message, key):
    # This firmware's CryptoJS wrapper passes message and key in this order.
    return hmac.new(key, message, hashlib.sha256).digest()


def encrypt_text(text, modulus, exponent):
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import padding, rsa

    key = rsa.RSAPublicNumbers(int(exponent, 16), int(modulus, 16)).public_key()
    plain = base64.b64encode(text.encode())
    size = key.key_size // 8 - 42
    return "".join(
        key.encrypt(
            plain[index:index + size],
            padding.OAEP(mgf=padding.MGF1(hashes.SHA1()), algorithm=hashes.SHA1(), label=None),
        ).hex()
        for index in range(0, len(plain), size)
    )


def names(settings):
    radios = settings.get("WifiConfig", [])
    if len(radios) != 2:
        raise RouterError("expected exactly two main Wi-Fi radios")
    bands = [radio.get("FrequencyBand") for radio in radios]
    if len(set(bands)) != 2:
        raise RouterError("Wi-Fi radio identities are ambiguous")
    return [radio["WifiSsid"] for radio in radios]


def name_update(settings, targets):
    names(settings)
    if len(targets) != 2 or any(not isinstance(name, str) or not 1 <= len(name.encode()) <= 29 for name in targets):
        raise RouterError("invalid target SSIDs")
    payload = {
        "setGuestSsid": False,
        "DbhoEnable": settings["DbhoEnable"],
        "SyncWifiPwd": settings["SyncWifiPwd"],
        "oldPwd": "",
        "username": "admin",
    }
    for index, radio in enumerate(settings["WifiConfig"]):
        item = {
            "ID": radio["ID"], "ssid": targets[index],
            "ssidenable": radio["WifiSsidEnable"],
            "beacontype": radio["BeaconType"],
            "wpaencmode": radio["WpaEncryptionMode"],
            "channel": radio["Channel"], "wmm": radio["WMMEnable"],
            "advertisement": 0 if radio["WifiHideBroadcast"] else 1,
            "wpakey": radio["WpaPreSharedKey"],
        }
        if index == 0:
            item["notsetwebpassword"] = True
        if item["beacontype"] == "None":
            item.update(beacontype="Basic", basicencmode="None")
        payload["config2g" if index == 0 else "config5g"] = item
    if "wifiCompatEnable" in settings:
        payload["wifiCompatEnable"] = settings["wifiCompatEnable"]
    return {"data": payload, "action": "SsidSettings"}


def router_addresses(config):
    addresses = [str(ipaddress.IPv4Address(config["address"]))]
    expected = {mac.lower() for mac in config.get("mac_addresses", [])}
    for line in Path("/proc/net/arp").read_text().splitlines()[1:]:
        columns = line.split()
        if len(columns) >= 6 and columns[3].lower() in expected:
            address = str(ipaddress.IPv4Address(columns[0]))
            if address not in addresses:
                addresses.append(address)
    return addresses


def connect_router(config):
    for address in router_addresses(config):
        router = Router({**config, "address": address})
        try:
            router.request("/html/index.html")
        except (OSError, RouterError):
            continue
        router.login()
        return router
    raise RouterError("the pinned AX6 management endpoint is unavailable")


class Router:
    def __init__(self, config):
        self.url = "https://" + config["address"]
        self.password = config["password"]
        self.csrf = {}
        self.modulus = self.exponent = None
        self.http = urllib.request.build_opener(
            urllib.request.ProxyHandler({}), NoRedirect(),
            urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()),
            PinnedHTTPS(config["tls_sha256"]),
        )

    def request(self, path, data=None, encrypted=False, content_type=None):
        headers = {
            "Content-Type": "application/json; charset=utf-8",
            "_ResponseFormat": "JSON", "Origin": self.url,
            "Referer": self.url + "/html/index.html",
        }
        if content_type:
            headers["Content-Type"] = content_type
        body = None
        if data is not None:
            envelope = {"data": data, "csrf": self.csrf}
            if "action" in data:
                envelope = {**data, "csrf": self.csrf}
            text = json.dumps(envelope, ensure_ascii=False, separators=(",", ":"))
            if encrypted:
                text = encrypt_text(text, self.modulus, self.exponent)
                headers["Content-Type"] = "application/json;charset=UTF-8;enp;enc"
            body = text.encode()
        try:
            with self.http.open(
                urllib.request.Request(self.url + path, data=body, headers=headers), timeout=6
            ) as response:
                raw = response.read(1_048_577)
        except urllib.error.HTTPError as error:
            raise RouterError(f"management HTTP {error.code}") from None
        if len(raw) > 1_048_576:
            raise RouterError("management response too large")
        if path == "/html/index.html":
            page = raw.decode()
            for key in ("csrf_param", "csrf_token"):
                match = re.search(r'<meta name="' + key + r'" content="([^"]*)"', page)
                if not match:
                    raise RouterError("unsupported management login page")
                self.csrf[key] = match[1]
            return None
        result = json.loads(raw)
        if isinstance(result, dict) and result.get("csrf_param"):
            self.csrf = {key: result[key] for key in ("csrf_param", "csrf_token")}
        return result

    def login(self):
        self.request("/html/index.html")
        nonce = secrets.token_hex(32)
        challenge = self.request(
            "/api/system/user_login_nonce", {"username": "admin", "firstnonce": nonce}
        )
        if challenge.get("err") != 0:
            raise RouterError("management login challenge rejected")
        iterations = challenge["iterations"]
        if not isinstance(iterations, int) or not 1 <= iterations <= 1_000_000:
            raise RouterError("unsupported SCRAM iteration count")
        salted = hashlib.pbkdf2_hmac(
            "sha256", self.password.encode(), bytes.fromhex(challenge["salt"]), iterations
        )
        server_nonce = challenge["servernonce"]
        if not server_nonce.startswith(nonce):
            raise RouterError("server nonce does not match login challenge")
        auth = (nonce + "," + server_nonce + "," + server_nonce).encode()
        client_key = signature(salted, b"Client Key")
        server_key = signature(salted, b"Server Key")
        signed = signature(hashlib.sha256(client_key).digest(), auth)
        proof = bytes(a ^ b for a, b in zip(client_key, signed))
        result = self.request(
            "/api/system/user_login_proof",
            {"clientproof": proof.hex(), "finalnonce": server_nonce},
        )
        if result.get("err") != 0:
            raise RouterError("management login rejected")
        if not hmac.compare_digest(result["serversignature"], signature(server_key, auth).hex()):
            raise RouterError("management server signature invalid")
        if not hmac.compare_digest(
            result["rsapubkeysignature"],
            signature(bytes.fromhex(result["rsan"]), server_key).hex(),
        ):
            raise RouterError("management RSA signature invalid")
        self.modulus, self.exponent = result["rsan"], result["rsae"]
        info = self.request("/api/system/deviceinfo")
        if "AX6" not in info.get("FriendlyName", ""):
            raise RouterError("management endpoint is not the expected AX6")
        mode = self.request("/api/system/wlanmode")
        if mode.get("WLANMode") != 3:
            raise RouterError("router is no longer in Wi-Fi repeater mode")

    def wifi(self):
        settings = self.request("/api/ntwk/WlanGuideBasic?type=notshowpassall")
        names(settings)
        return settings

    def wifi_password(self, band):
        from cryptography.hazmat.primitives import padding
        from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

        if band not in ("2gwifi", "5gwifi"):
            raise RouterError("unsupported Wi-Fi password module")
        first, second = secrets.token_hex(32), secrets.token_hex(32)
        result = self.request(
            "/api/system/pwd",
            {"module": band, "nonce": encrypt_text(first + second, self.modulus, self.exponent),
             "hmac_len": 32},
            content_type="application/json; charset=utf-8;enp",
        )
        if result.get("err") != 0 or result.get("hmac_len") != 32:
            raise RouterError("router Wi-Fi password read rejected")
        iterations = result["iter"]
        if not isinstance(iterations, int) or not 1 <= iterations <= 1_000_000:
            raise RouterError("unsupported Wi-Fi response iteration count")
        aes_material = hashlib.pbkdf2_hmac(
            "sha256", first[:32].encode(), bytes.fromhex(first[32:]), iterations
        )
        authentication_key = hashlib.pbkdf2_hmac(
            "sha256", second[:32].encode(), bytes.fromhex(second[32:]), iterations
        )
        ciphertext = bytes.fromhex(result["pwd"])
        if not hmac.compare_digest(result["hash"], signature(ciphertext, authentication_key).hex()):
            raise RouterError("Wi-Fi password response signature invalid")
        decryptor = Cipher(algorithms.AES(aes_material[:16]), modes.CBC(aes_material[16:])).decryptor()
        padded = decryptor.update(ciphertext) + decryptor.finalize()
        unpadder = padding.PKCS7(128).unpadder()
        return (unpadder.update(padded) + unpadder.finalize()).decode("utf-8")

    def set_names(self, settings, targets):
        payload = name_update(settings, targets)
        for key in ("config2g", "config5g"):
            payload["data"][key]["wpakey"] = encrypt_text(
                payload["data"][key]["wpakey"], self.modulus, self.exponent
            )
        result = self.request(
            "/api/ntwk/WlanGuideBasic?type=notshowpassall",
            payload, encrypted=True,
        )
        if result.get("errcode") != 0:
            raise RouterError("router rejected SSID update")


def reconcile(router, ssid, apply=False):
    current = router.wifi()
    original = names(current)
    target = [ssid, ssid]
    if original == target:
        return "SSID_OK"
    if not apply:
        return "SSID_DRIFT"
    router.set_names(current, target)
    time.sleep(5)
    fresh = router.wifi()
    if names(fresh) != target:
        raise RouterError("SSID update has not taken effect")
    before, after = copy.deepcopy(current), copy.deepcopy(fresh)
    # Confirm that the ordinary Wi-Fi save preserved all observed settings.
    for settings in (before, after):
        for radio in settings["WifiConfig"]:
            radio.pop("WifiSsid", None)
            radio.pop("Channel", None)
    if before != after:
        raise RouterError("additional Wi-Fi settings changed; inspect before retrying")
    return "SSID_RESTORED"


def write_wifi_snapshot(router, path):
    settings = router.wifi()
    radios = settings["WifiConfig"]
    modules = {"2.4GHz": "2gwifi", "5GHz": "5gwifi"}
    payload = {
        "state": "online",
        "observed_monotonic": time.monotonic(),
        "radios": [
            {"band": radio["FrequencyBand"], "ssid": radio["WifiSsid"],
             "password": router.wifi_password(modules[radio["FrequencyBand"]])}
            for radio in radios
        ],
    }
    destination = Path(path)
    temporary = destination.with_suffix(".tmp")
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as stream:
        json.dump(payload, stream, ensure_ascii=False)
    os.replace(temporary, destination)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args()
    credential = Path(os.environ.get("CREDENTIALS_DIRECTORY", "/nonexistent")) / "router.json"
    config = json.loads((args.config or credential).read_text())
    ipaddress.IPv4Address(config["address"])
    if not re.fullmatch(r"[0-9a-f]{64}", config["tls_sha256"]):
        raise ValueError("missing router certificate fingerprint")
    ssid = config.get("ssid", "car")
    router = None
    last_write = -float("inf")
    previous = None
    wifi_updated = -float("inf")
    while True:
        try:
            if router is None:
                router = connect_router(config)
            apply = args.apply and time.monotonic() - last_write >= 120
            if apply and names(router.wifi()) != [ssid, ssid]:
                last_write = time.monotonic()
            outcome = reconcile(router, ssid, apply=apply)
            if outcome != previous:
                print(outcome, flush=True)
                previous = outcome
            if config.get("wifi_snapshot") and time.monotonic() - wifi_updated >= 60:
                try:
                    write_wifi_snapshot(router, config["wifi_snapshot"])
                    wifi_updated = time.monotonic()
                except (OSError, ValueError, KeyError, RouterError) as error:
                    print(f"WIFI_VIEW_UNAVAILABLE ({type(error).__name__})", flush=True)
            if args.once:
                return
            time.sleep(15)
        except (OSError, ValueError, KeyError, TypeError, RouterError) as error:
            # Avoid logging credential-bearing payloads, cookies or exception bodies.
            print(f"SSID_CHECK_FAILED ({type(error).__name__})", flush=True)
            if args.once:
                raise SystemExit(1) from None
            router = None
            time.sleep(120)


if __name__ == "__main__":
    main()
