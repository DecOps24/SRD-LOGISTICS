import csv, io
import re
import uuid
from html import escape
from functools import wraps
from decimal import Decimal, InvalidOperation
from datetime import date, timedelta, datetime
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django import forms
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Count, Sum, Q
from django.forms import modelformset_factory
from django.core.paginator import Paginator
from django.http import FileResponse, Http404, HttpResponse, JsonResponse
from django.shortcuts import render, redirect, get_object_or_404
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST
from openpyxl import load_workbook
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
from .models import Account, Branch, Customer, Destination, Employee, GoodsReceipt, RateMaster, Consignment, ImportedInvoice, InvoiceImportBatch, CashBookEntry, CashBookDay, TDSEntry, SalesInvoice, BillingSchedule, InvoiceLine, JournalEntry, JournalLine, PayrollLine, PayrollPayment, PayrollRun
from .forms import AccountForm, BranchForm, CustomerForm, DestinationForm, GoodsReceiptForm, RateMasterForm, ConsignmentForm, EmployeeConsignmentForm, LorryReceiptForm, LorryReceiptStatusForm, CashBookForm, CashBookDayForm, EmployeeCashExpenseForm, TDSForm, InvoiceEntryForm, InvoiceLineFormSet, JournalEntryForm, JournalLineFormSet, PayrollEmployeeForm, PayrollLineForm, PayrollPaymentFilterForm, PayrollPaymentForm, PayrollRunForm, StaffUserCreationForm
from .services import (
    apply_imported_invoice_payment as _apply_imported_invoice_payment,
    cashbook_daily_data as _cashbook_daily_data,
    invoice_payment_details as _invoice_payment_details,
    invoice_payment_for_lr as _invoice_payment_for_lr,
    get_cashbook_day as _get_cashbook_day,
    new_cashbook_voucher as _new_cashbook_voucher,
    new_lr_reference as _new_lr_reference,
)
from django.db.models import Max
from .payroll_services import (
    undo_salary_payment,
    add_missing_payroll_employees,
    create_payroll_run,
    post_payroll_run,
    record_payroll_payment,
)

PayrollLineFormSet = modelformset_factory(
    PayrollLine,
    form=PayrollLineForm,
    extra=0,
)

def staff_required(view):
    @login_required
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        if not request.user.is_staff:
            raise PermissionDenied
        return view(request, *args, **kwargs)
    return wrapped

@login_required
def dashboard(request):
    if not request.user.is_staff:
        return redirect("employee_dashboard")
    today=timezone.localdate()
    context={
      "customer_count":Customer.objects.filter(is_active=True).count(),
      "consignment_count":Consignment.objects.count(),
      "today_count":Consignment.objects.filter(arrival_at__date=today).count(),
      "pending_count":Consignment.objects.exclude(status__in=["delivered","returned"]).count(),
      "overdue":Consignment.objects.filter(arrival_at__lte=timezone.now()-timedelta(hours=48)).exclude(status__in=["delivered","returned"]).order_by("arrival_at")[:8],
      "recent":Consignment.objects.select_related("consignor","consignee","destination").order_by("-created_at")[:8],
      "cash_receipts":CashBookEntry.objects.filter(entry_date=today,entry_type="receipt").aggregate(v=Sum("amount"))["v"] or 0,
      "cash_payments":CashBookEntry.objects.filter(entry_date=today,entry_type="payment").aggregate(v=Sum("amount"))["v"] or 0,
      "invoice_total":SalesInvoice.objects.filter(invoice_date=today).aggregate(v=Sum("total"))["v"] or 0,
    }
    return render(request,"erp/dashboard.html",context)

@login_required
def employee_dashboard(request):
    if request.user.is_staff:
        return redirect("dashboard")
    today=timezone.localdate()
    context={
      "consignment_count":Consignment.objects.count(),
      "today_count":Consignment.objects.filter(arrival_at__date=today).count(),
      "pending_count":Consignment.objects.exclude(status__in=["delivered","returned"]).count(),
      "overdue":Consignment.objects.filter(arrival_at__lte=timezone.now()-timedelta(hours=48)).exclude(status__in=["delivered","returned"]).order_by("arrival_at")[:8],
      "recent":Consignment.objects.select_related("consignor","consignee","destination").order_by("-created_at")[:8],
    }
    return render(request,"erp/employee_dashboard.html",context)

@login_required
def generic_list(request, model, template, title, form_url, search_fields):
    q=request.GET.get("q",""); qs=model.objects.all()
    if q:
        cond=Q()
        for f in search_fields: cond |= Q(**{f+"__icontains":q})
        qs=qs.filter(cond)
    return render(request,template,{"items":qs,"title":title,"form_url":form_url,"q":q})

@login_required
def customers(request): return generic_list(request,Customer,"erp/list.html","Customers","customer_add",["code","name","phone","gstin"])
@login_required
def destinations(request): return generic_list(request,Destination,"erp/list.html","Destinations","destination_add",["name","billing_code","state"])
@login_required
def goods_receipts(request):
    q=request.GET.get("q","").strip()
    items=GoodsReceipt.objects.select_related("received_by")
    if q:
        items=items.filter(
            Q(gr_number__icontains=q)|Q(godown_no__icontains=q)|Q(vehicle_no__icontains=q)
            |Q(token_no__icontains=q)|Q(transport__icontains=q)
        )
    return render(request,"erp/goods_receipts.html",{"items":items,"q":q})

@staff_required
def branches(request):
    q=request.GET.get("q","").strip()
    items=Branch.objects.all()
    if q:
        items=items.filter(Q(code__icontains=q)|Q(name__icontains=q)|Q(city__icontains=q))
    return render(request,"erp/branches.html",{"items":items,"q":q})
@staff_required
def rates(request):
    qs=RateMaster.objects.select_related("customer","destination").all()
    return render(request,"erp/rates.html",{"items":qs})
@login_required
def consignments(request):
    qs=Consignment.objects.select_related("consignor","consignee","destination","sales_invoice").all().order_by("-arrival_at")
    q=request.GET.get("q","")
    if q: qs=qs.filter(Q(awb_number__icontains=q)|Q(consignor__name__icontains=q)|Q(consignee__name__icontains=q)|Q(destination__name__icontains=q))
    status=request.GET.get("status","")
    if status: qs=qs.filter(status=status)
    return render(request,"erp/consignments.html",{"items":qs,"q":q,"statuses":Consignment.STATUS_CHOICES,"selected_status":status})

@login_required
def save_form(request, form_class, template, title, success_url):
    form=form_class(request.POST or None)
    if request.method=="POST" and form.is_valid():
        obj=form.save(commit=False)
        if isinstance(obj,Consignment) and not obj.created_by_id: obj.created_by=request.user
        if isinstance(obj,GoodsReceipt) and not obj.received_by_id: obj.received_by=request.user
        obj.save(); messages.success(request,f"{title} saved successfully."); return redirect(success_url)
    return render(request,template,{"form":form,"title":title})
@staff_required
def customer_add(request): return save_form(request,CustomerForm,"erp/form.html","Customer","customers")
@staff_required
def destination_add(request): return save_form(request,DestinationForm,"erp/form.html","Destination","destinations")
@login_required
def goods_receipt_add(request): return save_form(request,GoodsReceiptForm,"erp/form.html","GR Entry","goods_receipts")
@staff_required
def branch_add(request): return save_form(request,BranchForm,"erp/form.html","Branch","branches")
@staff_required
def rate_add(request): return save_form(request,RateMasterForm,"erp/form.html","Rate","rates")
@login_required
def consignment_add(request):
    form_class=ConsignmentForm if request.user.is_staff else EmployeeConsignmentForm
    return save_form(request,form_class,"erp/form.html","LR Entry","lr_status")

