"""
Admin blueprint.
"""
from flask import (Blueprint, render_template, request, redirect, url_for,
                   session, flash, send_file, current_app)
from bson.objectid import ObjectId
from datetime import datetime
import os
import logging

logger = logging.getLogger(__name__)

from ..extensions import db
from ..models.user     import user_model
from ..models.property import property_model
from ..models.meter    import meter_model
from ..models.invoice  import invoice_model
from ..models.payment  import payment_model
from ..services.meter_service   import meter_service
from ..services.invoice_service import generate_for_tenant, build_invoice_data, duplicate_exists
from ..services.payment_service import payment_service
from ..services.notification_service import notification_service
from ..services import auth_service
from . import admin_required, current_admin_id, generate_meter_number

admin_bp = Blueprint('admin', __name__)


# Dashboard
@admin_bp.route('/dashboard')
@admin_required
def dashboard():
    aid          = current_admin_id()
    all_invoices = invoice_model.get_for_admin(aid)
    month_start  = datetime(datetime.utcnow().year, datetime.utcnow().month, 1)
    total_rev    = sum(i.get('total_amount', 0) - i.get('balance', 0) for i in all_invoices)
    outstanding  = sum(i.get('balance', 0) for i in all_invoices)
    monthly_rev  = sum(
        i.get('total_amount', 0) - i.get('balance', 0)
        for i in all_invoices if i.get('invoice_date', datetime.min) >= month_start
    )
    props       = property_model.get_for_admin(aid)
    total_units = sum(p.get('units_count', 0) for p in props)
    tenants_cnt = user_model.count({'owner_admin_id': aid, 'role': 'tenant', 'is_active': True})

    stats = {
        'properties':        len(props),
        'tenants':           tenants_cnt,
        'meters':            meter_model.count({'owner_admin_id': aid, 'is_assigned': True}),
        'pending_invoices':  sum(1 for i in all_invoices if i.get('status') in ('pending', 'partial')),
        'total_revenue':     total_rev,
        'monthly_revenue':   monthly_rev,
        'outstanding_balance': outstanding,
        'pending_payments':  payment_model.count({'owner_admin_id': aid, 'status': 'pending'}),
        'total_units':       total_units,
        'occupied_units':    tenants_cnt,
        'vacant_units':      total_units - tenants_cnt,
        'occupancy_rate':    (tenants_cnt / total_units * 100) if total_units else 0,
        'collection_rate':   (total_rev / (total_rev + outstanding) * 100)
                             if (total_rev + outstanding) else 0,
    }
    recent_readings = list(
        db.readings.find({'owner_admin_id': aid}).sort('reading_date', -1).limit(5))
    for r in recent_readings:
        t = db.users.find_one({'_id': r['tenant_id']}) if r.get('tenant_id') else None
        r['tenant_name'] = t['full_name'] if t else '—'
        inv_id = r.get('invoice_id')
        if inv_id:
            inv = db.invoices.find_one({'_id': inv_id})
            r['invoice_status'] = inv['status'] if inv else 'billed'
            r['invoice_number'] = inv['invoice_number'] if inv else None
            r['invoice_doc_id'] = str(inv['_id']) if inv else None
        else:
            r['invoice_status'] = 'unbilled'
            r['invoice_number'] = None
            r['invoice_doc_id'] = None
    return render_template('admin/dashboard.html', stats=stats, readings=recent_readings)


# Profile
@admin_bp.route('/profile', methods=['GET', 'POST'])
@admin_required
def profile():
    aid   = current_admin_id()
    admin = user_model.find_by_id(aid)
    if not admin:
        return redirect(url_for('auth.login'))

    if request.method == 'POST':
        full_name = request.form.get('full_name', '').strip()
        phone     = request.form.get('phone', '').strip()
        if not full_name or not phone:
            flash('Please fill all required fields', 'warning')
        else:
            user_model.update_one({'_id': aid}, {'$set': {'full_name': full_name, 'phone': phone}})
            session['full_name'] = full_name
            flash('Profile updated!', 'success')
        return redirect(url_for('admin.profile'))

    all_invoices = invoice_model.get_for_admin(aid)
    stats = {
        'properties':    property_model.count({'owner_admin_id': aid}),
        'tenants':       user_model.count({'owner_admin_id': aid, 'role': 'tenant'}),
        'total_revenue': sum(i.get('total_amount', 0) - i.get('balance', 0)
                             for i in all_invoices),
    }
    return render_template('admin/profile.html', admin=admin, stats=stats)


@admin_bp.route('/change-password', methods=['POST'])
@admin_required
def change_password():
    new_password     = request.form.get('new_password', '')
    confirm_password = request.form.get('confirm_password', '')

    # Validate confirmation FIRST – before any DB mutation
    if new_password != confirm_password:
        flash('Passwords do not match', 'danger')
        return redirect(url_for('admin.profile'))

    success, error = auth_service.change_password(
        user_id=current_admin_id(),
        current_password=request.form.get('current_password', ''),
        new_password=new_password,
    )
    if not success:
        flash(error, 'danger')
    else:
        flash('Password changed successfully!', 'success')
    return redirect(url_for('admin.profile'))


