from django.urls import include, path
from rest_framework.routers import DefaultRouter

from .views import (
    AccountViewSet,
    BillingScheduleViewSet,
    BranchViewSet,
    CashBookDayViewSet,
    CashBookEntryViewSet,
    ConsignmentViewSet,
    CustomerViewSet,
    DestinationViewSet,
    EmployeeExpenseViewSet,
    GoodsReceiptViewSet,
    JournalEntryViewSet,
    RateMasterViewSet,
    SalesInvoiceViewSet,
    TDSEntryViewSet,
    CurrentUserView,
    ThrottledTokenObtainPairView,
    ThrottledTokenRefreshView,
)

router = DefaultRouter()
router.register("customers", CustomerViewSet, basename="api-customer")
router.register("destinations", DestinationViewSet, basename="api-destination")
router.register("branches", BranchViewSet, basename="api-branch")
router.register("rates", RateMasterViewSet, basename="api-rate")
router.register("goods-receipts", GoodsReceiptViewSet, basename="api-goods-receipt")
router.register("consignments", ConsignmentViewSet, basename="api-consignment")
router.register("cashbook/entries", CashBookEntryViewSet, basename="api-cashbook-entry")
router.register("cashbook/days", CashBookDayViewSet, basename="api-cashbook-day")
router.register("expenses", EmployeeExpenseViewSet, basename="api-employee-expense")
router.register("accounts", AccountViewSet, basename="api-account")
router.register("journals", JournalEntryViewSet, basename="api-journal")
router.register("sales-invoices", SalesInvoiceViewSet, basename="api-sales-invoice")
router.register("billing-schedules", BillingScheduleViewSet, basename="api-billing-schedule")
router.register("tds-entries", TDSEntryViewSet, basename="api-tds-entry")

urlpatterns = [
    path("auth/token/", ThrottledTokenObtainPairView.as_view(), name="api_token_obtain"),
    path("auth/token/refresh/", ThrottledTokenRefreshView.as_view(), name="api_token_refresh"),
    path("me/", CurrentUserView.as_view(), name="api_current_user"),
    path("", include(router.urls)),
]
