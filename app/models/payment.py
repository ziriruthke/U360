"""
Payment collection schema and data access.
"""
from bson.objectid import ObjectId
from datetime import datetime, timedelta
from .base import BaseModel


class PaymentModel(BaseModel):
    collection_name = 'payments'

    # Read
    def get_for_admin(self, admin_id):
        return self.find_many(
            {'owner_admin_id': ObjectId(str(admin_id))},
            sort=[('created_at', -1)],
        )

    def get_for_tenant(self, tenant_id):
        return self.find_many(
            {'tenant_id': ObjectId(str(tenant_id))},
            sort=[('created_at', -1)],
        )

    def find_verified_for_invoice(self, invoice_id):
        """Return any verified/paid M-Pesa payment for this invoice (prevents double-pay)."""
        return self.col.find_one({
            'invoice_id': ObjectId(str(invoice_id)),
            'payment_method': 'mpesa',
            'status': {'$in': ['verified', 'paid']},
        })

    def find_pending_mpesa(self, tenant_id, invoice_id, phone, minutes=15):
        """Return a recent pending M-Pesa payment for the same phone+invoice combo."""
        return self.col.find_one({
            'tenant_id':    ObjectId(str(tenant_id)),
            'invoice_id':   ObjectId(str(invoice_id)),
            'phone_number': phone,
            'status':       'pending',
            'created_at':   {'$gte': datetime.utcnow() - timedelta(minutes=minutes)},
        })

    # Write
    def mark_verified(self, payment_id):
        self.col.update_one(
            {'_id': ObjectId(str(payment_id))},
            {'$set': {'status': 'verified', 'verified_at': datetime.utcnow()}},
        )

    def mark_failed(self, payment_id, reason=''):
        self.col.update_one(
            {'_id': ObjectId(str(payment_id))},
            {'$set': {'status': 'failed', 'failed_at': datetime.utcnow(),
                      'failure_reason': reason}},
        )


# Module-level singleton
payment_model = PaymentModel()
