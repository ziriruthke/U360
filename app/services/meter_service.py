"""
Meter reading and reset business logic.
KEY FLOW – recording a reading:
  1. Acquire meter lock (blocks concurrent operations).
  2. Validate the reading is not less than the previous one.
  3. Check if the tenant has a pending payment (warn, but still allow).
  4. Insert the reading record and update meter.last_reading.
  5. Release the lock.
KEY FLOW – auto-resetting after payment:
  Called only by payment_service (never directly by a route).
  Locks each meter, logs the reset, sets last_reading = 0, releases lock.

"""
from dataclasses import dataclass, field
from datetime import datetime
from bson.objectid import ObjectId
from ..models.meter import meter_model
from ..extensions import db
import logging

logger = logging.getLogger(__name__)


@dataclass
class ServiceResult:
    """Returned by every service method so callers can check success/error."""
    success: bool
    error:   str  = ''
    data:    dict = field(default_factory=dict)


class MeterService:

    def record_reading(self, meter_id, current_reading, admin_id) -> ServiceResult:
        """Record a new meter reading with conflict prevention via locking."""

        # Step 1 – Lock
        if not meter_model.acquire_lock(meter_id, 'reading'):
            return ServiceResult(False, 'Meter is busy (locked). Try again in a moment.')

        try:
            meter = meter_model.find_by_id(meter_id)
            if not meter:
                return ServiceResult(False, 'Meter not found.')

            # Step 2 – Validate value
            prev    = float(meter.get('last_reading', 0))
            current = float(current_reading)
            if current < prev:
                return ServiceResult(
                    False,
                    f'Current reading ({current}) cannot be less than previous ({prev}).',
                )

            # Step 3 – Warn if tenant has a pending payment
            has_pending = False
            if meter.get('tenant_id'):
                has_pending = bool(db.payments.find_one(
                    {'tenant_id': meter['tenant_id'], 'status': 'pending'}))

            # Step 4 – Store reading and update meter
            db.readings.insert_one({
                'owner_admin_id':  ObjectId(str(admin_id)),
                'meter_id':        ObjectId(str(meter_id)),
                'meter_number':    meter['meter_number'],
                'meter_type':      meter['meter_type'],
                'tenant_id':       meter.get('tenant_id'),
                'property_id':     meter['property_id'],
                'previous_reading': prev,
                'current_reading':  current,
                'consumption':      current - prev,
                'reading_date':     datetime.utcnow(),
                'created_at':       datetime.utcnow(),
            })
            meter_model.set_reading(meter_id, current)

            warning = 'Note: tenant has a pending payment. Reading recorded.' if has_pending else ''
            return ServiceResult(True, warning, {'consumption': current - prev})

        finally:
            # Step 5 – Always release, even if an exception occurred
            meter_model.release_lock(meter_id)

    def reset_meter(self, meter_id, admin_id, reason='Manual reset by admin') -> ServiceResult:
        """Manually reset a meter to 0 (admin action)."""
        if not meter_model.acquire_lock(meter_id, 'reset'):
            return ServiceResult(False, 'Meter is busy. Try again shortly.')

        try:
            meter = meter_model.find_by_id(meter_id)
            if not meter:
                return ServiceResult(False, 'Meter not found.')

            old_reading = meter.get('last_reading', 0)
            if old_reading > 0:
                db.meter_resets.insert_one({
                    'owner_admin_id': ObjectId(str(admin_id)),
                    'meter_id':       ObjectId(str(meter_id)),
                    'meter_number':   meter['meter_number'],
                    'old_reading':    old_reading,
                    'reset_date':     datetime.utcnow(),
                    'reset_by':       'admin',
                    'tenant_id':      meter.get('tenant_id'),
                    'reason':         reason,
                })
            meter_model.reset(meter_id)
            return ServiceResult(True)

        finally:
            meter_model.release_lock(meter_id)

    def auto_reset_after_payment(self, tenant_id, admin_id, invoice_number, payment_id) -> int:
        """
        Reset all meters for a tenant after their utility invoice is fully paid.
        Called by payment_service only – not by routes directly.
        Returns the number of meters that were reset.
        """
        meters = meter_model.find_many({
            'tenant_id':      ObjectId(str(tenant_id)),
            'owner_admin_id': ObjectId(str(admin_id)),
            'last_reading':   {'$gt': 0},
        })
        reset_count = 0
        for m in meters:
            if not meter_model.acquire_lock(m['_id'], 'auto_reset'):
                logger.warning("Could not lock meter %s for auto-reset", m['_id'])
                continue
            try:
                db.meter_resets.insert_one({
                    'owner_admin_id': ObjectId(str(admin_id)),
                    'meter_id':       m['_id'],
                    'meter_number':   m['meter_number'],
                    'old_reading':    m['last_reading'],
                    'reset_date':     datetime.utcnow(),
                    'reset_by':       'System',
                    'tenant_id':      ObjectId(str(tenant_id)),
                    'reason':         f'Auto-reset after {invoice_number} payment',
                    'payment_id':     ObjectId(str(payment_id)),
                })
                meter_model.reset(m['_id'])
                reset_count += 1
            finally:
                meter_model.release_lock(m['_id'])

        return reset_count


# Module-level singleton
meter_service = MeterService()
