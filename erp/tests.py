from datetime import date
from decimal import Decimal
from io import BytesIO
from tempfile import TemporaryDirectory

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db.models import Sum
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from openpyxl import Workbook
from rest_framework.test import APIClient

from .forms import CashBookDayForm, CashBookForm, EmployeeConsignmentForm, GoodsReceiptForm, InvoiceEntryForm, LorryReceiptForm, LorryReceiptStatusForm, PayrollEmployeeForm, PayrollLineForm, RateMasterForm, TDSForm
from .models import Account, BillingSchedule, Branch, CashBookDay, CashBookEntry, Consignment, Customer, Destination, Employee, GoodsReceipt, ImportedInvoice, InvoiceImportBatch, InvoiceLine, JournalEntry, JournalLine, PayrollLine, PayrollPayment, PayrollRun, SalesInvoice
from .payroll_services import create_payroll_run, post_payroll_run, record_payroll_payment
from .signals import LOGIN_STARTED_AT_SESSION_KEY


class PayrollPortalTests(TestCase):
    def setUp(self):
        self.staff = get_user_model().objects.create_user(
            username="payroll-admin",
            password="pass",
            is_staff=True,
        )
        self.employee_user = get_user_model().objects.create_user(
            username="payroll-employee",
            password="pass",
        )
        self.expense = Account.objects.create(
            code="SAL-EXP",
            name="Salary Expense",
            account_type=Account.EXPENSE,
        )
        self.payable = Account.objects.create(
            code="SAL-PAY",
            name="Salary Payable",
            account_type=Account.LIABILITY,
        )
        self.cash = Account.objects.create(
            code="CASH-001",
            name="Cash in Hand",
            account_type=Account.ASSET,
        )
        self.bank = Account.objects.create(
            code="BANK-001",
            name="Bank",
            account_type=Account.ASSET,
        )

    def _create_run(self, employee, monthly_salary=None, daily_rate=None):
        if monthly_salary is not None:
            employee.pay_basis = Employee.MONTHLY
            employee.monthly_salary = Decimal(monthly_salary)
        else:
            employee.pay_basis = Employee.DAILY
            employee.daily_rate = Decimal(daily_rate)
        employee.save()
        return create_payroll_run(
            timezone.localdate().replace(day=1),
            self.expense,
            self.payable,
            self.staff,
        )

    def test_paid_and_undo_salary(self):
        employee = Employee.objects.create(employee_code="ONE", name="Worker")
        run = post_payroll_run(self._create_run(employee, monthly_salary="1250.25").pk, self.staff)
        line = run.lines.get()
        self.client.force_login(self.staff)
        dashboard = self.client.get(reverse("payroll"))
        self.assertNotContains(dashboard, "Create draft payroll")
        data = {"salary": f"{line.pk}:0:1250.25", "method": "cash", "payment_account": self.cash.pk}
        self.assertContains(dashboard, data["salary"])
        for _ in range(2):
            self.client.post(reverse("salary_paid"), data)
        payment = line.payments.get()
        self.assertEqual(payment.created_by, self.staff)
        self.assertEqual(payment.payment_date, timezone.localdate())
        self.assertIsNotNone(payment.created_at)
        undo = reverse("salary_undo", args=[payment.pk])
        self.assertContains(self.client.get(reverse("payroll")), undo)
        self.assertEqual(self.client.get(undo).status_code, 405)
        for _ in range(2):
            self.client.post(undo)
        self.client.post(reverse("salary_paid"), data)
        self.assertEqual(line.payments.count(), 2)
        reversal = line.payments.get(amount__lt=0)
        self.assertEqual(reversal.cashbook_entry.entry_type, CashBookEntry.RECEIPT)
        self.assertEqual(reversal.amount, -payment.amount)
        self.assertEqual(self.client.get(reverse("payroll")).context["salary_due"], payment.amount)
        self.assertNotContains(self.client.get(reverse("payroll_payment_history")), undo)

    def test_salary_balance_carries_forward_until_settled(self):
        employee = Employee.objects.create(employee_code="BAL", name="Worker")
        draft = self._create_run(employee, monthly_salary="1200.50")
        for year in (2020, 2021):
            run = create_payroll_run(
                draft.period_start.replace(year=year), self.expense, self.payable, self.staff
            )
            post_payroll_run(run.pk, self.staff)
        line = run.lines.get(employee=employee)
        employee.is_active = False
        employee.save()
        self.client.force_login(self.staff)
        url = reverse("payroll_payment_add", args=[run.pk, line.pk])
        for amount, due in [("200", "2201.00"), ("1000.50", "1200.50")]:
            record_payroll_payment(
                line.pk, amount=Decimal(amount), payment_date=timezone.localdate(),
                method=PayrollPayment.BANK, payment_account=self.bank,
                reference=amount, user=self.staff,
            )
            response = self.client.get(reverse("payroll"))
            self.assertEqual(response.context["salary_due"], Decimal(due))
            if amount == "200":
                self.assertContains(response, url)
            else:
                self.assertNotContains(response, url)

    def test_staff_only_salary_dashboard_and_login_link_options(self):
        self.client.force_login(self.staff)
        response = self.client.get(reverse("payroll"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.employee_user.username)

        self.client.force_login(self.employee_user)
        employee_response = self.client.get(reverse("payroll"))
        self.assertEqual(employee_response.status_code, 403)
        self.assertEqual(
            self.client.get(reverse("payroll_payment_history")).status_code,
            403,
        )
        self.assertNotContains(
            self.client.get(reverse("employee_dashboard")),
            "Salary & Payroll",
        )

    def test_worker_without_login_can_be_added_and_daily_days_are_manual(self):
        form = PayrollEmployeeForm(
            data={
                "employee_code": "WORKER-01",
                "name": "Daily Worker",
                "linked_user": "",
                "phone": "",
                "designation": "Loader",
                "pay_basis": Employee.DAILY,
                "monthly_salary": "0.00",
                "daily_rate": "1200.00",
                "joined_on": "",
                "is_active": "on",
            }
        )
        self.assertTrue(form.is_valid(), form.errors)
        employee = form.save()
        self.assertIsNone(employee.linked_user)

        run = self._create_run(employee, daily_rate="1200.00")
        line = run.lines.get(employee=employee)
        line_form = PayrollLineForm(
            data={"days_worked": "32", "include_in_payroll": "on"},
            instance=line,
            run=run,
        )
        self.assertFalse(line_form.is_valid())

        line.days_worked = Decimal("12.5")
        line.save()
        self.assertEqual(line.gross_amount, Decimal("15000.00"))

    def test_staff_can_create_draft_run_from_payroll_dashboard(self):
        employee = Employee.objects.create(
            employee_code="CREATE-01",
            name="Draft Employee",
            pay_basis=Employee.MONTHLY,
            monthly_salary=Decimal("22000.00"),
        )
        self.client.force_login(self.staff)
        today = timezone.localdate()

        response = self.client.post(
            reverse("payroll_run_create"),
            {
                "month": str(today.month),
                "year": str(today.year),
                "expense_account": self.expense.pk,
                "payable_account": self.payable.pk,
            },
        )

        run = PayrollRun.objects.get(period_start=today.replace(day=1))
        self.assertRedirects(
            response,
            reverse("payroll_run_detail", args=[run.pk]),
        )
        self.assertEqual(run.status, PayrollRun.DRAFT)
        self.assertEqual(run.lines.get(employee=employee).gross_amount, Decimal("22000.00"))

    def test_monthly_and_daily_payroll_snapshot_posts_balanced_journal(self):
        monthly = Employee.objects.create(
            employee_code="MONTH-01",
            name="Monthly Employee",
            pay_basis=Employee.MONTHLY,
            monthly_salary=Decimal("50000.00"),
        )
        daily = Employee.objects.create(
            employee_code="DAY-01",
            name="Daily Employee",
            pay_basis=Employee.DAILY,
            daily_rate=Decimal("1000.00"),
        )
        run = create_payroll_run(
            timezone.localdate().replace(day=1),
            self.expense,
            self.payable,
            self.staff,
        )
        monthly_line = run.lines.get(employee=monthly)
        daily_line = run.lines.get(employee=daily)
        daily_line.days_worked = Decimal("15.5")
        daily_line.save()

        self.assertEqual(monthly_line.gross_amount, Decimal("50000.00"))
        self.assertEqual(daily_line.gross_amount, Decimal("15500.00"))

        posted = post_payroll_run(run.pk, self.staff)
        posted.refresh_from_db()
        journal_lines = JournalLine.objects.filter(journal=posted.journal_entry)
        self.assertEqual(posted.status, PayrollRun.POSTED)
        self.assertEqual(
            journal_lines.aggregate(total=Sum("debit"))["total"],
            Decimal("65500.00"),
        )
        self.assertEqual(
            journal_lines.aggregate(total=Sum("credit"))["total"],
            Decimal("65500.00"),
        )

    def test_payroll_run_review_post_and_payment_pages_render(self):
        employee = Employee.objects.create(
            employee_code="REVIEW-01",
            name="Review Employee",
            pay_basis=Employee.MONTHLY,
            monthly_salary=Decimal("25000.00"),
        )
        run = self._create_run(employee, monthly_salary="25000.00")
        self.client.force_login(self.staff)

        draft_response = self.client.get(
            reverse("payroll_run_detail", args=[run.pk])
        )
        self.assertEqual(draft_response.status_code, 200)
        self.assertContains(draft_response, "Review Employee")
        self.assertContains(draft_response, "Save draft")

        self.client.post(
            reverse("payroll_run_detail", args=[run.pk]),
            {"action": "post"},
        )
        posted_response = self.client.get(
            reverse("payroll_run_detail", args=[run.pk])
        )
        self.assertEqual(posted_response.status_code, 200)
        self.assertContains(posted_response, "Record payment")

        payment_response = self.client.get(
            reverse(
                "payroll_payment_add",
                args=[run.pk, run.lines.get(employee=employee).pk],
            )
        )
        self.assertEqual(payment_response.status_code, 200)
        self.assertContains(payment_response, "Outstanding salary")

    def test_cash_and_bank_payments_post_to_ledger_and_only_cash_hits_cashbook(self):
        employee = Employee.objects.create(
            employee_code="PAY-01",
            name="Salary Employee",
            pay_basis=Employee.MONTHLY,
            monthly_salary=Decimal("3000.00"),
        )
        run = self._create_run(employee, monthly_salary="3000.00")
        run = post_payroll_run(run.pk, self.staff)
        line = run.lines.get(employee=employee)

        cash_payment = record_payroll_payment(
            line.pk,
            amount=Decimal("1000.00"),
            payment_date=timezone.localdate(),
            method=PayrollPayment.CASH,
            payment_account=self.cash,
            reference="CASH-SAL-1",
            user=self.staff,
        )
        bank_payment = record_payroll_payment(
            line.pk,
            amount=Decimal("2000.00"),
            payment_date=timezone.localdate(),
            method=PayrollPayment.BANK,
            payment_account=self.bank,
            reference="BANK-SAL-1",
            user=self.staff,
        )

        self.assertIsNotNone(cash_payment.cashbook_entry)
        self.assertIsNone(bank_payment.cashbook_entry)
        self.assertEqual(CashBookEntry.objects.count(), 1)
        self.assertTrue(CashBookDay.objects.filter(cash_date=timezone.localdate()).exists())
        self.assertEqual(PayrollPayment.objects.filter(line=line).aggregate(total=Sum("amount"))["total"], Decimal("3000.00"))

        self.client.force_login(self.staff)
        history_response = self.client.get(
            reverse("payroll_payment_history"),
            {
                "search": employee.name,
                "date_from": timezone.localdate().isoformat(),
                "date_to": timezone.localdate().isoformat(),
                "method": PayrollPayment.CASH,
            },
        )
        self.assertEqual(history_response.status_code, 200)
        self.assertContains(history_response, "Salary Employee")
        self.assertContains(history_response, "CASH-SAL-1")
        self.assertContains(history_response, "1000.00")
        self.assertNotContains(history_response, "BANK-SAL-1")

        run_response = self.client.get(reverse("payroll_run_detail", args=[run.pk]))
        self.assertContains(run_response, "Payment history for this payroll")
        self.assertContains(run_response, "CASH-SAL-1")

    def test_overpayment_is_rejected_without_creating_ledger_or_cashbook_entries(self):
        employee = Employee.objects.create(
            employee_code="LIMIT-01",
            name="Limited Salary",
            pay_basis=Employee.MONTHLY,
            monthly_salary=Decimal("1000.00"),
        )
        run = self._create_run(employee, monthly_salary="1000.00")
        run = post_payroll_run(run.pk, self.staff)
        line = run.lines.get(employee=employee)

        with self.assertRaises(ValidationError):
            record_payroll_payment(
                line.pk,
                amount=Decimal("1000.01"),
                payment_date=timezone.localdate(),
                method=PayrollPayment.CASH,
                payment_account=self.cash,
                reference="TOO-MUCH",
                user=self.staff,
            )

        self.assertEqual(PayrollPayment.objects.count(), 0)
        self.assertEqual(CashBookEntry.objects.count(), 0)
        self.assertEqual(JournalEntry.objects.count(), 1)


class ActiveFieldAndDateWidgetTests(TestCase):
    def test_active_checkbox_is_checked_and_uses_checkbox_styling(self):
        user = get_user_model().objects.create_user(username="admin", password="pass", is_staff=True)
        self.client.force_login(user)

        response = self.client.get(reverse("customer_add"))

        self.assertContains(response, 'class="form-check-input"')
        self.assertContains(response, 'name="is_active"')
        self.assertContains(response, "checked")

    def test_date_fields_render_as_date_inputs(self):
        self.assertEqual(RateMasterForm().fields["effective_from"].widget.input_type, "date")
        self.assertEqual(RateMasterForm().fields["effective_to"].widget.input_type, "date")
        self.assertEqual(CashBookForm().fields["entry_date"].widget.input_type, "date")
        self.assertEqual(TDSForm().fields["transaction_date"].widget.input_type, "date")
        self.assertNotIn("invoice_value", EmployeeConsignmentForm().fields)

    def test_goods_receipt_form_contains_requested_fields_in_order(self):
        form = GoodsReceiptForm()
        self.assertEqual(
            list(form.fields),
            ["gr_number", "received_date", "arrived_date", "godown_no", "vehicle_no", "token_no", "transport"],
        )
        self.assertEqual(
            [form.fields[field].label for field in form.fields],
            ["Crossing Number", "G.R Date", "Arrived Date", "Godown No", "Vehicle No", "Token No", "Transport"],
        )


class EmployeePortalTests(TestCase):
    def setUp(self):
        self.employee = get_user_model().objects.create_user(username="employee", password="pass")
        self.client.force_login(self.employee)

    def test_employee_lands_in_operations_portal_and_can_view_operations(self):
        response = self.client.get(reverse("dashboard"))
        self.assertRedirects(response, reverse("employee_dashboard"))
        employee_dashboard = self.client.get(reverse("employee_dashboard"))
        self.assertEqual(employee_dashboard.status_code, 200)
        self.assertContains(employee_dashboard, "GR Entry")
        self.assertContains(employee_dashboard, "LR Entry")
        self.assertContains(employee_dashboard, "LR Status")
        self.assertContains(employee_dashboard, "Daily Expense")
        self.assertEqual(self.client.get(reverse("consignments")).status_code, 200)
        self.assertEqual(self.client.get(reverse("customers")).status_code, 200)
        self.assertEqual(self.client.get(reverse("destinations")).status_code, 200)
        self.assertEqual(self.client.get(reverse("goods_receipts")).status_code, 200)
        self.assertEqual(self.client.get(reverse("lr_entry")).status_code, 200)
        lr_status = self.client.get(reverse("lr_status"))
        self.assertEqual(lr_status.status_code, 200)
        self.assertContains(lr_status, "LR Status")
        self.assertContains(lr_status, "In Transit")

    def test_employee_cannot_access_finance_or_admin_functions(self):
        self.assertEqual(self.client.get(reverse("billing")).status_code, 403)
        self.assertEqual(self.client.get(reverse("rates")).status_code, 403)
        self.assertEqual(self.client.get(reverse("cashbook")).status_code, 403)
        self.assertEqual(self.client.get(reverse("cashbook_add")).status_code, 403)
        self.assertEqual(self.client.get(reverse("cashbook_report")).status_code, 403)
        self.assertEqual(self.client.get(reverse("cashbook_report_pdf")).status_code, 403)
        self.assertEqual(self.client.get(reverse("employee_expenses")).status_code, 200)
        self.assertEqual(self.client.get(reverse("reports")).status_code, 403)
        self.assertEqual(self.client.get(reverse("accounts")).status_code, 403)
        self.assertEqual(self.client.get(reverse("account_add")).status_code, 403)
        self.assertEqual(self.client.get(reverse("journal_add")).status_code, 403)


class LoginSessionTimerTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="timer-employee",
            password="Secure-test-password-2026",
        )

    def test_topbar_shows_server_clock_and_persists_login_duration_until_logout(self):
        self.assertTrue(
            self.client.login(
                username="timer-employee",
                password="Secure-test-password-2026",
            )
        )

        response = self.client.get(reverse("employee_dashboard"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "data-topbar-clock")
        self.assertContains(response, "data-session-timer")
        self.assertContains(response, "data-current-date")
        self.assertContains(response, "data-current-time")
        login_started_at = self.client.session[LOGIN_STARTED_AT_SESSION_KEY]
        self.assertEqual(response.context["session_started_at"], login_started_at)

        self.client.get(reverse("employee_dashboard"))
        self.assertEqual(
            self.client.session[LOGIN_STARTED_AT_SESSION_KEY],
            login_started_at,
        )

        self.client.post(reverse("logout"))
        self.assertNotIn(LOGIN_STARTED_AT_SESSION_KEY, self.client.session)


class StaffUserManagementTests(TestCase):
    def setUp(self):
        self.admin = get_user_model().objects.create_user(
            username="staff-admin",
            password="pass",
            is_staff=True,
        )
        self.client.force_login(self.admin)

    def test_staff_can_create_employee_username_and_password(self):
        response = self.client.post(reverse("user_management"), {
            "username":"new-employee",
            "password1":"LogisticsStrong!2026",
            "password2":"LogisticsStrong!2026",
        })

        self.assertRedirects(response, reverse("user_management"))
        user = get_user_model().objects.get(username="new-employee")
        self.assertTrue(user.is_active)
        self.assertFalse(user.is_staff)
        self.assertFalse(user.is_superuser)
        self.assertTrue(user.check_password("LogisticsStrong!2026"))

    def test_user_reports_show_per_user_and_total_created_records(self):
        employee = get_user_model().objects.create_user(username="report-employee", password="pass")
        customer = Customer.objects.create(code="REPORT-C-1", name="Report Customer")
        destination = Destination.objects.create(name="Report Destination", billing_code="RPT")
        SalesInvoice.objects.create(invoice_no="REPORT-INV-1", customer=customer, created_by=employee)
        Consignment.objects.create(
            awb_number="REPORT-LR-1",
            consignor=customer,
            consignee=customer,
            destination=destination,
            created_by=employee,
        )
        GoodsReceipt.objects.create(gr_number="REPORT-GR-1", received_by=employee)
        CashBookEntry.objects.create(
            voucher_no="REPORT-CB-1",
            entry_type=CashBookEntry.RECEIPT,
            classification="Test",
            particulars="User report test",
            amount=Decimal("10.00"),
            created_by=employee,
        )
        InvoiceImportBatch.objects.create(file_name="report.xlsx", uploaded_by=employee)

        response = self.client.get(reverse("user_reports"))

        self.assertEqual(response.status_code, 200)
        report_user = next(user for user in response.context["users"] if user.pk == employee.pk)
        self.assertEqual(report_user.bill_count, 1)
        self.assertEqual(report_user.lr_count, 1)
        self.assertEqual(report_user.goods_receipt_count, 1)
        self.assertEqual(report_user.cashbook_count, 1)
        self.assertEqual(report_user.invoice_upload_count, 1)
        self.assertEqual(report_user.total_activity, 5)
        self.assertEqual(response.context["summary"]["bills"], 1)
        self.assertContains(response, "Bills Entered")
        self.assertContains(response, "Unassigned / legacy records")

    def test_employee_cannot_manage_users_or_view_user_reports(self):
        employee = get_user_model().objects.create_user(username="regular-employee", password="pass")
        self.client.force_login(employee)

        self.assertEqual(self.client.get(reverse("user_management")).status_code, 403)
        self.assertEqual(self.client.post(reverse("user_management"), {}).status_code, 403)
        self.assertEqual(self.client.get(reverse("user_reports")).status_code, 403)


class AccountsDashboardTests(TestCase):
    def setUp(self):
        self.admin=get_user_model().objects.create_user(
            username="accounts-admin",password="pass",is_staff=True,
        )
        self.client.force_login(self.admin)
        self.customer=Customer.objects.create(code="ACC-C-01",name="Accounts Customer")

    def test_dashboard_summarizes_invoice_cash_and_posted_ledger_by_period(self):
        today=timezone.localdate()
        receivable=Account.objects.create(code="1100",name="Receivables",account_type=Account.ASSET)
        sales=Account.objects.create(code="4000",name="Sales",account_type=Account.INCOME)
        rent=Account.objects.create(code="6100",name="Rent",account_type=Account.EXPENSE)
        bank=Account.objects.create(code="1000",name="Bank",account_type=Account.ASSET)
        SalesInvoice.objects.create(
            invoice_no="ACC-INV-01",
            customer=self.customer,
            invoice_date=today,
            subtotal=Decimal("100"),
            tax_amount=Decimal("20"),
            total=Decimal("120"),
            status="posted",
        )
        CashBookEntry.objects.create(
            voucher_no="ACC-CB-R-01",
            entry_date=today,
            entry_type=CashBookEntry.RECEIPT,
            classification="Customer receipt",
            particulars="Invoice collection",
            amount=Decimal("80"),
            created_by=self.admin,
        )
        CashBookEntry.objects.create(
            voucher_no="ACC-CB-P-01",
            entry_date=today,
            entry_type=CashBookEntry.PAYMENT,
            classification="Supplier payment",
            particulars="Office rent",
            amount=Decimal("30"),
            created_by=self.admin,
        )
        auto_invoice_journal=JournalEntry.objects.create(
            entry_no="AUTO-SI-LEGACY-01",entry_date=today,narration="Invoice posting",posted=True,
        )
        JournalLine.objects.create(journal=auto_invoice_journal,account=receivable,debit=Decimal("100"))
        JournalLine.objects.create(journal=auto_invoice_journal,account=sales,credit=Decimal("100"))
        income_journal=JournalEntry.objects.create(
            entry_no="ACC-JV-INC-01",entry_date=today,narration="Other income",posted=True,
        )
        JournalLine.objects.create(journal=income_journal,account=receivable,debit=Decimal("25"))
        JournalLine.objects.create(journal=income_journal,account=sales,credit=Decimal("25"))
        expense_journal=JournalEntry.objects.create(
            entry_no="ACC-JV-EXP-01",entry_date=today,narration="Rent expense",posted=True,
        )
        JournalLine.objects.create(journal=expense_journal,account=rent,debit=Decimal("30"))
        JournalLine.objects.create(journal=expense_journal,account=bank,credit=Decimal("30"))

        response=self.client.get(reverse("accounts"))

        self.assertEqual(response.status_code,200)
        self.assertEqual([period["label"] for period in response.context["summaries"]],["Today","This month","This year"])
        for period in response.context["summaries"]:
            self.assertEqual(period["invoice_total"],Decimal("120"))
            self.assertEqual(period["cash_received"],Decimal("80"))
            self.assertEqual(period["cash_paid"],Decimal("30"))
            self.assertEqual(period["ledger_income"],Decimal("125"))
            self.assertEqual(period["ledger_expenses"],Decimal("30"))
            self.assertEqual(period["ledger_profit"],Decimal("95"))
        self.assertContains(response,"Accounts & KPIs")
        self.assertContains(response,"Recent Posted Journals")
        account_rows={account.code:account for account in response.context["accounts"]}
        self.assertEqual(account_rows["6100"].balance_amount,Decimal("30"))
        self.assertEqual(account_rows["6100"].balance_side,"Dr")

    def test_account_creation_and_balanced_journal_posting(self):
        account_form_response=self.client.get(reverse("account_add"))
        self.assertEqual(account_form_response.status_code,200)
        account_response=self.client.post(reverse("account_add"),{
            "code":"6100",
            "name":"Office Rent",
            "account_type":Account.EXPENSE,
            "is_active":"on",
        })
        self.assertRedirects(account_response,reverse("accounts"))
        expense=Account.objects.get(code="6100")
        bank=Account.objects.create(code="1000",name="Bank",account_type=Account.ASSET)
        journal_data={
            "entry_no":"JV-TEST-001",
            "entry_date":timezone.localdate().isoformat(),
            "narration":"Monthly rent",
            "lines-TOTAL_FORMS":"2",
            "lines-INITIAL_FORMS":"0",
            "lines-MIN_NUM_FORMS":"0",
            "lines-MAX_NUM_FORMS":"20",
            "lines-0-account":str(expense.pk),
            "lines-0-debit":"100.00",
            "lines-0-credit":"0.00",
            "lines-1-account":str(bank.pk),
            "lines-1-debit":"0.00",
            "lines-1-credit":"90.00",
        }

        invalid_response=self.client.post(reverse("journal_add"),journal_data)

        self.assertEqual(invalid_response.status_code,200)
        self.assertContains(invalid_response,"Journal debits and credits must balance.")
        self.assertFalse(JournalEntry.objects.exists())

        journal_data["lines-0-credit"]="1.00"
        line_error_response=self.client.post(reverse("journal_add"),journal_data)
        self.assertContains(
            line_error_response,
            "Enter either a debit or a credit on each line, not both.",
        )
        journal_data["lines-0-credit"]="0.00"
        journal_data["lines-1-credit"]="100.00"
        response=self.client.post(reverse("journal_add"),journal_data)

        self.assertRedirects(response,reverse("accounts"))
        journal=JournalEntry.objects.get(entry_no="JV-TEST-001")
        self.assertTrue(journal.posted)
        self.assertEqual(journal.lines.aggregate(total=Sum("debit"))["total"],Decimal("100.00"))
        self.assertEqual(journal.lines.aggregate(total=Sum("credit"))["total"],Decimal("100.00"))

    def test_reserved_system_account_conflicts_are_reported_before_bill_creation(self):
        Account.objects.create(
            code="SYS-AR",
            name="Misconfigured Receivable",
            account_type=Account.LIABILITY,
        )
        with self.assertRaises(ValidationError):
            Account(
                code="sys-custom",
                name="Reserved Code",
                account_type=Account.ASSET,
            ).full_clean()
        form=InvoiceEntryForm(data={
            "invoice_no":"ACC-INV-CONFLICT",
            "customer":str(self.customer.pk),
            "schedule":"",
            "tax_amount":"0",
        })
        self.assertFalse(form.is_valid())
        self.assertTrue(any("SYS-AR" in error for error in form.non_field_errors()))


class CashBookTests(TestCase):
    def setUp(self):
        self.admin=get_user_model().objects.create_user(
            username="cashbook-admin",
            password="pass",
            is_staff=True,
        )
        self.client.force_login(self.admin)

    def test_daily_cash_count_drives_cash_in_hand_and_next_day_opening(self):
        today=timezone.localdate()
        yesterday=today-date.resolution
        CashBookEntry.objects.create(
            voucher_no="CB-OPEN-001",
            entry_date=yesterday,
            entry_type=CashBookEntry.RECEIPT,
            classification="Opening receipt",
            particulars="Previous day receipt",
            amount=Decimal("1000"),
        )
        CashBookEntry.objects.create(
            voucher_no="CB-OPEN-002",
            entry_date=yesterday,
            entry_type=CashBookEntry.PAYMENT,
            classification="Expense",
            particulars="Previous day expense",
            amount=Decimal("200"),
        )

        response=self.client.get(reverse("cashbook"),{"date":today.isoformat()})

        self.assertEqual(response.status_code,200)
        self.assertEqual(response.context["opening_balance"],Decimal("800"))
        self.assertEqual(response.context["expected_balance"],Decimal("800"))
        self.assertNotContains(response,"cashbook-summary-grid")
        self.assertContains(response,"View reports")
        self.assertContains(response,"Download daily PDF")
        page=response.content.decode()
        self.assertLess(page.index('id="cashbook-date"'),page.index("＋ Add transaction"))
        self.assertLess(page.index("＋ Add transaction"),page.index("View reports"))
        self.assertLess(page.index("View reports"),page.index("Download daily PDF"))
        self.assertContains(response,'data-denomination="500"')
        self.assertContains(response,"Number of notes / coins")
        CashBookEntry.objects.create(
            voucher_no="CB-OPEN-003",
            entry_date=yesterday,
            entry_type=CashBookEntry.RECEIPT,
            classification="Late receipt",
            particulars="Added after opening the next day",
            amount=Decimal("50"),
        )
        response=self.client.get(reverse("cashbook"),{"date":today.isoformat()})
        self.assertEqual(response.context["opening_balance"],Decimal("850"))

        count_response=self.client.post(reverse("cashbook"),{
            "action":"save_cash_count",
            "cash_date":today.isoformat(),
            "opening_balance":"850.00",
            "notes_500":"1",
            "notes_200":"1",
            "notes_100":"0",
            "notes_50":"0",
            "notes_20":"0",
            "notes_10":"0",
            "notes_5":"0",
            "notes_2":"0",
            "notes_1":"0",
        })

        self.assertRedirects(count_response,f"{reverse('cashbook')}?date={today.isoformat()}")
        day=CashBookDay.objects.get(cash_date=today)
        self.assertEqual(day.cash_counted,700)
        next_day_response=self.client.get(
            reverse("cashbook"),
            {"date":(today+date.resolution).isoformat()},
        )
        self.assertEqual(next_day_response.context["opening_balance"],Decimal("700"))

    def test_entry_records_receipts_payments_narration_and_running_balance(self):
        today=timezone.localdate()
        entry_form_response=self.client.get(
            reverse("cashbook_add"),
            {"date":today.isoformat()},
        )
        self.assertEqual(entry_form_response.status_code,200)
        self.assertContains(entry_form_response,"Narration")
        self.assertNotContains(entry_form_response,"Quick guide")

        receipt_response=self.client.post(reverse("cashbook_add"),{
            "entry_date":today.isoformat(),
            "entry_type":CashBookEntry.RECEIPT,
            "classification":"Customer receipt",
            "particulars":"Collected for LR 1001",
            "amount":"1500.00",
            "reference":"LR-1001",
        })

        self.assertRedirects(receipt_response,f"{reverse('cashbook')}?date={today.isoformat()}")
        receipt=CashBookEntry.objects.get(entry_date=today)
        self.assertTrue(receipt.voucher_no.startswith("CB-"))
        self.assertEqual(receipt.created_by,self.admin)

        payment_response=self.client.post(reverse("cashbook_add"),{
            "entry_date":today.isoformat(),
            "entry_type":CashBookEntry.PAYMENT,
            "classification":"Fuel",
            "particulars":"Vehicle fuel",
            "amount":"350.00",
            "reference":"",
        })
        self.assertEqual(payment_response.status_code,302)
        cashbook_response=self.client.get(reverse("cashbook"),{"date":today.isoformat()})

        self.assertEqual(cashbook_response.context["receipts"],Decimal("1500.00"))
        self.assertEqual(cashbook_response.context["payments"],Decimal("350.00"))
        self.assertEqual(cashbook_response.context["expected_balance"],Decimal("1150.00"))
        items=cashbook_response.context["items"]
        self.assertEqual(items[0].running_balance,Decimal("1500.00"))
        self.assertEqual(items[1].running_balance,Decimal("1150.00"))
        self.assertContains(cashbook_response,"Collected for LR 1001")

    def test_daily_report_page_and_pdf_include_selected_date_summary(self):
        today=timezone.localdate()
        CashBookEntry.objects.create(
            voucher_no="CB-REPORT-001",
            entry_date=today,
            entry_type=CashBookEntry.RECEIPT,
            classification="Customer receipt",
            particulars="Daily report receipt",
            amount=Decimal("225.00"),
        )

        report_response=self.client.get(
            reverse("cashbook_report"),
            {"date":today.isoformat()},
        )
        self.assertEqual(report_response.status_code,200)
        self.assertContains(report_response,"Daily Cash Book Report")
        self.assertContains(report_response,"Daily report receipt")
        self.assertContains(report_response,"row-cols-sm-2 row-cols-xl-3")
        self.assertContains(report_response,"cashbook-report-kpi cashbook-kpi-opening")

        pdf_response=self.client.get(
            reverse("cashbook_report_pdf"),
            {"date":today.isoformat()},
        )
        self.assertEqual(pdf_response.status_code,200)
        self.assertEqual(pdf_response["Content-Type"],"application/pdf")
        self.assertIn(b"%PDF",pdf_response.content[:10])
        self.assertIn(f'cashbook-{today.isoformat()}.pdf',pdf_response["Content-Disposition"])


class EmployeeCashExpenseTests(TestCase):
    def setUp(self):
        self.employee=get_user_model().objects.create_user(
            username="expense-employee",
            password="pass",
        )
        self.other_employee=get_user_model().objects.create_user(
            username="other-expense-employee",
            password="pass",
        )
        self.admin=get_user_model().objects.create_user(
            username="expense-admin",
            password="pass",
            is_staff=True,
        )
        self.client.force_login(self.employee)

    def test_employee_expense_is_saved_as_cash_payment_with_employee_attribution(self):
        today=timezone.localdate()
        response=self.client.post(reverse("employee_expenses"),{
            "entry_date":today.isoformat(),
            "classification":"Tea and refreshments",
            "particulars":"Tea for office staff",
            "amount":"120.00",
            "reference":"SHOP-27",
        })

        self.assertRedirects(response,reverse("employee_expenses"))
        expense=CashBookEntry.objects.get()
        self.assertEqual(expense.entry_type,CashBookEntry.PAYMENT)
        self.assertEqual(expense.created_by,self.employee)
        self.assertTrue(expense.voucher_no.startswith("CB-"))
        self.assertContains(self.client.get(reverse("employee_expenses")),"Tea for office staff")
        self.assertEqual(self.client.get(reverse("cashbook")).status_code,403)

    def test_employee_sees_only_own_expenses_while_staff_report_shows_recorder(self):
        today=timezone.localdate()
        CashBookEntry.objects.create(
            voucher_no="CB-OWN-001",
            entry_date=today,
            entry_type=CashBookEntry.PAYMENT,
            classification="Tea",
            particulars="Own expense",
            amount=Decimal("45"),
            created_by=self.employee,
        )
        CashBookEntry.objects.create(
            voucher_no="CB-OTHER-001",
            entry_date=today,
            entry_type=CashBookEntry.PAYMENT,
            classification="Supplies",
            particulars="Other employee expense",
            amount=Decimal("250"),
            created_by=self.other_employee,
        )

        response=self.client.get(reverse("employee_expenses"))

        self.assertContains(response,"Own expense")
        self.assertNotContains(response,"Other employee expense")
        self.client.force_login(self.admin)
        report_response=self.client.get(reverse("cashbook_report"),{"date":today.isoformat()})
        self.assertContains(report_response,"Own expense")
        self.assertContains(report_response,self.employee.username)
        self.assertContains(report_response,"Other employee expense")


class ConsignmentImportTests(TestCase):
    def setUp(self):
        user = get_user_model().objects.create_user(username="import-admin", password="pass", is_staff=True)
        self.client.force_login(user)
        self.destination = Destination.objects.create(name="Palakkad", billing_code="PKD")

    def test_sidebar_orders_import_before_lr_status(self):
        response = self.client.get(reverse("import_consignments"))
        content = response.content.decode().split('aria-label="Admin navigation">', 1)[1]

        self.assertLess(content.index("Rate Master"), content.index("Import Invoices"))
        self.assertLess(content.index("Import Invoices"), content.index("LR Entry"))
        self.assertLess(content.index("Import Invoices"), content.index("LR Status"))
        self.assertContains(response, 'class="active" href="/consignments/import/"')

    def test_employee_can_upload_invoices_and_see_sidebar_option(self):
        employee=get_user_model().objects.create_user(username="invoice-uploader",password="pass")
        self.client.force_login(employee)

        page=self.client.get(reverse("import_consignments"))
        self.assertEqual(page.status_code,200)
        self.assertContains(page,'class="active" href="/consignments/import/"')
        employee_navigation=page.content.decode().split('aria-label="Employee navigation">',1)[1]
        self.assertLess(employee_navigation.index("Import Invoices"),employee_navigation.index("LR Entry"))

        upload=SimpleUploadedFile(
            "employee-invoices.csv",
            b"lr_number,consignor,consignee,destination,to_pay\nEMP-LR-01,Sender,Receiver,Palakkad,125\n",
        )
        response=self.client.post(reverse("import_consignments"),{"file":upload})

        self.assertRedirects(response,reverse("import_consignments"))
        batch=InvoiceImportBatch.objects.get(file_name="employee-invoices.csv")
        self.assertEqual(batch.uploaded_by,employee)
        self.assertTrue(ImportedInvoice.objects.filter(batch=batch,lr_number="EMP-LR-01").exists())

    def test_imports_booking_invoice_report_and_categorizes_payment_amounts(self):
        Customer.objects.create(code="IMP-S-1", name="Existing sender")
        Customer.objects.create(code="IMP-R-1", name="Existing receiver")
        workbook = Workbook()
        sheet = workbook.active
        sheet.append([None, "Booking Invoice Report -"])
        sheet.append([
            "index", "LR No", "SubStation", "E-Way Bill Status", "E-Way Bill No",
            "Article No", "Main Invoice", "Booking Date", "Booked From", "Consignee",
            "Consignor", "Destination", "Description", "To Pay", "Paid", "F O V",
            "Less Amt", "Act Wgt", "Chg Wgt", "Value of Goods", "DD Amt",
            "Consignee GST", "Consignor GST", "Area", "Note **",
        ])
        sheet.append([
            1, "G1125440", "Koduvayur", "", "612219260878", 1, "AHJP/PKD/2627/121",
            "16-11-2026", "Saroli - ST", "Classic Readymade", "NIYATI CREATION",
            "Palakkad", "Bale - Garments", 981, 0, 20, 0, 82, 85, 28980, 0,
            "32SWCPS4184R1ZD", "24AVZPJ8293J1ZM", "COURT ROAD", "Fragile",
        ])
        sheet.append([
            2, "G1125441", "Pattambi", "", "652219260867", 2, "AHJP/PKD/2627/121",
            "17-11-2026", "Saroli - ST", "Classic Readymade", "NIYATI CREATION",
            "Palakkad", "General goods", 0, 250, 19, 0, 75, 75, 26565, 5,
            "32SWCPS4184R1ZD", "24AVZPJ8293J1ZM", "", "",
        ])
        sheet.append(["Total : 2"])
        stream = BytesIO()
        workbook.save(stream)
        upload = SimpleUploadedFile(
            "booking-report.xlsx",
            stream.getvalue(),
            content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )

        response = self.client.post(reverse("import_consignments"), {"file": upload})

        self.assertRedirects(response, reverse("import_consignments"))
        self.assertEqual(Consignment.objects.count(), 0)
        self.assertEqual(InvoiceImportBatch.objects.count(), 1)
        self.assertEqual(ImportedInvoice.objects.count(), 2)
        to_pay = ImportedInvoice.objects.get(lr_number="G1125440")
        self.assertEqual(to_pay.main_invoice, "AHJP/PKD/2627/121")
        self.assertEqual(to_pay.booking_date, date(2026, 11, 16))
        self.assertEqual(to_pay.article_count, 1)
        self.assertEqual(to_pay.substation, "Koduvayur")
        self.assertEqual(to_pay.eway_bill_number, "612219260878")
        self.assertEqual(to_pay.booked_from, "Saroli - ST")
        self.assertEqual(to_pay.description, "Bale - Garments")
        self.assertEqual(to_pay.charged_weight, Decimal("85"))
        self.assertEqual(to_pay.actual_weight, Decimal("82"))
        self.assertEqual(to_pay.goods_value, Decimal("28980"))
        self.assertEqual(to_pay.invoice_total, Decimal("981"))
        self.assertEqual(to_pay.fov, Decimal("20"))
        self.assertEqual(to_pay.consignee_gst, "32SWCPS4184R1ZD")
        self.assertEqual(to_pay.area, "COURT ROAD")
        self.assertEqual(to_pay.note, "Fragile")
        self.assertEqual(to_pay.consignor.code, "IMP-S-2")
        self.assertEqual(to_pay.consignee.code, "IMP-R-2")
        paid = ImportedInvoice.objects.get(lr_number="G1125441")
        self.assertFalse(paid.to_pay)
        self.assertEqual(paid.paid_amount, Decimal("250"))
        lookup = self.client.get(reverse("lr_invoice_lookup"), {"lr_number":"G1125440"})
        self.assertEqual(lookup.json()["credit"], "Y")
        self.assertEqual(lookup.json()["paid"], "N")
        paid_lookup = self.client.get(reverse("lr_invoice_lookup"), {"lr_number":"G1125441"})
        self.assertEqual(paid_lookup.json()["credit"], "N")
        self.assertEqual(paid_lookup.json()["paid"], "Y")
        self.assertEqual(paid_lookup.json()["bill_amount"], "0.00")
        self.assertEqual(paid_lookup.json()["payment_status"], "Already Paid")
        import_page=self.client.get(reverse("import_consignments"))
        self.assertContains(import_page,"Recent uploads")
        self.assertNotContains(import_page,"Supported columns")
        self.assertNotContains(import_page,"Each upload is saved as a dated batch")

    def test_import_keeps_support_for_existing_csv_column_names(self):
        csv_content = (
            "awb_number,company_invoice_no,consignor,consignee,destination,articles,"
            "actual_weight,charged_weight,invoice_value,billing_type\n"
            "CSV-LR-1,INV-1,Sender,Receiver,Palakkad,3,12.5,13,1500,weight\n"
        )
        upload = SimpleUploadedFile("legacy.csv", csv_content.encode("utf-8"))

        response = self.client.post(reverse("import_consignments"), {"file": upload})

        self.assertRedirects(response, reverse("import_consignments"))
        item = ImportedInvoice.objects.get(lr_number="CSV-LR-1")
        self.assertEqual(item.main_invoice, "INV-1")
        self.assertEqual(item.billing_type, Consignment.WEIGHT)
        self.assertEqual(item.goods_value, Decimal("1500"))

    def test_repeated_lr_upload_keeps_history_and_latest_lookup_wins(self):
        first_upload = SimpleUploadedFile(
            "first.csv",
            b"lr_number,consignor,consignee,destination,main_invoice,to_pay\nLR-REPEAT,Sender,Receiver,Palakkad,INV-OLD,100\n",
        )
        self.client.post(reverse("import_consignments"), {"file": first_upload})
        second_upload = SimpleUploadedFile(
            "second.csv",
            b"lr_number,consignor,consignee,destination,main_invoice,to_pay\nLR-REPEAT,Sender,Receiver,Palakkad,INV-NEW,250\n",
        )

        response = self.client.post(reverse("import_consignments"), {"file": second_upload})
        lookup = self.client.get(reverse("lr_invoice_lookup"), {"lr_number": "LR-REPEAT"})

        self.assertEqual(response.status_code, 302, response.content.decode()[:500])
        self.assertEqual(InvoiceImportBatch.objects.count(), 2)
        self.assertEqual(ImportedInvoice.objects.count(), 2)
        self.assertEqual(lookup.status_code, 200)
        self.assertEqual(lookup.json()["company_invoice_no"], "INV-NEW")
        self.assertEqual(lookup.json()["invoice_total"], "250.00")


class GoodsReceiptTests(TestCase):
    def setUp(self):
        self.employee = get_user_model().objects.create_user(username="gr-employee", password="pass")
        self.client.force_login(self.employee)

    def test_employee_can_record_and_view_goods_receipt(self):
        entry_page = self.client.get(reverse("goods_receipt_add"))
        for label in ("Crossing Number", "G.R Date", "Arrived Date", "Godown No", "Vehicle No", "Token No", "Transport"):
            self.assertContains(entry_page, label)

        response = self.client.post(reverse("goods_receipt_add"), {
            "gr_number": "CROSS-2026-001",
            "received_date": "2026-11-21",
            "arrived_date": "2026-11-21",
            "godown_no": "G-12",
            "vehicle_no": "MH12AB1234",
            "token_no": "TK-88",
            "transport": "SRD Express",
        })

        receipt = GoodsReceipt.objects.get(gr_number="CROSS-2026-001")
        self.assertRedirects(response, reverse("goods_receipts"))
        self.assertEqual(receipt.received_by, self.employee)
        self.assertEqual(receipt.godown_no, "G-12")
        self.assertContains(self.client.get(reverse("goods_receipts")), "CROSS-2026-001")


class LorryReceiptTests(TestCase):
    def setUp(self):
        self.employee = get_user_model().objects.create_user(username="lr-employee", password="pass")
        self.consignor = Customer.objects.create(code="LR-S-01", name="LR Consignor", phone="9000000001")
        self.consignee = Customer.objects.create(code="LR-R-01", name="LR Consignee")
        self.destination = Destination.objects.create(name="LR Destination", billing_code="LRD")
        self.goods_receipt = GoodsReceipt.objects.create(
            gr_number="CROSS-LR-01",
            received_date=date(2026, 11, 20),
            arrived_date=date(2026, 11, 21),
            godown_no="G-04",
            vehicle_no="MH12AA0001",
            transport="SRD Transport",
        )
        self.booking_branch = Branch.objects.create(code="BOM", name="Mumbai", city="Mumbai")
        self.delivery_branch = Branch.objects.create(code="PUN", name="Pune", city="Pune")
        self.client.force_login(self.employee)

    def _lr_post_data(self, lr_number, **overrides):
        data = {
            "lr_number": lr_number,
            "goods_receipt": self.goods_receipt.pk,
            "destination": self.destination.pk,
            "articles": "3",
            "book_date": "2026-11-21",
            "godown_no": "G-04",
            "consignor": self.consignor.pk,
            "consignee": self.consignee.pk,
            "charged_weight": "12.500",
            "packing": "Palletized",
            "lorry_freight": "100.00",
            "invoice_total": "1250.00",
            "from_location": "Mumbai",
            "paid": "Y",
            "booking_branch": self.booking_branch.pk,
            "delivery_branch": self.delivery_branch.pk,
            "driver_name": "Test Driver",
            "driver_mobile": "9000000002",
            "delivery_date": "2026-11-23",
            "remarks": "Handle carefully",
        }
        data.update(overrides)
        return data

    def _lr_status_post_data(self, lr, **overrides):
        data={
            "lr_number":lr.awb_number,
            "goods_receipt":lr.goods_receipt_id,
            "destination":lr.destination_id,
            "articles":"7",
            "book_date":"2026-11-20",
            "arrived_date":"2026-11-21",
            "actual_weight":"13.250",
            "bill_no":"BILL-STATUS-01",
            "bill_date":"2026-11-22",
            "company_invoice_no":"INV-STATUS-01",
            "consignor":lr.consignor_id,
            "consignee":lr.consignee_id,
            "invoice_total":"1350.00",
            "transport":"Status Transport",
            "contents":"Updated freight",
            "service_tax_details":"Tax reference",
            "lorry_freight":"125.00",
            "hamali_dd":"5.00",
            "receipt_charge":"2.00",
            "service_charge":"3.00",
            "service_tax":"4.00",
            "hamali_gd":"1.00",
            "demurrage":"0.00",
            "local_charges":"6.00",
            "discount_percent":"10.00",
            "paid":"Y",
            "credit":"N",
        }
        data.update(overrides)
        return data

    def test_lr_form_matches_requested_fields_and_saves_receipt_details(self):
        form = LorryReceiptForm()
        self.assertIn("documents", form.fields)
        self.assertEqual(form.fields["documents"].widget.input_type, "file")
        self.assertEqual(form.fields["contents"].widget.input_type, "text")
        for field in ("goods_receipt","book_date","godown_no","company_invoice_no","consignor","consignee","articles","actual_weight","charged_weight","invoice_value","billing_type","packing","lorry_freight","hamali_dd","invoice_total","from_location","paid","credit"):
            self.assertIn(field, form.fields)
        for field in ("bill_no","bill_date","arrived_date","transport","contents","service_tax_details","receipt_charge","service_charge","service_tax","hamali_gd","demurrage","local_charges","discount_percent","sub_total","discount_amount","bill_amount"):
            self.assertIn(field, form.fields)
        page = self.client.get(reverse("lr_entry"))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "Documents")
        self.assertContains(page, "lr-simple-entry-form")
        self.assertContains(page, "lr-bill-highlight")
        self.assertNotContains(page, "Booking Branch")
        self.assertContains(page, "CLEAR")
        self.assertContains(page, "CLOSE")
        for label in (
            "LR No","Book Date","Bill No","GR No","Arrived Date","Bill Date","Articles",
            "Weight","Invoice No","Consignor",
            "Transport","Consignee","Contents","Invoice Total","S.T Details","Paid (Y/N)",
            "Lorry Freight","Hamali D.D","Receipt Charge","Service Charge",
            "Service Tax","Hamali G.D","Demurrage","Local Charges","Sub Total","Discount %",
            "Discount Amount","Bill Amount","Credit (Y/N)",
        ):
            self.assertContains(page, label)
        self.assertContains(page, "F1 → Search")
        self.assertContains(page, 'aria-label="Search Consignor"')
        self.assertContains(page, 'aria-label="Search Consignee"')
        self.assertContains(page, 'id="lr-consignor-autocomplete"')
        self.assertContains(page, 'id="lr-gr-autocomplete"')
        self.assertEqual(form.fields["consignor"].widget.input_type, "hidden")
        expected_field_order=(
            "id_lr_number","id_book_date","id_bill_no","lr-gr-autocomplete","id_arrived_date",
            "id_bill_date","id_articles","id_actual_weight","id_company_invoice_no",
            "lr-consignor-autocomplete","id_transport","lr-consignee-autocomplete","id_contents","id_invoice_total",
            "id_service_tax_details","id_paid","id_lorry_freight",
            "id_hamali_dd","id_receipt_charge","id_service_charge","id_service_tax","id_hamali_gd",
            "id_demurrage","id_local_charges","id_sub_total","id_discount_percent",
            "id_discount_amount","id_bill_amount","id_credit","id_documents",
        )
        self.assertEqual(
            [page.content.index(f'id="{field_id}"'.encode()) for field_id in expected_field_order],
            sorted(page.content.index(f'id="{field_id}"'.encode()) for field_id in expected_field_order),
        )

        data = self._lr_post_data(page.context["lr_number"])
        response = self.client.post(reverse("lr_entry"), data)

        lr = Consignment.objects.get(awb_number=data["lr_number"])
        self.assertRedirects(response, reverse("lr_status"))
        self.assertEqual(lr.invoice_total, Decimal("1250.00"))
        self.assertEqual(lr.goods_receipt, self.goods_receipt)
        self.assertEqual(lr.booking_branch, self.booking_branch)
        self.assertEqual(lr.arrived_date, self.goods_receipt.arrived_date)
        self.assertEqual(lr.transport, self.goods_receipt.transport)
        self.assertEqual(lr.vehicle_number, self.goods_receipt.vehicle_no)
        self.assertEqual(lr.charged_weight, Decimal("12.500"))
        self.assertEqual(lr.packing, "Palletized")
        self.assertEqual(lr.lorry_freight, Decimal("100.00"))
        self.assertEqual(lr.from_location, "Mumbai")
        self.assertTrue(lr.paid)
        self.assertIsNone(lr.sales_invoice_id)
        self.assertFalse(SalesInvoice.objects.exists())

    def test_imported_invoice_lookup_prefills_and_accepts_uploaded_lr_number(self):
        batch = InvoiceImportBatch.objects.create(file_name="booking-report.xlsx")
        ImportedInvoice.objects.create(
            batch=batch,
            row_number=3,
            lr_number="G1125440",
            substation="Koduvayur",
            eway_bill_number="612219260878",
            article_count=4,
            main_invoice="AHJP/PKD/2627/121",
            booking_date=date(2026, 11, 16),
            booked_from="Saroli - ST",
            consignee_name=self.consignee.name,
            consignor_name=self.consignor.name,
            destination_name=self.destination.name,
            description="Bale - Garments",
            to_pay=Decimal("981"),
            invoice_total=Decimal("981"),
            fov=Decimal("20"),
            actual_weight=Decimal("82"),
            charged_weight=Decimal("85"),
            goods_value=Decimal("28980"),
            dd_amount=Decimal("5"),
            consignee=self.consignee,
            consignor=self.consignor,
            destination=self.destination,
        )

        lookup = self.client.get(reverse("lr_invoice_lookup"), {"lr_number": "G1125440"})
        page = self.client.get(reverse("lr_entry"))
        self.assertEqual(lookup.status_code, 200)
        self.assertEqual(lookup.json()["company_invoice_no"], "AHJP/PKD/2627/121")
        self.assertEqual(lookup.json()["contents"], "Bale - Garments")
        self.assertEqual(lookup.json()["consignor_id"], self.consignor.pk)
        self.assertEqual(lookup.json()["destination_id"], self.destination.pk)
        self.assertEqual(lookup.json()["credit"], "Y")
        self.assertEqual(lookup.json()["bill_amount"], "981.00")
        self.assertEqual(lookup.json()["payment_status"], "Balance Due: 981.00")
        self.assertContains(page, "data-invoice-lookup-url=")
        self.assertNotContains(page, "More Details")
        self.assertNotContains(page, "Booking Branch")
        for hidden_label in ("Charged Weight","Value of Goods","Billing Type","Booked From","Packing"):
            self.assertNotContains(page, hidden_label)
        self.assertFalse(LorryReceiptForm().fields["lr_number"].disabled)

        data = self._lr_post_data(
            "G1125440",
            company_invoice_no="AHJP/PKD/2627/121",
            book_date="2026-11-16",
            articles="4",
            actual_weight="82",
            charged_weight="85",
            invoice_value="28980",
            billing_type="article",
            packing="Bale - Garments",
            lorry_freight="981",
            hamali_dd="5",
            invoice_total="981",
            from_location="Saroli - ST",
            paid="N",
            credit="Y",
        )
        response = self.client.post(reverse("lr_entry"), data)

        item = Consignment.objects.get(awb_number="G1125440")
        self.assertRedirects(response, reverse("lr_status"))
        self.assertEqual(item.company_invoice_no, "AHJP/PKD/2627/121")
        self.assertEqual(item.actual_weight, Decimal("82"))
        self.assertEqual(item.invoice_value, Decimal("28980"))
        self.assertEqual(item.hamali_dd, Decimal("5"))
        self.assertTrue(item.credit)
        self.assertFalse(item.paid)
        self.assertEqual(item.bill_amount, Decimal("981.00"))
        self.assertContains(
            self.client.get(reverse("lr_edit", args=[item.pk])),
            'data-imported-bill-amount="981.00"',
        )

        paid_invoice = ImportedInvoice.objects.create(
            batch=batch,
            row_number=4,
            lr_number="G1125442",
            to_pay=Decimal("0"),
            paid_amount=Decimal("250"),
            invoice_total=Decimal("250"),
            consignor=self.consignor,
            consignee=self.consignee,
            destination=self.destination,
        )
        paid_lookup = self.client.get(reverse("lr_invoice_lookup"), {"lr_number": paid_invoice.lr_number})
        self.assertEqual(paid_lookup.json()["paid"], "Y")
        self.assertEqual(paid_lookup.json()["credit"], "N")
        self.assertEqual(paid_lookup.json()["bill_amount"], "0.00")
        self.assertEqual(paid_lookup.json()["payment_status"], "Already Paid")
        self.client.post(reverse("lr_entry"), self._lr_post_data(
            paid_invoice.lr_number,
            paid="Y",
            credit="N",
            lorry_freight="250",
        ))
        paid_lr = Consignment.objects.get(awb_number=paid_invoice.lr_number)
        self.assertTrue(paid_lr.paid)
        self.assertFalse(paid_lr.credit)
        self.assertEqual(paid_lr.bill_amount, Decimal("0.00"))

        partial_invoice = ImportedInvoice.objects.create(
            batch=batch,
            row_number=5,
            lr_number="G1125443",
            to_pay=Decimal("50"),
            paid_amount=Decimal("50"),
            invoice_total=Decimal("100"),
            consignor=self.consignor,
            consignee=self.consignee,
            destination=self.destination,
        )
        partial_lookup = self.client.get(reverse("lr_invoice_lookup"), {"lr_number": partial_invoice.lr_number})
        self.assertEqual(partial_lookup.json()["paid"], "N")
        self.assertEqual(partial_lookup.json()["credit"], "Y")
        self.assertEqual(partial_lookup.json()["bill_amount"], "50.00")

    def test_gr_lookup_returns_lr_totals(self):
        page = self.client.get(reverse("lr_entry"))
        data = self._lr_post_data(page.context["lr_number"])
        self.client.post(reverse("lr_entry"), data)

        response = self.client.get(reverse("lr_autocomplete"), {
            "kind": "goods_receipt",
            "id": self.goods_receipt.pk,
        })

        result = response.json()["results"][0]
        self.assertEqual(result["total_lr"], 1)
        self.assertEqual(result["total_articles"], 3)
        self.assertEqual(result["total_weight"], "12.500")
        self.assertEqual(result["total_freight"], "100.00")
        self.assertEqual(result["received_date"], "2026-11-20")
        self.assertEqual(result["arrived_date"], "2026-11-21")

    def test_lr_update_keeps_lr_number_and_updates_shipment_details(self):
        page = self.client.get(reverse("lr_entry"))
        data = self._lr_post_data(page.context["lr_number"])
        self.client.post(reverse("lr_entry"), data)
        lr = Consignment.objects.get(awb_number=data["lr_number"])

        edit_page = self.client.get(reverse("lr_edit", args=[lr.pk]))
        self.assertContains(edit_page, "UPDATE")
        status_form=LorryReceiptStatusForm(instance=lr)
        self.assertIn("bill_no",status_form.fields)
        self.assertIn("hamali_dd",status_form.fields)
        self.assertEqual(status_form.fields["contents"].widget.input_type,"text")
        self.assertNotIn("packing",status_form.fields)
        self.assertTrue(edit_page.context["form"].fields["bill_date"].disabled)
        for label in (
            "LR No","GR No","Articles","Book Date","Arrived Date","Weight","Bill No","Bill Date",
            "Invoice No","Consignor","Consignee","Invoice Total","Transport","Contents","S.T Details",
            "Lorry Freight","Hamali D.D","Receipt Charge","Service Charge","Service Tax","Hamali G.D",
            "Demurrage","Local Charges","Sub Total","Discount %","Discount Amount","Bill Amount",
            "Paid (Y/N)","Credit (Y/N)","Documents",
        ):
            self.assertContains(edit_page,label)
        expected_status_order=(
            "id_lr_number","id_book_date","id_bill_no","lr-gr-autocomplete","id_arrived_date",
            "id_bill_date","id_articles","id_actual_weight","id_company_invoice_no",
            "lr-consignor-autocomplete","id_transport","lr-consignee-autocomplete","id_contents",
            "id_invoice_total","id_service_tax_details","id_paid","id_lorry_freight","id_hamali_dd",
            "id_receipt_charge","id_service_charge","id_service_tax","id_hamali_gd","id_demurrage",
            "id_local_charges","id_sub_total","id_discount_percent","id_discount_amount",
            "id_bill_amount","id_credit","id_documents",
        )
        self.assertEqual(
            [edit_page.content.index(f'id="{field_id}"'.encode()) for field_id in expected_status_order],
            sorted(edit_page.content.index(f'id="{field_id}"'.encode()) for field_id in expected_status_order),
        )
        update_data = self._lr_status_post_data(
            lr,
            bill_no="",
        )
        response = self.client.post(reverse("lr_edit", args=[lr.pk]), update_data)

        lr.refresh_from_db()
        self.assertRedirects(response, reverse("lr_status"))
        self.assertEqual(lr.awb_number, data["lr_number"])
        self.assertEqual(lr.articles, 7)
        self.assertEqual(lr.actual_weight, Decimal("13.250"))
        self.assertEqual(lr.lorry_freight, Decimal("125.00"))
        self.assertEqual(lr.hamali_dd, Decimal("5.00"))
        self.assertEqual(lr.sub_total, Decimal("146.00"))
        self.assertEqual(lr.discount_amount, Decimal("14.60"))
        self.assertEqual(lr.bill_amount, Decimal("131.40"))
        self.assertTrue(lr.paid)
        self.assertFalse(lr.credit)
        self.assertIsNone(lr.bill_date)
        self.assertIsNone(lr.sales_invoice_id)

    def test_staff_can_edit_bill_date_from_lr_status_details(self):
        page=self.client.get(reverse("lr_entry"))
        data=self._lr_post_data(page.context["lr_number"])
        self.client.post(reverse("lr_entry"),data)
        lr=Consignment.objects.get(awb_number=data["lr_number"])
        admin=get_user_model().objects.create_user(username="lr-status-admin",password="pass",is_staff=True)
        self.client.force_login(admin)

        edit_page=self.client.get(reverse("lr_edit",args=[lr.pk]))
        self.assertFalse(edit_page.context["form"].fields["bill_date"].disabled)
        response=self.client.post(
            reverse("lr_edit",args=[lr.pk]),
            self._lr_status_post_data(lr,bill_date="2026-11-19"),
        )

        lr.refresh_from_db()
        self.assertRedirects(response,reverse("lr_status"))
        self.assertEqual(lr.bill_date,date(2026,11,19))

    def test_duplicate_lr_number_is_rejected(self):
        first_page = self.client.get(reverse("lr_entry"))
        first_data = self._lr_post_data(first_page.context["lr_number"])
        self.client.post(reverse("lr_entry"), first_data)

        second_page = self.client.get(reverse("lr_entry"))
        duplicate_data = self._lr_post_data(
            first_data["lr_number"],
        )
        response = self.client.post(reverse("lr_entry"), duplicate_data)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "This LR number already exists.")
        self.assertEqual(Consignment.objects.count(), 1)

    def test_missing_destination_error_appears_without_extra_fields(self):
        page = self.client.get(reverse("lr_entry"))
        data = self._lr_post_data(
            page.context["lr_number"],
            destination="",
        )

        response = self.client.post(reverse("lr_entry"), data)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Select a destination.")
        self.assertNotContains(response, "More Details")

    def test_lr_autocomplete_searches_master_records(self):
        lookups = (
            ("customer", "LR-S-01", self.consignor.pk, "LR Consignor"),
            ("goods_receipt", "CROSS-LR", self.goods_receipt.pk, "MH12AA0001"),
            ("destination", "LR Destination", self.destination.pk, "LR Destination (LRD)"),
            ("branch", "BOM", self.booking_branch.pk, "BOM - Mumbai"),
        )
        for kind, query, expected_id, expected_label in lookups:
            with self.subTest(kind=kind):
                response = self.client.get(reverse("lr_autocomplete"), {"kind": kind, "q": query})
                self.assertEqual(response.status_code, 200)
                result = response.json()["results"][0]
                self.assertEqual(result["id"], expected_id)
                self.assertIn(expected_label, result["label"] + result.get("details", ""))

    def test_lr_autocomplete_requires_login(self):
        self.client.logout()

        response = self.client.get(
            reverse("lr_autocomplete"),
            {"kind": "customer", "q": "LR"},
        )

        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.url.startswith(reverse("login")))

    def test_lr_document_is_only_downloadable_after_login(self):
        page = self.client.get(reverse("lr_entry"))
        data = self._lr_post_data(page.context["lr_number"])
        self.client.post(reverse("lr_entry"), data)
        lr = Consignment.objects.get(awb_number=data["lr_number"])

        self.client.logout()
        anonymous_response = self.client.get(reverse("lr_document", args=[lr.pk]))
        self.assertRedirects(
            anonymous_response,
            f"{reverse('login')}?next={reverse('lr_document', args=[lr.pk])}",
        )

        self.client.force_login(self.employee)
        with TemporaryDirectory() as media_root, override_settings(MEDIA_ROOT=media_root):
            lr.documents.save("lr-attachment.txt", ContentFile(b"LR attachment"), save=True)
            try:
                response = self.client.get(reverse("lr_document", args=[lr.pk]))
                self.assertEqual(response.status_code, 200)
                self.assertIn("attachment", response["Content-Disposition"])
                self.assertEqual(b"".join(response.streaming_content), b"LR attachment")
            finally:
                lr.documents.delete(save=False)


