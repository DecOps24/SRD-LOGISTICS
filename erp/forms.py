from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.forms import UserCreationForm
from decimal import Decimal
from django.utils import timezone
import re
from .models import Account, Branch, Customer, Destination, GoodsReceipt, RateMaster, Consignment, ImportedInvoice, CashBookEntry, CashBookDay, TDSEntry, SalesInvoice, JournalEntry
class StyledModelForm(forms.ModelForm):
    def __init__(self,*args,**kwargs):
        super().__init__(*args,**kwargs)
        for field in self.fields.values():
            if isinstance(field.widget,forms.CheckboxInput):
                widget_class="form-check-input"
            elif isinstance(field.widget,forms.Select):
                widget_class="form-select"
            else:
                widget_class="form-control"
            classes=field.widget.attrs.get("class","").split()
            if widget_class not in classes:
                classes.insert(0,widget_class)
            field.widget.attrs["class"]=" ".join(classes)

class StaffUserCreationForm(UserCreationForm):
    class Meta:
        model=get_user_model()
        fields=("username",)

    def __init__(self,*args,**kwargs):
        super().__init__(*args,**kwargs)
        self.fields["username"].help_text=""
        for field in self.fields.values():
            field.widget.attrs["class"]="form-control"

class CustomerForm(StyledModelForm):
    class Meta:
        model=Customer
        fields=["code","name","roles","contact_person","phone","email","gstin","address","is_active"]
class DestinationForm(StyledModelForm):
    class Meta: model=Destination; fields=["name","billing_code","state","is_active"]
class BranchForm(StyledModelForm):
    class Meta:
        model=Branch
        fields=["code","name","city","is_active"]
class GoodsReceiptForm(StyledModelForm):
    class Meta:
        model=GoodsReceipt
        fields=["gr_number","received_date","arrived_date","godown_no","vehicle_no","token_no","transport"]
        widgets={
            "received_date":forms.DateInput(attrs={"type":"date"}),
            "arrived_date":forms.DateInput(attrs={"type":"date"}),
        }
    def __init__(self,*args,**kwargs):
        super().__init__(*args,**kwargs)
        self.fields["gr_number"].label="Crossing Number"
        self.fields["received_date"].label="G.R Date"
        self.fields["arrived_date"].label="Arrived Date"
        self.fields["godown_no"].label="Godown No"
        self.fields["vehicle_no"].label="Vehicle No"
        self.fields["token_no"].label="Token No"
        self.fields["transport"].label="Transport"
class RateMasterForm(StyledModelForm):
    class Meta:
        model=RateMaster
        fields=["customer","destination","billing_type","article_rate","weight_rate","fov_rate","gc_charge","other_charge","effective_from","effective_to","is_active"]
        widgets={"effective_from":forms.DateInput(attrs={"type":"date"}),"effective_to":forms.DateInput(attrs={"type":"date"})}
class ConsignmentForm(StyledModelForm):
    class Meta:
        model=Consignment
        fields=["awb_number","company_invoice_no","consignor","consignee","destination","articles","actual_weight","charged_weight","invoice_value","billing_type","arrival_at","status","remarks"]
        widgets={"arrival_at":forms.DateTimeInput(attrs={"type":"datetime-local"},format="%Y-%m-%dT%H:%M")}
    def __init__(self,*args,**kwargs):
        super().__init__(*args,**kwargs); self.fields["arrival_at"].input_formats=["%Y-%m-%dT%H:%M"]
        self.fields["awb_number"].label="LR Number"
        self.fields["arrival_at"].label="LR Date and Time"
        self.fields["status"].label="LR Status"
        self.fields["articles"].label="Packages / Articles"
        self.fields["consignor"].queryset=Customer.objects.filter(is_active=True)
        self.fields["consignee"].queryset=Customer.objects.filter(is_active=True)
        self.fields["destination"].queryset=Destination.objects.filter(is_active=True)
class EmployeeConsignmentForm(ConsignmentForm):
    class Meta(ConsignmentForm.Meta):
        fields=[field for field in ConsignmentForm.Meta.fields if field != "invoice_value"]

