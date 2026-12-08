import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

BASE_DIR = Path(__file__).resolve().parent.parent


def _load_dotenv(env_path: Path) -> None:
    """Load simple KEY=VALUE pairs from .env if present without overwriting existing env."""
    if not env_path.exists():
        return
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        os.environ.setdefault(key, value)


_load_dotenv(BASE_DIR / ".env")


def _normalize_database_url(url: str) -> str:
    """Normalize Render/Heroku postgres:// URLs to SQLAlchemy psycopg v3 URLs."""
    if url.startswith("postgres://"):
        return "postgresql+psycopg://" + url[len("postgres://"):]
    if url.startswith("postgresql://") and "+" not in url.split("://", 1)[0]:
        return "postgresql+psycopg://" + url[len("postgresql://"):]
    return url


@dataclass
class Settings:
    app_name: str = os.getenv("APP_NAME", "Stay Local")
    base_url: str = os.getenv("BASE_URL", "http://127.0.0.1:8000").rstrip("/")
    secret_key: str = os.getenv("SECRET_KEY", "dev-insecure-secret-change-in-production")
    environment: str = os.getenv("ENVIRONMENT", "development")
    database_url: str = field(
        default_factory=lambda: _normalize_database_url(
            os.getenv("DATABASE_URL", f"sqlite:///{BASE_DIR / 'staylocal.db'}")
        )
    )
    city_config_path: str = os.getenv("CITY_CONFIG_PATH", str(BASE_DIR / "config" / "city_config.json"))
    upload_dir: Path = field(
        default_factory=lambda: Path(os.getenv("UPLOAD_DIR", str(BASE_DIR / "app" / "static" / "uploads")))
    )
    seed_demo_data: bool = field(
        default_factory=lambda: os.getenv(
            "SEED_DEMO_DATA",
            "false" if os.getenv("ENVIRONMENT", "development") == "production" else "true",
        ).lower() in ("1", "true", "yes")
    )

    # Payment (Stripe)
    stripe_secret_key: str = os.getenv("STRIPE_SECRET_KEY", "sk_test_placeholder")
    stripe_publishable_key: str = os.getenv("STRIPE_PUBLISHABLE_KEY", "pk_test_placeholder")
    stripe_webhook_secret: str = os.getenv("STRIPE_WEBHOOK_SECRET", "whsec_placeholder")

    # Email (SMTP)
    smtp_host: str = os.getenv("SMTP_HOST", "smtp.example.com")
    smtp_port: int = int(os.getenv("SMTP_PORT", "587"))
    smtp_user: str = os.getenv("SMTP_USER", "")
    smtp_password: str = os.getenv("SMTP_PASSWORD", "")
    email_from: str = os.getenv("EMAIL_FROM", "noreply@staylocal.example.com")

    # Maps
    maps_provider: str = os.getenv("MAPS_PROVIDER", "openstreetmap")
    maps_api_key: str = os.getenv("MAPS_API_KEY", "")

    # Cloudinary (photo bytes stay server-side; never pass these secrets to templates)
    cloudinary_cloud_name: str = os.getenv("CLOUDINARY_CLOUD_NAME", "")
    cloudinary_api_key: str = os.getenv("CLOUDINARY_API_KEY", "")
    cloudinary_api_secret: str = os.getenv("CLOUDINARY_API_SECRET", "")
    cloudinary_folder: str = os.getenv("CLOUDINARY_FOLDER", "stay/listing-photos")

    city_config: Dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.environment.lower() == "production" and (
            not self.secret_key
            or self.secret_key == "dev-insecure-secret-change-in-production"
            or "replace-with" in self.secret_key
        ):
            raise RuntimeError(
                "SECRET_KEY must be set to a strong random value when ENVIRONMENT=production."
            )
        if self.environment.lower() == "production":
            if not self.database_url.startswith(("postgresql://", "postgresql+")):
                raise RuntimeError(
                    "DATABASE_URL must use PostgreSQL when ENVIRONMENT=production."
                )
            # Production must never seed demo accounts or sample marketplace data.
            self.seed_demo_data = False
        self.reload_city_config()

    def reload_city_config(self) -> None:
        cfg_path = Path(self.city_config_path)
        if not cfg_path.is_absolute():
            cfg_path = BASE_DIR / cfg_path
        if cfg_path.exists():
            self.city_config = json.loads(cfg_path.read_text(encoding="utf-8"))
        else:
            self.city_config = {
                "city_name": "Local City",
                "currency": "USD",
                "currency_symbol": "$",
                "language": "en",
                "tax_rules": {
                    "tax_label": "Local Lodging Tax",
                    "transient_occupancy_tax_rate": 0.08,
                    "sales_or_vat_rate": 0.0,
                    "platform_service_fee_rate": 0.10,
                    "host_commission_rate": 0.03,
                    "apply_tax_to_cleaning_fee": True,
                },
                "regulations": {
                    "require_str_permit": False,
                    "permit_label": "STR Permit #",
                    "max_nights_per_year": None,
                    "max_guests_per_bedroom": None,
                    "min_stay_nights": 1,
                    "max_stay_nights": 30,
                    "require_admin_listing_approval": False,
                    "compliance_notice": "Verify local short-term rental rules before operating.",
                },
            }

    @property
    def stripe_is_configured(self) -> bool:
        return bool(
            self.stripe_secret_key
            and not self.stripe_secret_key.endswith("placeholder")
            and self.stripe_secret_key.startswith("sk_")
        )

    @property
    def smtp_is_configured(self) -> bool:
        return bool(
            self.smtp_host
            and self.smtp_host != "smtp.example.com"
            and self.smtp_user
            and self.smtp_password
            and "placeholder" not in self.smtp_password
        )

    @property
    def cloudinary_is_configured(self) -> bool:
        return bool(self.cloudinary_cloud_name and self.cloudinary_api_key and self.cloudinary_api_secret)

    def city_bookings_enabled(self, city: str) -> bool:
        """Only enable booking where this single-city config is verified.

        The current tax and compliance rules in city_config.json belong to
        settings.city_name. A new listing city must not inherit them silently.
        """
        return bool(city and city.strip().casefold() == self.city_name.casefold())

    @property
    def currency(self) -> str:
        return self.city_config.get("currency", "USD")

    @property
    def currency_symbol(self) -> str:
        return self.city_config.get("currency_symbol", "$")

    @property
    def city_name(self) -> str:
        return self.city_config.get("city_name", "Local City")

    @property
    def tax_rules(self) -> Dict[str, Any]:
        return self.city_config.get("tax_rules", {})

    @property
    def regulations(self) -> Dict[str, Any]:
        return self.city_config.get("regulations", {})


settings = Settings()

TRANSLATIONS: Dict[str, Dict[str, str]] = {
    "en": {
        "tagline": "Book local rooms, homes, and boutique hotels",
        "search_placeholder": "Neighborhood or property...",
        "check_in": "Check-in",
        "check_out": "Check-out",
        "guests": "Guests",
        "search": "Search",
        "per_night": "night",
        "reserve": "Reserve",
        "instant_book": "Instant Book",
    },
    "es": {
        "tagline": "Reserva habitaciones, casas y hoteles boutique locales",
        "search_placeholder": "Barrio o alojamiento...",
        "check_in": "Llegada",
        "check_out": "Salida",
        "guests": "Huéspedes",
        "search": "Buscar",
        "per_night": "noche",
        "reserve": "Reservar",
        "instant_book": "Reserva inmediata",
    },
}


def get_translations(lang: Optional[str] = None) -> Dict[str, str]:
    code = lang or settings.city_config.get("language", "en")
    return TRANSLATIONS.get(code, TRANSLATIONS["en"])