@login_required
def lr_entry(request):
    lr_number=(request.POST.get("lr_number") if request.method=="POST" else None) or _new_lr_reference()
    form=LorryReceiptForm(
        request.POST or None,
        request.FILES or None,
        initial={"lr_number":lr_number},
    )
    if request.method=="POST" and form.is_valid():
        with transaction.atomic():
            item=form.save(commit=False)
            item.awb_number=form.cleaned_data["lr_number"]
            if not item.created_by_id:
                item.created_by=request.user
            receipt=item.goods_receipt
            item.arrived_date=receipt.arrived_date
            item.transport=receipt.transport
            item.godown_no=item.godown_no or receipt.godown_no
            item.vehicle_number=receipt.vehicle_no
            if item.arrived_date:
                item.arrival_at=timezone.make_aware(datetime.combine(item.arrived_date,datetime.min.time()))
            item.save()
            _apply_imported_invoice_payment(item)
        messages.success(request,"LR saved successfully.")
        return redirect("lr_status")
    return render(request,"erp/lr_form.html",{
        "form":form,
        "lr_number":lr_number,
    })

@login_required
def lr_status_edit(request,pk):
    instance=get_object_or_404(Consignment,pk=pk)
    form=LorryReceiptStatusForm(
        request.POST or None,
        request.FILES or None,
        instance=instance,
        user=request.user,
        initial={"lr_number":instance.awb_number},
    )
    if request.method=="POST" and form.is_valid():
        with transaction.atomic():
            item=form.save(commit=False)
            item.awb_number=form.cleaned_data["lr_number"]
            if not item.created_by_id:
                item.created_by=request.user
            if item.goods_receipt:
                item.transport=item.transport or item.goods_receipt.transport
                if not item.destination_id and item.goods_receipt.destination_id:
                    item.destination=item.goods_receipt.destination
            if item.arrived_date:
                item.arrival_at=timezone.make_aware(datetime.combine(item.arrived_date,datetime.min.time()))
            item.save()
            _apply_imported_invoice_payment(item)
        messages.success(request,"LR details updated successfully.")
        return redirect("lr_status")
    payment=_invoice_payment_for_lr(instance.awb_number)
    return render(request,"erp/lr_status_form.html",{
        "form":form,
        "lr_number":instance.awb_number,
        "imported_payment":payment,
    })

@login_required
def lr_autocomplete(request):
    kind=request.GET.get("kind","")
    query=request.GET.get("q","").strip()
    item_id=request.GET.get("id","").strip()
    if kind not in {"customer","goods_receipt","destination","branch"}:
        return JsonResponse({"error":"Unsupported LR lookup type."},status=400)
    if item_id and not item_id.isdecimal():
        return JsonResponse({"results":[]})

    if kind=="customer":
        records=Customer.objects.filter(is_active=True)
        if item_id:
            records=records.filter(pk=item_id)
        elif query:
            records=records.filter(Q(code__icontains=query)|Q(name__icontains=query)|Q(phone__icontains=query))
        results=[
            {
                "id":record.pk,
                "label":str(record),
                "details":" · ".join(value for value in (record.phone,record.email,record.gstin,record.address) if value),
            }
            for record in records.order_by("name","id")[:10]
        ]
    elif kind=="goods_receipt":
        records=GoodsReceipt.objects.annotate(
            lr_total=Count("lorry_receipts",distinct=True),
            articles_total=Sum("lorry_receipts__articles"),
            weight_total=Sum("lorry_receipts__charged_weight"),
            freight_total=Sum("lorry_receipts__lorry_freight"),
        )
        if item_id:
            records=records.filter(pk=item_id)
        elif query:
            records=records.filter(gr_number__icontains=query)
        else:
            records=records.none()
        results=[
            {
                "id":record.pk,
                "label":str(record),
                "details":" · ".join(value for value in (record.godown_no,record.vehicle_no,record.transport) if value),
                "godown_no":record.godown_no,
                "vehicle_no":record.vehicle_no,
                "transport":record.transport,
                "arrived_date":record.arrived_date,
                "received_date":record.received_date,
                "destination_id":record.destination_id,
                "total_lr":record.lr_total or 0,
                "total_articles":record.articles_total or 0,
                "total_weight":format(Decimal(record.weight_total or 0),".3f"),
                "total_freight":format(Decimal(record.freight_total or 0),".2f"),
            }
            for record in records.order_by("-received_date","-id")[:10]
        ]
    elif kind=="destination":
        records=Destination.objects.filter(is_active=True)
        if item_id:
            records=records.filter(pk=item_id)
        elif query:
            records=records.filter(Q(name__icontains=query)|Q(billing_code__icontains=query))
        else:
            records=records.none()
        results=[
            {"id":record.pk,"label":str(record),"details":record.state}
            for record in records.order_by("name","id")[:10]
        ]
    else:
        records=Branch.objects.filter(is_active=True)
        if item_id:
            records=records.filter(pk=item_id)
        elif query:
            records=records.filter(Q(code__icontains=query)|Q(name__icontains=query)|Q(city__icontains=query))
        else:
            records=records.none()
        results=[
            {"id":record.pk,"label":str(record),"details":record.city}
            for record in records.order_by("name","id")[:10]
        ]
    return JsonResponse({"results":results})

@login_required
@require_GET
def lr_invoice_lookup(request):
    lr_number=request.GET.get("lr_number","").strip()
    if not lr_number:
        return JsonResponse({"error":"Enter an LR number."},status=400)
    invoice=ImportedInvoice.objects.select_related(
        "batch","consignor","consignee","destination",
    ).filter(lr_number__iexact=lr_number).order_by(
        "-batch__uploaded_at","-batch_id","-row_number","-id",
    ).first()
    if not invoice:
        return JsonResponse({"error":"No uploaded invoice found for this LR number."},status=404)
    consignor=invoice.consignor or Customer.objects.filter(name=invoice.consignor_name).first()
    consignee=invoice.consignee or Customer.objects.filter(name=invoice.consignee_name).first()
    destination=invoice.destination or Destination.objects.filter(name__iexact=invoice.destination_name).first()
    payment_total=invoice.to_pay+invoice.paid_amount
    payment=_invoice_payment_details(invoice)
    return JsonResponse({
        "lr_number":invoice.lr_number,
        "company_invoice_no":invoice.main_invoice,
        "book_date":invoice.booking_date.isoformat() if invoice.booking_date else "",
        "consignor_id":consignor.pk if consignor else "",
        "consignor_label":str(consignor) if consignor else invoice.consignor_name,
        "consignor_details":f"GSTIN: {invoice.consignor_gst}" if invoice.consignor_gst else "",
        "consignee_id":consignee.pk if consignee else "",
        "consignee_label":str(consignee) if consignee else invoice.consignee_name,
        "consignee_details":f"GSTIN: {invoice.consignee_gst}" if invoice.consignee_gst else "",
        "destination_id":destination.pk if destination else "",
        "destination_label":str(destination) if destination else invoice.destination_name,
        "articles":invoice.article_count,
        "billing_type":invoice.billing_type,
        "actual_weight":str(invoice.actual_weight),
        "charged_weight":str(invoice.charged_weight),
        "invoice_value":str(invoice.goods_value),
        "packing":invoice.description,
        "contents":invoice.description,
        "lorry_freight":str(payment_total),
        "hamali_dd":str(invoice.dd_amount),
        "invoice_total":str(invoice.invoice_total),
        "bill_amount":str(payment["bill_amount"]),
        "payment_status":payment["status"],
        "from_location":invoice.booked_from,
        "paid":"Y" if payment["paid"] else "N",
        "credit":"Y" if payment["credit"] else "N",
        "remarks":invoice.note,
        "uploaded_on":timezone.localtime(invoice.batch.uploaded_at).date().isoformat(),
        "substation":invoice.substation,
        "eway_bill_status":invoice.eway_bill_status,
        "eway_bill_number":invoice.eway_bill_number,
        "fov":str(invoice.fov),
        "less_amount":str(invoice.less_amount),
        "area":invoice.area,
    })