class LorryReceiptForm(StyledModelForm):
    lr_number=forms.CharField(label="LR No",widget=forms.TextInput(attrs={
        "class":"form-control","placeholder":"Enter LR No","autofocus":True,
    }))
    paid=forms.TypedChoiceField(
        label="Paid (Y/N)",choices=(("N","N"),("Y","Y")),
        coerce=lambda value:value=="Y",required=False,empty_value=False,widget=forms.Select,
    )
    credit=forms.TypedChoiceField(
        label="Credit (Y/N)",choices=(("N","N"),("Y","Y")),
        coerce=lambda value:value=="Y",required=False,empty_value=False,widget=forms.Select,
    )
    sub_total=forms.DecimalField(
        label="Sub Total",max_digits=14,decimal_places=2,required=False,disabled=True,
        widget=forms.NumberInput(attrs={"data-lr-calculated":"subtotal","step":"0.01"}),
    )
    discount_amount=forms.DecimalField(
        label="Discount Amount",max_digits=14,decimal_places=2,required=False,disabled=True,
        widget=forms.NumberInput(attrs={"data-lr-calculated":"discount","step":"0.01"}),
    )
    bill_amount=forms.DecimalField(
        label="Bill Amount",max_digits=14,decimal_places=2,required=False,disabled=True,
        widget=forms.NumberInput(attrs={"data-lr-calculated":"bill","step":"0.01"}),
    )

    class Meta:
        model=Consignment
        fields=[
            "goods_receipt","destination","articles","book_date","arrived_date","actual_weight","bill_no","bill_date",
            "company_invoice_no","consignor","consignee","invoice_total","transport","contents","service_tax_details",
            "lorry_freight","hamali_dd","receipt_charge","service_charge","service_tax","hamali_gd","demurrage",
            "local_charges","discount_percent","paid","credit","godown_no","charged_weight","invoice_value",
            "billing_type","packing","from_location","booking_branch","delivery_branch","driver_name",
            "driver_mobile","delivery_date","documents","remarks",
        ]
        widgets={
            "book_date":forms.DateInput(attrs={"type":"date"}),
            "arrived_date":forms.DateInput(attrs={"type":"date"}),
            "bill_date":forms.DateInput(attrs={"type":"date"}),
            "delivery_date":forms.DateInput(attrs={"type":"date"}),
            "articles":forms.NumberInput(attrs={"min":"1","step":"1"}),
            "actual_weight":forms.NumberInput(attrs={"min":"0","step":"0.001"}),
            "charged_weight":forms.NumberInput(attrs={"min":"0","step":"0.001"}),
            "invoice_value":forms.NumberInput(attrs={"min":"0","step":"0.01"}),
            "lorry_freight":forms.NumberInput(attrs={"min":"0","step":"0.01"}),
            "hamali_dd":forms.NumberInput(attrs={"min":"0","step":"0.01"}),
            "receipt_charge":forms.NumberInput(attrs={"min":"0","step":"0.01"}),
            "service_charge":forms.NumberInput(attrs={"min":"0","step":"0.01"}),
            "service_tax":forms.NumberInput(attrs={"min":"0","step":"0.01"}),
            "hamali_gd":forms.NumberInput(attrs={"min":"0","step":"0.01"}),
            "demurrage":forms.NumberInput(attrs={"min":"0","step":"0.01"}),
            "local_charges":forms.NumberInput(attrs={"min":"0","step":"0.01"}),
            "discount_percent":forms.NumberInput(attrs={"min":"0","max":"100","step":"0.01"}),
            "invoice_total":forms.NumberInput(attrs={"min":"0","step":"0.01"}),
            "contents":forms.TextInput(attrs={"placeholder":"Enter contents"}),
            "documents":forms.ClearableFileInput(attrs={"class":"form-control"}),
        }

    def __init__(self,*args,**kwargs):
        super().__init__(*args,**kwargs)
        if self.instance.pk:
            self.initial["paid"]="Y" if self.instance.paid else "N"
            self.initial["credit"]="Y" if self.instance.credit else "N"
        elif not self.is_bound:
            self.initial.setdefault("paid","N")
            self.initial.setdefault("credit","N")
            self.initial.setdefault("billing_type",Consignment.ARTICLE)
        for field_name in (
            "actual_weight","charged_weight","invoice_value","invoice_total","lorry_freight","hamali_dd",
            "receipt_charge","service_charge","service_tax","hamali_gd","demurrage","local_charges",
            "discount_percent","arrived_date","bill_no","bill_date","transport","contents","service_tax_details",
        ):
            self.fields[field_name].required=False
        self.fields["goods_receipt"].queryset=GoodsReceipt.objects.order_by("-received_date","-id")
        self.fields["goods_receipt"].required=False
        self.fields["consignor"].queryset=Customer.objects.filter(is_active=True)
        self.fields["consignee"].queryset=Customer.objects.filter(is_active=True)
        self.fields["destination"].queryset=Destination.objects.filter(is_active=True)
        self.fields["destination"].required=False
        self.fields["billing_type"].required=False
        self.fields["booking_branch"].queryset=Branch.objects.filter(is_active=True)
        self.fields["delivery_branch"].queryset=Branch.objects.filter(is_active=True)
        for field_name in ("goods_receipt","consignor","consignee","destination","booking_branch","delivery_branch"):
            self.fields[field_name].widget=forms.HiddenInput()
        for field_name in (
            "charged_weight","invoice_value","billing_type","packing","from_location","remarks","godown_no",
            "booking_branch","delivery_branch","driver_name","driver_mobile","delivery_date",
        ):
            self.fields[field_name].widget=forms.HiddenInput()
        self.fields["consignor"].required=False
        self.fields["consignee"].required=False
        self.fields["goods_receipt"].label="GR No"
        self.fields["book_date"].label="Book Date"
        self.fields["arrived_date"].label="Arrived Date"
        self.fields["articles"].label="Articles"
        self.fields["actual_weight"].label="Weight"
        self.fields["billing_type"].label="Billing Type"
        self.fields["charged_weight"].label="Charged Weight"
        self.fields["bill_no"].label="Bill No"
        self.fields["bill_date"].label="Bill Date"
        self.fields["lorry_freight"].label="Lorry Freight"
        self.fields["hamali_dd"].label="Hamali D.D"
        self.fields["receipt_charge"].label="Receipt Charge"
        self.fields["service_charge"].label="Service Charge"
        self.fields["service_tax"].label="Service Tax"
        self.fields["hamali_gd"].label="Hamali G.D"
        self.fields["demurrage"].label="Demurrage"
        self.fields["local_charges"].label="Local Charges"
        self.fields["discount_percent"].label="Discount %"
        self.fields["invoice_total"].label="Invoice Total"
        self.fields["invoice_value"].label="Value of Goods"
        self.fields["company_invoice_no"].label="Invoice No"
        self.fields["from_location"].label="Booked From"
        self.fields["driver_name"].label="Driver Name"
        self.fields["documents"].label="Documents"
        self.fields["godown_no"].label="Godown No"
        self.fields["booking_branch"].label="Booking Branch"
        self.fields["delivery_branch"].label="Delivery Branch"
        self.fields["driver_mobile"].label="Driver Mobile"
        self.fields["delivery_date"].label="Delivery Date"
        self.fields["contents"].label="Contents"
        self.fields["service_tax_details"].label="S.T Details"
        self.fields["transport"].label="Transport"
        self.fields["discount_amount"].label="Discount Amount"
        self.fields["bill_amount"].label="Bill Amount"
        self.fields["sub_total"].label="Sub Total"
        for field_name in (
            "actual_weight","charged_weight","invoice_value","invoice_total","lorry_freight","hamali_dd",
            "receipt_charge","service_charge","service_tax","hamali_gd","demurrage","local_charges",
        ):
            self.fields[field_name].min_value=Decimal("0")
        self.fields["discount_percent"].min_value=Decimal("0")
        self.fields["discount_percent"].max_value=Decimal("100")

    def clean_lr_number(self):
        value=self.cleaned_data.get("lr_number","")
        if not value:
            return value
        is_generated_reference=re.fullmatch(r"LR-\d{8}-[A-F0-9]{8}",value)
        imported=ImportedInvoice.objects.filter(lr_number__iexact=value).order_by(
            "-batch__uploaded_at","-batch_id","-row_number","-id",
        ).first()
        if not is_generated_reference and not imported:
            raise forms.ValidationError("Enter an LR number from an imported invoice or use the generated LR number.")
        if imported:
            value=imported.lr_number
        if self.instance.pk and value != self.instance.awb_number:
            raise forms.ValidationError("The LR number cannot be changed.")
        if Consignment.objects.exclude(pk=self.instance.pk).filter(awb_number=value).exists():
            raise forms.ValidationError("This LR number already exists.")
        return value

    def clean(self):
        cleaned_data=super().clean()
        amount_fields=(
            "invoice_value","invoice_total","lorry_freight","hamali_dd","receipt_charge","service_charge",
            "service_tax","hamali_gd","demurrage","local_charges","discount_percent",
        )
        for field_name in amount_fields:
            if cleaned_data.get(field_name) is None:
                cleaned_data[field_name]=Decimal("0.00")
        for field_name in ("actual_weight","charged_weight"):
            if cleaned_data.get(field_name) is None:
                cleaned_data[field_name]=Decimal("0.000")
        if cleaned_data.get("articles") is None:
            cleaned_data["articles"]=1
        if not cleaned_data.get("billing_type"):
            cleaned_data["billing_type"]=Consignment.ARTICLE
        if cleaned_data.get("book_date") is None:
            cleaned_data["book_date"]=timezone.localdate()
        for field_name,message in (
            ("goods_receipt","Select a GR entry."),
            ("consignor","Select a consignor."),
            ("consignee","Select a consignee."),
        ):
            if not cleaned_data.get(field_name):
                self.add_error(field_name,message)
        if not cleaned_data.get("destination"):
            self.add_error("destination","Select a destination.")
        for field_name in amount_fields:
            value=cleaned_data.get(field_name)
            if value is not None and value < 0:
                self.add_error(field_name,"Amount cannot be negative.")
        for field_name in ("actual_weight","charged_weight"):
            weight=cleaned_data.get(field_name)
            if weight is not None and weight < 0:
                self.add_error(field_name,"Weight cannot be negative.")
        return cleaned_data

