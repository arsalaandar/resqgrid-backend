from typing import Literal

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    DATABASE_URL: str

    APP_ENV: Literal["development", "testing", "staging", "production"] = "development"

    OTP_PROVIDER: str = "console"
    OTP_HMAC_SECRET: str = Field(min_length=32)
    OTP_TTL_SECONDS: int = 300
    OTP_MAX_ATTEMPTS: int = 5
    FAST2SMS_API_KEY: SecretStr | None = None
    # Per-phone send limits, enforced in the OTP service (not just per IP).
    OTP_RESEND_COOLDOWN_SECONDS: int = 60
    OTP_MAX_REQUESTS_PER_HOUR: int = 5
    OTP_MAX_REQUESTS_PER_DAY: int = 10

    JWT_SECRET_KEY: str = Field(min_length=32)
    JWT_ACCESS_TOKEN_EXPIRE_MINUTES: int = 15
    JWT_ISSUER: str = "resqgrid-api"
    JWT_AUDIENCE: str = "resqgrid-mobile"

    JWT_REFRESH_TOKEN_EXPIRE_DAYS: int = 7
    JWT_SESSION_ABSOLUTE_EXPIRE_DAYS: int = 30

    # "memory://" is per-process and only suitable for development and tests.
    # Use a shared store such as redis://host:6379/0 for multiple workers.
    RATE_LIMIT_STORAGE_URI: str = "memory://"

    DB_POOL_SIZE: int = 10
    DB_MAX_OVERFLOW: int = 20

    # Requests handled at the same time; extra requests wait in a queue and get
    # a 503 after REQUEST_QUEUE_TIMEOUT_SECONDS. Keep this at or below
    # DB_POOL_SIZE + DB_MAX_OVERFLOW so requests never wait for each other's
    # database connections. 0 turns the limit off.
    MAX_CONCURRENT_REQUESTS: int = Field(default=25, ge=0)
    REQUEST_QUEUE_TIMEOUT_SECONDS: float = Field(default=5.0, gt=0)
    # Prometheus metrics endpoint.
    METRICS_ENABLED: bool = True
    # Bearer token Prometheus must send to read /metrics. Required in staging
    # and production while metrics are enabled.
    METRICS_TOKEN: str | None = Field(default=None, min_length=32)

    LOG_LEVEL: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    # "json" for servers and log tools, "text" for reading logs in a terminal.
    LOG_FORMAT: Literal["json", "text"] = "json"

    INCIDENT_PHOTO_STORAGE_DIR: str = "storage/incident_photos"
    INCIDENT_PHOTO_MAX_SIZE_BYTES: int = 10 * 1024 * 1024
    # Total accepted bytes per upload request, across all files.
    INCIDENT_PHOTO_MAX_TOTAL_BYTES: int = 60 * 1024 * 1024
    # Decoded pixel cap. A small, highly compressed file can expand to a huge
    # bitmap, so size limits alone do not bound memory use.
    INCIDENT_PHOTO_MAX_PIXELS: int = 40_000_000
    INCIDENT_PHOTO_MIN_COUNT: int = 3
    INCIDENT_PHOTO_MAX_COUNT: int = 10
    INCIDENT_PHOTO_MAX_DISTANCE_METERS: float = 100.0
    # Photos must come from the in-app camera, with capture details sent by it.
    # Turn this on only to accept gallery photos that carry EXIF GPS.
    INCIDENT_PHOTO_ALLOW_EXIF_UPLOAD: bool = False
    # Worst GPS accuracy accepted for a capture.
    INCIDENT_PHOTO_MAX_GPS_ACCURACY_METERS: float = 50.0
    # How old a capture may be when it is uploaded.
    INCIDENT_PHOTO_MAX_CAPTURE_AGE_MINUTES: int = 60
    # How far ahead of the server clock a capture time may be.
    INCIDENT_PHOTO_CAPTURE_CLOCK_SKEW_MINUTES: int = 5
    VOICE_NOTE_STORAGE_DIR: str = "storage/voice_notes"
    VOICE_NOTE_MAX_SIZE_BYTES: int = 5 * 1024 * 1024

    model_config = SettingsConfigDict(
        env_file=".env",
        extra="ignore",
    )

    @model_validator(mode="after")
    def validate_security_settings(self):
        if self.JWT_SECRET_KEY == self.OTP_HMAC_SECRET:
            raise ValueError("JWT_SECRET_KEY and OTP_HMAC_SECRET must be different.")

        if self.JWT_SESSION_ABSOLUTE_EXPIRE_DAYS < self.JWT_REFRESH_TOKEN_EXPIRE_DAYS:
            raise ValueError(
                "JWT_SESSION_ABSOLUTE_EXPIRE_DAYS must be greater than or "
                "equal to JWT_REFRESH_TOKEN_EXPIRE_DAYS."
            )

        pool_capacity = self.DB_POOL_SIZE + self.DB_MAX_OVERFLOW

        if self.MAX_CONCURRENT_REQUESTS > pool_capacity:
            raise ValueError(
                "MAX_CONCURRENT_REQUESTS must not exceed DB_POOL_SIZE + "
                "DB_MAX_OVERFLOW, or requests can wait for each other's "
                "database connections."
            )
        if self.OTP_PROVIDER == "fast2sms" and not self.FAST2SMS_API_KEY:
            raise ValueError("FAST2SMS_API_KEY is required for the fast2sms provider.")

        if self.APP_ENV in ("staging", "production"):
            if self.OTP_PROVIDER == "console":
                raise ValueError(
                    "The console OTP provider is not allowed in this environment."
                )

            if self.RATE_LIMIT_STORAGE_URI.startswith("memory://"):
                raise ValueError(
                    "Shared rate-limit storage (for example redis://) is "
                    "required in this environment."
                )

        if self.APP_ENV in ("staging", "production") and self.METRICS_ENABLED:
            if not self.METRICS_TOKEN:
                raise ValueError(
                    "METRICS_TOKEN is required when metrics are enabled in this "
                    "environment."
                )

            if self.METRICS_TOKEN in (self.JWT_SECRET_KEY, self.OTP_HMAC_SECRET):
                raise ValueError(
                    "METRICS_TOKEN must be different from the JWT and OTP secrets."
                )

        return self


settings = Settings()