class BillingDateEditTests(TestCase):
    def setUp(self):
        admin = get_user_model().objects.create_user(username="admin", password="pass", is_staff=True)
        self.client.force_login(admin)
        self.customer = Customer.objects.create(code="C-01", name="Test Customer")
        self.invoice = SalesInvoice.objects.create(invoice_no="INV-01", customer=self.customer)
        self.schedule = BillingSchedule.objects.create(schedule_no="BS-01", customer=self.customer)

    def test_admin_can_edit_invoice_and_schedule_dates(self):
        for record_type, record_id in (
            ("invoice", self.invoice.pk),
            ("schedule", self.schedule.pk),
        ):
            response = self.client.post(
                reverse("billing"),
                {
                    "record_type": record_type,
                    "record_id": record_id,
                    "billing_date": "2026-03-15",
                },
            )
            self.assertRedirects(response, reverse("billing"))

        self.invoice.refresh_from_db()
        self.schedule.refresh_from_db()
        self.assertEqual(self.invoice.invoice_date, date(2026, 3, 15))
        self.assertEqual(self.schedule.schedule_date, date(2026, 3, 15))


class RestApiTests(TestCase):
    def setUp(self):
        self.employee = get_user_model().objects.create_user(
            username="api-employee",
            password="Secure-test-password-2026",
        )
        self.staff = get_user_model().objects.create_user(
            username="api-staff",
            password="Secure-test-password-2026",
            is_staff=True,
        )
        self.client = APIClient()

    def test_api_requires_authentication_and_issues_jwt_tokens(self):
        anonymous_response = self.client.get(reverse("api_current_user"))
        self.assertEqual(anonymous_response.status_code, 401)

        token_response = self.client.post(
            reverse("api_token_obtain"),
            {
                "username": "api-employee",
                "password": "Secure-test-password-2026",
            },
            format="json",
        )

        self.assertEqual(token_response.status_code, 200)
        self.assertIn("access", token_response.data)
        self.client.credentials(
            HTTP_AUTHORIZATION=f"Bearer {token_response.data['access']}"
        )
        user_response = self.client.get(reverse("api_current_user"))
        self.assertEqual(user_response.status_code, 200)
        self.assertFalse(user_response.data["is_staff"])

    def test_employee_expense_api_forces_payment_and_scopes_entries_to_owner(self):
        other_employee = get_user_model().objects.create_user(username="other-api-employee")
        CashBookEntry.objects.create(
            voucher_no="CB-OTHER-API",
            entry_type=CashBookEntry.PAYMENT,
            classification="Tea",
            particulars="Other employee expense",
            amount=Decimal("15.00"),
            created_by=other_employee,
        )
        self.client.force_authenticate(self.employee)

        response = self.client.post(
            reverse("api-employee-expense-list"),
            {
                "entry_date": timezone.localdate().isoformat(),
                "classification": "Office supplies",
                "particulars": "Pens",
                "amount": "125.00",
                "entry_type": "receipt",
            },
            format="json",
        )

        self.assertEqual(response.status_code, 201)
        entry = CashBookEntry.objects.get(voucher_no=response.data["voucher_no"])
        self.assertEqual(entry.entry_type, CashBookEntry.PAYMENT)
        self.assertEqual(entry.created_by, self.employee)

        listed = self.client.get(reverse("api-cashbook-entry-list"))
        self.assertEqual(listed.status_code, 200)
        self.assertEqual(listed.data["count"], 1)
        self.assertEqual(listed.data["results"][0]["particulars"], "Pens")

        self.assertEqual(self.client.get(reverse("api-cashbook-day-list")).status_code, 403)

    def test_employee_lr_api_uses_imported_invoice_payment_classification(self):
        customer = Customer.objects.create(code="API-C1", name="API Customer")
        destination = Destination.objects.create(
            name="API Destination",
            billing_code="API",
        )
        receipt = GoodsReceipt.objects.create(gr_number="API-GR-1")
        batch = InvoiceImportBatch.objects.create(file_name="api-import.xlsx")
        ImportedInvoice.objects.create(
            batch=batch,
            row_number=1,
            lr_number="API-IMPORTED-LR",
            paid_flag=True,
            paid_amount=Decimal("240.00"),
        )
        self.client.force_authenticate(self.employee)

        response = self.client.post(
            reverse("api-consignment-list"),
            {
                "awb_number": "API-IMPORTED-LR",
                "goods_receipt": receipt.pk,
                "consignor": customer.pk,
                "consignee": customer.pk,
                "destination": destination.pk,
                "articles": 2,
            },
            format="json",
        )

        self.assertEqual(response.status_code, 201, response.data)
        lr = Consignment.objects.get(awb_number="API-IMPORTED-LR")
        self.assertTrue(lr.paid)
        self.assertFalse(lr.credit)
        self.assertEqual(lr.bill_amount, Decimal("0.00"))

    def test_staff_cashbook_api_records_count_and_returns_daily_summary(self):
        selected_date = timezone.localdate()
        self.client.force_authenticate(self.staff)
        entry_response = self.client.post(
            reverse("api-cashbook-entry-list"),
            {
                "entry_date": selected_date.isoformat(),
                "entry_type": "receipt",
                "classification": "Customer payment",
                "particulars": "Cash received",
                "amount": "250.00",
            },
            format="json",
        )
        self.assertEqual(entry_response.status_code, 201)

        count_response = self.client.post(
            reverse("api-cashbook-day-count"),
            {
                "cash_date": selected_date.isoformat(),
                "notes_500": 1,
                "notes_200": 1,
                "notes_100": 1,
            },
            format="json",
        )
        self.assertEqual(count_response.status_code, 200)
        self.assertEqual(count_response.data["cash_counted"], 800)

        report_response = self.client.get(
            reverse("api-cashbook-day-daily-summary"),
            {"date": selected_date.isoformat()},
        )
        self.assertEqual(report_response.status_code, 200)
        self.assertEqual(report_response.data["receipts"], Decimal("250.00"))
        self.assertEqual(report_response.data["expected_balance"], Decimal("250.00"))
        self.assertEqual(report_response.data["variance"], Decimal("550.00"))