@login_required
def lr_document(request,pk):
    item=get_object_or_404(Consignment,pk=pk)
    if not item.documents:
        raise Http404("This LR has no attached document.")
    return FileResponse(
        item.documents.open("rb"),
        as_attachment=True,
        filename=item.documents.name.rsplit("/",1)[-1],
    )

def _cashbook_pdf_table_style():
    return TableStyle([
        ("BACKGROUND",(0,0),(-1,0),colors.HexColor("#202a38")),
        ("TEXTCOLOR",(0,0),(-1,0),colors.white),
        ("FONTNAME",(0,0),(-1,0),"Helvetica-Bold"),
        ("FONTSIZE",(0,0),(-1,-1),7.5),
        ("ROWBACKGROUNDS",(0,1),(-1,-1),[colors.white,colors.HexColor("#f5f7fa")]),
        ("GRID",(0,0),(-1,-1),0.35,colors.HexColor("#dce2eb")),
        ("VALIGN",(0,0),(-1,-1),"TOP"),
        ("ALIGN",(-1,0),(-1,-1),"RIGHT"),
        ("LEFTPADDING",(0,0),(-1,-1),5),
        ("RIGHTPADDING",(0,0),(-1,-1),5),
        ("TOPPADDING",(0,0),(-1,-1),5),
        ("BOTTOMPADDING",(0,0),(-1,-1),5),
    ])

@staff_required
def cashbook_add(request):
    raw_date=request.GET.get("date")
    try:
        selected_date=date.fromisoformat(raw_date) if raw_date else timezone.localdate()
    except ValueError:
        messages.error(request,"Choose a valid cash book date.")
        return redirect("cashbook")
    form=CashBookForm(request.POST or None,initial={"entry_date":selected_date})
    if request.method=="POST" and form.is_valid():
        entry=form.save(commit=False)
        entry.voucher_no=_new_cashbook_voucher()
        entry.created_by=request.user
        entry.save()
        _get_cashbook_day(entry.entry_date)
        messages.success(request,"Cash book transaction saved.")
        return redirect(f"{reverse('cashbook')}?date={entry.entry_date.isoformat()}")
    return render(request,"erp/cashbook_entry_form.html",{
        "form":form,
        "selected_date":selected_date,
    })

@login_required
def employee_expenses(request):
    if request.user.is_staff:
        return redirect("cashbook")
    form=EmployeeCashExpenseForm(request.POST or None,initial={"entry_date":timezone.localdate()})
    if request.method=="POST" and form.is_valid():
        entry=form.save(commit=False)
        entry.voucher_no=_new_cashbook_voucher()
        entry.entry_type=CashBookEntry.PAYMENT
        entry.created_by=request.user
        entry.save()
        _get_cashbook_day(entry.entry_date)
        messages.success(request,"Company expense saved.")
        return redirect("employee_expenses")
    items=CashBookEntry.objects.filter(
        created_by=request.user,
        entry_type=CashBookEntry.PAYMENT,
    ).order_by("-entry_date","-id")[:25]
    return render(request,"erp/employee_expenses.html",{
        "form":form,
        "items":items,
    })

@staff_required
def tds_add(request): return save_form(request,TDSForm,"erp/form.html","TDS Entry","tds_list")

def _get_or_create_import_customer(name,prefix,gstin=""):
    existing=Customer.objects.filter(name=name).first()
    if existing:
        if gstin and not existing.gstin:
            existing.gstin=gstin
            existing.save(update_fields=["gstin"])
        return existing
    suffix=1
    while True:
        code=f"{prefix}-{suffix}"
        try:
            with transaction.atomic():
                return Customer.objects.create(name=name,code=code,gstin=gstin)
        except IntegrityError:
            existing=Customer.objects.filter(name=name).first()
            if existing:
                return existing
            if not Customer.objects.filter(code=code).exists():
                raise
            suffix+=1