# Properties
@admin_bp.route('/properties')
@admin_required
def properties():
    aid        = current_admin_id()
    prop_list  = property_model.get_for_admin(aid)
    for p in prop_list:
        occupied = db.users.count_documents({
            'owner_admin_id': aid,
            'property_id':    p['_id'],
            'role':           'tenant',
            'is_active':      True,
        })
        p['occupied_units'] = occupied
        p['vacant_units']   = max(0, p.get('units_count', 0) - occupied)
    return render_template('admin/properties.html', properties=prop_list)


@admin_bp.route('/properties/add', methods=['POST'])
@admin_required
def add_property():
    aid           = current_admin_id()
    property_name = request.form.get('property_name', '').strip()
    address       = request.form.get('address', '').strip()
    property_type = request.form.get('property_type', '').strip()
    unit_type     = request.form.get('unit_type', '').strip()

    if not all([property_name, address, property_type, unit_type]):
        flash('All property fields are required', 'danger')
        return redirect(url_for('admin.properties'))

    try:
        units_count = int(request.form.get('units_count', 1))
        if units_count < 1:
            raise ValueError
    except (ValueError, TypeError):
        flash('Units count must be a positive number', 'danger')
        return redirect(url_for('admin.properties'))

    pid = property_model.insert_one({
        'owner_admin_id': aid,
        'property_name':  property_name,
        'address':        address,
        'property_type':  property_type,
        'unit_type':      unit_type,
        'units_count':    units_count,
    }).inserted_id

    # Auto-create meters for each unit
    for unit in range(1, units_count + 1):
        for mtype in ('water', 'electricity', 'gas'):
            meter_model.insert_one({
                'owner_admin_id': aid,
                'property_id':    pid,
                'meter_number':   generate_meter_number(mtype, property_name),
                'meter_type':     mtype,
                'unit_number':    f"{unit_type.title()} {unit}",
                'last_reading':   0,
                'is_assigned':    False,
            })
    flash('Property added!', 'success')
    return redirect(url_for('admin.properties'))


@admin_bp.route('/properties/<property_id>/edit', methods=['POST'])
@admin_required
def edit_property(property_id):
    aid = current_admin_id()
    prop = property_model.find_one({'_id': ObjectId(property_id), 'owner_admin_id': aid})
    if not prop:
        flash('Property not found', 'danger')
        return redirect(url_for('admin.properties'))

    property_name = request.form.get('property_name', '').strip()
    address       = request.form.get('address', '').strip()
    property_type = request.form.get('property_type', '').strip()

    if not all([property_name, address, property_type]):
        flash('All fields are required', 'danger')
        return redirect(url_for('admin.properties'))

    property_model.update_one(
        {'_id': ObjectId(property_id), 'owner_admin_id': aid},
        {'$set': {
            'property_name': property_name,
            'address':       address,
            'property_type': property_type,
        }},
    )
    flash(f'Property "{property_name}" updated!', 'success')
    return redirect(url_for('admin.properties'))


@admin_bp.route('/properties/<property_id>/delete', methods=['POST'])
@admin_required
def delete_property(property_id):
    aid  = current_admin_id()
    prop = property_model.find_one({'_id': ObjectId(property_id), 'owner_admin_id': aid})
    if not prop:
        flash('Property not found', 'danger')
        return redirect(url_for('admin.properties'))

    # Block deletion if any active tenants are assigned to this property
    active_tenants = db.users.count_documents({
        'owner_admin_id': aid,
        'property_id':    ObjectId(property_id),
        'role':           'tenant',
        'is_active':      True,
    })
    if active_tenants > 0:
        flash(
            f'Cannot delete — {active_tenants} active tenant(s) are still assigned to this property. '
            'Remove or reassign them first.', 'danger'
        )
        return redirect(url_for('admin.properties'))

    property_model.delete_one({'_id': ObjectId(property_id), 'owner_admin_id': aid})
    flash(f'Property "{prop.get("property_name","")}" deleted.', 'success')
    return redirect(url_for('admin.properties'))


# Tenants
@admin_bp.route('/tenants')
@admin_required
def tenants():
    aid         = current_admin_id()
    tenant_list = user_model.get_tenants(aid, active_only=False)
    # Build a dict of pending/partial invoices keyed by tenant _id (as string)
    tenant_invoices = {}
    for t in tenant_list:
        prop = property_model.find_by_id(t['property_id']) if t.get('property_id') else None
        t['property_name'] = prop['property_name'] if prop else 'N/A'
        pending = invoice_model.find_many(
            {'tenant_id': t['_id'], 'status': {'$in': ['pending', 'partial']}},
            sort=[('invoice_date', -1)]
        )
        tenant_invoices[str(t['_id'])] = list(pending)

    # Payment methods for the admin
    pay_methods = list(db.payment_methods.find({'owner_admin_id': aid, 'is_enabled': True}))

    return render_template('admin/tenants.html', tenants=tenant_list,
                           properties=property_model.get_for_admin(aid),
                           tenant_invoices=tenant_invoices,
                           pay_methods=pay_methods)


