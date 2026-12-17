from decimal import Decimal, ROUND_HALF_UP
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone

class Customer(models.Model):
    CUSTOMER = "customer"
    CONSIGNOR = "consignor"
    CONSIGNEE = "consignee"
    ROLE_CHOICES = [(CUSTOMER,"Customer"),(CONSIGNOR,"Consignor"),(CONSIGNEE,"Consignee")]
    code = models.CharField(max_length=30, unique=True)
    name = models.CharField(max_length=180)
    roles = models.CharField(max_length=20, choices=ROLE_CHOICES, default=CUSTOMER)
    contact_person = models.CharField(max_length=120, blank=True)
    phone = models.CharField(max_length=30, blank=True)
    email = models.EmailField(blank=True)
    gstin = models.CharField(max_length=20, blank=True)
    address = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    def __str__(self): return f"{self.code} - {self.name}"
    class Meta: ordering = ["name"]

class Destination(models.Model):
    name = models.CharField(max_length=120, unique=True)
    billing_code = models.CharField(max_length=20)
    state = models.CharField(max_length=100, blank=True)
    is_active = models.BooleanField(default=True)
    def __str__(self): return f"{self.name} ({self.billing_code})"
    class Meta: ordering = ["name"]

class Branch(models.Model):
    code = models.CharField(max_length=30, unique=True)
    name = models.CharField(max_length=120)
    city = models.CharField(max_length=100, blank=True)
    is_active = models.BooleanField(default=True)
    def __str__(self): return f"{self.code} - {self.name}"
    class Meta: ordering = ["name"]

class InvoiceImportBatch(models.Model):
    file_name = models.CharField(max_length=255)
    uploaded_at = models.DateTimeField(auto_now_add=True)
    uploaded_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL)
    class Meta:
        ordering = ["-uploaded_at","-id"]
    def __str__(self): return f"{self.file_name} ({self.uploaded_at:%Y-%m-%d})"

class ImportedInvoice(models.Model):
    batch = models.ForeignKey(InvoiceImportBatch, on_delete=models.CASCADE, related_name="invoices")
    row_number = models.PositiveIntegerField()
    lr_number = models.CharField(max_length=60, db_index=True)
    substation = models.CharField(max_length=120, blank=True)
    eway_bill_status = models.CharField(max_length=60, blank=True)
    eway_bill_number = models.CharField(max_length=60, blank=True)
    article_count = models.PositiveIntegerField(default=1)
    billing_type = models.CharField(max_length=12, default="article", choices=[("article","Per Article"),("weight","Charged Weight")])
    main_invoice = models.CharField(max_length=60, blank=True)
    booking_date = models.DateField(null=True, blank=True)
    booked_from = models.CharField(max_length=120, blank=True)
    consignee_name = models.CharField(max_length=180, blank=True)
    consignee_gst = models.CharField(max_length=20, blank=True)
    consignor_name = models.CharField(max_length=180, blank=True)
    consignor_gst = models.CharField(max_length=20, blank=True)
    destination_name = models.CharField(max_length=120, blank=True)
    description = models.TextField(blank=True)
    to_pay = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    paid_amount = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    paid_flag = models.BooleanField(default=False)
    invoice_total = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    fov = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    less_amount = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    actual_weight = models.DecimalField(max_digits=12, decimal_places=3, default=0)
    charged_weight = models.DecimalField(max_digits=12, decimal_places=3, default=0)
    goods_value = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    dd_amount = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    consignee = models.ForeignKey(Customer, null=True, blank=True, on_delete=models.SET_NULL, related_name="imported_invoices_as_consignee")
    consignor = models.ForeignKey(Customer, null=True, blank=True, on_delete=models.SET_NULL, related_name="imported_invoices_as_consignor")
    destination = models.ForeignKey(Destination, null=True, blank=True, on_delete=models.SET_NULL, related_name="imported_invoices")
    area = models.CharField(max_length=120, blank=True)
    note = models.TextField(blank=True)

    class Meta:
        ordering = ["-batch__uploaded_at","-batch_id","-row_number","-id"]

    def __str__(self): return self.lr_number

