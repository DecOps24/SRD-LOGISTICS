import uuid
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from .models import (
    Account,
    CashBookEntry,
    Employee,
    JournalEntry,
    JournalLine,
    PayrollLine,
    PayrollPayment,
    PayrollRun,
)
from .services import get_cashbook_day, new_cashbook_voucher


def _new_journal_number(prefix):
    while True:
        number = (
            f"{prefix}-{timezone.localdate():%Y%m%d}-"
            f"{uuid.uuid4().hex[:8].upper()}"
        )
        if not JournalEntry.objects.filter(entry_no=number).exists():
            return number


def _employee_rate(employee):
    if employee.pay_basis == Employee.MONTHLY:
        rate = employee.monthly_salary
    else:
        rate = employee.daily_rate
    if rate <= 0:
        raise ValidationError(
            f"{employee.employee_code} has no positive configured pay rate."
        )
    return rate


def _create_payroll_line(run, employee):
    return PayrollLine.objects.create(
        run=run,
        employee=employee,
        employee_code=employee.employee_code,
        employee_name=employee.name,
        pay_basis=employee.pay_basis,
        rate_snapshot=_employee_rate(employee),
    )


@transaction.atomic
def create_payroll_run(period_start, expense_account, payable_account, user):
    if not expense_account.is_active or expense_account.account_type != Account.EXPENSE:
        raise ValidationError("Select an active salary expense account.")
    if not payable_account.is_active or payable_account.account_type != Account.LIABILITY:
        raise ValidationError("Select an active salary payable account.")

    run = PayrollRun.objects.create(
        period_start=period_start,
        expense_account=expense_account,
        payable_account=payable_account,
        created_by=user,
    )
    employees = Employee.objects.filter(is_active=True).order_by(
        "name", "employee_code"
    )
    for employee in employees:
        _create_payroll_line(run, employee)
    return run


@transaction.atomic
def add_missing_payroll_employees(run_id):
    run = PayrollRun.objects.select_for_update().get(pk=run_id)
    if run.status != PayrollRun.DRAFT:
        raise ValidationError("Employees cannot be added to a posted payroll run.")

    existing_ids = PayrollLine.objects.filter(run=run).values_list(
        "employee_id", flat=True
    )
    employees = Employee.objects.filter(is_active=True).exclude(
        pk__in=existing_ids
    ).order_by("name", "employee_code")
    new_lines = []
    for employee in employees:
        new_lines.append(_create_payroll_line(run, employee))
    return len(new_lines)


@transaction.atomic
def post_payroll_run(run_id, user):
    run = (
        PayrollRun.objects.select_for_update()
        .select_related("expense_account", "payable_account")
        .get(pk=run_id)
    )
    if run.status != PayrollRun.DRAFT:
        raise ValidationError("This payroll run has already been posted.")
    if run.period_start > timezone.localdate().replace(day=1):
        raise ValidationError("A future payroll period cannot be posted.")
    if (
        not run.expense_account.is_active
        or run.expense_account.account_type != Account.EXPENSE
    ):
        raise ValidationError("The salary expense account is no longer active.")
    if (
        not run.payable_account.is_active
        or run.payable_account.account_type != Account.LIABILITY
    ):
        raise ValidationError("The salary payable account is no longer active.")

    lines = list(
        PayrollLine.objects.select_for_update().filter(
            run=run,
            include_in_payroll=True,
        )
    )
    total = sum(
        (line.gross_amount for line in lines),
        Decimal("0.00"),
    )
    if not lines or total <= 0:
        raise ValidationError(
            "Add employees and enter payable days for daily-wage employees before posting."
        )

    journal = JournalEntry.objects.create(
        entry_no=_new_journal_number("SAL"),
        entry_date=run.period_start,
        narration=f"Salary payroll - {run.period_start:%B %Y}",
        posted=True,
    )
    JournalLine.objects.create(
        journal=journal,
        account=run.expense_account,
        debit=total,
        credit=Decimal("0.00"),
    )
    JournalLine.objects.create(
        journal=journal,
        account=run.payable_account,
        debit=Decimal("0.00"),
        credit=total,
    )
    run.status = PayrollRun.POSTED
    run.journal_entry = journal
    run.posted_by = user
    run.posted_at = timezone.now()
    run.save(
        update_fields=["status", "journal_entry", "posted_by", "posted_at"]
    )
    return run