class LorryReceiptStatusForm(StyledModelForm):
    lr_number=forms.CharField(label="LR No",required=False,disabled=True,widget=forms.TextInput(attrs={"class":"form-control"}))
    paid=forms.TypedChoiceField(
        label="Paid (Y/N)",choices=(("N","N"),("Y","Y")),
        coerce=lambda value:value=="Y",required=False,empty_value=False,widget=forms.Select,
    )
    credit=forms.TypedChoiceField(
        label="Credit (Y/N)",choices=(("N","N"),("Y","Y")),
        coerce=lambda value:value=="Y",required=False,empty_value=False,widget=forms.Select,
    )
    sub_total=forms.DecimalField(
        label="Sub Total",max_digits=14,decimal_places=2,required=False,disabled=True,
        widget=forms.NumberInput(attrs={"data-lr-calculated":"subtotal","step":"0.01"}),
    )
    discount_amount=forms.DecimalField(
        label="Discount Amount",max_digits=14,decimal_places=2,required=False,disabled=True,
        widget=forms.NumberInput(attrs={"data-lr-calculated":"discount","step":"0.01"}),
    )
    bill_amount=forms.DecimalField(
        label="Bill Amount",max_digits=14,decimal_places=2,required=False,disabled=True,
        widget=forms.NumberInput(attrs={"data-lr-calculated":"bill","step":"0.01"}),
    )

    class Meta:
        model=Consignment
        fields=[
            "goods_receipt","destination","articles","book_date","arrived_date","actual_weight","bill_no","bill_date",
            "company_invoice_no","consignor","consignee","invoice_total","transport","contents","service_tax_details",
            "lorry_freight","hamali_dd","receipt_charge","service_charge","service_tax","hamali_gd","demurrage",
            "local_charges","discount_percent","paid","credit","documents",
        ]
        widgets={
            "book_date":forms.DateInput(attrs={"type":"date"}),
            "arrived_date":forms.DateInput(attrs={"type":"date"}),
            "bill_date":forms.DateInput(attrs={"type":"date"}),
            "articles":forms.NumberInput(attrs={"min":"1","step":"1"}),
            "actual_weight":forms.NumberInput(attrs={"min":"0","step":"0.001"}),
            "invoice_total":forms.NumberInput(attrs={"min":"0","step":"0.01"}),
            "lorry_freight":forms.NumberInput(attrs={"min":"0","step":"0.01"}),
            "hamali_dd":forms.NumberInput(attrs={"min":"0","step":"0.01"}),
            "receipt_charge":forms.NumberInput(attrs={"min":"0","step":"0.01"}),
            "service_charge":forms.NumberInput(attrs={"min":"0","step":"0.01"}),
            "service_tax":forms.NumberInput(attrs={"min":"0","step":"0.01"}),
            "hamali_gd":forms.NumberInput(attrs={"min":"0","step":"0.01"}),
            "demurrage":forms.NumberInput(attrs={"min":"0","step":"0.01"}),
            "local_charges":forms.NumberInput(attrs={"min":"0","step":"0.01"}),
            "discount_percent":forms.NumberInput(attrs={"min":"0","max":"100","step":"0.01"}),
            "contents":forms.TextInput(attrs={"placeholder":"Enter contents"}),
            "documents":forms.ClearableFileInput(attrs={"class":"form-control"}),
        }

    def __init__(self,*args,user=None,**kwargs):
        super().__init__(*args,**kwargs)
        if self.instance.pk:
            self.initial["paid"]="Y" if self.instance.paid else "N"
            self.initial["credit"]="Y" if self.instance.credit else "N"
            for name in ("sub_total","discount_amount","bill_amount"):
                self.initial[name]=getattr(self.instance,name)
        if user is not None and not user.is_staff:
            self.fields["bill_date"].disabled=True
        self.fields["goods_receipt"].queryset=GoodsReceipt.objects.all()
        self.fields["consignor"].queryset=Customer.objects.all()
        self.fields["consignee"].queryset=Customer.objects.all()
        self.fields["destination"].queryset=Destination.objects.all()
        for field_name in ("goods_receipt","consignor","consignee","destination"):
            self.fields[field_name].widget=forms.HiddenInput()
        self.fields["goods_receipt"].label="GR No"
        self.fields["book_date"].label="Book Date"
        self.fields["arrived_date"].label="Arrived Date"
        self.fields["actual_weight"].label="Weight"
        self.fields["bill_no"].label="Bill No"
        self.fields["bill_date"].label="Bill Date"
        self.fields["company_invoice_no"].label="Invoice No"
        self.fields["invoice_total"].label="Invoice Total"
        self.fields["transport"].label="Transport"
        self.fields["contents"].label="Contents"
        self.fields["articles"].label="Articles"
        self.fields["service_tax_details"].label="S.T Details"
        for field_name,label in (
            ("lorry_freight","Lorry Freight"),
            ("hamali_dd","Hamali D.D"),
            ("receipt_charge","Receipt Charge"),
            ("service_charge","Service Charge"),
            ("service_tax","Service Tax"),
            ("hamali_gd","Hamali G.D"),
            ("demurrage","Demurrage"),
            ("local_charges","Local Charges"),
            ("discount_percent","Discount %"),
        ):
            self.fields[field_name].label=label
        self.fields["actual_weight"].min_value=Decimal("0")
        for field_name in ("invoice_total","lorry_freight","hamali_dd","receipt_charge","service_charge","service_tax","hamali_gd","demurrage","local_charges"):
            self.fields[field_name].min_value=Decimal("0")

    def clean_lr_number(self):
        value=self.cleaned_data.get("lr_number","")
        if value and value!=self.instance.awb_number:
            raise forms.ValidationError("The LR number cannot be changed.")
        return value

    def clean_bill_no(self):
        value=self.cleaned_data.get("bill_no")
        value=value.strip() if value else ""
        if value and Consignment.objects.exclude(pk=self.instance.pk).filter(bill_no=value).exists():
            raise forms.ValidationError("This bill number already exists.")
        return value or None

    def clean(self):
        cleaned_data=super().clean()
        charge_fields=(
            "actual_weight","invoice_total","lorry_freight","hamali_dd","receipt_charge","service_charge",
            "service_tax","hamali_gd","demurrage","local_charges","discount_percent",
        )
        for field_name in charge_fields:
            if cleaned_data.get(field_name) is None:
                cleaned_data[field_name]=Decimal("0.00")
            elif cleaned_data[field_name]<0:
                self.add_error(field_name,"Amount cannot be negative.")
        discount_percent=cleaned_data.get("discount_percent")
        if discount_percent is not None and discount_percent>100:
            self.add_error("discount_percent","Discount must be between 0 and 100.")
        if cleaned_data.get("articles") is None:
            cleaned_data["articles"]=1
        if cleaned_data.get("book_date") is None:
            cleaned_data["book_date"]=timezone.localdate()
        for field_name,message in (
            ("goods_receipt","Select a GR entry."),
            ("consignor","Select a consignor."),
            ("consignee","Select a consignee."),
            ("destination","Select a destination."),
        ):
            if not cleaned_data.get(field_name):
                self.add_error(field_name,message)
        return cleaned_data

