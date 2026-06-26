"""
JSON API endpoints.
Covers:
  - Admin-only APIs (statistics, invoice preview, available units)
  - Shared APIs (payment methods)
  - Tenant APIs (statistics, notice counts)
  - M-Pesa STK Push + callback

validate -> call service/helper -> return JSON.
"""
from flask import Blueprint, request, jsonify, session, current_app
from bson.objectid import ObjectId
from datetime import datetime
import os
import logging

from ..extensions import db
from ..models.user    import user_model
from ..models.invoice import invoice_model
from ..models.payment import payment_model
from ..services.payment_service import payment_service
from ..services.invoice_service import build_invoice_data
from . import admin_required, tenant_required, login_required, rate_limit, current_admin_id

api_bp = Blueprint('api', __name__)
logger = logging.getLogger(__name__)

# Safaricom callback IPs – only these are allowed to hit /mpesa/callback
SAFARICOM_IPS = [
    '196.201.214.200', '196.201.214.206', '196.201.213.114',
    '196.201.214.207', '196.201.214.208', '196.201.213.44',
    '196.201.212.127', '196.201.212.128', '196.201.212.129',
]

# Admin APIs
@api_bp.route('/available-units/<property_id>')
@admin_required
def available_units(property_id):
    aid    = current_admin_id()
    meters = list(db.meters.find({'property_id': ObjectId(property_id),
                                  'owner_admin_id': aid, 'is_assigned': False}))
    units  = {}
    for m in meters:
        u = m['unit_number']
        units.setdefault(u, {'unit_number': u, 'meters': []})
        units[u]['meters'].append({'meter_type': m['meter_type'],
                                   'meter_number': m['meter_number']})
    return jsonify({'success': True, 'units': list(units.values())})


@api_bp.route('/invoice-preview', methods=['POST'])
@admin_required
def invoice_preview():
    aid  = current_admin_id()
    data = request.get_json() or {}
    ids  = data.get('tenant_ids', [])
    if not ids:
        return jsonify({'success': False, 'error': 'No tenants selected'}), 400

    previews = []
    for tid_str in ids:
        tenant = user_model.find_one({'_id': ObjectId(tid_str), 'owner_admin_id': aid})
        if not tenant:
            continue
        idata  = build_invoice_data(tenant, aid)
        credit = idata['credit_balance']
        ps     = idata['payment_settings']

        if not idata['rent_items'] and not idata['utilities_by_type']:
            previews.append({'tenant_id': tid_str, 'tenant_name': tenant.get('full_name'),
                             'status': 'skipped', 'reason': 'No rent or consumption data'})
            continue

        if idata['rent_items']:
            bal    = max(0.0, idata['rent_subtotal'] - credit)
            credit = max(0.0, credit - (idata['rent_subtotal'] - bal))
            previews.append({
                'tenant_id': tid_str, 'tenant_name': tenant.get('full_name'),
                'tenant_email': tenant.get('email'), 'unit': tenant.get('unit_number'),
                'invoice_type': 'rent', 'status': 'ready',
                'line_items': idata['rent_items'],
                'total_amount': round(idata['rent_subtotal'], 2),
                'balance_due': round(bal, 2),
                'credit_balance': round(float(tenant.get('credit_balance', 0)), 2),
                'deadline_days': 30,
            })

        for utype, udata in idata['utilities_by_type'].items():
            bal    = max(0.0, udata['subtotal'] - credit)
            credit = max(0.0, credit - (udata['subtotal'] - bal))
            previews.append({
                'tenant_id': tid_str, 'tenant_name': tenant.get('full_name'),
                'tenant_email': tenant.get('email'), 'unit': tenant.get('unit_number'),
                'invoice_type': 'utility', 'utility_type': utype, 'status': 'ready',
                'line_items': udata['line_items'],
                'total_amount': round(udata['subtotal'], 2),
                'balance_due': round(bal, 2),
                'deadline_days': ps.get('utility_deadline_days', 15),
            })

    ready = sum(1 for p in previews if p.get('status') == 'ready')
    return jsonify({'success': True, 'previews': previews,
                    'ready_count': ready, 'skipped_count': len(previews) - ready})


