from datetime import date
from decimal import Decimal
from tempfile import TemporaryDirectory

from django.contrib.auth import get_user_model
from django.core.files.base import ContentFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .forms import CashBookForm, EmployeeConsignmentForm, GoodsReceiptForm, LorryReceiptForm, LorryReceiptStatusForm, RateMasterForm, TDSForm
from .models import BillingSchedule, Branch, Consignment, Customer, Destination, GoodsReceipt, InvoiceLine, SalesInvoice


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
        self.assertEqual(self.client.get(reverse("reports")).status_code, 403)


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
        for field in ("goods_receipt","book_date","godown_no","consignor","consignee","articles","charged_weight","packing","lorry_freight","invoice_total","from_location","paid"):
            self.assertIn(field, form.fields)
        for field in ("bill_no","bill_date","credit","hamali_dd","receipt_charge","service_charge","service_tax","discount_percent"):
            self.assertNotIn(field, form.fields)
        page = self.client.get(reverse("lr_entry"))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "Documents")
        self.assertContains(page, "Booking Branch")
        self.assertContains(page, "CLEAR")
        self.assertContains(page, "CLOSE")
        for label in (
            "GR No","G.R Date","Arrived Date","Godown No","Vehicle No","Transporter",
            "Total LR","Total Articles","Total Weight","Total Freight","LR No","Book Date",
            "Consignor","Consignee","Articles","Charged Weight","Packing","Freight",
            "Invoice Total","From","Paid (Y/N)",
        ):
            self.assertContains(page, label)
        self.assertContains(page, "F1 → Search")
        self.assertContains(page, 'aria-label="Search Consignor"')
        self.assertContains(page, 'aria-label="Search Consignee"')
        self.assertContains(page, 'id="lr-consignor-autocomplete"')
        self.assertContains(page, 'id="lr-gr-autocomplete"')
        self.assertEqual(form.fields["consignor"].widget.input_type, "hidden")
        expected_field_order=(
            "lr-gr-autocomplete","gr-received-date","gr-arrived-date","gr-godown-no",
            "gr-vehicle-no","gr-transporter","gr-total-lr","gr-total-articles","gr-total-weight",
            "gr-total-freight","id_lr_number","id_book_date","id_godown_no",
            "lr-consignor-autocomplete","lr-consignee-autocomplete","id_articles",
            "id_charged_weight","id_packing","id_lorry_freight","id_invoice_total",
            "id_from_location","id_paid",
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

    def test_missing_destination_opens_additional_information_with_error(self):
        page = self.client.get(reverse("lr_entry"))
        data = self._lr_post_data(
            page.context["lr_number"],
            destination="",
        )

        response = self.client.post(reverse("lr_entry"), data)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Select a destination.")
        self.assertContains(response, '<details class="lr-additional" open>')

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
        self.assertEqual(InvoiceLine.objects.filter(invoice=invoice).count(), 1)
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
