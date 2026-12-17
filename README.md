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
5. Upload the daily booking invoice report from **Import Invoices**. Any signed-in employee or staff administrator can upload; batches are retained by date and do not create LRs.
6. Record received goods from **GR Entry** and review them in **GR Register**.
7. Open **LR Entry**, type an LR number from an uploaded invoice, review the auto-filled data, select its GR, and save. The latest upload is used when an LR number appears in more than one batch. Track or update saved LRs in **LR Status**.
8. Enter bills, then print them from **My Bills** or **Bills**.
9. In **Cash Book**, enter daily cash receipts and expenses with a narration, then count the cash in hand by denomination. The opening balance carries from the prior day's cash count; use **View reports** or **Download daily PDF** for date-wise reports.
10. Enter TDS transactions.
11. Use **Accounts & KPIs** for daily, monthly, and yearly invoice, receipt, cash-payment, ledger expense, and ledger profit summaries. Add expense and adjustment journals as balanced debit/credit entries.
12. Use **Salary & Payroll** to add employees (with or without CRM accounts), create a monthly draft, enter payable days for daily-wage workers, and post approved gross pay to the salary expense/payable ledger accounts. Record cash or bank payments against each employee; cash payouts also appear in Cash Book.

## Employee portal and access
Employees use the same sign-in page at `/accounts/login/`; non-staff accounts are sent to the employee operations portal at `/employee/`. The top bar shows the server-local date/time and time since sign-in; this is session duration, not active/idle work tracking, and stops when the user logs out or the session expires. Staff administrators create employee accounts through **User Management** and review per-user activity in **User Reports**. Both employees and staff can enter Goods Receipts and Lorry Receipts, update LR statuses, and upload invoice reports. Employees can record company-cash expenses in **Daily Expenses**; those payments are attributed to the employee and appear in the staff **Cash Book** and daily reports. **LR Entry** accepts an uploaded LR number and fills available details from its latest matching upload; the user selects a GR and reviews the compact entry form before saving. **Edit LR** from LR Status opens the detailed LR record form; printable invoices are created separately from **Enter Bill**. New bills use today's server-local date. Employees can view and print their own bills, while staff can view all bills and edit invoice or schedule dates. Cashbook balances/reports, receipt entry, TDS, Accounts & KPIs, rate configuration, branch management, and Django administration remain limited to staff accounts.

Bill line amounts are calculated as quantity × rate and rounded to two decimal places. Enter the tax amount explicitly; the ERP does not infer a GST rate or tax split.

## Salary and payroll
Staff administrators can maintain a separate employee salary roster and optionally link each profile to one active non-admin CRM account. Workers without system logins can be added directly. Monthly profiles use their fixed monthly salary; daily-wage profiles use a manually entered number of payable days for each month. This is not attendance tracking and does not calculate deductions or statutory contributions.

Each monthly payroll is first created as a draft with a salary expense account and salary payable liability account. Review the employee lines and manually entered payable days before posting; posting creates a balanced ledger journal and locks the run. Record full or partial payments from the payable balance using an active asset account. Every payout is retained with its payment date, employee, amount, payment number, method, account, reference, and recording user. The staff-only Salary Payment Register can be searched and filtered by employee/reference, date range, and payment method; payroll details also show their payment history. Cash payouts create a cashbook payment; bank transfers do not. Review account mappings and payroll reports with your accountant before production use.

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

The FOV/GC calculation is an initial configurable assumption. Confirm the real SRD Logistics tariff rules before production use. Sales invoices post to the ledger as receivables, sales income, and tax payable. The Accounts & KPIs page shows invoice totals and cash-book receipts/payments separately; ledger profit is posted income minus posted expense accounts. Enter expenses and adjustments through balanced journal entries. Cash-book receipts/payments are not automatically reconciled to customer or bank ledger accounts.

## 7. Important scope and production notes
This is **Version 0.1 – runnable foundation**, not a finished audited accounting ERP. The following require business samples/rules and should be completed before production:
- Exact company-software import mapping/API integration. This project currently imports CSV/XLSX; it cannot connect to an unknown vendor system without its export format/API credentials.
- Customer-specific automatic rate precedence, manual overrides and approval workflow.
- Credit-note/reversal workflow, invoice approval, and jurisdiction-specific tax invoice compliance.
- Customer/vendor subledgers, accounts-receivable settlement, cash-book-to-ledger reconciliation, opening balances, and TDS journals.
- Cashbook-to-bank/ledger reconciliation, cash-count variance approval/audit trail, and the exact existing paper layout.
- Stock movement audit trail, delivery proof and scheduled notifications. The dashboard currently flags 48-hour pending consignments when loaded; background email/SMS notifications need a task queue and credentials.
- Fine-grained role design, tamper-evident audit logs, provider-specific backup scheduling, monitoring and restore drills.
- Automated tests, financial reconciliation and GST/TDS review by your accountant.

