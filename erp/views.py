import csv, io
import re
import uuid
from functools import wraps
from decimal import Decimal, InvalidOperation
from datetime import date, timedelta, datetime
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django import forms
from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, transaction
from django.db.models import Count, Sum, Q
from django.http import FileResponse, Http404, HttpResponse, JsonResponse
from django.shortcuts import render, redirect, get_object_or_404
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST
from openpyxl import load_workbook
from .models import Branch, Customer, Destination, GoodsReceipt, RateMaster, Consignment, ImportedInvoice, InvoiceImportBatch, CashBookEntry, TDSEntry, SalesInvoice, BillingSchedule, InvoiceLine
from .forms import BranchForm, CustomerForm, DestinationForm, GoodsReceiptForm, RateMasterForm, ConsignmentForm, EmployeeConsignmentForm, LorryReceiptForm, LorryReceiptStatusForm, CashBookForm, TDSForm, InvoiceEntryForm, InvoiceLineFormSet, StaffUserCreationForm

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

def _new_lr_reference():
    while True:
        number=f"LR-{timezone.localdate():%Y%m%d}-{uuid.uuid4().hex[:8].upper()}"
        if not Consignment.objects.filter(awb_number=number).exists():
            return number

def _latest_imported_invoice_for_lr(lr_number):
    return ImportedInvoice.objects.filter(lr_number__iexact=lr_number).order_by(
        "-batch__uploaded_at","-batch_id","-row_number","-id",
    ).first()

def _invoice_payment_details(invoice):
    paid=invoice.paid_flag or (invoice.to_pay <= 0 and invoice.paid_amount > 0)
    if paid:
        bill_amount=Decimal("0.00")
        status="Already Paid"
    else:
        bill_amount=invoice.to_pay if invoice.to_pay > 0 else max(
            invoice.invoice_total-invoice.paid_amount,Decimal("0.00"),
        )
        status=f"Balance Due: {bill_amount:,.2f}" if bill_amount > 0 else "No balance due"
    return {
        "bill_amount":bill_amount,
        "credit":bill_amount > 0,
        "paid":paid,
        "status":status,
    }

def _invoice_payment_for_lr(lr_number):
    invoice=_latest_imported_invoice_for_lr(lr_number)
    return _invoice_payment_details(invoice) if invoice else None

def _apply_imported_invoice_payment(item):
    invoice=_latest_imported_invoice_for_lr(item.awb_number)
    if not invoice:
        return None
    payment=_invoice_payment_details(invoice)
    item.paid=payment["paid"]
    item.credit=payment["credit"]
    item.bill_amount=payment["bill_amount"]
    Consignment.objects.filter(pk=item.pk).update(
        paid=item.paid,
        credit=item.credit,
        bill_amount=item.bill_amount,
    )
    return payment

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
@staff_required
def cashbook_add(request): return save_form(request,CashBookForm,"erp/form.html","Cash Book Entry","cashbook")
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
    items=CashBookEntry.objects.order_by("-entry_date","-id")
    return render(request,"erp/cashbook.html",{"items":items,"receipts":items.filter(entry_type="receipt").aggregate(v=Sum("amount"))["v"] or 0,"payments":items.filter(entry_type="payment").aggregate(v=Sum("amount"))["v"] or 0})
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

@staff_required
def reports(request):
    return render(request,"erp/reports.html",{"billing":SalesInvoice.objects.aggregate(v=Sum("total"))["v"] or 0,"pending":Consignment.objects.exclude(status__in=["delivered","returned"]).count(),"tds":TDSEntry.objects.aggregate(v=Sum("tds_amount"))["v"] or 0})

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
            invoice.save()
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

@login_required
def bill_print(request,pk):
    invoice=get_object_or_404(
        SalesInvoice.objects.select_related("customer","schedule").prefetch_related("lines__consignment"),
        pk=pk,
    )
    if not request.user.is_staff and invoice.created_by_id != request.user.id:
        raise PermissionDenied
    return render(request,"erp/bill_print.html",{"invoice":invoice})