@api_bp.route('/admin/statistics')
@admin_required
def admin_statistics():
    aid      = current_admin_id()
    invoices = list(db.invoices.find({'owner_admin_id': aid}))
    total_units = sum(p.get('units_count', 0)
                      for p in db.properties.find({'owner_admin_id': aid}))
    tenants     = db.users.count_documents(
        {'owner_admin_id': aid, 'role': 'tenant', 'is_active': True})
    month_start = datetime(datetime.utcnow().year, datetime.utcnow().month, 1)

    return jsonify({'success': True, 'statistics': {
        'properties':      db.properties.count_documents({'owner_admin_id': aid}),
        'tenants':         tenants,
        'meters':          db.meters.count_documents({'owner_admin_id': aid, 'is_assigned': True}),
        'pending_invoices': sum(1 for i in invoices if i.get('status') in ('pending', 'partial')),
        'total_revenue':    round(sum(i.get('total_amount', 0) - i.get('balance', 0)
                                     for i in invoices), 2),
        'monthly_revenue':  round(sum(
            i.get('total_amount', 0) - i.get('balance', 0)
            for i in invoices if i.get('invoice_date', datetime.min) >= month_start), 2),
        'outstanding_balance': round(sum(i.get('balance', 0) for i in invoices
                                         if i.get('status') in ('pending', 'partial')), 2),
        'total_units':     total_units,
        'occupied_units':  tenants,
        'vacant_units':    total_units - tenants,
        'occupancy_rate':  round(tenants / total_units * 100 if total_units else 0, 2),
    }})


#  Shared APIs
@api_bp.route('/payment-methods')
@login_required
def payment_methods():
    if session.get('role') == 'tenant':
        tenant = user_model.find_by_id(session['user_id'])
        if not tenant:
            return jsonify({'success': False, 'error': 'Tenant not found'}), 404
        aid = tenant.get('owner_admin_id')
    else:
        aid = current_admin_id()

    user_model.ensure_payment_methods(aid)
    methods = list(db.payment_methods.find(
        {'owner_admin_id': aid, 'is_enabled': True}).sort('method_type', 1))
    for m in methods:
        m['_id']            = str(m['_id'])
        m['owner_admin_id'] = str(m['owner_admin_id'])
        m.pop('created_at', None)
        m.pop('updated_at', None)
    return jsonify({'success': True, 'methods': methods})


# Tenant APIs
@api_bp.route('/notices/unread-count')
@tenant_required
def unread_count():
    tid = ObjectId(session['user_id'])
    return jsonify({'success': True,
                    'count': db.notifications.count_documents({'user_id': tid, 'is_read': False})})


@api_bp.route('/notices/<notification_id>/mark-read', methods=['POST'])
@tenant_required
def mark_read(notification_id):
    tid    = ObjectId(session['user_id'])
    result = db.notifications.update_one(
        {'_id': ObjectId(notification_id), 'user_id': tid},
        {'$set': {'is_read': True, 'read_at': datetime.utcnow()}},
    )
    return jsonify({'success': bool(result.modified_count)})


@api_bp.route('/tenant/statistics')
@tenant_required
def tenant_statistics():
    tid      = ObjectId(session['user_id'])
    invoices = list(db.invoices.find({'tenant_id': tid}))
    tenant   = user_model.find_by_id(tid)
    return jsonify({'success': True, 'statistics': {
        'total_invoices':    len(invoices),
        'pending_invoices':  sum(1 for i in invoices if i.get('status') in ('pending', 'partial')),
        'paid_invoices':     sum(1 for i in invoices if i.get('status') == 'paid'),
        'total_billed':      round(sum(i.get('total_amount', 0) for i in invoices), 2),
        'total_paid':        round(sum(i.get('total_amount', 0) - i.get('balance', 0)
                                       for i in invoices), 2),
        'total_outstanding': round(sum(i.get('balance', 0) for i in invoices
                                       if i.get('status') in ('pending', 'partial')), 2),
        'credit_balance':    round(tenant.get('credit_balance', 0) if tenant else 0, 2),
        'meters_count':      db.meters.count_documents({'tenant_id': tid}),
    }})