Do not use live financial/customer data until the workflows, access controls, backups and accounting calculations have been tested and approved.

## 8. PostgreSQL configuration
Set a PostgreSQL connection URL in `.env`, for example:
```env
DJANGO_ENV=production
DJANGO_DEBUG=False
DJANGO_SECRET_KEY=use-a-long-random-secret
DJANGO_ALLOWED_HOSTS=your-domain.com
DJANGO_CSRF_TRUSTED_ORIGINS=https://your-domain.com
DATABASE_URL=postgresql://srd_user:your_password@localhost:5432/srd_logistics
MEDIA_ROOT=/persistent-storage/media
```
In production, `DJANGO_ENV=production` requires a secret key, explicit allowed hosts, and PostgreSQL; debug mode is rejected. Configure the persistent volume at `MEDIA_ROOT`, HTTPS termination, CSRF trusted origins, and a secrets manager. WhiteNoise serves collected static assets. Run `python manage.py migrate --noinput` once as a release/deploy step; do not run migrations independently in every web worker.

The included `Dockerfile` builds a Gunicorn image and collects static assets. A paid managed container host with managed PostgreSQL (for example, Render) is a low-operations starting point; use persistent media storage or object storage, never an ephemeral/free filesystem for company documents. Provide the required environment variables at runtime, mount durable storage for `MEDIA_ROOT`, and run migrations as a one-off release command. A container filesystem is not durable storage.

Before cutover, make a verified backup and migrate the current SQLite database and media files to the production database/storage; the Docker image intentionally excludes `db.sqlite3` and `media/`. Confirm record counts and representative invoice, LR, and cashbook totals before directing staff to the hosted system. HSTS subdomain/preload settings are left opt-in until every company subdomain is confirmed to use HTTPS.

No automatic business-data cleanup is enabled. Keep invoices, LR/GR records, cashbook entries, import batches, and uploaded documents. Daily encrypted database and media backups, off-site retention, and a successful restore drill are required before go-live; configure them with the selected host/storage provider. Do not use a cleanup job to purge business records or attachments.

## 9. REST API
The versioned API is rooted at `/api/v1/`. Obtain a short-lived access token at `POST /api/v1/auth/token/` with `username` and `password`, then send `Authorization: Bearer <access-token>`. Refresh at `POST /api/v1/auth/token/refresh/`; `GET /api/v1/me/` returns the authenticated user and staff flag. Responses are paginated (50 per page); use `?page=2`, `?search=...`, and supported ordering fields as appropriate. Token requests are throttled.

Operational endpoints include customers, destinations, branches, rates, goods receipts, consignments, employee expenses, cashbook entries/days, sales invoices, billing schedules, accounts, journals, and TDS entries. Authenticated employees can create GRs and LRs, update LR status, and submit expenses; their cashbook API view is limited to their own payments. Staff can manage reference data, use the full cashbook/report endpoints, and read accounting reports. Financial records cannot be deleted through the API. Accounting posting, invoice creation, spreadsheet import, and PDF workflows remain on their existing web screens so API requests cannot bypass their current validation/posting rules.

Useful operations:
- `GET /api/v1/consignments/next-number/` generates an LR reference.
- `POST /api/v1/consignments/` creates an LR; imported LR payment status is applied using the same logic as the web entry form.
- `POST /api/v1/consignments/{id}/status/` accepts a valid `status`.
- `POST /api/v1/expenses/` records an employee payment; the server forces it to a payment and assigns the authenticated employee.
- Staff can read `GET /api/v1/cashbook/days/daily-summary/?date=YYYY-MM-DD` and save denomination counts with `POST /api/v1/cashbook/days/count/`.
- `GET /healthz/` reports application/database readiness without exposing internal details.

## 10. Next development step
Review the chart of accounts, system sales/tax accounts, expense-account setup, opening balances, and cash-book reconciliation with your accountant before using the ledger for statutory reporting. Share a masked cash book sample and article/weight tariffs including FOV and GC to refine the remaining workflows.