@transaction.atomic
def record_payroll_payment(
    line_id,
    *,
    amount,
    payment_date,
    method,
    payment_account,
    reference,
    user,
    expected_version=None,
):
    line = (
        PayrollLine.objects.select_for_update()
        .select_related("run", "employee")
        .get(pk=line_id)
    )
    run = PayrollRun.objects.select_for_update().get(pk=line.run_id)
    payable_account = Account.objects.select_for_update().get(
        pk=run.payable_account_id
    )
    account = Account.objects.select_for_update().get(pk=payment_account.pk)

    if run.status != PayrollRun.POSTED:
        raise ValidationError("Post the payroll run before recording payments.")
    if (
        not payable_account.is_active
        or payable_account.account_type != Account.LIABILITY
    ):
        raise ValidationError("The salary payable account is no longer active.")
    if not line.include_in_payroll:
        raise ValidationError("This employee is excluded from the payroll run.")
    if method not in dict(PayrollPayment.PAYMENT_METHOD_CHOICES):
        raise ValidationError("Choose cash or bank transfer.")
    if not account.is_active or account.account_type != Account.ASSET:
        raise ValidationError("Choose an active cash or bank asset account.")
    if payment_date > timezone.localdate():
        raise ValidationError("Payment date cannot be in the future.")
    if amount <= 0:
        raise ValidationError("Payment amount must be greater than zero.")

    paid = PayrollPayment.objects.filter(line=line).aggregate(
        total=Sum("amount")
    )["total"] or Decimal("0.00")
    outstanding = line.gross_amount - paid
    if expected_version is not None and (
        amount != outstanding or (line.payments.order_by("-pk").values_list("pk", flat=True).first() or 0) != expected_version
    ):
        raise ValidationError("This balance has changed. Check the latest amount before paying.")
    if amount > outstanding:
        raise ValidationError(
            f"Payment exceeds the outstanding salary of ₹{outstanding:,.2f}."
        )

    narration = (
        f"Salary payment - {line.employee_name} - "
        f"{run.period_start:%b %Y}"
    )
    journal = JournalEntry.objects.create(
        entry_no=_new_journal_number("SALPAY"),
        entry_date=payment_date,
        narration=narration,
        posted=True,
    )
    JournalLine.objects.create(
        journal=journal,
        account=run.payable_account,
        debit=amount,
        credit=Decimal("0.00"),
    )
    JournalLine.objects.create(
        journal=journal,
        account=account,
        debit=Decimal("0.00"),
        credit=amount,
    )

    cashbook_entry = None
    if method == PayrollPayment.CASH:
        cashbook_entry = CashBookEntry.objects.create(
            voucher_no=new_cashbook_voucher(),
            entry_date=payment_date,
            entry_type=CashBookEntry.PAYMENT,
            classification="Salary",
            particulars=narration,
            amount=amount,
            reference=reference,
            created_by=user,
        )
        get_cashbook_day(payment_date)

    payment_no = (
        f"SP-{timezone.localdate():%Y%m%d}-{uuid.uuid4().hex[:8].upper()}"
    )
    return PayrollPayment.objects.create(
        line=line,
        payment_no=payment_no,
        payment_date=payment_date,
        method=method,
        payment_account=account,
        amount=amount,
        reference=reference,
        journal_entry=journal,
        cashbook_entry=cashbook_entry,
        created_by=user,
    )


@transaction.atomic
def undo_salary_payment(payment_id, user):
    payment = PayrollPayment.objects.select_related("line").get(pk=payment_id)
    PayrollLine.objects.select_for_update().get(pk=payment.line_id)
    # The unique payment number also prevents a second reversal on concurrent requests.
    reversal_no = f"REV-{payment.pk}"
    if payment.amount <= 0 or PayrollPayment.objects.filter(payment_no=reversal_no).exists():
        raise ValidationError("This payment has already been reversed.")
    today = timezone.localdate()
    narration = f"Reverse salary payment {payment.payment_no} - {payment.line.employee_name}"
    journal = JournalEntry.objects.create(
        entry_no=_new_journal_number("SALREV"), entry_date=today,
        narration=narration, posted=True,
    )
    for item in JournalLine.objects.filter(journal_id=payment.journal_entry_id):
        JournalLine.objects.create(
            journal=journal, account_id=item.account_id, debit=item.credit, credit=item.debit,
        )
    cash_entry = None
    if payment.method == PayrollPayment.CASH:
        cash_entry = CashBookEntry.objects.create(
            voucher_no=new_cashbook_voucher(), entry_date=today,
            entry_type=CashBookEntry.RECEIPT, classification="Salary",
            particulars=narration, amount=payment.amount,
            reference=payment.payment_no, created_by=user,
        )
        get_cashbook_day(today)
    return PayrollPayment.objects.create(
        line=payment.line, payment_no=reversal_no, payment_date=today,
        method=payment.method, payment_account_id=payment.payment_account_id,
        amount=-payment.amount, reference=payment.payment_no, journal_entry=journal,
        cashbook_entry=cash_entry, created_by=user,
    )