@admin_bp.route('/tenants/add', methods=['POST'])
@admin_required
def add_tenant():
    aid         = current_admin_id()
    email       = request.form.get('email', '').strip().lower()
    property_id = request.form.get('property_id', '').strip()
    unit_number = request.form.get('unit_number', '').strip()

    if not all([email, request.form.get('password'), request.form.get('full_name'),
                request.form.get('phone'), property_id, unit_number]):
        flash('All fields are required', 'danger')
        return redirect(url_for('admin.tenants'))

    if user_model.find_by_email(email):
        flash('Email already registered', 'danger')
        return redirect(url_for('admin.tenants'))

    try:
        property_oid = ObjectId(property_id)
    except Exception:
        flash('Invalid property selected', 'danger')
        return redirect(url_for('admin.tenants'))

    if not property_model.find_by_id(property_oid):
        flash('Property not found', 'danger')
        return redirect(url_for('admin.tenants'))

    try:
        rent = float(request.form.get('rent_amount', 0))
    except ValueError:
        flash('Invalid rent amount', 'danger')
        return redirect(url_for('admin.tenants'))

    result = user_model.create_tenant(
        email=email,
        password=request.form.get('password'),
        full_name=request.form.get('full_name'),
        phone=request.form.get('phone'),
        property_id=property_oid,
        unit_number=unit_number,
        rent_amount=rent,
        owner_admin_id=aid,
    )
    meter_model.assign_to_tenant(property_id, unit_number, result.inserted_id)

    # Email the tenant their login credentials
    from ..services.notification_service import notification_service
    login_url = url_for('auth.login', _external=True)
    notification_service.send_tenant_credentials(
        email=email,
        full_name=request.form.get('full_name'),
        password=request.form.get('password'),
        login_url=login_url,
    )

    flash(f'Tenant added with monthly rent of KES {rent:.2f}! Login credentials emailed to {email}.', 'success')
    return redirect(url_for('admin.tenants'))


@admin_bp.route('/tenants/<tenant_id>/delete', methods=['POST'])
@admin_required
def delete_tenant(tenant_id):
    aid    = current_admin_id()
    tenant = user_model.find_one({'_id': ObjectId(tenant_id), 'owner_admin_id': aid})
    if not tenant:
        flash('Tenant not found', 'danger')
        return redirect(url_for('admin.tenants'))
    meter_model.unassign_from_tenant(tenant_id)
    user_model.soft_delete(tenant_id)
    flash(f"Tenant {tenant['full_name']} removed.", 'success')
    return redirect(url_for('admin.tenants'))


@admin_bp.route('/tenants/<tenant_id>/update-rent', methods=['POST'])
@admin_required
def update_tenant_rent(tenant_id):
    try:
        rent = float(request.form.get('rent_amount', 0))
        user_model.update_one({'_id': ObjectId(tenant_id), 'owner_admin_id': current_admin_id()},
                              {'$set': {'rent_amount': rent}})
        flash('Rent updated!', 'success')
    except Exception:
        flash('Error updating rent', 'danger')
    return redirect(url_for('admin.tenants'))


@admin_bp.route('/tenants/<tenant_id>/update-details', methods=['POST'])
@admin_required
def update_tenant_details(tenant_id):
    """Update tenant personal info (name, phone, email, unit) and optionally rent."""
    aid    = current_admin_id()
    tenant = user_model.find_one({'_id': ObjectId(tenant_id), 'owner_admin_id': aid})
    if not tenant:
        flash('Tenant not found', 'danger')
        return redirect(url_for('admin.tenants'))

    full_name   = request.form.get('full_name', '').strip()
    phone       = request.form.get('phone', '').strip()
    email       = request.form.get('email', '').strip().lower()
    unit_number = request.form.get('unit_number', '').strip()

    if not full_name or not phone or not email:
        flash('Name, phone and email are required', 'warning')
        return redirect(url_for('admin.tenants'))

    # Check email uniqueness if changed
    if email != tenant.get('email', ''):
        existing = user_model.find_by_email(email)
        if existing and str(existing['_id']) != tenant_id:
            flash('Email already in use by another account', 'danger')
            return redirect(url_for('admin.tenants'))

    updates = {
        'full_name':   full_name,
        'phone':       phone,
        'email':       email,
        'unit_number': unit_number,
        'updated_at':  datetime.utcnow(),
    }
    try:
        rent = float(request.form.get('rent_amount', tenant.get('rent_amount', 0)))
        updates['rent_amount'] = rent
    except (ValueError, TypeError):
        pass

    user_model.update_one({'_id': ObjectId(tenant_id), 'owner_admin_id': aid},
                          {'$set': updates})
    flash(f"Tenant {full_name}'s details updated.", 'success')
    return redirect(url_for('admin.tenants'))