@login_required
def import_consignments(request):
    if request.method=="POST" and request.FILES.get("file"):
        f=request.FILES["file"]; name=f.name.lower()
        try:
            if name.endswith(".csv"):
                source_rows=list(csv.reader(io.StringIO(f.read().decode("utf-8-sig"))))
            elif name.endswith(".xlsx"):
                wb=load_workbook(f,data_only=True,read_only=True); ws=wb.active
                source_rows=list(ws.iter_rows(values_only=True))
            else: raise ValueError("Upload .csv or .xlsx only.")
            def header_key(value):
                return re.sub(r"[^a-z0-9]","",str(value or "").lower())
            lr_headers={"lrno","lrnumber","awbnumber","awb","consignmentno"}
            header_index=next(
                (index for index,row in enumerate(source_rows)
                 if lr_headers.intersection(header_key(value) for value in row)),
                None,
            )
            if header_index is None:
                raise ValueError("Could not find an LR No or AWB Number header row.")
            headers=[str(value or "").strip() for value in source_rows[header_index]]
            rows=[
                (index+1,dict(zip(headers,row)))
                for index,row in enumerate(source_rows[header_index+1:],start=header_index+1)
                if any(value is not None for value in row)
            ]
            records=[]; skipped=[]
            for n,row in rows:
                def get(*keys, default=""):
                    for k in keys:
                        for actual in row:
                            if header_key(actual)==header_key(k):
                                value=row[actual]
                                return default if value is None or value=="" else value
                    return default
                awb=str(get("awb_number","awb","consignment_no","lr_no","lr_number")).strip()
                if not awb or awb.lower().startswith("total"):
                    continue
                consignor_name=str(get("consignor","consignor_name")).strip()
                consignee_name=str(get("consignee","consignee_name")).strip()
                dest_name=str(get("destination","city")).strip()
                def decimal_value(value, field_name):
                    try:
                        result=Decimal(str(value).replace(",","").strip() or "0")
                    except (InvalidOperation, ValueError):
                        raise ValueError(f"invalid {field_name} value '{value}'")
                    if not result.is_finite() or result < 0:
                        raise ValueError(f"invalid {field_name} value '{value}'")
                    return result
                def date_value(value):
                    if not value:
                        return None
                    if isinstance(value,datetime):
                        return value.date()
                    if isinstance(value,date):
                        return value
                    for date_format in ("%d-%m-%Y","%d/%m/%Y","%Y-%m-%d"):
                        try:
                            return datetime.strptime(str(value).strip(),date_format).date()
                        except ValueError:
                            pass
                    raise ValueError(f"invalid booking date '{value}'")
                try:
                    article_count=decimal_value(get("articles","article_count","article_no",default=1),"article count")
                    if article_count != article_count.to_integral_value():
                        raise ValueError(f"invalid article count '{article_count}'")
                    articles=int(article_count)
                    actual_weight=decimal_value(get("actual_weight","weight","act_wgt",default=0),"actual weight")
                    charged_weight=decimal_value(get("charged_weight","chg_wgt",default=0),"charged weight")
                    invoice_value=decimal_value(get("invoice_value","value_of_goods",default=0),"invoice value")
                    to_pay=decimal_value(get("to_pay",default=0),"To Pay")
                    paid_value=get("paid",default=0)
                    paid_token=str(paid_value).strip().lower()
                    paid_mark=paid_token in {"y","yes","true"}
                    paid_amount=Decimal("0") if paid_mark or paid_token in {"n","no","false"} else decimal_value(paid_value,"Paid")
                    invoice_total=decimal_value(get("invoice_total",default=to_pay+paid_amount),"invoice total")
                    fov=decimal_value(get("fov","f_o_v",default=0),"FOV")
                    less_amount=decimal_value(get("less_amount","less_amt",default=0),"Less Amount")
                    dd_amount=decimal_value(get("dd_amount","dd_amt",default=0),"DD Amount")
                    book_date=date_value(get("book_date","booking_date"))
                    if articles < 1:
                        raise ValueError("article count must be at least 1")
                    billing_type=str(get("billing_type",default="article")).strip().lower() or "article"
                    if billing_type not in dict(Consignment.BILLING_CHOICES):
                        raise ValueError(f"invalid billing type '{billing_type}'")
                except (ValueError, InvalidOperation) as e:
                    skipped.append(f"Row {n}: {e}")
                    continue
                records.append({
                    "row_number":n,
                    "lr_number":awb,
                    "substation":str(get("substation")).strip(),
                    "eway_bill_status":str(get("eway_bill_status")).strip(),
                    "eway_bill_number":str(get("eway_bill_number","eway_bill_no")).strip(),
                    "article_count":articles,
                    "billing_type":billing_type,
                    "main_invoice":str(get("main_invoice","company_invoice_no","invoice_no")).strip(),
                    "booking_date":book_date,
                    "booked_from":str(get("booked_from","from_location")).strip(),
                    "consignee_name":consignee_name,
                    "consignee_gst":str(get("consignee_gst")).strip(),
                    "consignor_name":consignor_name,
                    "consignor_gst":str(get("consignor_gst")).strip(),
                    "destination_name":dest_name,
                    "description":str(get("description","contents","packing")).strip(),
                    "to_pay":to_pay,
                    "paid_amount":paid_amount,
                    "paid_flag":paid_mark,
                    "invoice_total":invoice_total,
                    "fov":fov,
                    "less_amount":less_amount,
                    "actual_weight":actual_weight,
                    "charged_weight":charged_weight,
                    "goods_value":invoice_value,
                    "dd_amount":dd_amount,
                    "area":str(get("area")).strip(),
                    "note":str(get("note","remarks")).strip(),
                })
            if not records:
                messages.error(request,"No invoice rows with an LR number were found in this file.")
            else:
                with transaction.atomic():
                    batch=InvoiceImportBatch.objects.create(file_name=f.name,uploaded_by=request.user)
                    for record in records:
                        consignee=_get_or_create_import_customer(
                            record["consignee_name"],"IMP-R",record["consignee_gst"],
                        ) if record["consignee_name"] else None
                        consignor=_get_or_create_import_customer(
                            record["consignor_name"],"IMP-S",record["consignor_gst"],
                        ) if record["consignor_name"] else None
                        destination=Destination.objects.filter(
                            name__iexact=record["destination_name"],
                        ).first() if record["destination_name"] else None
                        ImportedInvoice.objects.create(
                            batch=batch,
                            consignee=consignee,
                            consignor=consignor,
                            destination=destination,
                            **record,
                        )
                messages.success(request,f"Saved {len(records)} invoice rows for {timezone.localdate():%d %b %Y}. No LRs were created.")
            if skipped:
                messages.warning(request,"Some rows were skipped: "+"; ".join(skipped[:12]))
            return redirect("import_consignments")
        except Exception as e: messages.error(request,f"Import failed: {e}")
    batches=InvoiceImportBatch.objects.annotate(invoice_count=Count("invoices"))[:20]
    return render(request,"erp/import.html",{"batches":batches})

@login_required
@require_POST
def update_status(request,pk):
    item=get_object_or_404(Consignment,pk=pk)
    if request.method=="POST":
        status=request.POST.get("status")
        if status in dict(Consignment.STATUS_CHOICES):
            item.status=status
            if status=="dispatched" and not item.dispatched_at: item.dispatched_at=timezone.now()
            if status=="delivered": item.delivered_at=timezone.now()
            item.save(); messages.success(request,"LR status updated.")
    return redirect("lr_status")

@staff_required
def cashbook(request):
    raw_date=request.POST.get("cash_date") if request.method=="POST" else request.GET.get("date")
    try:
        selected_date=date.fromisoformat(raw_date) if raw_date else timezone.localdate()
    except ValueError:
        messages.error(request,"Choose a valid cash book date.")
        return redirect("cashbook")
    day=_get_cashbook_day(selected_date)
    if request.method=="POST":
        if request.POST.get("action")!="save_cash_count":
            messages.error(request,"Choose a valid cash book action.")
            return redirect(f"{reverse('cashbook')}?date={selected_date.isoformat()}")
        count_form=CashBookDayForm(request.POST,instance=day)
        if count_form.is_valid():
            day=count_form.save(commit=False)
            day.counted_at=timezone.now()
            day.counted_by=request.user
            day.save()
            messages.success(request,"Daily cash count saved.")
            return redirect(f"{reverse('cashbook')}?date={selected_date.isoformat()}")
    else:
        count_form=CashBookDayForm(instance=day)
    context=_cashbook_daily_data(selected_date,day,count_form)
    context["count_form"]=count_form
    return render(request,"erp/cashbook.html",context)

@staff_required
def cashbook_report(request):
    raw_date=request.GET.get("date")
    try:
        selected_date=date.fromisoformat(raw_date) if raw_date else timezone.localdate()
    except ValueError:
        messages.error(request,"Choose a valid cash book report date.")
        return redirect("cashbook")
    day=_get_cashbook_day(selected_date)
    return render(request,"erp/cashbook_report.html",_cashbook_daily_data(selected_date,day))

