"""
Tenant-facing routes.
Functions:
  1. Authenticate the tenant (via decorator).
  2. Fetch data from models or call a service.
  3. Return a rendered template or JSON response.
"""
from flask import (Blueprint, render_template, request, redirect, url_for,
                   session, flash, jsonify, send_file, current_app)
from werkzeug.utils import secure_filename
from bson.objectid import ObjectId
from datetime import datetime
import os

from ..extensions import db
from ..models.user     import user_model
from ..models.meter    import meter_model
from ..models.invoice  import invoice_model
from ..models.payment  import payment_model
from ..models.property import property_model
from ..services import auth_service
from . import tenant_required, current_tenant_id, allowed_file

tenant_bp = Blueprint('tenant', __name__)


# Dashboard
@tenant_bp.route('/dashboard')
@tenant_required
def dashboard():
    tid    = current_tenant_id()
    tenant = user_model.find_by_id(tid)
    if not tenant:
        return redirect(url_for('auth.login'))

    prop           = property_model.find_by_id(tenant['property_id']) \
                     if tenant.get('property_id') else None
    meters         = meter_model.get_for_tenant(tid)
    recent_invoices = invoice_model.find_many({'tenant_id': tid},
                                              sort=[('invoice_date', -1)], limit=5)
    pending        = [i for i in recent_invoices if i.get('status') in ('pending', 'partial')]

    stats = {
        'meters':           len(meters),
        'pending_invoices': invoice_model.count(
            {'tenant_id': tid, 'status': {'$in': ['pending', 'partial']}}),
        'pending_amount':   sum(i.get('balance', 0) for i in pending),
        'credit_balance':   tenant.get('credit_balance', 0),
        'unread_notices':   db.notifications.count_documents({'user_id': tid, 'is_read': False}),
        'rent_amount':      tenant.get('rent_amount', 0),
    }
    return render_template('tenant/dashboard.html', stats=stats, meters=meters,
                           invoices=recent_invoices, property=prop, tenant=tenant,
                           unread_notices_count=stats['unread_notices'],
                           now=datetime.utcnow())


#  Invoices
@tenant_bp.route('/invoices')
@tenant_required
def invoices():
    return render_template('tenant/invoices.html',
                           invoices=invoice_model.get_for_tenant(current_tenant_id()),
                           now=datetime.utcnow())


@tenant_bp.route('/invoice/<invoice_id>')
@tenant_required
def view_invoice(invoice_id):
    tid = current_tenant_id()
    inv = invoice_model.find_one({'_id': ObjectId(invoice_id), 'tenant_id': tid})
    if not inv:
        flash('Invoice not found', 'danger')
        return redirect(url_for('tenant.invoices'))

    payments = payment_model.find_many({'invoice_id': ObjectId(invoice_id)},
                                       sort=[('created_at', -1)])
    tenant   = user_model.find_by_id(tid)
    methods  = list(db.payment_methods.find(
        {'owner_admin_id': tenant['owner_admin_id'], 'is_enabled': True})) if tenant else []
    return render_template('tenant/invoice_detail.html', invoice=inv, payments=payments,
                           payment_methods=methods, now=datetime.utcnow())


@tenant_bp.route('/invoice/<invoice_id>/pay', methods=['POST'])
@tenant_required
def pay_invoice(invoice_id):
    """Submit a manual payment (receipt upload / M-Pesa code / etc.)."""
    tid = current_tenant_id()
    inv = invoice_model.find_one({'_id': ObjectId(invoice_id), 'tenant_id': tid})
    if not inv:
        return jsonify({'success': False, 'message': 'Invoice not found'}), 404
    if inv.get('status') == 'paid':
        return jsonify({'success': False, 'message': 'Invoice already paid'}), 400

    try:
        amount = float(request.form.get('amount', 0))
        assert amount > 0
    except Exception:
        return jsonify({'success': False, 'message': 'Amount must be greater than 0'}), 400

    method     = request.form.get('payment_method', '')
    method_cfg = db.payment_methods.find_one(
        {'owner_admin_id': inv['owner_admin_id'], 'method_type': method, 'is_enabled': True})
    if not method_cfg:
        return jsonify({'success': False, 'message': 'Invalid payment method'}), 400

    pay_data = {
        'owner_admin_id':    inv['owner_admin_id'],
        'tenant_id':         tid,
        'invoice_id':        ObjectId(invoice_id),
        'amount':            amount,
        'payment_method':    method,
        'payment_method_name': method_cfg['method_name'],
        'status':            'pending',
        'created_at':        datetime.utcnow(),
        'updated_at':        datetime.utcnow(),
    }

    # Handle optional receipt file upload
    if 'receipt_file' in request.files:
        f = request.files['receipt_file']
        if f and f.filename and allowed_file(f.filename, file_stream=f.stream):
            name = (f"{tid}_{datetime.utcnow().strftime('%Y%m%d%H%M%S')}_"
                    f"{secure_filename(f.filename)}")
            f.save(os.path.join(current_app.config['UPLOAD_FOLDER'], name))
            pay_data['receipt_filename'] = name

    # Method-specific fields
    field_map = {
        'mpesa':         ['phone_number', 'mpesa_transaction_code'],
        'bank_transfer': ['bank_name', 'bank_reference', 'bank_transfer_date'],
        'cheque':        ['cheque_number', 'cheque_bank', 'cheque_date'],
        'cash':          ['cash_receipt_number', 'cash_payment_date'],
    }
    for field_name in field_map.get(method, []):
        val = request.form.get(field_name, '')
        if val:
            pay_data[field_name] = val

    notes = request.form.get('payment_notes', '').strip()
    if notes:
        pay_data['payment_notes'] = notes

    db.payments.insert_one(pay_data)

    extra = ''
    if amount > inv.get('balance', 0):
        over  = amount - inv['balance']
        extra = f" KES {over:.2f} overpayment will be credited after verification."
    return jsonify({
        'success': True,
        'message': f"Payment of KES {amount:.2f} submitted for verification!{extra}",
        'amount':  amount,
        'method':  method_cfg['method_name'],
    })