class GoodsReceipt(models.Model):
    GOOD = "good"
    DAMAGED = "damaged"
    PARTIAL = "partial"
    CONDITION_CHOICES = [(GOOD,"Good"),(DAMAGED,"Damaged"),(PARTIAL,"Partially damaged")]
    gr_number = models.CharField(max_length=60, unique=True)
    received_date = models.DateField(default=timezone.localdate)
    arrived_date = models.DateField(default=timezone.localdate)
    godown_no = models.CharField(max_length=60, default="")
    vehicle_no = models.CharField(max_length=40, default="")
    token_no = models.CharField(max_length=40, default="")
    transport = models.CharField(max_length=120, default="")
    consignor = models.ForeignKey(Customer, null=True, blank=True, on_delete=models.PROTECT, related_name="goods_receipts")
    destination = models.ForeignKey(Destination, null=True, blank=True, on_delete=models.PROTECT)
    packages = models.PositiveIntegerField(default=1)
    actual_weight = models.DecimalField(max_digits=12, decimal_places=3, default=0)
    received_condition = models.CharField(max_length=12, choices=CONDITION_CHOICES, default=GOOD)
    remarks = models.TextField(blank=True)
    received_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL)
    created_at = models.DateTimeField(auto_now_add=True)
    def __str__(self): return self.gr_number
    class Meta: ordering = ["-received_date","-id"]

class RateMaster(models.Model):
    ARTICLE = "article"
    WEIGHT = "weight"
    BILLING_CHOICES = [(ARTICLE,"Per Article"),(WEIGHT,"Charged Weight")]
    customer = models.ForeignKey(Customer, on_delete=models.PROTECT, related_name="rates")
    destination = models.ForeignKey(Destination, on_delete=models.PROTECT)
    billing_type = models.CharField(max_length=12, choices=BILLING_CHOICES)
    article_rate = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    weight_rate = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    fov_rate = models.DecimalField(max_digits=8, decimal_places=3, default=0, help_text="Percentage rate; set 0 if not applicable.")
    gc_charge = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    other_charge = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    effective_from = models.DateField(default=timezone.localdate)
    effective_to = models.DateField(null=True, blank=True)
    is_active = models.BooleanField(default=True)
    class Meta:
        ordering = ["customer__name","destination__name"]
        constraints = [models.UniqueConstraint(fields=["customer","destination","billing_type","effective_from"], name="unique_customer_destination_rate_date")]
    def __str__(self): return f"{self.customer} / {self.destination} / {self.get_billing_type_display()}"