@admin_bp.route('/tenants/<tenant_id>/record-payment', methods=['POST'])
@admin_required
def record_payment_for_tenant(tenant_id):
    """Admin records / simulates a payment on behalf of a tenant."""
    aid    = current_admin_id()
    tenant = user_model.find_one({'_id': ObjectId(tenant_id), 'owner_admin_id': aid})
    if not tenant:
        flash('Tenant not found', 'danger')
        return redirect(url_for('admin.tenants'))

    invoice_id = request.form.get('invoice_id', '').strip()
    method     = request.form.get('payment_method', '').strip()
    simulate   = request.form.get('simulate', 'false') == 'true'

    try:
        amount = float(request.form.get('amount', 0))
        assert amount > 0
    except Exception:
        flash('Amount must be greater than 0', 'danger')
        return redirect(url_for('admin.tenants'))

    # Resolve invoice
    try:
        inv = invoice_model.find_one({'_id': ObjectId(invoice_id),
                                      'tenant_id': ObjectId(tenant_id)})
    except Exception:
        inv = None
    if not inv:
        flash('Invoice not found', 'danger')
        return redirect(url_for('admin.tenants'))

    if inv.get('status') == 'paid':
        flash('Invoice is already fully paid', 'warning')
        return redirect(url_for('admin.tenants'))

    method_cfg = db.payment_methods.find_one(
        {'owner_admin_id': aid, 'method_type': method, 'is_enabled': True})
    if not method_cfg:
        flash('Invalid payment method', 'danger')
        return redirect(url_for('admin.tenants'))

    pay_data = {
        'owner_admin_id':     aid,
        'tenant_id':          ObjectId(tenant_id),
        'invoice_id':         ObjectId(invoice_id),
        'invoice_number':     inv.get('invoice_number', ''),
        'tenant_name':        tenant.get('full_name', ''),
        'amount':             amount,
        'payment_method':     method,
        'payment_method_name': method_cfg.get('method_name', method),
        'status':             'pending',
        'recorded_by_admin':  True,
        'created_at':         datetime.utcnow(),
        'updated_at':         datetime.utcnow(),
    }

    notes = request.form.get('payment_notes', '').strip()
    if notes:
        pay_data['payment_notes'] = notes

    # Simulate M-Pesa if requested
    if simulate and method == 'mpesa':
        from ..helpers.mpesa_helper import simulate_mpesa_payment
        phone = tenant.get('phone', '')
        result = simulate_mpesa_payment(phone, amount, inv.get('invoice_number', ''))
        if result.get('success'):
            pay_data['mpesa_transaction_code'] = result.get('checkout_request_id', '')
            pay_data['phone_number']           = phone
            pay_data['simulated']              = True
            # Auto-verify simulated payments
            pay_data['status'] = 'verified'
            pay_data['verified_at'] = datetime.utcnow()
            db.payments.insert_one(pay_data)
            result2 = payment_service._apply_verified_payment(pay_data, pay_data['_id'])
            if result2.success:
                flash(
                    f"Simulated M-Pesa payment of KES {amount:,.2f} verified for "
                    f"{tenant['full_name']}. "
                    f"{'KES ' + str(result2.data.get('credit_amount',0)) + ' credited.' if result2.data.get('credit_amount',0) > 0 else ''}",
                    'success')
            else:
                flash(f'Payment recorded but verification error: {result2.error}', 'warning')
        else:
            flash(f"Simulation failed: {result.get('error','Unknown error')}", 'danger')
        return redirect(url_for('admin.tenants'))

    db.payments.insert_one(pay_data)
    flash(f"Payment of KES {amount:,.2f} recorded for {tenant['full_name']} — pending verification.",
          'success')
    return redirect(url_for('admin.tenants'))


@admin_bp.route('/meters')
@admin_required
def meters():
    aid        = current_admin_id()
    meter_list = meter_model.get_for_admin(aid)
    for m in meter_list:
        t = user_model.find_by_id(m['tenant_id']) if m.get('tenant_id') else None
        m['tenant_name'] = t['full_name'] if t else 'Vacant'
        p = property_model.find_by_id(m['property_id'])
        m['property_name'] = p['property_name'] if p else 'N/A'
    return render_template('admin/meters.html', meters=meter_list)


@admin_bp.route('/meters/reset/<meter_id>', methods=['POST'])
@admin_required
def reset_meter(meter_id):
    reason = request.form.get('reason', 'Manual reset by admin')
    result = meter_service.reset_meter(meter_id, current_admin_id(), reason)
    flash('Meter reset!' if result.success else result.error,
          'success' if result.success else 'danger')
    return redirect(url_for('admin.meters'))


