"""
Invoice generation business logic.

BILLING MODEL:
  - Every meter reading is immediately invoiced when saved (unless already billed).
  - A reading is marked 'billed' by storing invoice_id on it.
  - If 3 readings are unpaid when the admin generates invoices, all 3 are included
    as line items on a single invoice for that utility type — accumulated total.
  - Rent invoices are still one-per-month (no readings needed).
  - Auto-reset still fires after full payment but no longer deletes billing history.
"""
from datetime import datetime, timedelta
from bson.objectid import ObjectId
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError
from ..extensions import db
import logging

logger = logging.getLogger(__name__)

# Default rates per utility type (used when no rate record exists yet for an admin)
_DEFAULT_RATES = {'electricity': 20.0, 'water': 50.0, 'gas': 100.0}


def _get_rate(admin_id, utility_type):
    """
    Look up the per-unit rate for a given utility type under an admin.
    If no rate record exists yet, initialise all default rates for that admin
    so subsequent lookups are correct — avoids the 50.0-for-everything fallback.
    Returns a float.
    """
    aid = ObjectId(str(admin_id))
    rate_doc = db.rates.find_one({'owner_admin_id': aid, 'utility_type': utility_type})
    if rate_doc:
        return float(rate_doc['rate_per_unit'])
    # No rate configured → seed defaults for this admin then re-fetch
    for utype, default_rate in _DEFAULT_RATES.items():
        db.rates.update_one(
            {'owner_admin_id': aid, 'utility_type': utype},
            {'$setOnInsert': {'owner_admin_id': aid, 'utility_type': utype,
                              'rate_per_unit': default_rate, 'currency': 'KES'}},
            upsert=True,
        )
    rate_doc = db.rates.find_one({'owner_admin_id': aid, 'utility_type': utility_type})
    return float(rate_doc['rate_per_unit']) if rate_doc else _DEFAULT_RATES.get(utility_type, 20.0)



def _billing_period():
    """Return (start, end) of the current calendar month (UTC)."""
    now = datetime.utcnow()
    start = datetime(now.year, now.month, 1)
    end   = datetime(now.year + 1, 1, 1) if now.month == 12 \
            else datetime(now.year, now.month + 1, 1)
    return start, end


def _apply_credit(amount, credit_balance):
    """
    Reduce amount owed using tenant's credit balance.
    Returns: (balance_due, credit_used, remaining_credit, status)
    """
    credit_balance = max(0.0, float(credit_balance))
    if credit_balance <= 0:
        return amount, 0.0, credit_balance, 'pending'
    if credit_balance >= amount:
        remaining = max(0.0, credit_balance - amount)
        return 0.0, amount, remaining, 'paid'
    used = credit_balance
    return amount - used, used, 0.0, 'partial'


def _utility_type_code(utype):
    """Return a short letter code for a utility type."""
    known = {
        'water': 'W', 'electricity': 'E', 'gas': 'G',
        'internet': 'I', 'sewage': 'S', 'garbage': 'B',
    }
    code = known.get(utype.lower())
    if code:
        return code
    code = utype[0].upper()
    logger.warning("Unknown utility type '%s' - using code '%s'.", utype, code)
    return code


def _get_unbilled_readings_for_meter(meter_id):
    """
    Return all readings for a meter that have not yet been invoiced,
    ordered oldest-first so line items appear chronologically.
    """
    return list(
        db.readings.find(
            {'meter_id': ObjectId(str(meter_id)), 'invoice_id': {'$exists': False}}
        ).sort('reading_date', 1)
    )


def _mark_readings_billed(reading_ids, invoice_id):
    """Stamp invoice_id on each reading so it is never double-billed."""
    if not reading_ids:
        return
    db.readings.update_many(
        {'_id': {'$in': [ObjectId(str(r)) for r in reading_ids]}},
        {'$set': {'invoice_id': ObjectId(str(invoice_id))}},
    )


# ── Public API ─────────────────────────────────────────────────────────────────

def next_invoice_counter(admin_id):
    """
    Atomically return and increment this month's invoice counter for an admin.
    Call once per invoice, never once per generation run.
    """
    current_month = datetime.utcnow().strftime('%Y%m')
    doc = db.invoice_counters.find_one_and_update(
        {'admin_id': ObjectId(str(admin_id)), 'month': current_month},
        {'$inc': {'counter': 1}},
        upsert=True,
        return_document=ReturnDocument.AFTER,
    )
    return doc['counter']


