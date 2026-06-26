"""
Shared base class for all models + DB setup.

WHY A BASE CLASS?
  Avoids repeating find/insert/update boilerplate in every model.
  All models inherit from BaseModel and only need to set `collection_name`.

create MongoDB collections and indexes on first run.
"""
from bson.objectid import ObjectId
from pymongo import ASCENDING, DESCENDING
from datetime import datetime
import logging

from ..extensions import db

logger = logging.getLogger(__name__)


class BaseModel:
    """
    Thin wrapper around a single MongoDB collection.
    Subclasses set `collection_name` and gain free CRUD methods.
    All data is returned as plain Python dicts – no ORM magic.
    """
    collection_name: str = ''

    @property
    def col(self):
        return db[self.collection_name]

    # Read
    def find_by_id(self, doc_id):
        return self.col.find_one({'_id': ObjectId(str(doc_id))})

    def find_one(self, query):
        return self.col.find_one(query)

    def find_many(self, query=None, sort=None, limit=0):
        cursor = self.col.find(query or {})
        if sort:
            cursor = cursor.sort(sort)
        if limit:
            cursor = cursor.limit(limit)
        return list(cursor)

    def count(self, query=None):
        return self.col.count_documents(query or {})

    # Write
    def insert_one(self, data):
        data.setdefault('created_at', datetime.utcnow())
        return self.col.insert_one(data)

    def update_one(self, query, update, upsert=False):
        update = dict(update)
        set_clause = dict(update.get('$set', {}))
        set_clause['updated_at'] = datetime.utcnow()
        update['$set'] = set_clause
        return self.col.update_one(query, update, upsert=upsert)

    def update_many(self, query, update):
        return self.col.update_many(query, update)

    def delete_one(self, query):
        return self.col.delete_one(query)


#  Database Bootstrap
def initialize_database():
    """Create all collections and indexes on first run. Safe to call repeatedly."""
    schema = {
        'users':            [([('email', ASCENDING)], {'unique': True, 'sparse': True}),
                             ([('owner_admin_id', ASCENDING)], {}),
                             ([('role', ASCENDING)], {})],
        'properties':       [([('owner_admin_id', ASCENDING)], {})],
        'meters':           [([('owner_admin_id', ASCENDING)], {}),
                             ([('tenant_id', ASCENDING)], {}),
                             ([('meter_number', ASCENDING)], {'unique': True})],
        'meter_locks':      [([('meter_id', ASCENDING)], {'unique': True}),
                             ([('expires_at', ASCENDING)], {'expireAfterSeconds': 0})],
        'readings':         [([('meter_id', ASCENDING)], {}),
                             ([('reading_date', DESCENDING)], {})],
        'invoices':         [([('owner_admin_id', ASCENDING)], {}),
                             ([('tenant_id', ASCENDING)], {}),
                             ([('invoice_number', ASCENDING)], {'unique': True}),
                             ([('status', ASCENDING)], {}),
                             # Compound indexes for common dashboard queries
                             ([('owner_admin_id', ASCENDING), ('status', ASCENDING)], {}),
                             ([('owner_admin_id', ASCENDING), ('invoice_date', DESCENDING)], {}),
                             ([('tenant_id', ASCENDING), ('status', ASCENDING)], {})],
        'payments':         [([('invoice_id', ASCENDING)], {}),
                             ([('tenant_id', ASCENDING)], {}),
                             ([('mpesa_checkout_request_id', ASCENDING)], {}),
                             # Compound index for pending payment lookups
                             ([('owner_admin_id', ASCENDING), ('status', ASCENDING)], {})],
        'rates':            [([('owner_admin_id', ASCENDING),
                               ('utility_type', ASCENDING)], {'unique': True})],
        'payment_methods':  [([('owner_admin_id', ASCENDING)], {}),
                             ([('is_enabled', ASCENDING)], {})],
        'password_resets':  [([('token', ASCENDING)], {'unique': True}),
                             ([('expires_at', ASCENDING)], {})],
        'notifications':    [([('user_id', ASCENDING), ('is_read', ASCENDING)], {}),
                             ([('created_at', DESCENDING)], {})],
        'notices':          [([('owner_admin_id', ASCENDING)], {}),
                             ([('created_at', DESCENDING)], {})],
        'meter_resets':     [([('meter_id', ASCENDING)], {})],
        'mpesa_callbacks':  [([('created_at', DESCENDING)], {})],
        'invoice_counters': [([('admin_id', ASCENDING), ('month', ASCENDING)],
                              {'unique': True})],
    }

    existing = set(db.list_collection_names())
    for name, indexes in schema.items():
        if name not in existing:
            db.create_collection(name)
        for spec, opts in indexes:
            try:
                db[name].create_index(spec, **opts)
            except Exception as e:
                if 'already exists' not in str(e).lower():
                    logger.warning("Index warning on %s: %s", name, e)

    logger.info("Database initialised")


def validate_database_integrity():
    """Patch schema gaps from older data (safe to run on every startup)."""
    db.users.update_many(
        {'role': 'tenant', 'credit_balance': {'$exists': False}},
        {'$set': {'credit_balance': 0.0}},
    )
    db.users.update_many({'is_active': {'$exists': False}}, {'$set': {'is_active': True}})
    db.meters.update_many({'last_reading': {'$exists': False}}, {'$set': {'last_reading': 0}})
    db.payments.update_many({'status': {'$exists': False}}, {'$set': {'status': 'pending'}})

    for inv in db.invoices.find({'balance': {'$exists': False}}):
        db.invoices.update_one(
            {'_id': inv['_id']},
            {'$set': {'balance': inv.get('total_amount', 0)}},
        )
    db.invoices.update_many(
        {'credit_applied': {'$exists': False}},
        {'$set': {'credit_applied': 0.0}},
    )
    logger.info("Database integrity validated")
