"""
User collection schema and data access.

ONLY defines:
  - What a user document looks like
  - How to read/write user documents
"""
from bson.objectid import ObjectId
from datetime import datetime
from werkzeug.security import generate_password_hash
from .base import BaseModel
from ..extensions import db


class UserModel(BaseModel):
    collection_name = 'users'

    # Read
    def find_by_email(self, email):
        return self.col.find_one({'email': email.lower().strip()})

    def get_tenants(self, admin_id, active_only=True):
        query = {'owner_admin_id': ObjectId(str(admin_id)), 'role': 'tenant'}
        if active_only:
            query['is_active'] = True
        return self.find_many(query)

    # Write
    def create_admin(self, email, password, full_name, phone):
        return self.insert_one({
            'email':       email.lower().strip(),
            'password':    generate_password_hash(password),
            'role':        'admin',
            'full_name':   full_name.strip(),
            'phone':       phone.strip(),
            'is_active':   True,
        })

    def create_tenant(self, email, password, full_name, phone,
                      property_id, unit_number, rent_amount, owner_admin_id):
        return self.insert_one({
            'email':          email.lower().strip(),
            'password':       generate_password_hash(password),
            'role':           'tenant',
            'full_name':      full_name.strip(),
            'phone':          phone.strip(),
            'property_id':    ObjectId(str(property_id)),
            'unit_number':    unit_number,
            'rent_amount':    float(rent_amount),
            'owner_admin_id': ObjectId(str(owner_admin_id)),
            'is_active':      True,
            'credit_balance': 0.0,
        })

    def soft_delete(self, user_id):
        self.col.update_one(
            {'_id': ObjectId(str(user_id))},
            {'$set': {'is_active': False, 'deleted_at': datetime.utcnow()}},
        )

    def add_credit(self, user_id, amount):
        """Atomically add to credit balance (use negative amount to deduct)."""
        self.col.update_one(
            {'_id': ObjectId(str(user_id))},
            {'$inc': {'credit_balance': float(amount)}},
        )

    def ensure_payment_methods(self, admin_id):
        """Create default payment methods for a new admin if none exist yet."""
        aid = ObjectId(str(admin_id))
        if db.payment_methods.count_documents({'owner_admin_id': aid}) > 0:
            return
        now = datetime.utcnow()
        defaults = [
            {
                'method_type': 'mpesa', 'method_name': 'M-Pesa',
                'is_enabled': True, 'is_default': True, 'requires_receipt': False,
                'prompt_message': 'Enter your M-Pesa phone number.',
                'instructions': 'You will receive an STK push. Enter your PIN.',
            },
            {
                'method_type': 'bank_transfer', 'method_name': 'Bank Transfer',
                'is_enabled': True, 'is_default': False, 'requires_receipt': True,
                'prompt_message': 'Upload your bank transfer receipt.',
                'instructions': 'Transfer and upload receipt.',
            },
            {
                'method_type': 'cash', 'method_name': 'Cash',
                'is_enabled': True, 'is_default': False, 'requires_receipt': True,
                'prompt_message': 'Pay at office and upload receipt.',
                'instructions': 'Visit office during business hours.',
            },
            {
                'method_type': 'cheque', 'method_name': 'Cheque',
                'is_enabled': False, 'is_default': False, 'requires_receipt': True,
                'prompt_message': 'Provide cheque details.',
                'instructions': 'Make payable to us and upload cheque image.',
            },
        ]
        for m in defaults:
            m.update({'owner_admin_id': aid, 'created_at': now, 'updated_at': now})
        db.payment_methods.insert_many(defaults)


# Module-level singleton – import this everywhere
user_model = UserModel()