def duplicate_exists(admin_id, tenant_id, current_month, invoice_type_filter):
    """
    Return True if a rent invoice already exists this month.
    Utility invoices are never skipped here — they accumulate unbilled readings.
    """
    aid = ObjectId(str(admin_id))
    tid = ObjectId(str(tenant_id))

    if invoice_type_filter in ('both', 'rent'):
        if db.invoices.find_one({
            'owner_admin_id': aid, 'tenant_id': tid, 'invoice_type': 'rent',
            'invoice_number': {'$regex': f'^INV-{current_month}-R'},
        }):
            return True

    return False


def build_invoice_data(tenant, admin_id, invoice_type_filter='both'):
    """
    Calculate what invoices SHOULD be generated for one tenant.
    For utilities: collects ALL unbilled readings across ALL time (not just this month).
    Returns a dict — does NOT write to the database.
    """
    billing_start, billing_end = _billing_period()
    meters = list(db.meters.find({'tenant_id': tenant['_id']}))
    aid    = ObjectId(str(admin_id))

    rent_items, rent_subtotal = [], 0.0
    utilities_by_type = {}   # { meter_type: { line_items, subtotal, reading_ids } }

    # ── Rent ──────────────────────────────────────────────────────────────────
    if invoice_type_filter in ('both', 'rent'):
        rent = float(tenant.get('rent_amount', 0))
        if rent > 0:
            rent_items.append({
                'description': f"Monthly Rent - {tenant.get('unit_number', 'N/A')}",
                'consumption': 1, 'rate': rent, 'amount': rent, 'type': 'rent',
            })
            rent_subtotal = rent

    # ── Utilities: accumulate ALL unbilled readings ───────────────────────────
    if invoice_type_filter in ('both', 'utility'):
        for meter in meters:
            unbilled = _get_unbilled_readings_for_meter(meter['_id'])
            if not unbilled:
                continue

            rate     = _get_rate(aid, meter['meter_type'])
            mtype    = meter['meter_type']
            utilities_by_type.setdefault(mtype, {'line_items': [], 'subtotal': 0.0, 'reading_ids': []})

            for reading in unbilled:
                consumption = float(reading.get('consumption', 0))
                if consumption <= 0:
                    continue
                amount = consumption * rate
                date_label = reading['reading_date'].strftime('%d %b %Y') \
                             if reading.get('reading_date') else ''
                utilities_by_type[mtype]['line_items'].append({
                    'description': f"{mtype.title()} - {meter['meter_number']} ({date_label})",
                    'consumption': consumption,
                    'rate':        rate,
                    'amount':      amount,
                    'type':        'utility',
                    'reading_id':  str(reading['_id']),
                })
                utilities_by_type[mtype]['subtotal']    += amount
                utilities_by_type[mtype]['reading_ids'].append(reading['_id'])

    return {
        'rent_items':        rent_items,
        'rent_subtotal':     rent_subtotal,
        'utilities_by_type': utilities_by_type,
        'credit_balance':    float(tenant.get('credit_balance', 0)),
        'billing_start':     billing_start,
        'billing_end':       billing_end,
        'payment_settings':  db.payment_settings.find_one({'owner_admin_id': aid}) or {},
    }


