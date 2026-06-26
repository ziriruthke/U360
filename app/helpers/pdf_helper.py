"""
PDF generation utility.
Functionss:
  - Build a formatted PDF for an invoice.
  - Save the file to storage/invoices/.
  - Return the file path.

"""
from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.platypus import (SimpleDocTemplate, Table, TableStyle,
                                 Paragraph, Spacer)
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import inch
from reportlab.lib.enums import TA_CENTER
import logging

logger = logging.getLogger(__name__)

# Brand colour used throughout the PDF
BRAND_COLOR = colors.HexColor('#667eea')


def generate_invoice_pdf(invoice, tenant, prop, filepath):
    """
    Build and save an invoice PDF.
    """
    doc   = SimpleDocTemplate(filepath, pagesize=letter)
    story = []
    styles = getSampleStyleSheet()

    title_style = ParagraphStyle(
        'Title', parent=styles['Heading1'],
        fontSize=22, textColor=BRAND_COLOR,
        spaceAfter=20, alignment=TA_CENTER,
    )
    heading_style = ParagraphStyle(
        'Heading', parent=styles['Heading2'],
        fontSize=13, textColor=BRAND_COLOR, spaceAfter=10,
    )

    # Header
    story.append(Paragraph("<b>Utility360</b>", title_style))
    story.append(Spacer(1, 0.2 * inch))

    # Invoice & tenant info
    inv_info = [
        ['Invoice Number:',  invoice.get('invoice_number', 'N/A')],
        ['Invoice Date:',    _fmt_date(invoice.get('invoice_date'))],
        ['Due Date:',        _fmt_date(invoice.get('due_date'))],
        ['Status:',          invoice.get('status', '').upper()],
    ]
    tenant_info = [
        ['Bill To:', ''],
        ['Name:',    tenant.get('full_name', 'N/A') if tenant else 'N/A'],
        ['Unit:',    tenant.get('unit_number', 'N/A') if tenant else 'N/A'],
        ['Property:', prop.get('property_name', 'N/A') if prop else 'N/A'],
    ]
    combined = []
    for i in range(max(len(inv_info), len(tenant_info))):
        left  = inv_info[i]    if i < len(inv_info)    else ['', '']
        right = tenant_info[i] if i < len(tenant_info) else ['', '']
        combined.append(left + [''] + right)

    info_table = Table(combined, colWidths=[1.5 * inch, 2 * inch,
                                            0.5 * inch, 1.5 * inch, 2 * inch])
    info_table.setStyle(TableStyle([
        ('FONTNAME',  (0, 0), (0, -1), 'Helvetica-Bold'),
        ('FONTNAME',  (3, 0), (3, -1), 'Helvetica-Bold'),
        ('FONTSIZE',  (0, 0), (-1, -1), 10),
        ('TEXTCOLOR', (0, 0), (0, -1), BRAND_COLOR),
        ('TEXTCOLOR', (3, 0), (3, -1), BRAND_COLOR),
    ]))
    story.append(info_table)
    story.append(Spacer(1, 0.3 * inch))

    # Line items
    story.append(Paragraph("<b>Invoice Details</b>", heading_style))
    rows = [['Description', 'Consumption', 'Rate (KES)', 'Amount (KES)']]
    for item in invoice.get('line_items', []):
        consumption = item.get('consumption', 1)
        cons_label  = f"{consumption:.2f} units" if item.get('type') != 'rent' else '1 month'
        rows.append([
            item.get('description', ''),
            cons_label,
            f"{item.get('rate', 0):.2f}",
            f"{item.get('amount', 0):.2f}",
        ])

    line_table = Table(rows, colWidths=[3 * inch, 1.5 * inch, 1.5 * inch, 1.5 * inch])
    line_table.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), BRAND_COLOR),
        ('TEXTCOLOR',  (0, 0), (-1, 0), colors.whitesmoke),
        ('ALIGN',      (0, 0), (-1, 0), 'CENTER'),
        ('FONTNAME',   (0, 0), (-1, 0), 'Helvetica-Bold'),
        ('FONTSIZE',   (0, 0), (-1, 0), 11),
        ('BACKGROUND', (0, 1), (-1, -1), colors.beige),
        ('ALIGN',      (1, 1), (-1, -1), 'RIGHT'),
        ('FONTSIZE',   (0, 1), (-1, -1), 10),
        ('TOPPADDING', (0, 1), (-1, -1), 6),
        ('BOTTOMPADDING', (0, 1), (-1, -1), 6),
        ('GRID',       (0, 0), (-1, -1), 1, colors.black),
    ]))
    story.append(line_table)
    story.append(Spacer(1, 0.2 * inch))

    # Totals
    subtotal = invoice.get('subtotal', 0)
    tax      = invoice.get('tax_amount', 0)
    total    = invoice.get('total_amount', subtotal)
    balance  = invoice.get('balance', total)

    totals = [
        ['Subtotal:',     f'KES {subtotal:.2f}'],
        ['Tax:',          f'KES {tax:.2f}'],
        ['Total Amount:', f'KES {total:.2f}'],
        ['Balance Due:',  f'KES {balance:.2f}'],
    ]
    totals_table = Table(totals, colWidths=[5.5 * inch, 2 * inch])
    totals_table.setStyle(TableStyle([
        ('ALIGN',     (0, 0), (-1, -1), 'RIGHT'),
        ('FONTNAME',  (0, 0), (-1, -1), 'Helvetica-Bold'),
        ('FONTSIZE',  (0, 0), (-1, -1), 11),
        ('TEXTCOLOR', (0, -1), (-1, -1), colors.HexColor('#dc3545')),
        ('FONTSIZE',  (0, -1), (-1, -1), 13),
        ('LINEABOVE', (0, -1), (-1, -1), 2, BRAND_COLOR),
        ('TOPPADDING', (0, 0), (-1, -1), 7),
    ]))
    story.append(totals_table)
    story.append(Spacer(1, 0.3 * inch))

    # Footer
    footer_style = ParagraphStyle(
        'Footer', parent=styles['Normal'],
        fontSize=9, textColor=colors.HexColor('#666666'), alignment=TA_CENTER,
    )
    story.append(Paragraph(
        "Thank you for your business!<br/>"
        "Questions? Contact support@utility360.com",
        footer_style,
    ))

    doc.build(story)
    logger.info("Invoice PDF saved: %s", filepath)
    return filepath


def _fmt_date(dt):
    """Format a datetime object as 'Month DD, YYYY', or 'N/A' if missing."""
    if not dt:
        return 'N/A'
    try:
        return dt.strftime('%B %d, %Y')
    except Exception:
        return str(dt)