@admin_bp.route('/readings')
@admin_required
def readings():
    aid          = current_admin_id()
    all_readings = list(db.readings.find({'owner_admin_id': aid}).sort('reading_date', -1))
    for r in all_readings:
        t = user_model.find_by_id(r.get('tenant_id')) if r.get('tenant_id') else None
        r['tenant_name'] = t['full_name'] if t else 'Unassigned'
        inv_id = r.get('invoice_id')
        if inv_id:
            inv = db.invoices.find_one({'_id': inv_id})
            if inv:
                r.update({
                    'invoice_status':  inv['status'],
                    'invoice_balance': inv.get('balance', 0),
                    'invoice_number':  inv['invoice_number'],
                    'invoice_doc_id':  str(inv['_id']),
                })
            else:
                r.update({'invoice_status': 'billed', 'invoice_balance': None,
                          'invoice_number': None, 'invoice_doc_id': None})
        else:
            r.update({'invoice_status': 'unbilled', 'invoice_balance': None,
                      'invoice_number': None, 'invoice_doc_id': None})
    return render_template('admin/readings.html', readings=all_readings,
                           meters=meter_model.get_assigned(aid))


@admin_bp.route('/readings/add', methods=['POST'])
@admin_required
def add_reading():
    meter_id = request.form.get('meter_id')
    try:
        current_reading = float(request.form.get('current_reading'))
    except (TypeError, ValueError):
        flash('Invalid reading value', 'danger')
        return redirect(url_for('admin.readings'))

    result = meter_service.record_reading(
        meter_id=meter_id,
        current_reading=current_reading,
        admin_id=current_admin_id(),
    )
    if not result.success:
        flash(result.error, 'danger')
        return redirect(url_for('admin.readings'))

    if result.error:
        flash(result.error, 'warning')

    # Auto-generate invoice immediately for this reading
    meter = meter_model.find_by_id(meter_id)
    if meter and meter.get('tenant_id'):
        from ..services.invoice_service import generate_invoice_for_reading
        # get the reading we just inserted (latest for this meter)
        reading_doc = db.readings.find_one(
            {'meter_id': ObjectId(str(meter_id))},
            sort=[('reading_date', -1)],
        )
        if reading_doc:
            inv_num, inv_id = generate_invoice_for_reading(
                reading_doc, meter, current_admin_id())
            if inv_num:
                flash(f'Reading recorded and invoice {inv_num} updated.', 'success')
            else:
                flash('Reading recorded! No invoice generated (no billable consumption).', 'success')
        else:
            flash('Reading recorded!', 'success')
    else:
        flash('Reading recorded!', 'success')

    return redirect(url_for('admin.readings'))


#  Rates
@admin_bp.route('/rates', methods=['GET', 'POST'])
@admin_required
def rates():
    aid = current_admin_id()
    if request.method == 'POST':
        for utype in ('water', 'electricity', 'gas'):
            db.rates.update_one(
                {'owner_admin_id': aid, 'utility_type': utype},
                {'$set': {'rate_per_unit': float(request.form.get(f'{utype}_rate', 50))}},
                upsert=True,
            )
        flash('Rates updated!', 'success')
        return redirect(url_for('admin.rates'))

    rate_list = list(db.rates.find({'owner_admin_id': aid}))
    if not rate_list:
        defaults = [{'owner_admin_id': aid, 'utility_type': t, 'rate_per_unit': r, 'currency': 'KES'}
                    for t, r in (('water', 50.0), ('electricity', 20.0), ('gas', 100.0))]
        db.rates.insert_many(defaults)
        rate_list = defaults
    return render_template('admin/rates.html', rates=rate_list)


# Invoices
@admin_bp.route('/invoices')
@admin_required
def invoices():
    aid      = current_admin_id()
    inv_list = invoice_model.get_for_admin(aid)
    for inv in inv_list:
        t = user_model.find_by_id(inv['tenant_id'])
        inv['tenant_name'] = t['full_name'] if t else 'Unknown'
    return render_template('admin/invoices.html', invoices=inv_list, now=datetime.now())


@admin_bp.route('/invoices/generate', methods=['POST'])
@admin_required
def generate_invoices():
    aid           = current_admin_id()
    itype         = request.form.get('invoice_type', 'both')
    current_month = datetime.utcnow().strftime('%Y%m')
    generated = skipped = errors = 0

    for tenant in db.users.find({'owner_admin_id': aid, 'role': 'tenant', 'is_active': True}):
        if duplicate_exists(aid, tenant['_id'], current_month, itype):
            skipped += 1
            continue
        try:
            cnt = generate_for_tenant(tenant, aid, itype)
            generated += cnt if cnt else 0
            skipped   += 0 if cnt else 1
        except Exception as e:
            errors += 1
            logger.error("Invoice generation failed for tenant %s: %s",
                         tenant.get('_id'), e, exc_info=True)

    msg = f'{generated} invoice(s) generated. {skipped} skipped.'
    if errors:
        msg += f' {errors} error(s) – check logs.'
    flash(msg, 'success' if not errors else 'warning')
    return redirect(url_for('admin.invoices'))