def generate_for_tenant(tenant, admin_id, invoice_type_filter='both'):
    """
    Persist invoices for one tenant and send email notifications.
    - Rent:    one invoice per month (skips if already exists this month).
    - Utility: one invoice per utility type covering ALL unbilled readings.
               If a tenant has 3 unpaid electricity readings, they all appear
               as line items on a single electricity invoice.
    Returns the number of invoices created.
    """
    from .notification_service import notification_service

    data           = build_invoice_data(tenant, admin_id, invoice_type_filter)
    current_month  = datetime.utcnow().strftime('%Y%m')
    aid            = ObjectId(str(admin_id))
    created        = 0
    credit_balance = data['credit_balance']

    ps       = data['payment_settings']
    rent_due = datetime.utcnow() + timedelta(days=30)
    util_due = datetime.utcnow() + timedelta(
        days=ps.get('utility_deadline_days', 0),
        hours=ps.get('utility_deadline_hours', 0),
        minutes=ps.get('utility_deadline_minutes', 0),
    )

    def _build_doc(inv_num, itype, line_items, subtotal, due_date, extra=None):
        doc = {
            'owner_admin_id':       aid,
            'tenant_id':            tenant['_id'],
            'property_id':          tenant.get('property_id'),
            'invoice_number':       inv_num,
            'invoice_type':         itype,
            'invoice_date':         datetime.utcnow(),
            'due_date':             due_date,
            'billing_period_start': data['billing_start'],
            'billing_period_end':   data['billing_end'],
            'line_items':           line_items,
            'subtotal':             subtotal,
            'tax_amount':           0.0,
            'total_amount':         subtotal,
            'created_at':           datetime.utcnow(),
        }
        if extra:
            doc.update(extra)
        return doc

    def _safe_insert(doc):
        try:
            result = db.invoices.insert_one(doc)
            return result.inserted_id
        except DuplicateKeyError:
            logger.warning("Duplicate invoice number skipped: %s", doc.get('invoice_number'))
            return None

    # ── Rent invoice ──────────────────────────────────────────────────────────
    if data['rent_items'] and invoice_type_filter in ('both', 'rent'):
        # Only one rent invoice per month
        if not db.invoices.find_one({
            'owner_admin_id': aid, 'tenant_id': tenant['_id'], 'invoice_type': 'rent',
            'invoice_number': {'$regex': f'^INV-{current_month}-R'},
        }):
            counter = next_invoice_counter(admin_id)
            inv_num = f"INV-{current_month}-R-{counter:05d}"
            bal, credit_used, credit_balance, status = _apply_credit(
                data['rent_subtotal'], credit_balance)
            if credit_used > 0:
                db.users.update_one({'_id': tenant['_id']},
                                    {'$inc': {'credit_balance': -credit_used}})
            doc = _build_doc(
                inv_num, 'rent', data['rent_items'], data['rent_subtotal'], rent_due,
                {'credit_applied': credit_used, 'balance': bal, 'status': status},
            )
            inv_id = _safe_insert(doc)
            if inv_id:
                created += 1
                notification_service.send_invoice_email(
                    tenant.get('email', ''), tenant.get('full_name', 'Tenant'),
                    inv_num, f"{bal:.2f}", rent_due.strftime('%B %d, %Y'))

    # ── Utility invoices: one per utility type, all unbilled readings ─────────
    if data['utilities_by_type'] and invoice_type_filter in ('both', 'utility'):
        for utype, udata in data['utilities_by_type'].items():
            if not udata['line_items']:
                continue

            counter   = next_invoice_counter(admin_id)
            type_code = _utility_type_code(utype)
            inv_num   = f"INV-{current_month}-{type_code}-{counter:05d}"

            reading_count = len(udata['reading_ids'])
            bal, credit_used, credit_balance, status = _apply_credit(
                udata['subtotal'], credit_balance)
            if credit_used > 0:
                db.users.update_one({'_id': tenant['_id']},
                                    {'$inc': {'credit_balance': -credit_used}})

            doc = _build_doc(
                inv_num, 'utility', udata['line_items'], udata['subtotal'], util_due,
                {
                    'utility_type':   utype,
                    'credit_applied': credit_used,
                    'balance':        bal,
                    'status':         status,
                    'reading_count':  reading_count,
                },
            )
            inv_id = _safe_insert(doc)
            if inv_id:
                # Mark all readings as billed so they are never double-invoiced
                _mark_readings_billed(udata['reading_ids'], inv_id)
                created += 1
                period_note = f"{reading_count} reading(s)" if reading_count > 1 else ""
                notification_service.send_invoice_email(
                    tenant.get('email', ''), tenant.get('full_name', 'Tenant'),
                    inv_num, f"{bal:.2f}", util_due.strftime('%B %d, %Y'),
                    period_note=period_note)

    return created