class CashBookForm(StyledModelForm):
    amount=forms.DecimalField(
        max_digits=14,
        decimal_places=2,
        min_value=Decimal("0.01"),
        widget=forms.NumberInput(attrs={"class":"form-control","min":"0.01","step":"0.01"}),
    )

    class Meta:
        model=CashBookEntry
        fields=["entry_date","entry_type","classification","particulars","amount","reference"]
        labels={
            "entry_date":"Transaction date",
            "entry_type":"Cash flow",
            "classification":"Category",
            "particulars":"Narration",
            "amount":"Amount (₹)",
            "reference":"Bill / reference number",
        }
        widgets={"entry_date":forms.DateInput(attrs={"type":"date"})}

class EmployeeCashExpenseForm(StyledModelForm):
    amount=forms.DecimalField(
        max_digits=14,
        decimal_places=2,
        min_value=Decimal("0.01"),
        widget=forms.NumberInput(attrs={"class":"form-control","min":"0.01","step":"0.01"}),
    )

    class Meta:
        model=CashBookEntry
        fields=["entry_date","classification","particulars","amount","reference"]
        labels={
            "entry_date":"Expense date",
            "classification":"Expense type",
            "particulars":"Description / narration",
            "amount":"Amount paid (₹)",
            "reference":"Receipt / reference (optional)",
        }
        widgets={"entry_date":forms.DateInput(attrs={"type":"date"})}

    def clean_entry_date(self):
        entry_date=self.cleaned_data["entry_date"]
        if entry_date>timezone.localdate():
            raise forms.ValidationError("Expense date cannot be in the future.")
        return entry_date

