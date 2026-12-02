"""Fast2SMS delivery (Quick SMS route, which needs no DLT template).

The API key goes in a header and the message in a POST body, so neither the key
nor the OTP ends up in a URL that a proxy or access log might record.
"""

import json
import re
import urllib.error
import urllib.request

from app.core.config import settings

ENDPOINT = "https://www.fast2sms.com/dev/bulkV2"
TIMEOUT_SECONDS = 10
_INDIAN_MOBILE = re.compile(r"^\+91([6-9]\d{9})$")


class Fast2SMSError(RuntimeError):
    """Delivery failed. The message never contains the OTP or the API key."""


class Fast2SMSOTPProvider:
    def __init__(self, api_key: str) -> None:
        if not api_key:
            raise Fast2SMSError("FAST2SMS_API_KEY is not set.")
        self._api_key = api_key

    def send_otp(self, phone: str, code: str) -> None:
        match = _INDIAN_MOBILE.match(phone)
        if match is None:
            raise Fast2SMSError("Fast2SMS can only send to Indian +91 mobile numbers.")

        minutes = max(1, settings.OTP_TTL_SECONDS // 60)
        payload = {
            "route": "q",
            "message": f"Your ResQGrid login code is {code}. Valid for {minutes} min.",
            "numbers": match.group(1),
        }
        request = urllib.request.Request(
            ENDPOINT,
            data=json.dumps(payload).encode(),
            headers={
                "authorization": self._api_key,
                "Content-Type": "application/json",
            },
            method="POST",
        )

        try:
            with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as resp:
                body = json.loads(resp.read().decode() or "{}")
        except urllib.error.HTTPError as exc:
            msg = f"Fast2SMS rejected the request ({exc.code})."
            raise Fast2SMSError(msg) from None
        except (urllib.error.URLError, TimeoutError, ValueError):
            raise Fast2SMSError("Could not reach Fast2SMS.") from None

        if not isinstance(body, dict) or body.get("return") is not True:
            reason = body.get("message") if isinstance(body, dict) else None
            detail = reason[0] if isinstance(reason, list) and reason else reason
            raise Fast2SMSError(f"Fast2SMS did not send the SMS: {detail or 'unknown'}")