@admin_bp.route('/invoices/selective', methods=['GET', 'POST'])
@admin_required
def selective_invoices():
    aid = current_admin_id()
    if request.method == 'POST':
        itype = request.form.get('invoice_type', 'both')
        ids   = request.form.getlist('tenant_ids')
        if not ids:
            flash('Select at least one tenant', 'warning')
            return redirect(url_for('admin.selective_invoices'))

        current_month = datetime.utcnow().strftime('%Y%m')
        generated = skipped = errors = 0
        for tid in ids:
            try:
                tenant = user_model.find_one({'_id': ObjectId(tid), 'owner_admin_id': aid})
            except Exception:
                errors += 1
                continue
            if not tenant:
                continue
            if duplicate_exists(aid, tenant['_id'], current_month, itype):
                skipped += 1
                continue
            try:
                cnt = generate_for_tenant(tenant, aid, itype)
                generated += cnt if cnt else 0
                skipped   += 0 if cnt else 1
            except Exception as e:
                errors += 1
                logger.error("Selective invoice error for %s: %s", tid, e, exc_info=True)

        if generated:
            flash(f'{generated} invoice(s) generated!', 'success')
        if skipped:
            flash(f'{skipped} tenant(s) skipped.', 'warning')
        if errors:
            flash(f'{errors} error(s) – check logs.', 'danger')
        return redirect(url_for('admin.invoices'))

    billing_start = datetime(datetime.utcnow().year, datetime.utcnow().month, 1)
    tenant_list   = user_model.get_tenants(aid)
    for t in tenant_list:
        p = property_model.find_by_id(t['property_id']) if t.get('property_id') else None
        t['property_name']  = p['property_name'] if p else 'N/A'
        t['meters_count']   = meter_model.count({'tenant_id': t['_id']})
        t['has_readings']   = bool(db.readings.find_one({
            'meter_id': {'$in': [m['_id'] for m in meter_model.get_for_tenant(t['_id'])]},
            'reading_date': {'$gte': billing_start},
        })) or t.get('rent_amount', 0) > 0
    return render_template('admin/selective_invoices.html', tenants=tenant_list)


@admin_bp.route('/invoice/<invoice_id>')
@admin_required
def invoice_detail(invoice_id):
    aid = current_admin_id()
    inv = invoice_model.find_one({'_id': ObjectId(invoice_id), 'owner_admin_id': aid})
    if not inv:
        flash('Invoice not found', 'danger')
        return redirect(url_for('admin.invoices'))
    tenant   = user_model.find_by_id(inv['tenant_id'])
    prop     = property_model.find_by_id(inv['property_id']) if inv.get('property_id') else None
    payments = payment_model.find_many({'invoice_id': ObjectId(invoice_id)},
                                       sort=[('created_at', -1)])
    return render_template('admin/invoice_detail.html', invoice=inv, tenant=tenant,
                           property=prop, payments=payments, now=datetime.now())


@admin_bp.route('/invoice/<invoice_id>/export')
@admin_required
def export_invoice_pdf(invoice_id):
    aid = current_admin_id()
    inv = invoice_model.find_one({'_id': ObjectId(invoice_id), 'owner_admin_id': aid})
    if not inv:
        flash('Invoice not found', 'danger')
        return redirect(url_for('admin.invoices'))
    tenant   = user_model.find_by_id(inv['tenant_id'])
    prop     = property_model.find_by_id(inv['property_id']) if inv.get('property_id') else None
    filename = f"{inv['invoice_number']}.pdf"
    filepath = os.path.join(current_app.config['EXPORT_FOLDER'], filename)
    from ..helpers.pdf_helper import generate_invoice_pdf
    generate_invoice_pdf(inv, tenant, prop, filepath)
    return send_file(filepath, as_attachment=True, download_name=filename,
                     mimetype='application/pdf')


@admin_bp.route('/invoices/followup')
@admin_required
def invoices_followup():
    aid      = current_admin_id()
    inv_list = list(db.invoices.find(
        {'owner_admin_id': aid, 'marked_for_followup': True, 'balance': {'$gt': 0}}
    ).sort('followup_date', -1))
    for inv in inv_list:
        t = user_model.find_by_id(inv['tenant_id'])
        inv.update({
            'tenant_name':  t['full_name'] if t else 'N/A',
            'tenant_phone': t['phone']     if t else 'N/A',
            'tenant_email': t['email']     if t else 'N/A',
        })
    return render_template('admin/invoices_followup.html', invoices=inv_list,
                           now=datetime.utcnow())


#  Payments
@admin_bp.route('/payments')
@admin_required
def payments():
    aid      = current_admin_id()
    pay_list = payment_model.get_for_admin(aid)
    for p in pay_list:
        t = user_model.find_by_id(p['tenant_id'])
        p['tenant_name'] = t['full_name'] if t else 'Unknown'
        inv = invoice_model.find_by_id(p['invoice_id'])
        p['invoice_number'] = inv['invoice_number'] if inv else 'N/A'
    return render_template('admin/payments.html', payments=pay_list)