class CashBookDayForm(StyledModelForm):
    opening_balance=forms.DecimalField(
        max_digits=14,
        decimal_places=2,
        min_value=Decimal("0"),
        widget=forms.NumberInput(attrs={"class":"form-control","min":"0","step":"0.01"}),
        label="Opening cash (₹)",
    )

    class Meta:
        model=CashBookDay
        fields=[
            "opening_balance",
            "notes_500","notes_200","notes_100","notes_50","notes_20",
            "notes_10","notes_5","notes_2","notes_1",
        ]
        labels={
            "notes_500":"₹500 notes",
            "notes_200":"₹200 notes",
            "notes_100":"₹100 notes",
            "notes_50":"₹50 notes",
            "notes_20":"₹20 notes",
            "notes_10":"₹10 notes",
            "notes_5":"₹5 coins/notes",
            "notes_2":"₹2 coins",
            "notes_1":"₹1 coins",
        }

    def __init__(self,*args,**kwargs):
        super().__init__(*args,**kwargs)
        for field_name in self.Meta.fields:
            if field_name.startswith("notes_"):
                denomination=field_name.split("_",1)[1]
                self.fields[field_name].widget.attrs.update({
                    "class":"form-control cash-note-count",
                    "min":"0",
                    "step":"1",
                    "data-denomination":denomination,
                })