@staff_required
def cashbook_report_pdf(request):
    raw_date=request.GET.get("date")
    try:
        selected_date=date.fromisoformat(raw_date) if raw_date else timezone.localdate()
    except ValueError:
        messages.error(request,"Choose a valid cash book report date.")
        return redirect("cashbook")
    day=_get_cashbook_day(selected_date)
    data=_cashbook_daily_data(selected_date,day)
    buffer=io.BytesIO()
    document=SimpleDocTemplate(
        buffer,
        pagesize=landscape(A4),
        rightMargin=12*mm,
        leftMargin=12*mm,
        topMargin=12*mm,
        bottomMargin=12*mm,
        title=f"Cash Book - {selected_date.isoformat()}",
    )
    styles=getSampleStyleSheet()
    styles.add(ParagraphStyle(
        name="CashBookCell",
        parent=styles["BodyText"],
        fontName="Helvetica",
        fontSize=7.5,
        leading=9,
        spaceAfter=0,
    ))
    styles.add(ParagraphStyle(
        name="CashBookTitle",
        parent=styles["Title"],
        fontName="Helvetica-Bold",
        fontSize=17,
        leading=21,
        alignment=0,
        textColor=colors.HexColor("#202a38"),
        spaceAfter=3,
    ))
    styles.add(ParagraphStyle(
        name="CashBookDate",
        parent=styles["BodyText"],
        fontSize=9,
        leading=12,
        textColor=colors.HexColor("#667085"),
        spaceAfter=10,
    ))
    cell_style=styles["CashBookCell"]
    def pdf_cell(value):
        return Paragraph(escape(str(value)),cell_style)
    def money(value):
        return f"INR {Decimal(value):,.2f}"
    story=[
        Paragraph("SRD LOGISTICS — DAILY CASH BOOK",styles["CashBookTitle"]),
        Paragraph(selected_date.strftime("%A, %d %B %Y"),styles["CashBookDate"]),
    ]
    summary_rows=[
        [pdf_cell("Opening cash"),pdf_cell(money(data["opening_balance"])),pdf_cell("Cash received"),pdf_cell(money(data["receipts"]))],
        [pdf_cell("Expenses / paid"),pdf_cell(money(data["payments"])),pdf_cell("Expected balance"),pdf_cell(money(data["expected_balance"]))],
        [pdf_cell("Cash in hand"),pdf_cell(money(data["counted_cash"]) if data["has_cash_count"] else "Not counted"),pdf_cell("Count difference"),pdf_cell(money(data["cash_variance"]) if data["has_cash_count"] else "—")],
    ]
    summary_table=Table(summary_rows,colWidths=[42*mm,50*mm,42*mm,50*mm])
    summary_table.setStyle(TableStyle([
        ("BACKGROUND",(0,0),(-1,-1),colors.HexColor("#f4f6fa")),
        ("TEXTCOLOR",(0,0),(-1,-1),colors.HexColor("#253246")),
        ("FONTNAME",(0,0),(-1,-1),"Helvetica"),
        ("FONTSIZE",(0,0),(-1,-1),8),
        ("FONTNAME",(0,0),(0,-1),"Helvetica-Bold"),
        ("FONTNAME",(2,0),(2,-1),"Helvetica-Bold"),
        ("BOX",(0,0),(-1,-1),0.5,colors.HexColor("#dce2eb")),
        ("INNERGRID",(0,0),(-1,-1),0.35,colors.HexColor("#dce2eb")),
        ("VALIGN",(0,0),(-1,-1),"MIDDLE"),
        ("LEFTPADDING",(0,0),(-1,-1),7),
        ("RIGHTPADDING",(0,0),(-1,-1),7),
        ("TOPPADDING",(0,0),(-1,-1),6),
        ("BOTTOMPADDING",(0,0),(-1,-1),6),
    ]))
    story.extend([summary_table,Spacer(1,7*mm),Paragraph("Cash denomination count",styles["Heading2"])])
    denomination_data=[[pdf_cell("Denomination"),pdf_cell("Notes / coins"),pdf_cell("Value")]]
    for row in data["denomination_rows"]:
        denomination_data.append([
            pdf_cell(f"INR {row['value']}"),
            pdf_cell(row["count"]),
            pdf_cell(money(row["total"])),
        ])
    denomination_data.append([
        pdf_cell("Counted total"),
        "",
        pdf_cell(money(day.cash_counted) if data["has_cash_count"] else "Not counted"),
    ])
    denomination_table=Table(denomination_data,colWidths=[35*mm,35*mm,42*mm],repeatRows=1)
    denomination_table.setStyle(_cashbook_pdf_table_style())
    story.extend([denomination_table,Spacer(1,7*mm),Paragraph("Transactions",styles["Heading2"])])
    transaction_data=[[
        pdf_cell("Voucher"),
        pdf_cell("Flow"),
        pdf_cell("Category"),
        pdf_cell("Narration"),
        pdf_cell("Reference"),
        pdf_cell("Entered by"),
        pdf_cell("Received"),
        pdf_cell("Paid"),
        pdf_cell("Balance"),
    ]]
    for item in data["items"]:
        transaction_data.append([
            pdf_cell(item.voucher_no),
            pdf_cell(item.get_entry_type_display()),
            pdf_cell(item.classification),
            pdf_cell(item.particulars),
            pdf_cell(item.reference or "—"),
            pdf_cell(item.created_by.username if item.created_by else "—"),
            pdf_cell(money(item.amount) if item.entry_type==CashBookEntry.RECEIPT else "—"),
            pdf_cell(money(item.amount) if item.entry_type==CashBookEntry.PAYMENT else "—"),
            pdf_cell(money(item.running_balance)),
        ])
    if not data["items"]:
        transaction_data.append([pdf_cell("No entries for this day"),"","","","","","","",""])
    transaction_table=Table(
        transaction_data,
        colWidths=[25*mm,18*mm,27*mm,50*mm,22*mm,24*mm,25*mm,25*mm,28*mm],
        repeatRows=1,
    )
    transaction_table.setStyle(_cashbook_pdf_table_style())
    story.append(transaction_table)
    document.build(story)
    response=HttpResponse(buffer.getvalue(),content_type="application/pdf")
    response["Content-Disposition"]=f'attachment; filename="cashbook-{selected_date.isoformat()}.pdf"'
    return response
@staff_required
def tds_list(request):
    return render(request,"erp/tds.html",{"items":TDSEntry.objects.select_related("customer").order_by("-transaction_date")})

@staff_required
def user_management(request):
    form=StaffUserCreationForm(request.POST or None)
    if request.method=="POST" and form.is_valid():
        user=form.save(commit=False)
        user.is_active=True
        user.is_staff=False
        user.is_superuser=False
        user.save()
        messages.success(request,f"Employee account '{user.username}' created.")
        return redirect("user_management")
    users=get_user_model().objects.order_by("username")
    return render(request,"erp/user_management.html",{"form":form,"users":users})

@staff_required
@require_POST
def salary_paid(request):
    try:
        line_id, version, amount = request.POST.get("salary", "").split(":")
        line_id, version = int(line_id), int(version)
    except ValueError:
        raise PermissionDenied
    get_object_or_404(PayrollLine, pk=line_id)
    form = PayrollPaymentForm({
        "method": request.POST.get("method"),
        "payment_account": request.POST.get("payment_account"),
        "amount": amount, "payment_date": timezone.localdate(),
    })
    if form.is_valid():
        data = form.cleaned_data
        try:
            payment = record_payroll_payment(
                line_id, user=request.user, expected_version=version, **data
            )
        except ValidationError as error:
            messages.error(request, error.messages[0])
        else:
            request.session["salary_account"] = payment.payment_account_id
            request.session["salary_method"] = payment.method
            messages.success(request, f"{payment.line.employee_name} paid {payment.amount:.2f}. Use Edit to undo.")
    else:
        messages.error(request, "Check the payment method, account and amount.")
    return redirect("payroll")


@staff_required
@require_POST
def salary_undo(request, pk):
    get_object_or_404(PayrollPayment, pk=pk)
    try:
        undo_salary_payment(pk, request.user)
    except ValidationError as error:
        messages.error(request, error.messages[0])
    else:
        messages.success(request, "Payment reversed. The salary balance has been restored.")
    return redirect("payroll")


