"""
Application factory.
Call create_app() to get a fully configured Flask instance.
"""
import os
import sys
import logging
from flask import Flask

import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from config import get_config

from .extensions import mail, init_db

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s %(name)s %(levelname)s %(message)s',
    handlers=[
        logging.FileHandler('utility360.log', encoding='utf-8'),
        logging.StreamHandler(
            stream=open(sys.stdout.fileno(), mode='w', encoding='utf-8', buffering=1)
            if sys.platform == 'win32' else sys.stdout
        ),
    ],
)
logger = logging.getLogger(__name__)


def create_app(config_class=None):
    """Create and return a configured Flask application."""
    app = Flask(__name__)

    # 1. Load config
    cfg = config_class or get_config()
    app.config.from_object(cfg)

    # 2. Fix MAIL_DEFAULT_SENDER: Flask-Mail requires this to be set.
    #    Fall back to MAIL_USERNAME if the .env doesn't define it separately.
    if not app.config.get('MAIL_DEFAULT_SENDER') and app.config.get('MAIL_USERNAME'):
        app.config['MAIL_DEFAULT_SENDER'] = app.config['MAIL_USERNAME']

    # 3. Initialise Flask-Mail
    mail.init_app(app)

    # 4. CSRF protection
    try:
        from flask_wtf.csrf import CSRFProtect
        if app.config.get('WTF_CSRF_ENABLED', True):
            CSRFProtect(app)
            logger.info("CSRF protection enabled")
        else:
            logger.info("CSRF protection disabled (WTF_CSRF_ENABLED=False)")
    except ImportError:
        logger.warning(
            "Flask-WTF not installed - CSRF protection is DISABLED. "
            "Run: pip install flask-wtf"
        )

    with app.app_context():
        # 5. Connect database and bootstrap collections/indexes
        init_db(app)
        from .models.base import initialize_database, validate_database_integrity
        initialize_database()
        validate_database_integrity()

        # 6. Ensure storage folders exist
        os.makedirs(app.config['UPLOAD_FOLDER'], exist_ok=True)
        os.makedirs(app.config['EXPORT_FOLDER'], exist_ok=True)

        # 7. Register blueprints
        from .routes.auth_routes   import auth_bp
        from .routes.admin_routes  import admin_bp
        from .routes.tenant_routes import tenant_bp
        from .routes.api_routes    import api_bp

        app.register_blueprint(auth_bp)
        app.register_blueprint(admin_bp,  url_prefix='/admin')
        app.register_blueprint(tenant_bp, url_prefix='/tenant')
        app.register_blueprint(api_bp,    url_prefix='/api')

    _warn_missing_env(app.config)
    return app


def _warn_missing_env(config):
    """Log warnings if critical environment variables are missing."""
    for var in ('MAIL_USERNAME', 'MAIL_PASSWORD', 'MAIL_SERVER'):
        if not config.get(var):
            logger.warning("Missing %s - email features will not work", var)
    for var in ('MPESA_CONSUMER_KEY', 'MPESA_SHORTCODE', 'MPESA_CALLBACK_URL'):
        if not config.get(var):
            logger.warning("Missing %s - M-Pesa features disabled", var)