class TDSForm(StyledModelForm):
    class Meta:
        model=TDSEntry
        fields=["customer","transaction_date","reference","section","taxable_amount","rate_percent","certificate_no","remarks"]
        widgets={"transaction_date":forms.DateInput(attrs={"type":"date"})}

class InvoiceEntryForm(StyledModelForm):
    tax_amount=forms.DecimalField(
        max_digits=14,decimal_places=2,min_value=Decimal("0"),
        widget=forms.NumberInput(attrs={"class":"form-control","step":"0.01"}),
    )

    class Meta:
        model=SalesInvoice
        fields=["invoice_no","customer","schedule","tax_amount"]

    def __init__(self,*args,**kwargs):
        super().__init__(*args,**kwargs)
        self.fields["customer"].queryset=Customer.objects.filter(is_active=True)
        self.fields["schedule"].required=False

    def clean(self):
        cleaned_data=super().clean()
        customer=cleaned_data.get("customer")
        schedule=cleaned_data.get("schedule")
        if customer and schedule and schedule.customer_id != customer.id:
            self.add_error("schedule","Choose a billing schedule for the selected customer.")
        expected_types={
            "SYS-AR":Account.ASSET,
            "SYS-SALES":Account.INCOME,
            "SYS-TAX":Account.LIABILITY,
        }
        for account in Account.objects.filter(code__in=expected_types):
            if account.account_type != expected_types[account.code]:
                self.add_error(
                    None,
                    f"Reserved system account {account.code} has an incorrect type. Fix it before entering bills.",
                )
        return cleaned_data

