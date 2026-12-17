import re
from datetime import datetime, time
from decimal import Decimal

from django.conf import settings
from django.db import transaction
from django.utils import timezone
from rest_framework import serializers

from erp.models import (
    Account,
    Branch,
    BillingSchedule,
    CashBookDay,
    CashBookEntry,
    Consignment,
    Customer,
    Destination,
    GoodsReceipt,
    JournalEntry,
    JournalLine,
    RateMaster,
    InvoiceLine,
    SalesInvoice,
    TDSEntry,
)
from erp.services import apply_imported_invoice_payment, new_cashbook_voucher


class CustomerSerializer(serializers.ModelSerializer):
    class Meta:
        model = Customer
        fields = (
            "id", "code", "name", "roles", "contact_person", "phone", "email",
            "gstin", "address", "is_active", "created_at",
        )
        read_only_fields = ("id", "created_at")


class DestinationSerializer(serializers.ModelSerializer):
    class Meta:
        model = Destination
        fields = ("id", "name", "billing_code", "state", "is_active")
        read_only_fields = ("id",)


class BranchSerializer(serializers.ModelSerializer):
    class Meta:
        model = Branch
        fields = ("id", "code", "name", "city", "is_active")
        read_only_fields = ("id",)


class RateMasterSerializer(serializers.ModelSerializer):
    class Meta:
        model = RateMaster
        fields = "__all__"
        read_only_fields = ("id",)


class GoodsReceiptSerializer(serializers.ModelSerializer):
    received_by = serializers.CharField(
        source="received_by.username", read_only=True, allow_null=True
    )

    class Meta:
        model = GoodsReceipt
        fields = (
            "id", "gr_number", "received_date", "arrived_date", "godown_no",
            "vehicle_no", "token_no", "transport", "received_by", "created_at",
        )
        read_only_fields = ("id", "received_by", "created_at")

    def create(self, validated_data):
        validated_data["received_by"] = self.context["request"].user
        return super().create(validated_data)