#  M-Pesa
@api_bp.route('/mpesa/stk-push', methods=['POST'])
@tenant_required
@rate_limit(10, 60)
def mpesa_stk_push():
    tid    = ObjectId(session['user_id'])
    tenant = user_model.find_by_id(tid)
    if not tenant:
        return jsonify({'success': False, 'error': 'Tenant not found'}), 404

    payload    = request.get_json() or {}
    invoice_id = payload.get('invoice_id')
    phone      = payload.get('phone_number', '').strip()

    try:
        amount = float(payload.get('amount'))
        assert amount > 0
    except Exception:
        return jsonify({'success': False, 'error': 'Invalid amount'}), 400

    if not invoice_id:
        return jsonify({'success': False, 'error': 'Invoice ID required'}), 400
    if not phone:
        return jsonify({'success': False, 'error': 'Phone number required'}), 400

    inv = invoice_model.find_one({'_id': ObjectId(invoice_id), 'tenant_id': tid})
    if not inv:
        return jsonify({'success': False, 'error': 'Invoice not found'}), 404
    if inv.get('status') == 'paid':
        return jsonify({'success': False, 'error': 'Invoice already paid'}), 400
    # Block if a verified M-Pesa payment already exists for this invoice
    if payment_model.find_verified_for_invoice(invoice_id):
        return jsonify({'success': False,
                        'error': 'A payment has already been confirmed for this invoice.',
                        'already_paid': True}), 400

    # Normalise phone to 254XXXXXXXXX
    if phone.startswith('0'):
        phone = '254' + phone[1:]
    elif phone.startswith('+254'):
        phone = phone[1:]
    if len(phone) != 12 or not phone.isdigit():
        return jsonify({'success': False,
                        'error': 'Invalid phone number (use 07XX or 254XXX)'}), 400

    # Prevent duplicate pending requests within 15 minutes
    if payment_model.find_pending_mpesa(tid, invoice_id, phone, minutes=15):
        return jsonify({'success': False,
                        'error': 'Payment request already pending. Please wait.'}), 429

    # Check all required env vars are present
    required_env = ['MPESA_CONSUMER_KEY', 'MPESA_CONSUMER_SECRET',
                    'MPESA_SHORTCODE', 'MPESA_PASSKEY', 'MPESA_CALLBACK_URL']
    if any(not os.getenv(v) for v in required_env):
        return jsonify({'success': False, 'error': 'Payment service not configured'}), 500

    try:
        from ..helpers.mpesa_helper import MPesaHelper
        helper = MPesaHelper(
            consumer_key=os.getenv('MPESA_CONSUMER_KEY'),
            consumer_secret=os.getenv('MPESA_CONSUMER_SECRET'),
            shortcode=os.getenv('MPESA_SHORTCODE'),
            passkey=os.getenv('MPESA_PASSKEY'),
            environment=current_app.config.get('MPESA_ENVIRONMENT', 'sandbox'),
        )
        result = helper.stk_push(
            phone_number=phone,
            amount=int(amount),
            account_reference=inv['invoice_number'],
            transaction_desc=f"Payment for {inv['invoice_number']}",
            callback_url=os.getenv('MPESA_CALLBACK_URL'),
        )
    except Exception as e:
        logger.error("M-Pesa STK error: %s", e)
        return jsonify({'success': False, 'error': 'Payment service unavailable'}), 503

    if result.get('success'):
        payment_doc = {
            'owner_admin_id':             inv['owner_admin_id'],
            'tenant_id':                  tid,
            'invoice_id':                 ObjectId(invoice_id),
            'amount':                     amount,
            'payment_method':             'mpesa',
            'payment_method_name':        'M-Pesa',
            'phone_number':               phone,
            'mpesa_checkout_request_id':  result.get('checkout_request_id'),
            'status':                     'pending',
            'created_at':                 datetime.utcnow(),
            'updated_at':                 datetime.utcnow(),
        }
        insert_result = db.payments.insert_one(payment_doc)
        payment_doc['_id'] = insert_result.inserted_id

        # Simulated payments stay PENDING — admin must verify them manually.
        # (No auto-confirm thread; this mirrors the production flow where Safaricom
        #  sends a real callback only after the user enters their PIN and it succeeds.)

        message = ('Payment prompt sent! Enter your M-Pesa PIN on your phone.'
                   if not result.get('simulated')
                   else 'Payment submitted — waiting for admin approval.')
        return jsonify({'success': True,
                        'message': message,
                        'simulated': bool(result.get('simulated')),
                        'checkout_request_id': result.get('checkout_request_id'),
                        'payment_id': str(insert_result.inserted_id)})

    return jsonify({'success': False, 'error': result.get('error', 'STK push failed')}), 500


