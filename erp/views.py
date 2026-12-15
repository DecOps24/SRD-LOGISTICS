import csv, io
import re
import uuid
from functools import wraps
from decimal import Decimal
from datetime import timedelta, datetime
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django import forms
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Count, Sum, Q
from django.http import FileResponse, Http404, HttpResponse, JsonResponse
from django.shortcuts import render, redirect, get_object_or_404
from django.utils import timezone
from django.views.decorators.http import require_POST
from openpyxl import load_workbook
from .models import Branch, Customer, Destination, GoodsReceipt, RateMaster, Consignment, CashBookEntry, TDSEntry, SalesInvoice, BillingSchedule, InvoiceLine
from .forms import BranchForm, CustomerForm, DestinationForm, GoodsReceiptForm, RateMasterForm, ConsignmentForm, EmployeeConsignmentForm, LorryReceiptForm, LorryReceiptStatusForm, CashBookForm, TDSForm, InvoiceEntryForm, InvoiceLineFormSet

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
        messages.success(request,"LR details updated successfully.")
        return redirect("lr_status")
    return render(request,"erp/lr_status_form.html",{
        "form":form,
        "lr_number":instance.awb_number,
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

@staff_required
def import_consignments(request):
    if request.method=="POST" and request.FILES.get("file"):
        f=request.FILES["file"]; name=f.name.lower()
        try:
            if name.endswith(".csv"):
                rows=list(csv.DictReader(io.StringIO(f.read().decode("utf-8-sig"))))
            elif name.endswith(".xlsx"):
                wb=load_workbook(f,data_only=True,read_only=True); ws=wb.active
                vals=list(ws.iter_rows(values_only=True)); headers=[str(x).strip() for x in vals[0]]
                rows=[dict(zip(headers,r)) for r in vals[1:] if any(v is not None for v in r)]
            else: raise ValueError("Upload .csv or .xlsx only.")
            created=0; skipped=[]
            for n,row in enumerate(rows, start=2):
                def get(*keys, default=""):
                    for k in keys:
                        for actual in row:
                            if str(actual).strip().lower()==k.lower(): return row[actual] or default
                    return default
                awb=str(get("awb_number","awb","consignment_no")).strip()
                if not awb: skipped.append(f"Row {n}: missing AWB"); continue
                if Consignment.objects.filter(awb_number=awb).exists(): skipped.append(f"Row {n}: duplicate AWB {awb}"); continue
                consignor_name=str(get("consignor","consignor_name")).strip()
                consignee_name=str(get("consignee","consignee_name")).strip()
                dest_name=str(get("destination","city")).strip()
                if not consignor_name or not consignee_name or not dest_name:
                    skipped.append(f"Row {n}: consignor, consignee or destination missing"); continue
                consignor,_=Customer.objects.get_or_create(name=consignor_name,defaults={"code":f"IMP-S-{Consignment.objects.count()+1}"})
                consignee,_=Customer.objects.get_or_create(name=consignee_name,defaults={"code":f"IMP-R-{Consignment.objects.count()+1}"})
                dest=Destination.objects.filter(name__iexact=dest_name).first()
                if not dest: skipped.append(f"Row {n}: destination '{dest_name}' not found; add it in Destination Master first"); continue
                Consignment.objects.create(awb_number=awb,company_invoice_no=str(get("company_invoice_no","invoice_no")),consignor=consignor,consignee=consignee,destination=dest,articles=int(get("articles","article_count",default=1) or 1),actual_weight=Decimal(str(get("actual_weight","weight",default=0) or 0)),charged_weight=Decimal(str(get("charged_weight",default=0) or 0)),invoice_value=Decimal(str(get("invoice_value",default=0) or 0)),billing_type=str(get("billing_type",default="article")).lower(),created_by=request.user,imported_batch=f.name)
                created+=1
            messages.success(request,f"Imported {created} consignments.")
            if skipped: messages.warning(request,"Some rows were skipped: "+"; ".join(skipped[:12]))
            return redirect("lr_status")
        except Exception as e: messages.error(request,f"Import failed: {e}")
    return render(request,"erp/import.html")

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