class ConsignmentSerializer(serializers.ModelSerializer):
    consignor_name = serializers.CharField(source="consignor.name", read_only=True)
    consignee_name = serializers.CharField(source="consignee.name", read_only=True)
    destination_name = serializers.CharField(source="destination.name", read_only=True)
    goods_receipt_number = serializers.CharField(
        source="goods_receipt.gr_number", read_only=True, allow_null=True
    )
    document_attached = serializers.SerializerMethodField()
    documents = serializers.FileField(write_only=True, required=False)

    class Meta:
        model = Consignment
        fields = (
            "id", "awb_number", "company_invoice_no", "goods_receipt",
            "goods_receipt_number", "consignor", "consignor_name", "consignee",
            "consignee_name", "destination", "destination_name", "articles",
            "actual_weight", "charged_weight", "packing", "invoice_value",
            "invoice_total", "from_location", "transport", "contents", "book_date",
            "arrived_date", "bill_no", "bill_date", "lorry_freight", "hamali_dd",
            "receipt_charge", "service_charge", "service_tax",
            "service_tax_details", "hamali_gd", "demurrage", "local_charges",
            "sub_total", "discount_percent", "discount_amount", "bill_amount",
            "paid", "credit", "documents", "document_attached", "godown_no",
            "booking_branch", "delivery_branch", "vehicle_number", "driver_name",
            "driver_mobile", "delivery_date", "billing_type", "status", "remarks",
            "created_by", "created_at", "updated_at",
        )
        read_only_fields = (
            "id", "goods_receipt_number", "consignor_name", "consignee_name",
            "destination_name", "document_attached", "sub_total",
            "discount_amount", "bill_amount", "status", "created_by",
            "created_at", "updated_at",
        )

    def get_fields(self):
        fields = super().get_fields()
        if self.instance:
            fields["awb_number"].read_only = True
        request = self.context.get("request")
        if request and not request.user.is_staff and self.instance:
            fields["bill_date"].read_only = True
            for name in (
                "charged_weight", "invoice_value", "billing_type", "packing",
                "from_location", "booking_branch", "delivery_branch",
                "vehicle_number", "driver_name", "driver_mobile", "delivery_date",
                "remarks",
            ):
                fields[name].read_only = True
        return fields

    def get_document_attached(self, obj):
        return bool(obj.documents)

    def validate_awb_number(self, value):
        from erp.services import latest_imported_invoice_for_lr

        if self.instance:
            if value != self.instance.awb_number:
                raise serializers.ValidationError("The LR number cannot be changed.")
            return value

        invoice = latest_imported_invoice_for_lr(value)
        if invoice:
            return invoice.lr_number
        if not re.fullmatch(r"LR-\d{8}-[A-F0-9]{8}", value):
            raise serializers.ValidationError(
                "Enter an imported LR number or a generated LR number."
            )
        return value

    def validate_documents(self, value):
        maximum = getattr(settings, "MAX_DOCUMENT_UPLOAD_SIZE", 10 * 1024 * 1024)
        if value.size > maximum:
            raise serializers.ValidationError(
                f"File size must not exceed {maximum // (1024 * 1024)} MB."
            )
        return value

    def validate(self, attrs):
        if not self.instance:
            for field in ("goods_receipt", "consignor", "consignee", "destination"):
                if not attrs.get(field):
                    raise serializers.ValidationError({field: "This field is required."})
        nonnegative_fields = (
            "actual_weight", "charged_weight", "invoice_value", "invoice_total",
            "lorry_freight", "hamali_dd", "receipt_charge", "service_charge",
            "service_tax", "hamali_gd", "demurrage", "local_charges",
            "discount_percent",
        )
        for field in nonnegative_fields:
            value = attrs.get(field)
            if value is not None and value < Decimal("0"):
                raise serializers.ValidationError({field: "This value cannot be negative."})
        if attrs.get("discount_percent", Decimal("0")) > Decimal("100"):
            raise serializers.ValidationError(
                {"discount_percent": "Discount must be between 0 and 100."}
            )
        return attrs

    def create(self, validated_data):
        item = Consignment(**validated_data)
        item.created_by = self.context["request"].user
        if item.goods_receipt:
            receipt = item.goods_receipt
            item.arrived_date = receipt.arrived_date
            item.transport = item.transport or receipt.transport
            item.godown_no = item.godown_no or receipt.godown_no
            item.vehicle_number = receipt.vehicle_no
            item.arrival_at = timezone.make_aware(
                datetime.combine(item.arrived_date, time.min)
            )
        with transaction.atomic():
            item.save()
            apply_imported_invoice_payment(item)
        return item

    def update(self, instance, validated_data):
        for field, value in validated_data.items():
            setattr(instance, field, value)
        if instance.goods_receipt:
            receipt = instance.goods_receipt
            instance.transport = instance.transport or receipt.transport
            instance.godown_no = instance.godown_no or receipt.godown_no
            if not instance.destination_id and receipt.destination_id:
                instance.destination = receipt.destination
            if instance.arrived_date:
                instance.arrival_at = timezone.make_aware(
                    datetime.combine(instance.arrived_date, time.min)
                )
        with transaction.atomic():
            instance.save()
            apply_imported_invoice_payment(instance)
        return instance


class CashBookEntrySerializer(serializers.ModelSerializer):
    created_by = serializers.CharField(
        source="created_by.username", read_only=True, allow_null=True
    )

    class Meta:
        model = CashBookEntry
        fields = (
            "id", "voucher_no", "entry_date", "entry_type", "classification",
            "particulars", "amount", "reference", "created_by", "created_at",
        )
        read_only_fields = ("id", "voucher_no", "created_by", "created_at")

    def validate_amount(self, value):
        if value <= 0:
            raise serializers.ValidationError("Amount must be greater than zero.")
        return value

    def create(self, validated_data):
        validated_data["voucher_no"] = new_cashbook_voucher()
        validated_data["created_by"] = self.context["request"].user
        return super().create(validated_data)