def generate_invoice_for_reading(reading_doc, meter_doc, admin_id):
    """
    Immediately generate (or update) a utility invoice when a reading is saved.
    - Finds all other unbilled readings for the same meter type + tenant.
    - Issues one invoice covering them all (accumulates if previous unpaid exists).
    Called directly from the add_reading route.
    Returns (invoice_number, invoice_id) or (None, None) on skip.
    """
    tenant = db.users.find_one({'_id': meter_doc['tenant_id']})
    if not tenant:
        return None, None

    aid    = ObjectId(str(admin_id))
    mtype  = meter_doc['meter_type']

    # Collect ALL unbilled readings for this meter type across all meters for this tenant
    tenant_meters = list(db.meters.find({'tenant_id': tenant['_id'], 'meter_type': mtype}))
    all_reading_ids, all_line_items, total_consumption, total_amount = [], [], 0.0, 0.0

    rate     = _get_rate(aid, mtype)

    for m in tenant_meters:
        for r in _get_unbilled_readings_for_meter(m['_id']):
            consumption = float(r.get('consumption', 0))
            if consumption <= 0:
                continue
            amount     = consumption * rate
            date_label = r['reading_date'].strftime('%d %b %Y') if r.get('reading_date') else ''
            all_line_items.append({
                'description': f"{mtype.title()} - {m['meter_number']} ({date_label})",
                'consumption': consumption,
                'rate':        rate,
                'amount':      amount,
                'type':        'utility',
                'reading_id':  str(r['_id']),
            })
            all_reading_ids.append(r['_id'])
            total_consumption += consumption
            total_amount      += amount

    if not all_line_items:
        return None, None

    from .notification_service import notification_service

    # Check if there's already an open (unpaid/partial) utility invoice of this type
    # If yes, we void it and reissue with the updated totals so admin always
    # sees one clean outstanding invoice per utility type.
    existing = db.invoices.find_one({
        'owner_admin_id': aid,
        'tenant_id':      tenant['_id'],
        'invoice_type':   'utility',
        'utility_type':   mtype,
        'status':         {'$in': ['pending', 'partial']},
    })

    current_month = datetime.utcnow().strftime('%Y%m')
    ps       = db.payment_settings.find_one({'owner_admin_id': aid}) or {}
    util_due = datetime.utcnow() + timedelta(
        days=ps.get('utility_deadline_days', 0),
        hours=ps.get('utility_deadline_hours', 0),
        minutes=ps.get('utility_deadline_minutes', 0),
    )
    credit_balance = float(tenant.get('credit_balance', 0))

    if existing:
        # Unmark any readings already on the existing invoice so we can re-accumulate
        db.readings.update_many(
            {'invoice_id': existing['_id']},
            {'$unset': {'invoice_id': ''}},
        )
        # Re-collect (now includes the previously billed readings + the new one)
        all_reading_ids, all_line_items, total_amount = [], [], 0.0
        for m in tenant_meters:
            for r in _get_unbilled_readings_for_meter(m['_id']):
                consumption = float(r.get('consumption', 0))
                if consumption <= 0:
                    continue
                amount     = consumption * rate
                date_label = r['reading_date'].strftime('%d %b %Y') if r.get('reading_date') else ''
                all_line_items.append({
                    'description': f"{mtype.title()} - {m['meter_number']} ({date_label})",
                    'consumption': consumption,
                    'rate':        rate,
                    'amount':      amount,
                    'type':        'utility',
                    'reading_id':  str(r['_id']),
                })
                all_reading_ids.append(r['_id'])
                total_amount += amount

        bal, credit_used, _, status = _apply_credit(total_amount, credit_balance)
        # Update the existing invoice in-place
        db.invoices.update_one(
            {'_id': existing['_id']},
            {'$set': {
                'line_items':    all_line_items,
                'subtotal':      total_amount,
                'total_amount':  total_amount,
                'balance':       bal,
                'status':        status,
                'credit_applied': credit_used,
                'reading_count': len(all_reading_ids),
                'updated_at':    datetime.utcnow(),
            }},
        )
        _mark_readings_billed(all_reading_ids, existing['_id'])
        logger.info("Updated invoice %s with new reading — %d reading(s), total KES %.2f",
                    existing['invoice_number'], len(all_reading_ids), total_amount)
        return existing['invoice_number'], existing['_id']

    else:
        # No open invoice — create a fresh one
        counter   = next_invoice_counter(admin_id)
        type_code = _utility_type_code(mtype)
        inv_num   = f"INV-{current_month}-{type_code}-{counter:05d}"
        bal, credit_used, _, status = _apply_credit(total_amount, credit_balance)
        if credit_used > 0:
            db.users.update_one({'_id': tenant['_id']},
                                {'$inc': {'credit_balance': -credit_used}})
        billing_start, billing_end = _billing_period()
        doc = {
            'owner_admin_id':       aid,
            'tenant_id':            tenant['_id'],
            'property_id':          tenant.get('property_id'),
            'invoice_number':       inv_num,
            'invoice_type':         'utility',
            'utility_type':         mtype,
            'invoice_date':         datetime.utcnow(),
            'due_date':             util_due,
            'billing_period_start': billing_start,
            'billing_period_end':   billing_end,
            'line_items':           all_line_items,
            'subtotal':             total_amount,
            'tax_amount':           0.0,
            'total_amount':         total_amount,
            'balance':              bal,
            'status':               status,
            'credit_applied':       credit_used,
            'reading_count':        len(all_reading_ids),
            'created_at':           datetime.utcnow(),
        }
        try:
            result = db.invoices.insert_one(doc)
            inv_id = result.inserted_id
        except DuplicateKeyError:
            logger.warning("Duplicate invoice on reading-triggered generation: %s", inv_num)
            return None, None

        _mark_readings_billed(all_reading_ids, inv_id)
        notification_service.send_invoice_email(
            tenant.get('email', ''), tenant.get('full_name', 'Tenant'),
            inv_num, f"{bal:.2f}", util_due.strftime('%B %d, %Y'))
        logger.info("Auto-generated invoice %s for %d reading(s), KES %.2f",
                    inv_num, len(all_reading_ids), total_amount)
        return inv_num, inv_id