@admin_bp.route('/payments/verify/<payment_id>', methods=['POST'])
@admin_required
def verify_payment(payment_id):
    result = payment_service.verify_payment(payment_id, current_admin_id())
    if result.success:
        data = result.data
        if data.get('credit_amount', 0) > 0:
            flash(f"Verified! KES {data['credit_amount']:.2f} overpayment credited.", 'success')
        elif data.get('status') == 'paid':
            flash('Payment verified! Invoice fully paid.', 'success')
        else:
            flash(f"Payment verified! Balance: KES {data.get('new_balance', 0):.2f}", 'success')
    else:
        flash(result.error, 'danger')
    return redirect(url_for('admin.payments'))


@admin_bp.route('/payment/<payment_id>/receipt')
@admin_required
def view_payment_receipt(payment_id):
    aid     = current_admin_id()
    payment = payment_model.find_one({'_id': ObjectId(payment_id), 'owner_admin_id': aid})
    if payment and payment.get('receipt_filename'):
        filepath = os.path.join(current_app.config['UPLOAD_FOLDER'],
                                payment['receipt_filename'])
        if os.path.exists(filepath):
            return send_file(filepath)
    flash('Receipt not found', 'danger')
    return redirect(url_for('admin.payments'))


@admin_bp.route('/payment-settings', methods=['GET', 'POST'])
@admin_required
def payment_settings():
    aid = current_admin_id()
    if request.method == 'POST':
        method_id  = request.form.get('method_id')
        is_enabled = request.form.get('is_enabled') == 'true'
        if not is_enabled:
            enabled_count = db.payment_methods.count_documents({
                'owner_admin_id': aid, 'is_enabled': True,
                '_id': {'$ne': ObjectId(method_id)},
            })
            if enabled_count == 0:
                flash('Cannot disable all payment methods!', 'danger')
                return redirect(url_for('admin.payment_settings'))
        db.payment_methods.update_one(
            {'_id': ObjectId(method_id), 'owner_admin_id': aid},
            {'$set': {
                'is_enabled':      is_enabled,
                'prompt_message':  request.form.get('prompt_message', '').strip(),
                'instructions':    request.form.get('instructions', '').strip(),
            }},
        )
        flash('Payment method updated!', 'success')
        return redirect(url_for('admin.payment_settings'))

    user_model.ensure_payment_methods(aid)
    return render_template('admin/payment_settings.html',
                           payment_methods=list(db.payment_methods.find({'owner_admin_id': aid})))


@admin_bp.route('/payment-deadline-settings', methods=['GET', 'POST'])
@admin_required
def configure_payment_deadline():
    aid = current_admin_id()
    if request.method == 'POST':
        try:
            db.payment_settings.update_one(
                {'owner_admin_id': aid},
                {'$set': {
                    'utility_deadline_days':    int(request.form.get('utility_deadline_days', 0)),
                    'utility_deadline_hours':   int(request.form.get('utility_deadline_hours', 0)),
                    'utility_deadline_minutes': int(request.form.get('utility_deadline_minutes', 0)),
                    'reminder_days':            int(request.form.get('reminder_days', 5)),
                }},
                upsert=True,
            )
            flash('Deadline settings updated!', 'success')
        except ValueError:
            flash('Invalid input', 'danger')
        return redirect(url_for('admin.configure_payment_deadline'))

    settings = db.payment_settings.find_one({'owner_admin_id': aid}) or {
        'utility_deadline_days': 0, 'utility_deadline_hours': 0,
        'utility_deadline_minutes': 0, 'reminder_days': 5,
    }
    return render_template('admin/payment_deadline_settings.html', settings=settings)


@admin_bp.route('/send-payment-reminders', methods=['POST'])
@admin_required
def send_payment_reminders():
    aid = current_admin_id()

    # Snapshot the invoice list synchronously (fast DB read), then send in background
    invoices_to_remind = list(db.invoices.find({
        'owner_admin_id': aid, 'balance': {'$gt': 0},
        'status': {'$in': ['pending', 'partial', 'overdue']},
    }))

    import threading
    app_ctx = current_app._get_current_object()

    def _do_reminders():
        with app_ctx.app_context():
            sent = 0
            for inv in invoices_to_remind:
                tenant = user_model.find_by_id(inv['tenant_id'])
                if not tenant:
                    continue
                due  = inv.get('due_date')
                days = (due - datetime.utcnow()).days if due else 0
                try:
                    if days < 0:
                        notification_service.send_overdue_notice(
                            tenant['email'], tenant['full_name'],
                            inv['invoice_number'], f"{inv['balance']:.2f}", abs(days))
                        db.invoices.update_one({'_id': inv['_id']},
                                               {'$set': {'status': 'overdue'}})
                    else:
                        notification_service.send_payment_reminder(
                            tenant['email'], tenant['full_name'],
                            inv['invoice_number'], f"{inv['balance']:.2f}",
                            due.strftime('%B %d, %Y') if due else 'N/A')
                    db.payment_reminders.insert_one({
                        'owner_admin_id': aid, 'invoice_id': inv['_id'],
                        'tenant_id': inv['tenant_id'], 'sent_at': datetime.utcnow(),
                        'reminder_type': 'overdue' if days < 0 else 'upcoming',
                    })
                    sent += 1
                except Exception:
                    pass
            logger.info("Payment reminders dispatched: %d", sent)

    threading.Thread(target=_do_reminders, daemon=True).start()
    flash(f'Sending reminders to {len(invoices_to_remind)} tenant(s) in the background.', 'success')
    return redirect(url_for('admin.invoices'))