class Consignment(models.Model):
    ARRIVED="arrived"; PENDING="pending"; DISPATCHED="dispatched"; OUT="out_for_delivery"; DELIVERED="delivered"; HOLD="hold"; RETURNED="returned"
    STATUS_CHOICES=[(PENDING,"Booked"),(DISPATCHED,"In Transit"),(ARRIVED,"Arrived"),(OUT,"Out for delivery"),(DELIVERED,"Delivered"),(HOLD,"On Hold"),(RETURNED,"Returned")]
    ARTICLE="article"; WEIGHT="weight"
    BILLING_CHOICES=[(ARTICLE,"Per Article"),(WEIGHT,"Charged Weight")]
    awb_number = models.CharField(max_length=60, unique=True)
    company_invoice_no = models.CharField(max_length=60, blank=True)
    goods_receipt = models.ForeignKey(GoodsReceipt, null=True, blank=True, on_delete=models.SET_NULL, related_name="lorry_receipts")
    consignor = models.ForeignKey(Customer, on_delete=models.PROTECT, related_name="sent_consignments")
    consignee = models.ForeignKey(Customer, on_delete=models.PROTECT, related_name="received_consignments")
    destination = models.ForeignKey(Destination, on_delete=models.PROTECT)
    articles = models.PositiveIntegerField(default=1)
    actual_weight = models.DecimalField(max_digits=12, decimal_places=3, default=0)
    charged_weight = models.DecimalField(max_digits=12, decimal_places=3, default=0)
    packing = models.CharField(max_length=120, blank=True)
    invoice_value = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    invoice_total = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    from_location = models.CharField(max_length=120, blank=True)
    transport = models.CharField(max_length=120, blank=True)
    contents = models.TextField(blank=True)
    book_date = models.DateField(default=timezone.localdate)
    arrived_date = models.DateField(null=True, blank=True)
    bill_no = models.CharField(max_length=60, null=True, blank=True, unique=True)
    bill_date = models.DateField(null=True, blank=True)
    lorry_freight = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    hamali_dd = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    receipt_charge = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    service_charge = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    service_tax = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    service_tax_details = models.CharField(max_length=240, blank=True)
    hamali_gd = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    demurrage = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    local_charges = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    sub_total = models.DecimalField(max_digits=14, decimal_places=2, default=0, editable=False)
    discount_percent = models.DecimalField(max_digits=6, decimal_places=2, default=0)
    discount_amount = models.DecimalField(max_digits=14, decimal_places=2, default=0, editable=False)
    bill_amount = models.DecimalField(max_digits=14, decimal_places=2, default=0, editable=False)
    paid = models.BooleanField(default=False)
    credit = models.BooleanField(default=False)
    documents = models.FileField(upload_to="lr_documents/", blank=True)
    godown_no = models.CharField(max_length=60, blank=True)
    booking_branch = models.ForeignKey(Branch, null=True, blank=True, on_delete=models.SET_NULL, related_name="booked_lrs")
    delivery_branch = models.ForeignKey(Branch, null=True, blank=True, on_delete=models.SET_NULL, related_name="delivery_lrs")
    vehicle_number = models.CharField(max_length=40, blank=True)
    driver_name = models.CharField(max_length=120, blank=True)
    driver_mobile = models.CharField(max_length=30, blank=True)
    delivery_date = models.DateField(null=True, blank=True)
    sales_invoice = models.ForeignKey("SalesInvoice", null=True, blank=True, on_delete=models.SET_NULL, related_name="lorry_receipts")
    billing_type = models.CharField(max_length=12, choices=BILLING_CHOICES, default=ARTICLE)
    arrival_at = models.DateTimeField(default=timezone.now)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=PENDING)
    dispatched_at = models.DateTimeField(null=True, blank=True)
    delivered_at = models.DateTimeField(null=True, blank=True)
    imported_batch = models.CharField(max_length=80, blank=True)
    remarks = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL)
    def __str__(self): return self.awb_number
    class Meta:
        indexes = [
            models.Index(fields=["arrival_at"], name="lr_arrival_idx"),
            models.Index(fields=["status", "arrival_at"], name="lr_status_arrival_idx"),
        ]
    @property
    def is_overdue(self):
        return self.status not in [self.DELIVERED,self.RETURNED] and self.arrival_at <= timezone.now()-timezone.timedelta(hours=48)
    @property
    def billing_amount(self):
        rate = RateMaster.objects.filter(customer=self.consignor,destination=self.destination,billing_type=self.billing_type,is_active=True,effective_from__lte=timezone.localdate()).filter(models.Q(effective_to__isnull=True)|models.Q(effective_to__gte=timezone.localdate())).order_by("-effective_from").first()
        if not rate: return None
        if self.billing_type == self.ARTICLE:
            return (Decimal(self.articles)*rate.article_rate) + rate.gc_charge + rate.other_charge
        freight = Decimal(self.charged_weight)*rate.weight_rate
        fov = (self.invoice_value*rate.fov_rate/Decimal("100"))
        return freight + fov + rate.gc_charge + rate.other_charge
    def save(self,*args,**kwargs):
        charge_fields=(
            "lorry_freight","hamali_dd","receipt_charge","service_charge",
            "service_tax","hamali_gd","demurrage","local_charges",
        )
        charges=sum(
            (Decimal(str(getattr(self,field_name) or 0)) for field_name in charge_fields),
            Decimal("0.00"),
        )
        self.sub_total=charges.quantize(Decimal("0.01"),rounding=ROUND_HALF_UP)
        discount_percent=Decimal(str(self.discount_percent or 0))
        self.discount_amount=(self.sub_total*discount_percent/Decimal("100")).quantize(Decimal("0.01"),rounding=ROUND_HALF_UP)
        self.bill_amount=(self.sub_total-self.discount_amount).quantize(Decimal("0.01"),rounding=ROUND_HALF_UP)
        super().save(*args,**kwargs)

class BillingSchedule(models.Model):
    schedule_no = models.CharField(max_length=40, unique=True)
    customer = models.ForeignKey(Customer, on_delete=models.PROTECT)
    schedule_date = models.DateField(default=timezone.localdate)
    consignments = models.ManyToManyField(Consignment, related_name="schedules")
    created_at = models.DateTimeField(auto_now_add=True)
    def __str__(self): return self.schedule_no

class SalesInvoice(models.Model):
    invoice_no = models.CharField(max_length=40, unique=True)
    customer = models.ForeignKey(Customer, on_delete=models.PROTECT)
    invoice_date = models.DateField(default=timezone.localdate)
    schedule = models.ForeignKey(BillingSchedule, null=True, blank=True, on_delete=models.SET_NULL)
    subtotal = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    tax_amount = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    total = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    status = models.CharField(max_length=20, default="draft", choices=[("draft","Draft"),("posted","Posted"),("paid","Paid"),("cancelled","Cancelled")])
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="sales_invoices")
    created_at = models.DateTimeField(auto_now_add=True)
    def __str__(self): return self.invoice_no
    class Meta:
        indexes = [
            models.Index(fields=["invoice_date"], name="invoice_date_idx"),
        ]

