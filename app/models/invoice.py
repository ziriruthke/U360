"""
Invoice collection schema and data access.
"""
from bson.objectid import ObjectId
from datetime import datetime
from .base import BaseModel


class InvoiceModel(BaseModel):
    collection_name = 'invoices'

    # Read
    def get_for_admin(self, admin_id):
        return self.find_many(
            {'owner_admin_id': ObjectId(str(admin_id))},
            sort=[('invoice_date', -1)],
        )

    def get_for_tenant(self, tenant_id):
        return self.find_many(
            {'tenant_id': ObjectId(str(tenant_id))},
            sort=[('invoice_date', -1)],
        )

    def get_pending(self, admin_id):
        return self.find_many({
            'owner_admin_id': ObjectId(str(admin_id)),
            'status': {'$in': ['pending', 'partial']},
        })

    # Write
    def apply_payment(self, invoice_id, amount):
        """
        Reduce the invoice balance and update the status.
        Returns the updated invoice dict, or None if not found.
        """
        inv = self.find_by_id(invoice_id)
        if not inv:
            return None
        new_balance = max(0.0, float(inv.get('balance', 0)) - float(amount))
        new_status  = 'paid' if new_balance <= 0 else 'partial'
        self.col.update_one(
            {'_id': ObjectId(str(invoice_id))},
            {'$set': {
                'balance':           new_balance,
                'status':            new_status,
                'last_payment_date': datetime.utcnow(),
            }},
        )
        inv['balance'] = new_balance
        inv['status']  = new_status
        return inv


# Module-level singleton
invoice_model = InvoiceModel()
