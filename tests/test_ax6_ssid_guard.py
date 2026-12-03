import copy
import importlib.util
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

path = Path(__file__).resolve().parents[1] / "deployment/network/ax6_ssid_guard.py"
spec = importlib.util.spec_from_file_location("ssid_guard", path)
guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)


def settings():
    radios = [
        dict(FrequencyBand=band, ID=f"radio-{index}", WifiSsid="upstream",
             WifiSsidEnable=True, BeaconType="11i", WpaEncryptionMode="AES",
             Channel=channel, WMMEnable=True, WifiHideBroadcast=False,
             WpaPreSharedKey="masked-existing-password")
        for index, (band, channel) in enumerate((("2.4GHz", 1), ("5GHz", 157)))
    ]
    return dict(WifiConfig=radios, DbhoEnable=False, SyncWifiPwd=0, wifiCompatEnable=False)


class SsidGuardTests(unittest.TestCase):
    def test_wifi_password_response_is_verified_before_decryption(self):
        import hashlib
        from cryptography.hazmat.primitives import padding
        from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

        first, second = "ab" * 32, "cd" * 32
        key = hashlib.pbkdf2_hmac("sha256", first[:32].encode(), bytes.fromhex(first[32:]), 1000)
        auth = hashlib.pbkdf2_hmac("sha256", second[:32].encode(), bytes.fromhex(second[32:]), 1000)
        padder = padding.PKCS7(128).padder()
        plain = padder.update(b"fixture-only") + padder.finalize()
        encryptor = Cipher(algorithms.AES(key[:16]), modes.CBC(key[16:])).encryptor()
        cipher = encryptor.update(plain) + encryptor.finalize()
        response = dict(err=0, hmac_len=32, iter=1000, pwd=cipher.hex(),
                        hash=guard.signature(cipher, auth).hex())
        router = Mock(modulus="unused", exponent="unused")
        router.request.return_value = response
        with patch.object(guard.secrets, "token_hex", side_effect=[first, second]), \
             patch.object(guard, "encrypt_text", return_value="encrypted-nonce"):
            self.assertEqual(guard.Router.wifi_password(router, "2gwifi"), "fixture-only")
        response["hash"] = "00" * 32
        with patch.object(guard.secrets, "token_hex", side_effect=[first, second]), \
             patch.object(guard, "encrypt_text", return_value="encrypted-nonce"):
            with self.assertRaises(guard.RouterError):
                guard.Router.wifi_password(router, "5gwifi")

    def test_address_discovery_matches_only_this_router(self):
        arp = (
            "IP address HW type Flags HW address Mask Device\n"
            "10.10.24.192 0x1 0x2 02:74:94:27:2c:9c * p2p0\n"
            "10.10.24.50 0x1 0x2 00:11:22:33:44:55 * p2p0\n"
        )
        config = dict(address="10.10.24.126", mac_addresses=["02:74:94:27:2C:9C"])
        with patch.object(guard.Path, "read_text", return_value=arp):
            self.assertEqual(guard.router_addresses(config), ["10.10.24.126", "10.10.24.192"])

    def test_payload_keeps_radio_settings_and_existing_password_marker(self):
        source = settings()
        before = copy.deepcopy(source)
        update = guard.name_update(source, ["car", "car"])["data"]
        self.assertEqual(source, before)
        for key, old in zip(("config2g", "config5g"), source["WifiConfig"]):
            self.assertEqual(update[key]["ssid"], "car")
            self.assertEqual(update[key]["wpakey"], old["WpaPreSharedKey"])
            self.assertEqual(update[key]["ID"], old["ID"])
            self.assertEqual(update[key]["channel"], old["Channel"])
            self.assertEqual(update[key]["beacontype"], old["BeaconType"])
        self.assertEqual(update["SyncWifiPwd"], 0)
        self.assertEqual(update["oldPwd"], "")

    def test_already_correct_names_make_no_write(self):
        current = settings()
        for radio in current["WifiConfig"]:
            radio["WifiSsid"] = "car"
        router = Mock()
        router.wifi.return_value = current
        self.assertEqual(guard.reconcile(router, "car", apply=True), "SSID_OK")
        router.set_names.assert_not_called()

    def test_read_only_probe_reports_drift_without_write(self):
        router = Mock()
        router.wifi.return_value = settings()
        self.assertEqual(guard.reconcile(router, "car"), "SSID_DRIFT")
        router.set_names.assert_not_called()

    def test_both_names_are_restored_and_verified(self):
        original = settings()
        fresh = copy.deepcopy(original)
        for radio in fresh["WifiConfig"]:
            radio["WifiSsid"] = "car"
        router = Mock()
        router.wifi.side_effect = [original, fresh]
        with patch.object(guard.time, "sleep"):
            self.assertEqual(guard.reconcile(router, "car", True), "SSID_RESTORED")
        router.set_names.assert_called_once_with(original, ["car", "car"])

    def test_unexpected_radio_configuration_is_rejected(self):
        invalid = settings()
        invalid["WifiConfig"] = invalid["WifiConfig"][:1]
        with self.assertRaises(guard.RouterError):
            guard.name_update(invalid, ["car", "car"])

    def test_empty_password_is_preserved_as_empty_vendor_marker(self):
        self.assertEqual(guard.encrypt_text("", "ff" * 256, "010001"), "")


if __name__ == "__main__":
    unittest.main()
