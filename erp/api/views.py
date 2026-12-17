from datetime import date

from django.utils import timezone
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.filters import OrderingFilter, SearchFilter
from rest_framework.permissions import IsAdminUser, IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView
from rest_framework_simplejwt.views import TokenObtainPairView, TokenRefreshView

from erp.models import (
    Account,
    BillingSchedule,
    Branch,
    CashBookDay,
    CashBookEntry,
    Consignment,
    Customer,
    Destination,
    GoodsReceipt,
    JournalEntry,
    RateMaster,
    SalesInvoice,
    TDSEntry,
)
from erp.services import cashbook_daily_data, get_cashbook_day, new_lr_reference
from .permissions import EmployeeOnlyPermission, StaffWritePermission
from .serializers import (
    AccountSerializer,
    BillingScheduleSerializer,
    BranchSerializer,
    CashBookDaySerializer,
    CashBookEntrySerializer,
    ConsignmentSerializer,
    CustomerSerializer,
    DestinationSerializer,
    EmployeeExpenseSerializer,
    GoodsReceiptSerializer,
    JournalEntrySerializer,
    RateMasterSerializer,
    SalesInvoiceSerializer,
    TDSEntrySerializer,
)


class ThrottledTokenObtainPairView(TokenObtainPairView):
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "auth"


class ThrottledTokenRefreshView(TokenRefreshView):
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "auth"


class CurrentUserView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        return Response(
            {
                "id": request.user.id,
                "username": request.user.get_username(),
                "is_staff": request.user.is_staff,
            }
        )


class StaffWritableViewSet(
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.CreateModelMixin,
    mixins.UpdateModelMixin,
    viewsets.GenericViewSet,
):
    permission_classes = [StaffWritePermission]
    filter_backends = [SearchFilter, OrderingFilter]
    http_method_names = ["get", "post", "put", "patch", "head", "options"]


class StaffCreatableViewSet(
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.CreateModelMixin,
    viewsets.GenericViewSet,
):
    permission_classes = [StaffWritePermission]
    filter_backends = [SearchFilter, OrderingFilter]
    http_method_names = ["get", "post", "head", "options"]


class CustomerViewSet(StaffWritableViewSet):
    queryset = Customer.objects.all()
    serializer_class = CustomerSerializer
    search_fields = ["code", "name", "phone", "gstin"]
    ordering_fields = ["name", "code", "created_at"]
    ordering = ["name"]


class DestinationViewSet(StaffWritableViewSet):
    queryset = Destination.objects.all()
    serializer_class = DestinationSerializer
    search_fields = ["name", "billing_code", "state"]
    ordering_fields = ["name", "billing_code"]
    ordering = ["name"]


class BranchViewSet(StaffWritableViewSet):
    queryset = Branch.objects.all()
    serializer_class = BranchSerializer
    search_fields = ["code", "name", "city"]
    ordering_fields = ["name", "code"]
    ordering = ["name"]


class RateMasterViewSet(StaffWritableViewSet):
    queryset = RateMaster.objects.select_related("customer", "destination")
    serializer_class = RateMasterSerializer
    ordering_fields = ["effective_from", "customer__name", "destination__name"]


class GoodsReceiptViewSet(
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.CreateModelMixin,
    viewsets.GenericViewSet,
):
    permission_classes = [IsAuthenticated]
    serializer_class = GoodsReceiptSerializer
    queryset = GoodsReceipt.objects.select_related("received_by")
    filter_backends = [SearchFilter, OrderingFilter]
    search_fields = ["gr_number", "godown_no", "vehicle_no", "token_no", "transport"]
    ordering_fields = ["received_date", "arrived_date", "gr_number"]
    ordering = ["-received_date", "-id"]


class ConsignmentViewSet(
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.CreateModelMixin,
    mixins.UpdateModelMixin,
    viewsets.GenericViewSet,
):
    permission_classes = [IsAuthenticated]
    serializer_class = ConsignmentSerializer
    queryset = Consignment.objects.select_related(
        "goods_receipt", "consignor", "consignee", "destination", "created_by"
    )
    filter_backends = [SearchFilter, OrderingFilter]
    search_fields = [
        "awb_number", "company_invoice_no", "consignor__name",
        "consignee__name", "destination__name",
    ]
    ordering_fields = ["arrival_at", "book_date", "created_at", "status"]
    ordering = ["-arrival_at"]
    http_method_names = ["get", "post", "put", "patch", "head", "options"]

    def get_queryset(self):
        queryset = super().get_queryset()
        selected_status = self.request.query_params.get("status")
        if selected_status:
            queryset = queryset.filter(status=selected_status)
        return queryset

    @action(detail=False, methods=["get"], url_path="next-number")
    def next_number(self, request):
        return Response({"lr_number": new_lr_reference()})

    @action(detail=True, methods=["post"])
    def status(self, request, pk=None):
        item = self.get_object()
        new_status = request.data.get("status")
        if not isinstance(new_status, str) or new_status not in dict(
            Consignment.STATUS_CHOICES
        ):
            return Response(
                {"status": ["Choose a valid consignment status."]},
                status=status.HTTP_400_BAD_REQUEST,
            )
        item.status = new_status
        update_fields = ["status", "updated_at"]
        if new_status == Consignment.DISPATCHED and not item.dispatched_at:
            item.dispatched_at = timezone.now()
            update_fields.append("dispatched_at")
        if new_status == Consignment.DELIVERED and not item.delivered_at:
            item.delivered_at = timezone.now()
            update_fields.append("delivered_at")
        item.save(update_fields=update_fields)
        return Response(self.get_serializer(item).data)


