from app.core.config import settings
from app.providers.otp.base import OTPProvider
from app.providers.otp.console import ConsoleOTPProvider
from app.providers.otp.fast2sms import Fast2SMSOTPProvider


def get_otp_provider() -> OTPProvider:
    if settings.OTP_PROVIDER == "console":
        if settings.APP_ENV != "development":
            raise RuntimeError("Console OTP provider is only allowed in development.")

        return ConsoleOTPProvider()

    if settings.OTP_PROVIDER == "fast2sms":
        key = settings.FAST2SMS_API_KEY
        return Fast2SMSOTPProvider(key.get_secret_value() if key else "")

    raise RuntimeError(f"Unsupported OTP provider: {settings.OTP_PROVIDER}")
