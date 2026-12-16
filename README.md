# SRD Logistics ERP – Starter Release

Branding updated with the supplied SRD Logistics Pvt. Ltd. logo and SRD orange accent color. Includes separate admin and employee workspaces, GR entry/register, LR entry/status, editable billing dates, aligned active checkboxes, and consistent date pickers.

A runnable Django foundation for SRD Logistics. Includes authentication, dashboard, customer and destination masters, rate master, consignment register, CSV/XLSX import, 48-hour pending indicators, cash book entries, TDS entries and Django admin.

## 1. Requirements
- Python 3.10+
- Internet connection for installing packages and loading Bootstrap CDN
- SQLite is used by default for local development.
- PostgreSQL can be enabled using `DATABASE_URL`.

## 2. Run on Windows
Open PowerShell or Command Prompt in the extracted project folder:

```powershell
py -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
copy .env.example .env
py manage.py makemigrations erp
py manage.py migrate
py manage.py createsuperuser
py manage.py runserver
```

Open:
- ERP: http://127.0.0.1:8000/
- Admin: http://127.0.0.1:8000/admin/

Sign in using the superuser credentials you created.

## 3. Run on macOS/Linux
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
python manage.py makemigrations erp
python manage.py migrate
python manage.py createsuperuser
python manage.py runserver
```

## 4. First-time setup order
1. Sign in as a staff administrator and create employee accounts from **User Management**. The account form accepts a username and password and creates non-staff employee access.
2. Create Customers. Use unique customer codes.
3. Create Destinations and their billing codes, then add active branches in **Branch Master**.
4. Create Rate Master rows for each customer + destination + billing type.
5. Upload the daily booking invoice report from **Import Invoices**. Uploads are stored as dated batches and do not create LRs.
6. Record received goods from **GR Entry** and review them in **GR Register**.
7. Open **LR Entry**, type an LR number from an uploaded invoice, review the auto-filled data, select its GR, and save. The latest upload is used when an LR number appears in more than one batch. Track or update saved LRs in **LR Status**.
8. Enter bills, then print them from **My Bills** or **Bills**.
9. Enter cash book and TDS transactions.

## Employee portal and access
Employees use the same sign-in page at `/accounts/login/`; non-staff accounts are sent to the employee operations portal at `/employee/`. Staff administrators create employee accounts through **User Management** and review per-user bill, LR, GR, cash-book, and invoice-upload totals in **User Reports**. Both employees and staff can create and review Goods Receipts with crossing number, G.R date, arrived date, godown number, vehicle number, token number, and transport; enter Lorry Receipts; and update LR statuses. Staff upload daily invoice reports before LR entry. **LR Entry** accepts an uploaded LR number and fills available invoice details from the latest matching upload; the user selects its GR and reviews the details before saving. LR Entry records LR number, book date, GR-linked consignor/consignee, articles, actual and charged weight, goods value, packing, freight, invoice total, origin, and paid / To Pay status. Selecting a GR fills its date, arrival, godown, vehicle, and transporter details and shows aggregate LR, article, weight, and freight totals for that GR. Consignor and consignee lookups support the search icon and F1 shortcut. Destination, branches, driver, delivery, remarks, and document attachment remain available under Additional Information. **Edit LR** from LR Status opens the detailed LR record form with bill dates, freight charges, discount totals, payment status, and attachments; printable invoices are still created separately from **Enter Bill**, where bill lines can be linked to LRs. LR attachments are downloaded through an authenticated route. The LR workflow reuses the consignment register and stores LR numbers in its existing AWB number field. Status labels are Booked, In Transit, Arrived, Out for delivery, Delivered, On Hold, and Returned. Employees can also view customers and destinations, and enter and print bills. New bills always use today's server-local date; employees cannot submit a different invoice date. Employees can view and print their own bills, while staff can view all bills and edit invoice or schedule dates. Rate configuration, imports, cash book, TDS, reports, branch management, and Django administration remain limited to staff accounts. Staff accounts continue to use the admin workspace.

Bill line amounts are calculated as quantity × rate and rounded to two decimal places. Enter the tax amount explicitly; the ERP does not infer a GST rate or tax split.

## 5. Import file format
The import screen accepts `.csv` and `.xlsx`, detects a report header below title rows, and stores each upload in a dated batch. Repeated LR numbers remain in history; LR Entry uses the latest uploaded batch/row. Supported fields are case-insensitive:

| Column | Required | Example |
|---|---|---|
| Report column | Stored as |
|---|---|
| LR No / `awb_number` | LR lookup key |
| Main Invoice / `company_invoice_no` | Main invoice |
| Consignor, Consignee, Destination | Names and linked master records when available |
| Article No / `articles`; Act Wgt; Chg Wgt | Articles and weights |
| Booking Date; Booked From; Description | Booking date, origin, and packing |
| To Pay; Paid | Payment amounts; LR entry maps these to To Pay / Paid status |
| Value of Goods; F O V; Less Amt; DD Amt | Invoice value and charge details |
| E-Way Bill Status/No, SubStation, GST numbers, Area, Note | Retained on the dated imported invoice record |

Destination names that are not in Destination Master are still retained in the upload history; select a destination in LR Entry before saving that LR. Uploading only stages invoice data and never creates LRs by itself.

## 6. Billing calculation currently included
- Article: article count × article rate + configured GC + other fixed charge.
- Weight: charged weight × weight rate + FOV percentage of invoice value + configured GC + other fixed charge.

The FOV/GC calculation is an initial configurable assumption. Confirm the real SRD Logistics tariff rules before production use. LR freight and discount calculations are implemented; configurable tax rules, rate approvals, and the accounting invoice-posting workflow still need business rules.

## 7. Important scope and production notes
This is **Version 0.1 – runnable foundation**, not a finished audited accounting ERP. The following require business samples/rules and should be completed before production:
- Exact company-software import mapping/API integration. This project currently imports CSV/XLSX; it cannot connect to an unknown vendor system without its export format/API credentials.
- Customer-specific automatic rate precedence, manual overrides and approval workflow.
- Billing schedule and tax invoice PDF generation and invoice posting.
- Full double-entry accounting, chart-of-accounts mapping, customer/vendor ledgers and TDS accounting journals.
- Cash book opening balance, running balance and exact existing layout.
- Stock movement audit trail, delivery proof and scheduled notifications. The dashboard currently flags 48-hour pending consignments when loaded; background email/SMS notifications need a task queue and credentials.
- Fine-grained roles, audit logs, backups, deployment hardening, HTTPS, monitoring and restore testing.
- Automated tests, financial reconciliation and GST/TDS review by your accountant.

Do not use live financial/customer data until the workflows, access controls, backups and accounting calculations have been tested and approved.

## 8. PostgreSQL configuration
Set a PostgreSQL connection URL in `.env`, for example:
```env
DATABASE_URL=postgresql://srd_user:your_password@localhost:5432/srd_logistics
DJANGO_DEBUG=False
DJANGO_SECRET_KEY=use-a-long-random-secret
DJANGO_ALLOWED_HOSTS=your-domain.com
```
For production, configure HTTPS, secure cookies, static file serving, database backups and a proper secrets manager. Do not commit `.env` to source control.

## 9. Next development step
Share a masked sample company invoice export, the existing cash book format, and examples of article/weight tariffs including FOV and GC. Those are needed to implement exact import mapping, invoice generation and accounting automation safely.