class InvoiceLine(models.Model):
    invoice = models.ForeignKey(SalesInvoice, on_delete=models.CASCADE, related_name="lines")
    consignment = models.ForeignKey(Consignment, null=True, blank=True, on_delete=models.PROTECT)
    description = models.CharField(max_length=240)
    quantity = models.DecimalField(max_digits=12, decimal_places=3, default=1)
    rate = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    amount = models.DecimalField(max_digits=14, decimal_places=2, default=0)

class CashBookEntry(models.Model):
    RECEIPT="receipt"; PAYMENT="payment"
    TYPE_CHOICES=[(RECEIPT,"Receipt"),(PAYMENT,"Payment")]
    voucher_no = models.CharField(max_length=40, unique=True)
    entry_date = models.DateField(default=timezone.localdate)
    entry_type = models.CharField(max_length=10, choices=TYPE_CHOICES)
    classification = models.CharField(max_length=120)
    particulars = models.CharField(max_length=240)
    amount = models.DecimalField(max_digits=14, decimal_places=2)
    reference = models.CharField(max_length=100, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)
    created_at = models.DateTimeField(auto_now_add=True)
    def __str__(self): return self.voucher_no
    class Meta:
        indexes = [
            models.Index(fields=["entry_date", "entry_type"], name="cashbook_date_type_idx"),
            models.Index(
                fields=["created_by", "entry_type", "entry_date"],
                name="cashbook_user_type_date_idx",
            ),
        ]

class CashBookDay(models.Model):
    cash_date = models.DateField(unique=True)
    opening_balance = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    notes_500 = models.PositiveIntegerField(default=0)
    notes_200 = models.PositiveIntegerField(default=0)
    notes_100 = models.PositiveIntegerField(default=0)
    notes_50 = models.PositiveIntegerField(default=0)
    notes_20 = models.PositiveIntegerField(default=0)
    notes_10 = models.PositiveIntegerField(default=0)
    notes_5 = models.PositiveIntegerField(default=0)
    notes_2 = models.PositiveIntegerField(default=0)
    notes_1 = models.PositiveIntegerField(default=0)
    counted_at = models.DateTimeField(null=True, blank=True)
    counted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
    )

    @property
    def cash_counted(self):
        return sum(
            denomination * getattr(self, f"notes_{denomination}")
            for denomination in (500, 200, 100, 50, 20, 10, 5, 2, 1)
        )

    def __str__(self):
        return f"Cash count - {self.cash_date}"

class TDSEntry(models.Model):
    customer = models.ForeignKey(Customer, on_delete=models.PROTECT)
    transaction_date = models.DateField(default=timezone.localdate)
    reference = models.CharField(max_length=100)
    section = models.CharField(max_length=20, blank=True)
    taxable_amount = models.DecimalField(max_digits=14, decimal_places=2)
    rate_percent = models.DecimalField(max_digits=7, decimal_places=3)
    tds_amount = models.DecimalField(max_digits=14, decimal_places=2, editable=False)
    certificate_no = models.CharField(max_length=100, blank=True)
    remarks = models.TextField(blank=True)
    def save(self,*args,**kwargs):
        self.tds_amount=(self.taxable_amount*self.rate_percent/Decimal("100")).quantize(Decimal("0.01"))
        super().save(*args,**kwargs)
    def __str__(self): return f"{self.customer} - {self.tds_amount}"

class Account(models.Model):
    ASSET="asset"; LIABILITY="liability"; INCOME="income"; EXPENSE="expense"; EQUITY="equity"
    TYPES=[(ASSET,"Asset"),(LIABILITY,"Liability"),(INCOME,"Income"),(EXPENSE,"Expense"),(EQUITY,"Equity")]
    code=models.CharField(max_length=20,unique=True); name=models.CharField(max_length=120); account_type=models.CharField(max_length=15,choices=TYPES); is_active=models.BooleanField(default=True)
    def clean(self):
        super().clean()
        if self.code.strip().upper().startswith("SYS-"):
            raise ValidationError({"code":"Codes beginning with SYS- are reserved for system accounts."})
    def __str__(self): return f"{self.code} - {self.name}"