class EmployeeExpenseSerializer(serializers.ModelSerializer):
    created_by = serializers.CharField(
        source="created_by.username", read_only=True, allow_null=True
    )
    entry_type = serializers.CharField(read_only=True)
    voucher_no = serializers.CharField(read_only=True)

    class Meta:
        model = CashBookEntry
        fields = (
            "id", "voucher_no", "entry_date", "entry_type", "classification",
            "particulars", "amount", "reference", "created_by", "created_at",
        )
        read_only_fields = (
            "id", "voucher_no", "entry_type", "created_by", "created_at",
        )

    def validate_amount(self, value):
        if value <= 0:
            raise serializers.ValidationError("Amount must be greater than zero.")
        return value

    def validate_entry_date(self, value):
        if value > timezone.localdate():
            raise serializers.ValidationError("Expense date cannot be in the future.")
        return value

    def create(self, validated_data):
        validated_data["voucher_no"] = new_cashbook_voucher()
        validated_data["entry_type"] = CashBookEntry.PAYMENT
        validated_data["created_by"] = self.context["request"].user
        return super().create(validated_data)


class CashBookDaySerializer(serializers.ModelSerializer):
    cash_counted = serializers.IntegerField(read_only=True)

    class Meta:
        model = CashBookDay
        fields = (
            "id", "cash_date", "opening_balance", "notes_500", "notes_200",
            "notes_100", "notes_50", "notes_20", "notes_10", "notes_5",
            "notes_2", "notes_1", "counted_at", "counted_by", "cash_counted",
        )
        read_only_fields = (
            "id", "cash_date", "opening_balance", "counted_at",
            "counted_by", "cash_counted",
        )


class AccountSerializer(serializers.ModelSerializer):
    class Meta:
        model = Account
        fields = "__all__"

    def validate_code(self, value):
        if value.strip().upper().startswith("SYS-"):
            raise serializers.ValidationError(
                "Codes beginning with SYS- are reserved for system accounts."
            )
        return value


class JournalLineSerializer(serializers.ModelSerializer):
    account_code = serializers.CharField(source="account.code", read_only=True)
    account_name = serializers.CharField(source="account.name", read_only=True)

    class Meta:
        model = JournalLine
        fields = ("id", "account", "account_code", "account_name", "debit", "credit")


class JournalEntrySerializer(serializers.ModelSerializer):
    lines = JournalLineSerializer(many=True, read_only=True)

    class Meta:
        model = JournalEntry
        fields = ("id", "entry_no", "entry_date", "narration", "posted", "lines")


class InvoiceLineSerializer(serializers.ModelSerializer):
    class Meta:
        model = InvoiceLine
        fields = ("id", "consignment", "description", "quantity", "rate", "amount")


class SalesInvoiceSerializer(serializers.ModelSerializer):
    customer_name = serializers.CharField(source="customer.name", read_only=True)
    lines = InvoiceLineSerializer(many=True, read_only=True)

    class Meta:
        model = SalesInvoice
        fields = (
            "id", "invoice_no", "customer", "customer_name", "invoice_date",
            "schedule", "subtotal", "tax_amount", "total", "status", "created_by",
            "created_at", "lines",
        )


class BillingScheduleSerializer(serializers.ModelSerializer):
    customer_name = serializers.CharField(source="customer.name", read_only=True)
    consignments = serializers.PrimaryKeyRelatedField(many=True, read_only=True)

    class Meta:
        model = BillingSchedule
        fields = ("id", "schedule_no", "customer", "customer_name", "schedule_date", "consignments")


class TDSEntrySerializer(serializers.ModelSerializer):
    customer_name = serializers.CharField(source="customer.name", read_only=True)

    class Meta:
        model = TDSEntry
        fields = "__all__"