def _payroll_dashboard_context(employee_form=None, run_form=None):
    employees = Employee.objects.select_related("linked_user").all()
    available_users = get_user_model().objects.filter(
        is_active=True,
        is_staff=False,
        is_superuser=False,
    ).exclude(
        pk__in=Employee.objects.exclude(linked_user__isnull=True).values_list(
            "linked_user_id", flat=True
        )
    ).order_by("username")
    # Aggregate payments per line first so instalments never multiply gross pay.
    posted = (
        PayrollLine.objects.filter(run__status=PayrollRun.POSTED, include_in_payroll=True)
        .values("employee_id", "run_id", "run__period_start", "id", "gross_amount")
        .annotate(version=Max("payments__id"), paid=Sum("payments__amount", default=Decimal("0.00")))
        .order_by("run__period_start")
    )
    roster = {employee.pk: employee for employee in employees}
    for employee in roster.values():
        employee.earned = employee.paid = employee.balance = Decimal("0.00")
        employee.open_lines = []
    for line in posted:
        employee = roster[line["employee_id"]]
        line["due"] = line["gross_amount"] - line["paid"]
        employee.earned += line["gross_amount"]
        employee.paid += line["paid"]
        employee.balance += line["due"]
        if line["due"] > 0:
            employee.open_lines.append(line)

    reversed_numbers = set(PayrollPayment.objects.filter(amount__lt=0).values_list("reference", flat=True))
    latest = {}
    for payment in PayrollPayment.objects.filter(amount__gt=0).exclude(
        payment_no__in=reversed_numbers
    ).select_related("line__run", "created_by").order_by("-id").iterator():
        latest.setdefault(payment.line.employee_id, payment)
    for employee in employees:
        employee.last_salary_payment = latest.get(employee.pk)
    runs = list(PayrollRun.objects.order_by("-period_start")[:12])
    recent_payments = PayrollPayment.objects.select_related(
        "line__run",
        "payment_account",
        "created_by",
    ).order_by("-payment_date", "-id")[:8]
    for run in runs:
        run.payroll_total = run.lines.filter(
            include_in_payroll=True
        ).aggregate(total=Sum("gross_amount"))["total"] or Decimal("0.00")
        run.paid_total = PayrollPayment.objects.filter(
            line__run=run
        ).aggregate(total=Sum("amount"))["total"] or Decimal("0.00")
        run.outstanding_total = max(
            run.payroll_total - run.paid_total,
            Decimal("0.00"),
        )
    return {
        "employees": employees,
        "salary_accounts": PayrollPaymentForm().fields["payment_account"].queryset,
        "salary_due": sum((e.balance for e in employees), Decimal("0.00")),
        "active_employee_count": employees.filter(is_active=True).count(),
        "available_users": available_users,
        "runs": runs,
        "recent_payments": recent_payments,
        "employee_form": employee_form or PayrollEmployeeForm(),
        "run_form": run_form or PayrollRunForm(),
    }


@staff_required
def payroll_dashboard(request):
    return render(
        request,
        "erp/payroll_dashboard.html",
        _payroll_dashboard_context(),
    )


@staff_required
def payroll_employee_add(request):
    initial = {}
    linked_user_id = request.GET.get("linked_user")
    if linked_user_id:
        initial["linked_user"] = linked_user_id
    form = PayrollEmployeeForm(request.POST or None, initial=initial)
    if request.method == "POST" and form.is_valid():
        try:
            with transaction.atomic():
                employee = form.save()
        except IntegrityError:
            form.add_error(
                None,
                "That employee code or CRM login is already linked to another employee.",
            )
        else:
            messages.success(request, f"{employee.name} was added to the payroll roster.")
            return redirect("payroll")
    return render(
        request,
        "erp/form.html",
        {"form": form, "title": "Add payroll employee"},
    )


@staff_required
def payroll_employee_edit(request, pk):
    employee = get_object_or_404(Employee, pk=pk)
    form = PayrollEmployeeForm(request.POST or None, instance=employee)
    if request.method == "POST" and form.is_valid():
        try:
            with transaction.atomic():
                employee = form.save()
        except IntegrityError:
            form.add_error(
                None,
                "That employee code or CRM login is already linked to another employee.",
            )
        else:
            messages.success(request, f"{employee.name} was updated.")
            return redirect("payroll")
    return render(
        request,
        "erp/form.html",
        {"form": form, "title": "Edit payroll employee"},
    )


@staff_required
def payroll_run_create(request):
    form = PayrollRunForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            run = create_payroll_run(
                period_start=form.cleaned_data["period_start"],
                expense_account=form.cleaned_data["expense_account"],
                payable_account=form.cleaned_data["payable_account"],
                user=request.user,
            )
        except IntegrityError:
            form.add_error(None, "A payroll run already exists for that month.")
        except ValidationError as error:
            form.add_error(None, error)
        else:
            messages.success(
                request,
                f"Draft payroll for {run.period_start:%B %Y} was created.",
            )
            return redirect("payroll_run_detail", pk=run.pk)
    return render(
        request,
        "erp/payroll_create.html",
        {"run_form": form},
    )


def _payroll_run_context(run, formset):
    rows = []
    paid_by_line = dict(
        PayrollPayment.objects.filter(line__run=run)
        .values("line_id")
        .annotate(total=Sum("amount"))
        .values_list("line_id", "total")
    )
    for form in formset.forms:
        line = form.instance
        paid_amount = paid_by_line.get(line.pk, Decimal("0.00"))
        rows.append(
            {
                "form": form,
                "line": line,
                "paid_amount": paid_amount,
                "outstanding": max(line.gross_amount - paid_amount, Decimal("0.00")),
            }
        )
    payroll_total = sum(
        (
            row["line"].gross_amount
            for row in rows
            if row["line"].include_in_payroll
        ),
        Decimal("0.00"),
    )
    paid_total = sum(
        (row["paid_amount"] for row in rows),
        Decimal("0.00"),
    )
    return {
        "run": run,
        "line_formset": formset,
        "line_rows": rows,
        "payroll_total": payroll_total,
        "paid_total": paid_total,
        "outstanding_total": max(payroll_total - paid_total, Decimal("0.00")),
        "payments": PayrollPayment.objects.filter(line__run=run).select_related(
            "line__run",
            "payment_account",
            "created_by",
            "journal_entry",
            "cashbook_entry",
        ).order_by("-payment_date", "-id"),
    }


@staff_required
def payroll_run_detail(request, pk):
    run = get_object_or_404(PayrollRun, pk=pk)
    action = request.POST.get("action", "") if request.method == "POST" else ""
    line_formset = PayrollLineFormSet(
        request.POST if action == "save_lines" else None,
        queryset=PayrollLine.objects.filter(run=run).select_related("employee"),
        prefix="lines",
        form_kwargs={"run": run},
    )

    if request.method == "POST":
        if action == "save_lines":
            with transaction.atomic():
                locked_run = PayrollRun.objects.select_for_update().get(pk=run.pk)
                if locked_run.status != PayrollRun.DRAFT:
                    messages.error(request, "Posted payroll lines cannot be changed.")
                    return redirect("payroll_run_detail", pk=run.pk)
                if line_formset.is_valid():
                    line_formset.save()
                    messages.success(request, "Payroll draft was updated.")
                    return redirect("payroll_run_detail", pk=run.pk)
        elif action == "add_missing":
            try:
                added = add_missing_payroll_employees(run.pk)
            except ValidationError as error:
                messages.error(request, " ".join(error.messages))
            else:
                if added:
                    messages.success(request, f"Added {added} active employee(s).")
                else:
                    messages.info(request, "All active employees are already included.")
            return redirect("payroll_run_detail", pk=run.pk)
        elif action == "post":
            try:
                post_payroll_run(run.pk, request.user)
            except ValidationError as error:
                messages.error(request, " ".join(error.messages))
            else:
                messages.success(request, "Payroll posted to the ledger.")
                return redirect("payroll_run_detail", pk=run.pk)
            return redirect("payroll_run_detail", pk=run.pk)

    run.refresh_from_db()
    return render(
        request,
        "erp/payroll_run_detail.html",
        _payroll_run_context(run, line_formset),
    )


