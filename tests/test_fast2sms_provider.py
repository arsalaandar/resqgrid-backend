"""Fast2SMS provider: request shape, validation and failure handling."""

import io
import json
import urllib.error

import pytest

from app.core.config import settings
from app.providers.otp import factory, fast2sms
from app.providers.otp.fast2sms import Fast2SMSError, Fast2SMSOTPProvider


class _Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _capture(monkeypatch, body=None, exc=None):
    seen = {}

    def fake(request, timeout):
        seen["request"], seen["timeout"] = request, timeout
        if exc:
            raise exc
        return _Resp(json.dumps(body).encode())

    monkeypatch.setattr(fast2sms.urllib.request, "urlopen", fake)
    return seen


def test_sends_post_with_key_in_header_and_ten_digit_number(monkeypatch):
    seen = _capture(monkeypatch, {"return": True, "message": ["SMS sent."]})
    Fast2SMSOTPProvider("secret-key").send_otp("+919876543210", "123456")

    req = seen["request"]
    assert req.get_method() == "POST"
    assert req.full_url == fast2sms.ENDPOINT
    assert req.get_header("Authorization") == "secret-key"
    assert "secret-key" not in req.full_url and "123456" not in req.full_url
    payload = json.loads(req.data)
    assert payload["numbers"] == "9876543210"
    assert payload["route"] == "q"
    assert "123456" in payload["message"]
    assert seen["timeout"] == fast2sms.TIMEOUT_SECONDS


@pytest.mark.parametrize("phone", ["+14155550100", "+915555555555", "9876543210", ""])
def test_rejects_non_indian_or_malformed_numbers(monkeypatch, phone):
    seen = _capture(monkeypatch, {"return": True})
    with pytest.raises(Fast2SMSError, match="Indian"):
        Fast2SMSOTPProvider("k").send_otp(phone, "123456")
    assert "request" not in seen  # nothing was sent


def test_api_refusal_raises_without_leaking_code_or_key(monkeypatch):
    _capture(monkeypatch, {"return": False, "message": ["Invalid Authentication"]})
    with pytest.raises(Fast2SMSError) as err:
        Fast2SMSOTPProvider("secret-key").send_otp("+919876543210", "123456")
    assert "Invalid Authentication" in str(err.value)
    assert "123456" not in str(err.value) and "secret-key" not in str(err.value)


def test_http_error_and_network_error_are_wrapped(monkeypatch):
    http = urllib.error.HTTPError("u", 401, "no", {}, None)
    _capture(monkeypatch, exc=http)
    with pytest.raises(Fast2SMSError, match="401"):
        Fast2SMSOTPProvider("k").send_otp("+919876543210", "123456")

    _capture(monkeypatch, exc=urllib.error.URLError("down"))
    with pytest.raises(Fast2SMSError, match="Could not reach"):
        Fast2SMSOTPProvider("k").send_otp("+919876543210", "123456")


def test_empty_key_rejected():
    with pytest.raises(Fast2SMSError):
        Fast2SMSOTPProvider("")


def test_factory_builds_fast2sms_provider(monkeypatch):
    from pydantic import SecretStr

    monkeypatch.setattr(settings, "OTP_PROVIDER", "fast2sms")
    monkeypatch.setattr(settings, "FAST2SMS_API_KEY", SecretStr("abc"))
    assert isinstance(factory.get_otp_provider(), Fast2SMSOTPProvider)


def test_settings_require_key_for_fast2sms(monkeypatch):
    from pydantic import ValidationError

    monkeypatch.setenv("OTP_PROVIDER", "fast2sms")
    monkeypatch.delenv("FAST2SMS_API_KEY", raising=False)
    with pytest.raises(ValidationError, match="FAST2SMS_API_KEY"):
        settings.__class__(_env_file=None)