@api_bp.route('/mpesa/callback', methods=['POST'])
def mpesa_callback():
    # Verify caller is Safaricom
    caller_ip  = request.remote_addr
    forwarded  = request.headers.get('X-Forwarded-For', '')
    real_ip    = forwarded.split(',')[0].strip() if forwarded else caller_ip
    if real_ip not in SAFARICOM_IPS and caller_ip not in SAFARICOM_IPS:
        logger.warning("M-Pesa callback rejected from IP: %s / %s", caller_ip, real_ip)
        return jsonify({'ResultCode': 1, 'ResultDesc': 'Unauthorized'}), 403

    data = request.get_json()
    if not data or 'Body' not in data:
        return jsonify({'ResultCode': 1, 'ResultDesc': 'Invalid data'}), 400

    db.mpesa_callbacks.insert_one({'data': data, 'created_at': datetime.utcnow(),
                                   'processed': False})
    try:
        stk         = data['Body']['stkCallback']
        result_code = stk['ResultCode']
        checkout_id = stk['CheckoutRequestID']
    except KeyError as e:
        logger.error("Bad M-Pesa callback structure: %s", e)
        return jsonify({'ResultCode': 0, 'ResultDesc': 'Accepted'}), 200

    pay = db.payments.find_one({'mpesa_checkout_request_id': checkout_id})
    if not pay or pay.get('status') in ('verified', 'failed'):
        return jsonify({'ResultCode': 0, 'ResultDesc': 'Accepted'}), 200

    if result_code == 0:
        try:
            meta    = {i['Name']: i.get('Value') for i in stk['CallbackMetadata']['Item']}
            receipt = meta.get('MpesaReceiptNumber')
            result  = payment_service.process_mpesa_callback(pay, receipt)
            if not result.success:
                logger.error("M-Pesa callback processing failed: %s", result.error)
        except Exception as e:
            logger.error("M-Pesa callback error: %s", e, exc_info=True)
    else:
        payment_model.mark_failed(pay['_id'], stk.get('ResultDesc', ''))

    return jsonify({'ResultCode': 0, 'ResultDesc': 'Accepted'}), 200


@api_bp.route('/mpesa/check-status/<payment_id>')
@tenant_required
def mpesa_check_status(payment_id):
    tid = ObjectId(session['user_id'])
    pay = db.payments.find_one({'_id': ObjectId(payment_id), 'tenant_id': tid})
    if not pay:
        return jsonify({'success': False, 'error': 'Payment not found'}), 404
    return jsonify({
        'success':        True,
        'status':         pay.get('status', 'pending'),
        'amount':         pay.get('amount', 0),
        'payment_method': pay.get('payment_method_name', 'M-Pesa'),
        'mpesa_receipt':  pay.get('mpesa_receipt_number'),
        'created_at':     pay['created_at'].isoformat() if pay.get('created_at') else None,
        'verified_at':    pay['verified_at'].isoformat() if pay.get('verified_at') else None,
        'failure_reason': pay.get('failure_reason'),
    })