@staff_required
def payroll_payment_add(request, run_pk, line_pk):
    line = get_object_or_404(
        PayrollLine.objects.select_related("run"),
        pk=line_pk,
        run_id=run_pk,
    )
    if line.run.status != PayrollRun.POSTED or not line.include_in_payroll:
        messages.error(request, "This payroll line is not available for payment.")
        return redirect("payroll_run_detail", pk=run_pk)
    paid = line.payments.aggregate(total=Sum("amount"))["total"] or Decimal("0.00")
    outstanding = max(line.gross_amount - paid, Decimal("0.00"))
    if outstanding <= 0:
        messages.info(request, "This employee has no outstanding salary balance.")
        return redirect("payroll_run_detail", pk=run_pk)

    form = PayrollPaymentForm(
        request.POST or None,
        initial={"amount": outstanding},
    )
    if request.method == "POST" and form.is_valid():
        try:
            payment = record_payroll_payment(
                line.pk,
                amount=form.cleaned_data["amount"],
                payment_date=form.cleaned_data["payment_date"],
                method=form.cleaned_data["method"],
                payment_account=form.cleaned_data["payment_account"],
                reference=form.cleaned_data["reference"],
                user=request.user,
            )
        except ValidationError as error:
            form.add_error(None, error)
        else:
            messages.success(
                request,
                f"Salary payment {payment.payment_no} recorded and posted.",
            )
            return redirect("payroll_run_detail", pk=run_pk)
    return render(
        request,
        "erp/payroll_payment.html",
        {
            "form": form,
            "line": line,
            "outstanding": outstanding,
        },
    )


@staff_required
def payroll_payment_history(request):
    form = PayrollPaymentFilterForm(request.GET or None)
    payments = PayrollPayment.objects.select_related(
        "line__run",
        "payment_account",
        "created_by",
        "journal_entry",
        "cashbook_entry",
    )
    if form.is_valid():
        search = form.cleaned_data["search"].strip()
        date_from = form.cleaned_data["date_from"]
        date_to = form.cleaned_data["date_to"]
        method = form.cleaned_data["method"]
        if search:
            payments = payments.filter(
                Q(line__employee_name__icontains=search)
                | Q(line__employee_code__icontains=search)
                | Q(payment_no__icontains=search)
                | Q(reference__icontains=search)
                | Q(payment_account__name__icontains=search)
                | Q(payment_account__code__icontains=search)
            )
        if date_from:
            payments = payments.filter(payment_date__gte=date_from)
        if date_to:
            payments = payments.filter(payment_date__lte=date_to)
        if method:
            payments = payments.filter(method=method)

    payments = payments.order_by("-payment_date", "-id")
    total_paid = payments.aggregate(total=Sum("amount"))["total"] or Decimal("0.00")
    paginator = Paginator(payments, 50)
    page_obj = paginator.get_page(request.GET.get("page"))
    reversed_numbers = set(PayrollPayment.objects.filter(
        amount__lt=0, reference__in=[p.payment_no for p in page_obj]
    ).values_list("reference", flat=True))
    for payment in page_obj:
        payment.reversed = payment.payment_no in reversed_numbers
    query_params = request.GET.copy()
    query_params.pop("page", None)
    return render(
        request,
        "erp/payroll_payment_history.html",
        {
            "form": form,
            "page_obj": page_obj,
            "total_paid": total_paid,
            "query_string": query_params.urlencode(),
        },
    )

@staff_required
def user_reports(request):
    user_model=get_user_model()
    users=list(user_model.objects.annotate(
        bill_count=Count("sales_invoices",distinct=True),
        lr_count=Count("consignment",distinct=True),
        goods_receipt_count=Count("goodsreceipt",distinct=True),
        cashbook_count=Count("cashbookentry",distinct=True),
        invoice_upload_count=Count("invoiceimportbatch",distinct=True),
    ).order_by("is_staff","username"))
    for user in users:
        user.total_activity=sum((
            user.bill_count,
            user.lr_count,
            user.goods_receipt_count,
            user.cashbook_count,
            user.invoice_upload_count,
        ))
    summary={
        "user_count":user_model.objects.count(),
        "bills":SalesInvoice.objects.count(),
        "lrs":Consignment.objects.count(),
        "goods_receipts":GoodsReceipt.objects.count(),
        "cashbook_entries":CashBookEntry.objects.count(),
        "invoice_uploads":InvoiceImportBatch.objects.count(),
    }
    unassigned={
        "bill_count":SalesInvoice.objects.filter(created_by__isnull=True).count(),
        "lr_count":Consignment.objects.filter(created_by__isnull=True).count(),
        "goods_receipt_count":GoodsReceipt.objects.filter(received_by__isnull=True).count(),
        "cashbook_count":CashBookEntry.objects.filter(created_by__isnull=True).count(),
        "invoice_upload_count":InvoiceImportBatch.objects.filter(uploaded_by__isnull=True).count(),
    }
    unassigned["total_activity"]=sum(unassigned.values())
    return render(request,"erp/user_reports.html",{
        "users":users,
        "summary":summary,
        "unassigned":unassigned,
    })

def _period_accounting_totals(start_date,end_date):
    period_invoices=SalesInvoice.objects.filter(
        invoice_date__gte=start_date,
        invoice_date__lte=end_date,
    ).exclude(status="cancelled")
    invoice_total=period_invoices.aggregate(total=Sum("total"))["total"] or Decimal("0.00")
    invoice_income=period_invoices.aggregate(total=Sum("subtotal"))["total"] or Decimal("0.00")
    cash_received=CashBookEntry.objects.filter(
        entry_date__gte=start_date,
        entry_date__lte=end_date,
        entry_type=CashBookEntry.RECEIPT,
    ).aggregate(total=Sum("amount"))["total"] or Decimal("0.00")
    cash_paid=CashBookEntry.objects.filter(
        entry_date__gte=start_date,
        entry_date__lte=end_date,
        entry_type=CashBookEntry.PAYMENT,
    ).aggregate(total=Sum("amount"))["total"] or Decimal("0.00")
    posted_lines=JournalLine.objects.filter(
        journal__posted=True,
        journal__entry_date__gte=start_date,
        journal__entry_date__lte=end_date,
    )
    income_totals=posted_lines.filter(account__account_type=Account.INCOME).exclude(
        journal__entry_no__startswith="AUTO-SI-",
    ).aggregate(
        debit=Sum("debit"),credit=Sum("credit"),
    )
    expense_totals=posted_lines.filter(account__account_type=Account.EXPENSE).aggregate(
        debit=Sum("debit"),credit=Sum("credit"),
    )
    journal_income=(income_totals["credit"] or Decimal("0.00"))-(income_totals["debit"] or Decimal("0.00"))
    ledger_income=invoice_income+journal_income
    ledger_expenses=(expense_totals["debit"] or Decimal("0.00"))-(expense_totals["credit"] or Decimal("0.00"))
    return {
        "invoice_total":invoice_total,
        "cash_received":cash_received,
        "cash_paid":cash_paid,
        "ledger_income":ledger_income,
        "ledger_expenses":ledger_expenses,
        "ledger_profit":ledger_income-ledger_expenses,
    }

