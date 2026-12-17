import uuid
from decimal import Decimal

from django.db.models import Q, Sum
from django.utils import timezone

from .models import CashBookDay, CashBookEntry, Consignment, ImportedInvoice


def new_lr_reference():
    while True:
        number = f"LR-{timezone.localdate():%Y%m%d}-{uuid.uuid4().hex[:8].upper()}"
        if not Consignment.objects.filter(awb_number=number).exists():
            return number


def latest_imported_invoice_for_lr(lr_number):
    return (
        ImportedInvoice.objects.filter(lr_number__iexact=lr_number)
        .order_by("-batch__uploaded_at", "-batch_id", "-row_number", "-id")
        .first()
    )


def invoice_payment_details(invoice):
    paid = invoice.paid_flag or (
        invoice.to_pay <= 0 and invoice.paid_amount > 0
    )
    if paid:
        bill_amount = Decimal("0.00")
        status = "Already Paid"
    else:
        bill_amount = invoice.to_pay if invoice.to_pay > 0 else max(
            invoice.invoice_total - invoice.paid_amount, Decimal("0.00")
        )
        status = (
            f"Balance Due: {bill_amount:,.2f}"
            if bill_amount > 0
            else "No balance due"
        )
    return {
        "bill_amount": bill_amount,
        "credit": bill_amount > 0,
        "paid": paid,
        "status": status,
    }


def invoice_payment_for_lr(lr_number):
    invoice = latest_imported_invoice_for_lr(lr_number)
    return invoice_payment_details(invoice) if invoice else None


def apply_imported_invoice_payment(item):
    invoice = latest_imported_invoice_for_lr(item.awb_number)
    if not invoice:
        return None
    payment = invoice_payment_details(invoice)
    item.paid = payment["paid"]
    item.credit = payment["credit"]
    item.bill_amount = payment["bill_amount"]
    Consignment.objects.filter(pk=item.pk).update(
        paid=item.paid,
        credit=item.credit,
        bill_amount=item.bill_amount,
    )
    return payment


def new_cashbook_voucher():
    while True:
        voucher = f"CB-{timezone.localdate():%Y%m%d}-{uuid.uuid4().hex[:6].upper()}"
        if not CashBookEntry.objects.filter(voucher_no=voucher).exists():
            return voucher


def cashbook_net(entries):
    totals = entries.aggregate(
        receipts=Sum(
            "amount", filter=Q(entry_type=CashBookEntry.RECEIPT)
        ),
        payments=Sum(
            "amount", filter=Q(entry_type=CashBookEntry.PAYMENT)
        ),
    )
    return (totals["receipts"] or Decimal("0.00")) - (
        totals["payments"] or Decimal("0.00")
    )


def cashbook_opening_balance(selected_date):
    previous = CashBookDay.objects.filter(
        cash_date__lt=selected_date
    ).order_by("-cash_date").first()
    if previous:
        if previous.counted_at:
            balance = Decimal(previous.cash_counted)
            balance += cashbook_net(
                CashBookEntry.objects.filter(
                    entry_date=previous.cash_date,
                    created_at__gt=previous.counted_at,
                )
            )
        else:
            balance = previous.opening_balance + cashbook_net(
                CashBookEntry.objects.filter(entry_date=previous.cash_date)
            )
        balance += cashbook_net(
            CashBookEntry.objects.filter(
                entry_date__gt=previous.cash_date,
                entry_date__lt=selected_date,
            )
        )
        return balance
    return cashbook_net(
        CashBookEntry.objects.filter(entry_date__lt=selected_date)
    )


def get_cashbook_day(selected_date):
    day, _ = CashBookDay.objects.get_or_create(
        cash_date=selected_date,
        defaults={"opening_balance": cashbook_opening_balance(selected_date)},
    )
    if not day.counted_at:
        opening_balance = cashbook_opening_balance(selected_date)
        if day.opening_balance != opening_balance:
            day.opening_balance = opening_balance
            day.save(update_fields=["opening_balance"])
    return day


def cashbook_daily_data(selected_date, day, count_form=None):
    items = list(
        CashBookEntry.objects.filter(entry_date=selected_date)
        .select_related("created_by")
        .order_by("created_at", "id")
    )
    receipts = sum(
        (
            item.amount
            for item in items
            if item.entry_type == CashBookEntry.RECEIPT
        ),
        Decimal("0.00"),
    )
    payments = sum(
        (
            item.amount
            for item in items
            if item.entry_type == CashBookEntry.PAYMENT
        ),
        Decimal("0.00"),
    )
    running_balance = day.opening_balance
    for item in items:
        running_balance += (
            item.amount
            if item.entry_type == CashBookEntry.RECEIPT
            else -item.amount
        )
        item.running_balance = running_balance
    counted_cash = Decimal(day.cash_counted) if day.counted_at else None
    denominations = (
        (500, "notes_500", "notes"),
        (200, "notes_200", "notes"),
        (100, "notes_100", "notes"),
        (50, "notes_50", "notes"),
        (20, "notes_20", "notes"),
        (10, "notes_10", "notes"),
        (5, "notes_5", "coins / notes"),
        (2, "notes_2", "coins"),
        (1, "notes_1", "coins"),
    )
    denomination_rows = [
        {
            "value": value,
            "unit": unit,
            "field": count_form[field_name] if count_form else None,
            "count": getattr(day, field_name),
            "total": value * getattr(day, field_name),
        }
        for value, field_name, unit in denominations
    ]
    return {
        "items": items,
        "selected_date": selected_date,
        "day": day,
        "opening_balance": day.opening_balance,
        "receipts": receipts,
        "payments": payments,
        "expected_balance": running_balance,
        "counted_cash": counted_cash,
        "cash_variance": counted_cash - running_balance
        if counted_cash is not None
        else None,
        "has_cash_count": counted_cash is not None,
        "has_cash_variance": counted_cash is not None
        and counted_cash != running_balance,
        "counted_at": day.counted_at,
        "denomination_rows": denomination_rows,
    }