class EmployeeBillEntryTests(TestCase):
    def setUp(self):
        self.employee = get_user_model().objects.create_user(username="billing-employee", password="pass")
        self.customer = Customer.objects.create(code="BILL-C-01", name="Billing Customer")
        self.client.force_login(self.employee)

    def test_employee_creates_bill_with_today_date_and_can_print_it(self):
        create_response = self.client.get(reverse("bill_create"))
        self.assertEqual(create_response.status_code, 200)
        self.assertContains(create_response, "cannot be changed")

        response = self.client.post(reverse("bill_create"), {
            "invoice_no": "EMP-INV-01",
            "customer": self.customer.pk,
            "schedule": "",
            "tax_amount": "4.00",
            "invoice_date": "1999-01-01",
            "lines-TOTAL_FORMS": "1",
            "lines-INITIAL_FORMS": "0",
            "lines-MIN_NUM_FORMS": "0",
            "lines-MAX_NUM_FORMS": "1000",
            "lines-0-description": "Transport service",
            "lines-0-consignment": "",
            "lines-0-quantity": "2",
            "lines-0-rate": "10.00",
        })

        invoice = SalesInvoice.objects.get(invoice_no="EMP-INV-01")
        self.assertRedirects(response, reverse("bill_print", args=[invoice.pk]))
        self.assertEqual(invoice.invoice_date, timezone.localdate())
        self.assertEqual(invoice.subtotal, 20)
        self.assertEqual(invoice.total, 24)
        self.assertEqual(invoice.created_by, self.employee)
        self.assertEqual(invoice.status,"posted")
        self.assertEqual(InvoiceLine.objects.filter(invoice=invoice).count(), 1)
        journal=JournalEntry.objects.get(entry_no=f"AUTO-SI-{invoice.pk}")
        self.assertTrue(journal.posted)
        self.assertEqual(journal.lines.aggregate(total=Sum("debit"))["total"],Decimal("24.00"))
        self.assertEqual(journal.lines.aggregate(total=Sum("credit"))["total"],Decimal("24.00"))
        self.assertContains(self.client.get(reverse("bill_print", args=[invoice.pk])), "Transport service")

    def test_lr_is_billed_from_the_separate_bill_form(self):
        destination = Destination.objects.create(name="Bill LR Destination", billing_code="BLR")
        lr = Consignment.objects.create(
            awb_number="LR-SEPARATE-BILL-01",
            consignor=self.customer,
            consignee=self.customer,
            destination=destination,
            created_by=self.employee,
        )

        response = self.client.post(reverse("bill_create"), {
            "invoice_no": "EMP-LR-BILL-01",
            "customer": self.customer.pk,
            "schedule": "",
            "tax_amount": "0.00",
            "lines-TOTAL_FORMS": "1",
            "lines-INITIAL_FORMS": "0",
            "lines-MIN_NUM_FORMS": "0",
            "lines-MAX_NUM_FORMS": "1000",
            "lines-0-description": "Transport service",
            "lines-0-consignment": lr.pk,
            "lines-0-quantity": "1",
            "lines-0-rate": "50.00",
        })

        invoice = SalesInvoice.objects.get(invoice_no="EMP-LR-BILL-01")
        lr.refresh_from_db()
        self.assertRedirects(response, reverse("bill_print", args=[invoice.pk]))
        self.assertEqual(invoice.lines.get().consignment, lr)
        self.assertEqual(lr.sales_invoice, invoice)
        self.assertEqual(lr.bill_date, timezone.localdate())
        self.assertIsNone(lr.bill_no)

    def test_employee_cannot_print_another_employees_bill(self):
        another_employee = get_user_model().objects.create_user(username="another-billing-employee")
        invoice = SalesInvoice.objects.create(
            invoice_no="PRIVATE-INV",
            customer=self.customer,
            created_by=another_employee,
        )

        self.assertEqual(self.client.get(reverse("bill_print", args=[invoice.pk])).status_code, 403)