@staff_required
def accounts_dashboard(request):
    today=timezone.localdate()
    periods=(
        ("Today",today,today),
        ("This month",today.replace(day=1),today),
        ("This year",date(today.year,1,1),today),
    )
    summaries=[
        {"label":label,**_period_accounting_totals(start_date,end_date)}
        for label,start_date,end_date in periods
    ]
    account_totals={
        row["account_id"]:row
        for row in JournalLine.objects.filter(
            journal__posted=True,
            journal__entry_date__lte=today,
        ).values("account_id").annotate(debit=Sum("debit"),credit=Sum("credit"))
    }
    accounts=list(Account.objects.order_by("code"))
    for account in accounts:
        totals=account_totals.get(account.pk,{})
        debit=totals.get("debit") or Decimal("0.00")
        credit=totals.get("credit") or Decimal("0.00")
        debit_normal=account.account_type in (Account.ASSET,Account.EXPENSE)
        balance=debit-credit if debit_normal else credit-debit
        account.balance_amount=abs(balance)
        account.balance_side=("Dr" if debit_normal else "Cr") if balance >= 0 else ("Cr" if debit_normal else "Dr")
    return render(request,"erp/accounts.html",{
        "summaries":summaries,
        "accounts":accounts,
        "active_account_count":sum(1 for account in accounts if account.is_active),
        "posted_journals":JournalEntry.objects.filter(posted=True).count(),
        "recent_journals":JournalEntry.objects.filter(posted=True).annotate(
            total_debit=Sum("lines__debit"),
            total_credit=Sum("lines__credit"),
        ).order_by("-entry_date","-id")[:8],
    })

@staff_required
def account_add(request):
    form=AccountForm(request.POST or None)
    if request.method=="POST" and form.is_valid():
        form.save()
        messages.success(request,"Account saved.")
        return redirect("accounts")
    return render(request,"erp/form.html",{"form":form,"title":"Account"})

def _new_journal_reference():
    while True:
        reference=f"JV-{timezone.localdate():%Y%m%d}-{uuid.uuid4().hex[:8].upper()}"
        if not JournalEntry.objects.filter(entry_no=reference).exists():
            return reference

@staff_required
def journal_add(request):
    initial={"entry_no":_new_journal_reference()}
    form=JournalEntryForm(request.POST or None,initial=initial)
    line_formset=JournalLineFormSet(request.POST or None,prefix="lines")
    if request.method=="POST" and form.is_valid() and line_formset.is_valid():
        with transaction.atomic():
            journal=form.save(commit=False)
            journal.posted=True
            journal.save()
            for line_form in line_formset.forms:
                line=line_form.cleaned_data
                account=line.get("account")
                debit=line.get("debit") or Decimal("0.00")
                credit=line.get("credit") or Decimal("0.00")
                if account and (debit or credit):
                    JournalLine.objects.create(
                        journal=journal,
                        account=account,
                        debit=debit,
                        credit=credit,
                    )
        messages.success(request,"Balanced journal posted.")
        return redirect("accounts")
    return render(request,"erp/journal_form.html",{
        "form":form,
        "line_formset":line_formset,
        "active_accounts":Account.objects.filter(is_active=True).order_by("code"),
    })

@staff_required
def reports(request):
    return render(request,"erp/reports.html",{
        "billing":SalesInvoice.objects.aggregate(v=Sum("total"))["v"] or 0,
        "pending":Consignment.objects.exclude(status__in=["delivered","returned"]).count(),
        "tds":TDSEntry.objects.aggregate(v=Sum("tds_amount"))["v"] or 0,
    })

@staff_required
def billing(request):
    if request.method=="POST":
        date_form=forms.DateField()
        try:
            billing_date=date_form.clean(request.POST.get("billing_date"))
        except forms.ValidationError:
            messages.error(request,"Enter a valid billing date.")
        else:
            record_type=request.POST.get("record_type")
            record_id=request.POST.get("record_id")
            if record_type=="invoice":
                item=get_object_or_404(SalesInvoice,pk=record_id)
                item.invoice_date=billing_date
            elif record_type=="schedule":
                item=get_object_or_404(BillingSchedule,pk=record_id)
                item.schedule_date=billing_date
            else:
                raise PermissionDenied
            item.save()
            if record_type=="invoice":
                Consignment.objects.filter(sales_invoice=item).update(bill_date=billing_date)
            messages.success(request,"Billing date updated.")
        return redirect("billing")
    context={
        "invoices":SalesInvoice.objects.select_related("customer").order_by("-invoice_date","-id"),
        "schedules":BillingSchedule.objects.select_related("customer").order_by("-schedule_date","-id"),
    }
    return render(request,"erp/billing.html",context)

@login_required
def bills(request):
    invoices=SalesInvoice.objects.select_related("customer").order_by("-invoice_date","-id")
    if not request.user.is_staff:
        invoices=invoices.filter(created_by=request.user)
    return render(request,"erp/bills.html",{"items":invoices})

@login_required
def bill_create(request):
    invoice_form=InvoiceEntryForm(request.POST or None)
    line_formset=InvoiceLineFormSet(request.POST or None,prefix="lines")
    if request.method=="POST" and invoice_form.is_valid() and line_formset.is_valid():
        with transaction.atomic():
            invoice=invoice_form.save(commit=False)
            invoice.invoice_date=timezone.localdate()
            invoice.created_by=request.user
            line_data=[
                data for data in line_formset.cleaned_data
                if data.get("description") and not data.get("DELETE")
            ]
            amounts=[
                (data["quantity"]*data["rate"]).quantize(Decimal("0.01"))
                for data in line_data
            ]
            invoice.subtotal=sum(amounts,Decimal("0.00"))
            invoice.total=invoice.subtotal+invoice.tax_amount
            invoice.status="posted"
            invoice.save()
            _post_sales_invoice_to_ledger(invoice)
            for data,amount in zip(line_data,amounts):
                consignment=data.get("consignment")
                InvoiceLine.objects.create(
                    invoice=invoice,
                    description=data["description"],
                    consignment=consignment,
                    quantity=data["quantity"],
                    rate=data["rate"],
                    amount=amount,
                )
                if consignment:
                    consignment.sales_invoice=invoice
                    consignment.bill_date=invoice.invoice_date
                    consignment.save(update_fields=["sales_invoice","bill_date","updated_at"])
        messages.success(request,"Bill saved. It is ready to print.")
        return redirect("bill_print",pk=invoice.pk)
    return render(request,"erp/bill_form.html",{
        "form":invoice_form,
        "line_formset":line_formset,
        "billing_date":timezone.localdate(),
    })

def _system_account(code,name,account_type):
    account,_=Account.objects.get_or_create(
        code=code,
        defaults={"name":name,"account_type":account_type},
    )
    if account.account_type != account_type:
        raise ValueError(f"System account {code} must have account type {account_type}.")
    return account

def _post_sales_invoice_to_ledger(invoice):
    if invoice.total <= 0:
        return
    receivable=_system_account("SYS-AR","Accounts Receivable",Account.ASSET)
    sales=_system_account("SYS-SALES","Sales Revenue",Account.INCOME)
    tax_payable=_system_account("SYS-TAX","GST Payable",Account.LIABILITY)
    journal=JournalEntry.objects.create(
        entry_no=f"AUTO-SI-{invoice.pk}",
        entry_date=invoice.invoice_date,
        narration=f"Sales invoice {invoice.invoice_no}",
        posted=True,
    )
    JournalLine.objects.create(journal=journal,account=receivable,debit=invoice.total)
    if invoice.subtotal:
        JournalLine.objects.create(journal=journal,account=sales,credit=invoice.subtotal)
    if invoice.tax_amount:
        JournalLine.objects.create(journal=journal,account=tax_payable,credit=invoice.tax_amount)

@login_required
def bill_print(request,pk):
    invoice=get_object_or_404(
        SalesInvoice.objects.select_related("customer","schedule").prefetch_related("lines__consignment"),
        pk=pk,
    )
    if not request.user.is_staff and invoice.created_by_id != request.user.id:
        raise PermissionDenied
    return render(request,"erp/bill_print.html",{"invoice":invoice})