class InvoiceLineForm(forms.Form):
    description=forms.CharField(max_length=240,widget=forms.TextInput(attrs={"class":"form-control"}))
    consignment=forms.ModelChoiceField(queryset=Consignment.objects.all(),required=False,widget=forms.Select(attrs={"class":"form-select"}))
    quantity=forms.DecimalField(max_digits=12,decimal_places=3,min_value=Decimal("0.001"),initial=1,widget=forms.NumberInput(attrs={"class":"form-control invoice-quantity","step":"0.001"}))
    rate=forms.DecimalField(max_digits=12,decimal_places=2,min_value=Decimal("0"),widget=forms.NumberInput(attrs={"class":"form-control invoice-rate","step":"0.01"}))

class AccountForm(StyledModelForm):
    class Meta:
        model=Account
        fields=["code","name","account_type","is_active"]

    def clean_code(self):
        code=self.cleaned_data["code"].strip().upper()
        if code.startswith("SYS-"):
            raise forms.ValidationError("Codes beginning with SYS- are reserved for system accounts.")
        return code

class JournalEntryForm(StyledModelForm):
    class Meta:
        model=JournalEntry
        fields=["entry_no","entry_date","narration"]
        widgets={"entry_date":forms.DateInput(attrs={"type":"date"})}

class JournalLineForm(forms.Form):
    account=forms.ModelChoiceField(
        queryset=Account.objects.filter(is_active=True),
        required=False,
        empty_label="Select account",
        widget=forms.Select(attrs={"class":"form-select"}),
    )
    debit=forms.DecimalField(
        required=False,min_value=Decimal("0"),initial=Decimal("0.00"),
        widget=forms.NumberInput(attrs={"class":"form-control","min":"0","step":"0.01"}),
    )
    credit=forms.DecimalField(
        required=False,min_value=Decimal("0"),initial=Decimal("0.00"),
        widget=forms.NumberInput(attrs={"class":"form-control","min":"0","step":"0.01"}),
    )

class BaseJournalLineFormSet(forms.BaseFormSet):
    def clean(self):
        super().clean()
        if any(self.errors):
            return
        debit_total=Decimal("0.00")
        credit_total=Decimal("0.00")
        line_count=0
        for form in self.forms:
            data=form.cleaned_data
            account=data.get("account")
            debit=data.get("debit") or Decimal("0.00")
            credit=data.get("credit") or Decimal("0.00")
            if account is None and debit == 0 and credit == 0:
                continue
            if account is None:
                form.add_error("account","Select an account for this amount.")
                continue
            if debit > 0 and credit > 0:
                form.add_error(None,"Enter either a debit or a credit on each line, not both.")
                continue
            if debit == 0 and credit == 0:
                form.add_error(None,"Enter a debit or credit amount for each selected account.")
                continue
            debit_total+=debit
            credit_total+=credit
            line_count+=1
        if any(self.errors):
            return
        if line_count < 2:
            raise forms.ValidationError("Add at least two journal lines.")
        if debit_total != credit_total:
            raise forms.ValidationError("Journal debits and credits must balance.")

JournalLineFormSet=forms.formset_factory(
    JournalLineForm,formset=BaseJournalLineFormSet,extra=2,max_num=20,validate_max=True,
)

class BaseInvoiceLineFormSet(forms.BaseFormSet):
    def clean(self):
        super().clean()
        if any(self.errors):
            return
        lines=[
            form.cleaned_data for form in self.forms
            if form.cleaned_data.get("description") and not form.cleaned_data.get("DELETE")
        ]
        if not lines:
            raise forms.ValidationError("Add at least one bill line.")

InvoiceLineFormSet=forms.formset_factory(
    InvoiceLineForm,formset=BaseInvoiceLineFormSet,extra=1,can_delete=True
)
