from django.contrib import admin
from .models import *
admin.site.site_header = "SRD Logistics ERP Administration"
admin.site.site_title = "SRD Logistics ERP"
admin.site.index_title = "Business Management"
@admin.register(Customer)
class CustomerAdmin(admin.ModelAdmin):
    list_display=("code","name","roles","phone","gstin","is_active")
    search_fields=("code","name","phone","gstin")
    list_filter=("roles","is_active")
@admin.register(Consignment)
class ConsignmentAdmin(admin.ModelAdmin):
    list_display=("awb_number","consignor","consignee","destination","articles","status","arrival_at")
    search_fields=("awb_number","company_invoice_no","consignor__name","consignee__name")
    list_filter=("status","destination","billing_type")
@admin.register(GoodsReceipt)
class GoodsReceiptAdmin(admin.ModelAdmin):
    list_display=("gr_number","received_date","arrived_date","godown_no","vehicle_no","token_no","transport","received_by")
    search_fields=("gr_number","godown_no","vehicle_no","token_no","transport")
    list_filter=("received_condition","received_date")
@admin.register(Branch)
class BranchAdmin(admin.ModelAdmin):
    list_display=("code","name","city","is_active")
    search_fields=("code","name","city")
    list_filter=("is_active",)
for model in [Destination,RateMaster,BillingSchedule,SalesInvoice,InvoiceLine,CashBookEntry,TDSEntry,Account,JournalEntry,JournalLine]:
    admin.site.register(model)
