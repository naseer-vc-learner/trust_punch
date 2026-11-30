"""Encryption of stored secrets, and the two-factor code window."""

import os
import stat

import pyotp
import pytest

from app.core import crypto
from app.modules.mfa import service as mfa


def test_round_trip_and_format():
    sealed = crypto.encrypt("totp", "t1", b"JBSWY3DPEHPK3PXP", aad=b"user-1")
    assert sealed.startswith("v1.") and "JBSWY3DPEHPK3PXP" not in sealed
    assert crypto.decrypt("totp", "t1", sealed, aad=b"user-1") == b"JBSWY3DPEHPK3PXP"


def test_every_encryption_is_different():
    a = crypto.encrypt("totp", "t1", b"same", aad=b"u")
    b = crypto.encrypt("totp", "t1", b"same", aad=b"u")
    assert a != b


def test_a_secret_cannot_be_moved_to_another_row():
    sealed = crypto.encrypt("totp", "t1", b"secret", aad=b"user-1")
    with pytest.raises(crypto.DecryptionError):
        crypto.decrypt("totp", "t1", sealed, aad=b"user-2")


def test_purpose_and_tenant_keys_are_separate():
    sealed = crypto.encrypt("totp", "t1", b"secret", aad=b"u")
    with pytest.raises(crypto.DecryptionError):
        crypto.decrypt("totp", "t2", sealed, aad=b"u")
    with pytest.raises(crypto.DecryptionError):
        crypto.decrypt("face", "t1", sealed, aad=b"u")


@pytest.mark.parametrize("damage", ["flip", "truncate", "garbage", "other-version", "empty"])
def test_damaged_ciphertext_is_refused_not_crashed(damage):
    sealed = crypto.encrypt("totp", "t1", b"secret", aad=b"u")
    body = sealed.removeprefix("v1.")
    broken = {
        "flip": "v1." + ("A" if body[10] != "A" else "B").join([body[:10], body[11:]]),
        "truncate": "v1." + body[:8],
        "garbage": "v1.!!!not base64!!!",
        "other-version": "v9." + body,
        "empty": "",
    }[damage]
    with pytest.raises(crypto.DecryptionError):
        crypto.decrypt("totp", "t1", broken, aad=b"u")


def test_the_key_file_is_created_owner_only(tmp_path, monkeypatch):
    path = tmp_path / "keys" / "k.key"
    monkeypatch.setenv("TRUSTPUNCH_MASTER_KEY_FILE", str(path))
    crypto.encrypt("totp", "t", b"x")
    assert path.exists()
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert path.stat().st_size == 32


@pytest.mark.skipif(os.name != "posix", reason="file modes are POSIX")
def test_a_key_file_other_users_can_read_is_refused(tmp_path, monkeypatch):
    path = tmp_path / "open.key"
    path.write_bytes(os.urandom(32))
    path.chmod(0o644)
    monkeypatch.setenv("TRUSTPUNCH_MASTER_KEY_FILE", str(path))
    with pytest.raises(crypto.MasterKeyError, match="chmod 600"):
        crypto.encrypt("totp", "t", b"x")


def test_a_key_file_of_the_wrong_size_is_refused(tmp_path, monkeypatch):
    path = tmp_path / "short.key"
    path.write_bytes(b"too short")
    path.chmod(0o600)
    monkeypatch.setenv("TRUSTPUNCH_MASTER_KEY_FILE", str(path))
    with pytest.raises(crypto.MasterKeyError, match="32 bytes"):
        crypto.encrypt("totp", "t", b"x")


def test_mac_is_stable_and_scoped():
    assert crypto.mac("recovery", "t1", "ABCD") == crypto.mac("recovery", "t1", "ABCD")
    assert crypto.mac("recovery", "t1", "ABCD") != crypto.mac("recovery", "t2", "ABCD")
    assert crypto.mac("recovery", "t1", "ABCD") != crypto.mac("recovery", "t1", "ABCE")
    assert len(crypto.mac("recovery", "t1", "x")) == 64


class TestCodeWindow:
    SECRET = "JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP"  # 160 bits, as pyotp.random_base32()
    TS = 1_800_000_000.0  # any moment

    def _code(self, step: int) -> str:
        return pyotp.TOTP(self.SECRET).generate_otp(step)

    def test_this_step_and_one_either_side_match(self):
        step = int(self.TS // 30)
        for offset in (-1, 0, 1):
            assert mfa._match_step(self.SECRET, self._code(step + offset), self.TS) == step + offset

    def test_two_steps_away_does_not_match(self):
        step = int(self.TS // 30)
        assert mfa._match_step(self.SECRET, self._code(step + 2), self.TS) is None
        assert mfa._match_step(self.SECRET, self._code(step - 2), self.TS) is None

    def test_recovery_codes_ignore_case_and_dashes(self):
        assert mfa._normalise_recovery("abcd-efgh-jklm") == "ABCDEFGHJKLM"
        assert mfa._normalise_recovery(" ABCD EFGH JKLM ") == "ABCDEFGHJKLM"

    def test_recovery_codes_are_unambiguous_and_distinct(self):
        codes = mfa._new_recovery_codes()
        assert len(set(codes)) == mfa.RECOVERY_CODE_COUNT == 10
        for code in codes:
            assert len(code) == 14 and set(code.replace("-", "")) <= set(mfa._ALPHABET)
            assert not set(code) & set("01IO")
