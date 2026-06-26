"""
Flask extensions (DB connection, mail).

Import `db` and `mail` from here wherever you need them.
This file exists so extensions are created once and shared across the app
without circular import problems.
"""
from flask_mail import Mail
from pymongo import MongoClient
import logging

logger = logging.getLogger(__name__)

mail = Mail()

# Set by init_db() at startup. Import `db` anywhere you need MongoDB.
_client = None
db = None


def init_db(app):
    """Connect to MongoDB and expose the database as the module-level `db`."""
    global _client, db
    _client = MongoClient(
        app.config['MONGO_URI'],
        serverSelectionTimeoutMS=5000,
        maxPoolSize=100,
        minPoolSize=10,
        maxIdleTimeMS=300000,
    )
    db = _client[app.config['MONGO_DB_NAME']]
    logger.info("MongoDB connected to '%s'", app.config['MONGO_DB_NAME'])
    return db


def get_client():
    """Return the raw MongoClient (needed for multi-document transactions)."""
    return _client