class JournalEntry(models.Model):
    entry_no=models.CharField(max_length=40,unique=True); entry_date=models.DateField(default=timezone.localdate); narration=models.CharField(max_length=240); posted=models.BooleanField(default=False); created_at=models.DateTimeField(auto_now_add=True)
    def __str__(self): return self.entry_no

class JournalLine(models.Model):
    journal=models.ForeignKey(JournalEntry,on_delete=models.CASCADE,related_name="lines"); account=models.ForeignKey(Account,on_delete=models.PROTECT); debit=models.DecimalField(max_digits=14,decimal_places=2,default=0); credit=models.DecimalField(max_digits=14,decimal_places=2,default=0)


class Employee(models.Model):
    MONTHLY = "monthly"
    DAILY = "daily"
    PAY_BASIS_CHOICES = [(MONTHLY, "Monthly salary"), (DAILY, "Daily wages")]

    employee_code = models.CharField(max_length=30, unique=True)
    name = models.CharField(max_length=180)
    linked_user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="salary_profile",
    )
    phone = models.CharField(max_length=30, blank=True)
    designation = models.CharField(max_length=120, blank=True)
    pay_basis = models.CharField(max_length=10, choices=PAY_BASIS_CHOICES)
    monthly_salary = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    daily_rate = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    joined_on = models.DateField(null=True, blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name", "employee_code"]

    def __str__(self):
        return f"{self.employee_code} - {self.name}"


class PayrollRun(models.Model):
    DRAFT = "draft"
    POSTED = "posted"
    STATUS_CHOICES = [(DRAFT, "Draft"), (POSTED, "Posted")]

    period_start = models.DateField(unique=True)
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default=DRAFT)
    expense_account = models.ForeignKey(
        Account, on_delete=models.PROTECT, related_name="payroll_expense_runs"
    )
    payable_account = models.ForeignKey(
        Account, on_delete=models.PROTECT, related_name="payroll_payable_runs"
    )
    journal_entry = models.OneToOneField(
        JournalEntry,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="payroll_run",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="created_payroll_runs",
    )
    posted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="posted_payroll_runs",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    posted_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-period_start"]

    def __str__(self):
        return self.period_start.strftime("%B %Y")


class PayrollLine(models.Model):
    run = models.ForeignKey(PayrollRun, on_delete=models.PROTECT, related_name="lines")
    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="payroll_lines")
    employee_code = models.CharField(max_length=30)
    employee_name = models.CharField(max_length=180)
    pay_basis = models.CharField(max_length=10, choices=Employee.PAY_BASIS_CHOICES)
    rate_snapshot = models.DecimalField(max_digits=14, decimal_places=2)
    days_worked = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    include_in_payroll = models.BooleanField(default=True)
    gross_amount = models.DecimalField(max_digits=14, decimal_places=2, default=0)

    class Meta:
        ordering = ["employee_name", "employee_code"]
        constraints = [
            models.UniqueConstraint(
                fields=["run", "employee"],
                name="unique_employee_in_payroll_run",
            )
        ]

    def save(self, *args, **kwargs):
        if self.pay_basis == Employee.MONTHLY:
            self.gross_amount = self.rate_snapshot.quantize(Decimal("0.01"))
            self.days_worked = Decimal("0.00")
        else:
            self.gross_amount = (
                self.rate_snapshot * self.days_worked
            ).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.employee_name} - {self.run}"


class PayrollPayment(models.Model):
    CASH = "cash"
    BANK = "bank"
    PAYMENT_METHOD_CHOICES = [(CASH, "Cash"), (BANK, "Bank transfer")]

    line = models.ForeignKey(
        PayrollLine, on_delete=models.PROTECT, related_name="payments"
    )
    payment_no = models.CharField(max_length=40, unique=True)
    payment_date = models.DateField(default=timezone.localdate)
    method = models.CharField(max_length=10, choices=PAYMENT_METHOD_CHOICES)
    payment_account = models.ForeignKey(Account, on_delete=models.PROTECT)
    amount = models.DecimalField(max_digits=14, decimal_places=2)
    reference = models.CharField(max_length=100, blank=True)
    journal_entry = models.OneToOneField(
        JournalEntry, on_delete=models.PROTECT, related_name="payroll_payment"
    )
    cashbook_entry = models.OneToOneField(
        CashBookEntry,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="payroll_payment",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-payment_date", "-id"]

    def __str__(self):
        return self.payment_no
