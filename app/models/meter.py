"""
Meter collection schema, data access, and lock helpers.

WHY LOCKS?
  Prevents race conditions when:
  - Admin records a reading while a payment is being processed.
  - Two operations try to reset the same meter at the same time.
"""
from bson.objectid import ObjectId
from datetime import datetime, timedelta
from pymongo.errors import DuplicateKeyError
from .base import BaseModel
from ..extensions import db
import logging

logger = logging.getLogger(__name__)

LOCK_TTL_SECONDS = 60


class MeterModel(BaseModel):
    collection_name = 'meters'

    # Read
    def get_for_admin(self, admin_id):
        return self.find_many({'owner_admin_id': ObjectId(str(admin_id))})

    def get_assigned(self, admin_id):
        return self.find_many({'owner_admin_id': ObjectId(str(admin_id)), 'is_assigned': True})

    def get_for_tenant(self, tenant_id):
        return self.find_many({'tenant_id': ObjectId(str(tenant_id))})

    # Write
    def assign_to_tenant(self, property_id, unit_number, tenant_id):
        """Assign all unassigned meters in a unit to a tenant."""
        self.col.update_many(
            {'property_id': ObjectId(str(property_id)),
             'unit_number': unit_number,
             'is_assigned': False},
            {'$set': {'tenant_id': ObjectId(str(tenant_id)), 'is_assigned': True}},
        )

    def unassign_from_tenant(self, tenant_id):
        """Remove tenant association from all their meters."""
        self.col.update_many(
            {'tenant_id': ObjectId(str(tenant_id))},
            {'$set': {'is_assigned': False}, '$unset': {'tenant_id': ''}},
        )

    def set_reading(self, meter_id, reading_value):
        self.col.update_one(
            {'_id': ObjectId(str(meter_id))},
            {'$set': {'last_reading': float(reading_value)}},
        )

    def reset(self, meter_id):
        self.col.update_one(
            {'_id': ObjectId(str(meter_id))},
            {'$set': {'last_reading': 0, 'reset_date': datetime.utcnow()}},
        )

    # Lock helpers
    def acquire_lock(self, meter_id, operation_type='general', _depth=0):
        """
        Try to acquire an exclusive lock on this meter.
        Returns True if acquired, False if the meter is already busy.
        Uses MongoDB insert uniqueness: only one document per meter_id can exist.
        TTL index auto-expires the lock after LOCK_TTL_SECONDS (safety net).
        """
        if _depth > 2:
            logger.warning("acquire_lock max retries reached for meter %s", meter_id)
            return False
        meter_oid = ObjectId(str(meter_id))
        expires_at = datetime.utcnow() + timedelta(seconds=LOCK_TTL_SECONDS)
        try:
            db.meter_locks.insert_one({
                'meter_id':       meter_oid,
                'operation_type': operation_type,
                'acquired_at':    datetime.utcnow(),
                'expires_at':     expires_at,
            })
            return True
        except DuplicateKeyError:
            # Lock exists – check if it's expired
            existing = db.meter_locks.find_one({'meter_id': meter_oid})
            if existing and existing['expires_at'] < datetime.utcnow():
                db.meter_locks.delete_one({'meter_id': meter_oid})
                return self.acquire_lock(meter_id, operation_type, _depth=_depth + 1)
            logger.info("Meter %s is locked for '%s'", meter_id, operation_type)
            return False

    def release_lock(self, meter_id):
        db.meter_locks.delete_one({'meter_id': ObjectId(str(meter_id))})

    def is_locked(self, meter_id):
        lock = db.meter_locks.find_one({'meter_id': ObjectId(str(meter_id))})
        if not lock:
            return False
        if lock['expires_at'] < datetime.utcnow():
            self.release_lock(meter_id)
            return False
        return True


# Module-level singleton
meter_model = MeterModel()