@tenant_bp.route('/invoice/<invoice_id>/download')
@tenant_required
def download_invoice(invoice_id):
    tid    = current_tenant_id()
    inv    = invoice_model.find_one({'_id': ObjectId(invoice_id), 'tenant_id': tid})
    if not inv:
        flash('Invoice not found', 'danger')
        return redirect(url_for('tenant.invoices'))

    tenant   = user_model.find_by_id(tid)
    prop     = property_model.find_by_id(inv['property_id']) if inv.get('property_id') else None
    filename = f"{inv['invoice_number']}.pdf"
    filepath = os.path.join(current_app.config['EXPORT_FOLDER'], filename)
    os.makedirs(current_app.config['EXPORT_FOLDER'], exist_ok=True)

    from ..helpers.pdf_helper import generate_invoice_pdf
    generate_invoice_pdf(inv, tenant, prop, filepath)
    return send_file(filepath, as_attachment=True, download_name=filename,
                     mimetype='application/pdf')


# Credit balance
@tenant_bp.route('/credit-balance')
@tenant_required
def credit_balance():
    tid    = current_tenant_id()
    tenant = user_model.find_by_id(tid)
    if not tenant:
        return redirect(url_for('auth.login'))

    history = []
    for inv in db.invoices.find({'tenant_id': tid, 'credit_applied': {'$gt': 0}}).sort('invoice_date', -1):
        history.append({'date': inv.get('invoice_date'), 'amount': inv.get('credit_applied', 0),
                        'invoice': inv.get('invoice_number', 'N/A'), 'type': 'deducted'})
    for pay in db.payments.find({'tenant_id': tid, 'status': 'verified',
                                  'overpayment_amount': {'$gt': 0}}).sort('verified_at', -1):
        history.append({'date': pay.get('verified_at', pay.get('created_at')),
                        'amount': pay.get('overpayment_amount', 0),
                        'invoice': pay.get('invoice_number', 'N/A'), 'type': 'added'})
    history.sort(key=lambda x: x['date'] or datetime.min, reverse=True)
    return render_template('tenant/credit_balance.html',
                           credit_balance=tenant.get('credit_balance', 0),
                           credit_history=history, tenant=tenant)


# Meters
@tenant_bp.route('/meters')
@tenant_required
def meters():
    tid        = current_tenant_id()
    meter_list = meter_model.get_for_tenant(tid)
    for m in meter_list:
        m['recent_readings'] = list(
            db.readings.find({'meter_id': m['_id']}).sort('reading_date', -1).limit(5))
    return render_template('tenant/meters.html', meters=meter_list)


# Payments
@tenant_bp.route('/payments')
@tenant_required
def payments():
    tid      = current_tenant_id()
    pay_list = payment_model.get_for_tenant(tid)
    for p in pay_list:
        inv = invoice_model.find_by_id(p['invoice_id'])
        p['invoice_number'] = inv.get('invoice_number', 'N/A') if inv else 'N/A'
        p['invoice_date']   = inv.get('invoice_date') if inv else None
    return render_template('tenant/payments.html', payments=pay_list)


# Profile
@tenant_bp.route('/profile', methods=['GET', 'POST'])
@tenant_required
def profile():
    tid    = current_tenant_id()
    tenant = user_model.find_by_id(tid)
    if not tenant:
        return redirect(url_for('auth.login'))

    if request.method == 'POST':
        full_name = request.form.get('full_name', '').strip()
        phone     = request.form.get('phone', '').strip()
        if not full_name or not phone:
            flash('All fields required', 'warning')
        else:
            user_model.update_one({'_id': tid}, {'$set': {'full_name': full_name, 'phone': phone}})
            session['full_name'] = full_name
            flash('Profile updated!', 'success')
        return redirect(url_for('tenant.profile'))

    return render_template('tenant/profile.html', tenant=tenant)


@tenant_bp.route('/change-password', methods=['POST'])
@tenant_required
def change_password():
    success, error = auth_service.change_password(
        user_id=current_tenant_id(),
        current_password=request.form.get('current_password', ''),
        new_password=request.form.get('new_password', ''),
    )
    if not success:
        flash(error, 'danger')
    elif request.form.get('new_password') != request.form.get('confirm_password'):
        flash('Passwords do not match', 'danger')
    else:
        flash('Password changed!', 'success')
    return redirect(url_for('tenant.profile'))


# Notices
@tenant_bp.route('/notices')
@tenant_required
def notices():
    tid = current_tenant_id()
    return render_template('tenant/notices.html',
                           notifications=list(db.notifications.find(
                               {'user_id': tid}).sort('created_at', -1)))


@tenant_bp.route('/notices/<notification_id>/read', methods=['POST'])
@tenant_required
def mark_notice_read(notification_id):
    tid = current_tenant_id()
    db.notifications.update_one(
        {'_id': ObjectId(notification_id), 'user_id': tid},
        {'$set': {'is_read': True, 'read_at': datetime.utcnow()}},
    )
    return jsonify({'success': True})


@tenant_bp.route('/notices/unread-count')
@tenant_required
def get_unread_count():
    tid   = current_tenant_id()
    count = db.notifications.count_documents({'user_id': tid, 'is_read': False})
    return jsonify({'count': count})
