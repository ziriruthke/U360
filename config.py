"""
Environment-based configuration.
All settings live here. No logic, no routes, no DB calls – just values.
Load from a .env file via python-dotenv.
"""
import os
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()

BASE_DIR = Path(__file__).parent


class Config:
    """Base configuration shared by all environments."""

    # Security
    SECRET_KEY = os.environ.get('SECRET_KEY', 'marie')

    # Session cookie hardening
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = 'Lax'
    PERMANENT_SESSION_LIFETIME = 3600  # 1 hour

    # Database
    MONGO_URI    = os.environ.get('MONGO_URI', 'mongodb://localhost:27017/')
    MONGO_DB_NAME = 'U360'

    # Email (Flask-Mail)
    MAIL_SERVER         = os.environ.get('MAIL_SERVER', 'smtp.gmail.com')
    MAIL_PORT           = int(os.environ.get('MAIL_PORT', 587))
    MAIL_USE_TLS        = os.environ.get('MAIL_USE_TLS', 'True') == 'True'
    MAIL_USERNAME       = os.environ.get('MAIL_USERNAME')
    MAIL_PASSWORD       = os.environ.get('MAIL_PASSWORD')
    MAIL_DEFAULT_SENDER = os.environ.get('MAIL_DEFAULT_SENDER', 'utility360')

    # M-Pesa
    MPESA_ENVIRONMENT    = os.environ.get('MPESA_ENVIRONMENT', 'sandbox')
    MPESA_CONSUMER_KEY   = os.environ.get('MPESA_CONSUMER_KEY')
    MPESA_CONSUMER_SECRET = os.environ.get('MPESA_CONSUMER_SECRET')
    MPESA_SHORTCODE      = os.environ.get('MPESA_SHORTCODE')
    MPESA_PASSKEY        = os.environ.get('MPESA_PASSKEY')
    MPESA_CALLBACK_URL   = os.environ.get('MPESA_CALLBACK_URL')
    MPESA_SIMULATE       = os.environ.get('MPESA_SIMULATE', 'False') == 'True'

    # File storage
    UPLOAD_FOLDER = os.environ.get(
        'UPLOAD_FOLDER',
        str(BASE_DIR / 'app' / 'static' / 'uploads' / 'receipts'),
    )
    EXPORT_FOLDER = os.environ.get(
        'EXPORT_FOLDER',
        str(BASE_DIR / 'storage' / 'invoices'),
    )
    MAX_CONTENT_LENGTH = int(os.environ.get('MAX_CONTENT_LENGTH', 5 * 1024 * 1024))
    ALLOWED_EXTENSIONS = {'png', 'jpg', 'jpeg', 'gif', 'pdf'}


class DevelopmentConfig(Config):
    DEBUG = True


class ProductionConfig(Config):
    DEBUG = False
    SESSION_COOKIE_SECURE = True  # Only send cookie over HTTPS

    def __init__(self):
        if os.environ.get('SECRET_KEY', 'change-me-in-production') == 'change-me-in-production':
            raise RuntimeError(
                "SECRET_KEY environment variable must be set in production. "
                "Do not use the default placeholder key."
            )

class TestingConfig(Config):
    TESTING = True
    MONGO_DB_NAME = 'U360_test'
    WTF_CSRF_ENABLED = False

# Maps FLASK_ENV value → config class
config_map = {
    'development': DevelopmentConfig,
    'production':  ProductionConfig,
    'testing':     TestingConfig,
}

def get_config():
    """Return the right config class based on FLASK_ENV (default: development)."""
    env = os.environ.get('FLASK_ENV', 'development')
    return config_map.get(env, DevelopmentConfig)