class CashBookEntryViewSet(
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.CreateModelMixin,
    viewsets.GenericViewSet,
):
    permission_classes = [IsAuthenticated]
    filter_backends = [SearchFilter, OrderingFilter]
    search_fields = ["voucher_no", "classification", "particulars", "reference"]
    ordering_fields = ["entry_date", "created_at", "amount", "entry_type"]
    ordering = ["-entry_date", "-id"]

    def get_queryset(self):
        queryset = CashBookEntry.objects.select_related("created_by")
        if self.request.user.is_staff:
            entry_type = self.request.query_params.get("entry_type")
            if entry_type in dict(CashBookEntry.TYPE_CHOICES):
                queryset = queryset.filter(entry_type=entry_type)
            return queryset
        return queryset.filter(
            created_by=self.request.user,
            entry_type=CashBookEntry.PAYMENT,
        )

    def get_serializer_class(self):
        if self.request.user.is_staff:
            return CashBookEntrySerializer
        return EmployeeExpenseSerializer


class CashBookDayViewSet(viewsets.ReadOnlyModelViewSet):
    permission_classes = [IsAdminUser]
    serializer_class = CashBookDaySerializer
    queryset = CashBookDay.objects.select_related("counted_by").order_by("-cash_date")
    filter_backends = [OrderingFilter]
    ordering_fields = ["cash_date"]

    @action(detail=False, methods=["post"], url_path="count")
    def count(self, request):
        raw_date = request.data.get("cash_date")
        try:
            selected_date = date.fromisoformat(raw_date)
        except (TypeError, ValueError):
            return Response(
                {"cash_date": ["Use a valid YYYY-MM-DD date."]},
                status=status.HTTP_400_BAD_REQUEST,
            )
        day = get_cashbook_day(selected_date)
        data = request.data.copy()
        data.pop("cash_date", None)
        serializer = self.get_serializer(day, data=data, partial=True)
        serializer.is_valid(raise_exception=True)
        day = serializer.save(counted_at=timezone.now(), counted_by=request.user)
        return Response(self.get_serializer(day).data)

    @action(detail=False, methods=["get"], url_path="daily-summary")
    def daily_summary(self, request):
        raw_date = request.query_params.get("date")
        try:
            selected_date = date.fromisoformat(raw_date)
        except (TypeError, ValueError):
            return Response(
                {"date": ["Use a valid YYYY-MM-DD date."]},
                status=status.HTTP_400_BAD_REQUEST,
            )
        day = get_cashbook_day(selected_date)
        summary = cashbook_daily_data(selected_date, day)
        entries = CashBookEntrySerializer(summary["items"], many=True).data
        return Response(
            {
                "date": selected_date,
                "opening_balance": summary["opening_balance"],
                "receipts": summary["receipts"],
                "payments": summary["payments"],
                "expected_balance": summary["expected_balance"],
                "counted_cash": summary["counted_cash"],
                "variance": summary["cash_variance"],
                "entries": entries,
            }
        )


class EmployeeExpenseViewSet(
    mixins.ListModelMixin,
    mixins.CreateModelMixin,
    viewsets.GenericViewSet,
):
    permission_classes = [EmployeeOnlyPermission]
    serializer_class = EmployeeExpenseSerializer
    queryset = CashBookEntry.objects.none()
    filter_backends = [OrderingFilter]
    ordering_fields = ["entry_date", "created_at", "amount"]
    ordering = ["-entry_date", "-id"]

    def get_queryset(self):
        return CashBookEntry.objects.filter(
            created_by=self.request.user,
            entry_type=CashBookEntry.PAYMENT,
        )


class StaffReadOnlyViewSet(viewsets.ReadOnlyModelViewSet):
    permission_classes = [IsAdminUser]
    filter_backends = [SearchFilter, OrderingFilter]


class AccountViewSet(StaffCreatableViewSet):
    queryset = Account.objects.all()
    serializer_class = AccountSerializer
    search_fields = ["code", "name"]
    ordering_fields = ["code", "name", "account_type"]


class JournalEntryViewSet(StaffReadOnlyViewSet):
    queryset = JournalEntry.objects.prefetch_related("lines__account").order_by(
        "-entry_date", "-id"
    )
    serializer_class = JournalEntrySerializer
    search_fields = ["entry_no", "narration"]
    ordering_fields = ["entry_date", "entry_no"]


class SalesInvoiceViewSet(viewsets.ReadOnlyModelViewSet):
    permission_classes = [IsAuthenticated]
    serializer_class = SalesInvoiceSerializer
    filter_backends = [SearchFilter, OrderingFilter]
    search_fields = ["invoice_no", "customer__name"]
    ordering_fields = ["invoice_date", "total", "status"]
    ordering = ["-invoice_date", "-id"]

    def get_queryset(self):
        queryset = SalesInvoice.objects.select_related(
            "customer", "schedule", "created_by"
        ).prefetch_related("lines")
        if not self.request.user.is_staff:
            queryset = queryset.filter(created_by=self.request.user)
        return queryset


class BillingScheduleViewSet(StaffReadOnlyViewSet):
    queryset = BillingSchedule.objects.select_related("customer").prefetch_related(
        "consignments"
    )
    serializer_class = BillingScheduleSerializer
    search_fields = ["schedule_no", "customer__name"]
    ordering_fields = ["schedule_date", "schedule_no"]


class TDSEntryViewSet(StaffCreatableViewSet):
    queryset = TDSEntry.objects.select_related("customer").order_by(
        "-transaction_date", "-id"
    )
    serializer_class = TDSEntrySerializer
    search_fields = ["reference", "certificate_no", "customer__name"]
    ordering_fields = ["transaction_date", "taxable_amount", "tds_amount"]