@admin_bp.route('/payment-reminders')
@admin_required
def view_payment_reminders():
    aid       = current_admin_id()
    reminders = list(db.payment_reminders.find({'owner_admin_id': aid}).sort('sent_at', -1).limit(100))
    for r in reminders:
        inv  = db.invoices.find_one({'_id': r['invoice_id']})
        t    = user_model.find_by_id(r['tenant_id'])
        r['invoice_number'] = inv['invoice_number'] if inv else 'N/A'
        r['tenant_name']    = t['full_name'] if t else 'N/A'
    return render_template('admin/payment_reminders.html', reminders=reminders)


# ── Notices ───────────────────────────────────────────────────────────────────────

@admin_bp.route('/notices')
@admin_required
def notices():
    aid         = current_admin_id()
    notice_list = list(db.notices.find({'owner_admin_id': aid}).sort('created_at', -1))
    for n in notice_list:
        if n.get('recipient_type') == 'all':
            n['recipient_count'] = user_model.count(
                {'owner_admin_id': aid, 'role': 'tenant', 'is_active': True})
        elif n.get('recipient_type') == 'selected':
            n['recipient_count'] = len(n.get('recipient_ids', []))
        else:
            n['recipient_count'] = user_model.count(
                {'owner_admin_id': aid, 'role': 'tenant',
                 'property_id': n.get('property_id'), 'is_active': True})
    return render_template('admin/notices.html', notices=notice_list)


@admin_bp.route('/notices/new', methods=['GET', 'POST'])
@admin_required
def create_notice():
    aid = current_admin_id()
    if request.method == 'POST':
        title   = request.form.get('title', '').strip()
        message = request.form.get('message', '').strip()
        if not title or not message:
            flash('Title and message are required', 'warning')
            return redirect(url_for('admin.create_notice'))

        recipient_type = request.form.get('recipient_type', 'all')
        send_email     = request.form.get('send_email') == 'true'
        priority       = request.form.get('priority', 'normal')

        if recipient_type == 'all':
            recipients = user_model.get_tenants(aid)
        elif recipient_type == 'selected':
            ids        = [ObjectId(i) for i in request.form.getlist('tenant_ids')]
            recipients = list(db.users.find({'_id': {'$in': ids}, 'owner_admin_id': aid}))
        else:
            pid        = ObjectId(request.form.get('property_id', ''))
            recipients = list(db.users.find(
                {'owner_admin_id': aid, 'role': 'tenant',
                 'property_id': pid, 'is_active': True}))

        if not recipients:
            flash('No recipients found', 'warning')
            return redirect(url_for('admin.create_notice'))

        notice_data = {
            'owner_admin_id': aid, 'title': title, 'message': message,
            'priority': priority, 'recipient_type': recipient_type,
            'send_email': send_email, 'created_at': datetime.utcnow(),
            'created_by': session.get('full_name'),
        }
        if recipient_type == 'selected':
            notice_data['recipient_ids'] = [r['_id'] for r in recipients]
        elif recipient_type == 'property':
            notice_data['property_id'] = pid

        notice_id = db.notices.insert_one(notice_data).inserted_id

        # Create in-app notifications synchronously (fast DB writes),
        # then send emails in a background thread so the response is instant.
        for r in recipients:
            notification_service.create_in_app_notification(
                aid, r['_id'], notice_id, title, message, priority)

        if send_email:
            import threading
            app_ctx = current_app._get_current_object()
            recipients_snapshot = list(recipients)  # copy before thread starts

            def _send_notice_emails():
                with app_ctx.app_context():
                    for r in recipients_snapshot:
                        notification_service.send_notice_email(
                            r['email'], r['full_name'], title, message, priority)

            threading.Thread(target=_send_notice_emails, daemon=True).start()

        flash(f'Notice sent to {len(recipients)} tenant(s)!', 'success')
        return redirect(url_for('admin.notices'))

    tenant_list = user_model.get_tenants(aid)
    for t in tenant_list:
        p = property_model.find_by_id(t['property_id']) if t.get('property_id') else None
        t['property_name'] = p['property_name'] if p else 'N/A'
    return render_template('admin/create_notice.html', tenants=tenant_list,
                           properties=property_model.get_for_admin(aid))


@admin_bp.route('/notices/<notice_id>/delete', methods=['POST'])
@admin_required
def delete_notice(notice_id):
    aid = current_admin_id()
    db.notices.delete_one({'_id': ObjectId(notice_id), 'owner_admin_id': aid})
    db.notifications.delete_many({'notice_id': ObjectId(notice_id)})
    flash('Notice deleted', 'success')
    return redirect(url_for('admin.notices'))
