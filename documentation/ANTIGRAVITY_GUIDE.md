# WiFiFlow --- Antigravity Engineering Guide

**Document:** `ANTIGRAVITY_GUIDE.md`\
**Version:** 1.0\
**Status:** Initial engineering baseline\
**Product:** Multi-tenant Wi-Fi Billing and ISP Management SaaS\
**Initial market:** Kenya\
**Expansion:** East Africa, wider Africa, and the Middle East

------------------------------------------------------------------------

## 1. Purpose of this document

This document is the primary engineering instruction for building
WiFiFlow with Antigravity.

Antigravity must treat this document as the product and architecture
baseline. Implement the application incrementally, preserve the
architectural boundaries, and do not generate the entire system in one
operation.

**Core instruction:** Before changing code, inspect the existing
repository, identify the current milestone, read this guide, and report
the implementation plan. Do not overwrite working code or introduce
unapproved architectural changes.

Build one milestone at a time. For each milestone:

1.  Inspect the repository and relevant existing code.
2.  State the files and components that will be created or changed.
3.  Implement only the agreed scope.
4.  Add or update automated tests.
5.  Run migrations, linting, type checking, and tests as applicable.
6.  Report commands run, results, known limitations, and the next
    milestone.
7.  Do not claim a feature works unless it has been tested.

If a requirement is ambiguous, document the ambiguity and ask for
clarification rather than inventing business rules.

------------------------------------------------------------------------

## 2. Product vision

WiFiFlow is a commercial, multi-tenant SaaS platform for Wi-Fi hotspot
operators and internet service providers (ISPs).

The initial market entry is prepaid hotspot billing. The product will
progressively expand into full ISP operations, including PPPoE and
residential subscriptions.

### Target customers

-   Small Wi-Fi hotspot operators.
-   Apartment and estate internet providers.
-   Hostels and student accommodation providers.
-   Cybercafés and shared-workspace operators.
-   Hotels and guest Wi-Fi operators.
-   Growing and established ISPs.
-   Fiber and fixed-wireless ISPs.

### Core product capabilities

-   Multi-tenant ISP management.
-   Customer and subscriber management.
-   Internet package and bandwidth-profile management.
-   MikroTik router and network-site management.
-   Captive portal and voucher sales.
-   M-Pesa payment collection and reconciliation.
-   Subscription lifecycle and network entitlement management.
-   FreeRADIUS authentication, authorization, and accounting (AAA).
-   Network session and usage reporting.
-   PPPoE subscriber management.
-   Agent and reseller management.
-   Invoicing, receipts, notifications, and business analytics.
-   White-label branding and customer self-service.

### Product principles

1.  Business billing and network access are separate domains.
2.  A successful payment must not be lost if network provisioning fails.
3.  The backend, not the browser, is the authority for tenant identity
    and permissions.
4.  Network authentication must remain low-latency and resilient.
5.  Provider callbacks and network events must be safe to retry.
6.  The system must retain auditable financial and provisioning
    histories.
7.  The initial architecture should be a modular monolith, not premature
    microservices.
8.  Interfaces must be designed for mobile-first customer use and
    efficient ISP operations.

------------------------------------------------------------------------

## 3. Approved technology stack

Use these technologies unless a change is explicitly approved.

  Layer                          Technology
  ------------------------------ -----------------------------------------------------
  Web applications               Next.js with TypeScript
  UI                             Tailwind CSS and shadcn/ui
  Frontend monorepo              Turborepo
  Backend API                    Python with FastAPI
  Database                       PostgreSQL
  ORM                            SQLAlchemy 2.x
  Migrations                     Alembic
  Cache and coordination         Redis
  Background jobs                Celery
  Network AAA                    FreeRADIUS
  Initial router integration     MikroTik RouterOS API
  Payments                       Safaricom Daraja / M-Pesa
  Notifications                  Provider adapter; Africa's Talking is a candidate
  Reverse proxy                  Nginx
  Local and initial deployment   Docker Compose
  Testing                        pytest; frontend test tooling selected during setup
  API contract                   OpenAPI

Use supported, stable versions and pin dependencies. Record chosen
versions in the repository. Do not silently upgrade major dependencies.

### Architectural deployment model

Start with a modular FastAPI application and independently running
worker processes. Do not split every business module into a separate
service.

FreeRADIUS is a separate network AAA service. PostgreSQL, Redis,
FastAPI, Celery workers, Next.js, and FreeRADIUS are separate runtime
components.

------------------------------------------------------------------------

## 4. System architecture and domain boundaries

### 4.1 Business engine

Owns commercial and operational records:

-   Tenants and SaaS plans.
-   Users, memberships, roles, and permissions.
-   Customers and customer accounts.
-   Internet packages and bandwidth profiles.
-   Subscriptions and entitlements.
-   Payment intents, payments, allocations, refunds, and reconciliation.
-   Invoices and receipts.
-   Agents and commissions.
-   Notifications and audit events.

### 4.2 Network engine

Owns network-facing configuration and operational data:

-   Network sites.
-   Routers and NAS registrations.
-   Access points.
-   Network policies.
-   RADIUS authorization data.
-   RADIUS accounting ingestion.
-   Network sessions and usage.
-   Router health and incidents.
-   Hotspot and PPPoE provisioning.
-   CoA and Disconnect operations where supported.

### 4.3 Automation engine

Runs asynchronous and scheduled work:

-   Payment callback processing.
-   Payment reconciliation.
-   Subscription activation and expiry.
-   Network provisioning and retries.
-   Session disconnection.
-   Usage aggregation.
-   Notifications.
-   Router health checks.
-   Invoice generation and recurring billing.

### 4.4 Critical separation rules

-   FastAPI owns business rules and commercial state.
-   FreeRADIUS performs AAA; it must not implement M-Pesa or billing
    workflows.
-   MikroTik enforces network access; it is not the source of truth for
    payment state.
-   Celery handles work that should not block HTTP requests.
-   Next.js is the user interface and may provide a narrow
    backend-for-frontend layer, but it must not duplicate core business
    rules.
-   Do not make a synchronous FastAPI request part of every RADIUS
    authentication transaction.
-   RADIUS authorization data must be available through a secured,
    low-latency SQL integration and/or carefully designed cache.
-   All asynchronous operations must be observable and safely retryable.

------------------------------------------------------------------------

## 5. Repository structure

Use a monorepo with separate frontend and backend workspaces.

``` text
wiflow/
├── frontend/
│   ├── apps/
│   │   ├── platform-admin/
│   │   ├── isp-dashboard/
│   │   ├── customer-portal/
│   │   ├── captive-portal/
│   │   └── agent-portal/
│   └── packages/
│       ├── ui/
│       ├── api-client/
│       ├── types/
│       ├── validation/
│       ├── hooks/
│       └── utilities/
├── backend/
│   ├── app/
│   │   ├── core/
│   │   ├── modules/
│   │   ├── integrations/
│   │   ├── api/
│   │   └── main.py
│   ├── workers/
│   ├── migrations/
│   ├── tests/
│   └── requirements/
├── infrastructure/
│   ├── docker/
│   ├── nginx/
│   ├── freeradius/
│   └── monitoring/
├── documentation/
├── scripts/
├── docker-compose.yml
├── .env.example
└── README.md
```

Suggested backend modules:

``` text
backend/app/modules/
├── identity/
├── tenants/
├── customers/
├── network/
├── packages/
├── subscriptions/
├── payments/
├── billing/
├── vouchers/
├── radius/
├── sessions/
├── pppoe/
├── agents/
├── notifications/
├── monitoring/
├── reports/
└── audit/
```

Each module should have clear boundaries. Use `models`, `schemas`,
`services`, `repositories`, `api` and `tests` where appropriate. Avoid
creating empty layers that add no value. Keep business rules in
services/domain logic, not route handlers.

Suggested integrations:

``` text
backend/app/integrations/
├── payments/
│   ├── base.py
│   └── mpesa/
├── routers/
│   ├── base.py
│   └── mikrotik/
└── notifications/
```

------------------------------------------------------------------------

## 6. Multi-tenant architecture and security

### 6.1 Tenant model

Each ISP or Wi-Fi operator is a tenant. A tenant may have multiple
branches or network sites, routers, employees, customers, and payment
configurations.

A user identity is separate from tenant membership. A user may belong to
more than one tenant.

### 6.2 Tenant-owned records

Every tenant-owned record must include a non-null `tenant_id` foreign
key, unless the record is explicitly global/platform-owned.

Use composite constraints where needed to prevent cross-tenant
relationships. For example, a subscription must not reference a customer
or package belonging to another tenant.

### 6.3 Enforcement

Implement tenant isolation at multiple layers:

1.  Derive tenant context from the authenticated user's verified
    membership.
2.  Never trust a tenant ID supplied by the browser as proof of access.
3.  Enforce tenant authorization in backend services.
4.  Use PostgreSQL Row-Level Security (RLS) for tenant-owned tables.
5.  Scope background jobs and event payloads to a tenant.
6.  Scope reports, exports, search, and file access.
7.  Add automated tests that attempt cross-tenant reads and writes.

### 6.4 Connection pooling and RLS

Set tenant context transaction-locally, not as persistent session state.
Ensure context is reset safely when pooled database connections are
reused. Use explicit transactions for tenant-scoped operations.

Create separate, least-privilege database roles for application access,
migrations, and FreeRADIUS. Do not run the normal application as a
PostgreSQL superuser or RLS-bypass role.

Platform-wide administrative access must be explicit,
permission-controlled, logged, and narrowly implemented. Do not create a
general-purpose RLS bypass for ordinary application requests.

### 6.5 Identity and authorization

Implement:

-   Secure password hashing with Argon2id.
-   Short-lived access tokens.
-   Rotating, revocable refresh tokens.
-   Secure cookie handling for browser sessions.
-   Role-based access control with granular permissions.
-   Tenant membership checks.
-   Login throttling and account protections.
-   Audit events for sensitive administrative actions.

Initial roles may include Platform Super Admin, ISP Owner, ISP
Administrator, Network Administrator, Accountant, Customer Support,
Agent, and Customer. Roles must map to permissions; do not rely on
role-name checks scattered throughout the code.

------------------------------------------------------------------------

## 7. Database design standards

Use PostgreSQL, SQLAlchemy 2.x, and Alembic.

  Concern             Standard
  ------------------- ----------------------------------------
  Primary keys        UUID
  Foreign keys        UUID
  Money               `NUMERIC(18,2)`
  Timestamps          `TIMESTAMPTZ`
  Dates               `DATE`
  IP addresses        `INET` where suitable
  Currency            ISO 4217 code
  Phone numbers       Normalized E.164 format
  Tenant-owned data   `tenant_id`
  Audit timestamps    `created_at`, `updated_at`
  Statuses            Controlled enums or constrained values

Use UTC for stored timestamps. Apply tenant timezone for display and
business-calendar calculations. Kenya's default timezone is
`Africa/Nairobi`, but timezone must be configurable per tenant.

Never use floating-point types for financial values.

### 7.1 Logical database domains

Use logical schemas where this improves access control and organization:

-   `public`: identity, tenancy, customers, packages, subscriptions,
    payments, invoices.
-   `network`: sites, routers, access points, network policies, network
    operational records.
-   `radius`: FreeRADIUS SQL tables and related network
    authentication/accounting data.
-   `audit`: audit and immutable event records.

These are PostgreSQL schemas in one database initially, not separate
database servers. Revisit physical separation only when scale, security,
or operations justify it.

### 7.2 Initial entity inventory

**Tenancy** - `tenants` - `tenant_settings` - `tenant_domains` -
`saas_plans` - `tenant_subscriptions`

**Identity** - `users` - `tenant_memberships` - `roles` -
`permissions` - `role_permissions` - `user_roles` - `refresh_tokens`

**Customers** - `customers` - `customer_addresses` -
`customer_contacts` - `customer_notes`

**Network** - `network_sites` - `routers` - `router_credentials` -
`router_interfaces` - `access_points` - `network_policies` -
`router_health_metrics` - `nas`

**Products and subscriptions** - `internet_packages` -
`bandwidth_profiles` - `subscriptions` - `subscription_history` -
`subscription_entitlements` - `subscription_events` - `network_accounts`

**Payments and billing** - `payment_gateway_accounts` -
`payment_intents` - `payments` - `payment_callbacks` -
`payment_allocations` - `payment_refunds` - `payment_reconciliations` -
`invoices` - `invoice_lines` - `receipts`

**Hotspot and network usage** - `vouchers` - `voucher_batches` -
`network_sessions` - RADIUS `radcheck`, `radreply`, `radgroupcheck`,
`radgroupreply`, `radusergroup`, `radacct`, `radpostauth` - Network
usage aggregates

**Sales and communications** - `agents` - `agent_commissions` -
`agent_transactions` - `notification_templates` - `notification_logs`

**Audit and reliability** - `audit_logs` - `outbox_events` -
`provisioning_events` - `integration_events` - `idempotency_records`

Do not create all tables blindly in Sprint 1. Implement only entities
required by the current milestone, with reviewed migrations and
constraints.

------------------------------------------------------------------------

## 8. Core business entities and rules

### 8.1 Tenant

A tenant represents an ISP or Wi-Fi operator. Store its business
identity, slug, country, currency, timezone, status, and SaaS plan
relationship.

Tenant settings must not contain plaintext gateway passwords, API
secrets, router credentials, or private keys. Store secret references or
encrypted secret values using a documented key-management strategy.

### 8.2 Customer

A customer belongs to one tenant. A customer may have multiple network
accounts and subscriptions. Support prepaid guest purchases that can
later be associated with a registered customer, while retaining a
traceable purchase record.

National identification should be optional unless a documented legal or
operational requirement makes it necessary. Collect the minimum personal
data required.

### 8.3 Internet package

A package is the commercial offer. It should support:

-   Time-based validity.
-   Data allowances.
-   Monthly or other recurring periods.
-   Unlimited access subject to explicit policy.
-   Price and currency.
-   Download and upload speed references.
-   Concurrent-session limit.
-   Status and availability.
-   Renewal policy.

Separate the commercial package from the reusable network bandwidth
profile.

At purchase/activation, snapshot the commercial and technical terms
granted to the customer. Later edits to a package must not silently
alter an existing paid subscription.

### 8.4 Subscription

A subscription connects a customer/network account to a purchased
package and an entitlement.

Support states such as:

-   `PENDING`
-   `ACTIVE`
-   `SUSPENDED`
-   `EXPIRED`
-   `CANCELLED`
-   `CLOSED`

Define allowed state transitions centrally. Do not allow arbitrary
status updates from generic CRUD endpoints.

Store activation and expiry as timezone-aware timestamps. Define whether
a package's validity begins at payment confirmation, first successful
authentication, or an explicitly selected start time. Make this a
documented package/tenant policy; do not assume one rule for every
package.

### 8.5 Payment

A payment intent is created before contacting the provider. A provider
transaction is recorded only after verified provider confirmation.

Separate: - Payment intent. - Provider transaction/payment. - Payment
allocation. - Subscription activation. - Refund and reconciliation.

Use immutable financial event history. Corrections should be represented
by reversal/refund/adjustment records rather than silently editing
settled transactions.

Use provider-specific uniqueness constraints where the provider
guarantees transaction-reference uniqueness. Handle nullable provider
references for pending intents correctly.

### 8.6 Network account and session

A network account is the authentication identity used by
RADIUS/PPPoE/hotspot. Keep it separate from the customer's personal
profile.

Network sessions should retain NAS identity, RADIUS session ID, assigned
IP, MAC address where available, start/stop times, byte counters, and
termination cause. Do not assume a MAC address is a reliable customer
identity.

------------------------------------------------------------------------

## 9. RADIUS-first network architecture

FreeRADIUS is the central AAA system. MikroTik is the initial NAS/router
vendor.

### 9.1 Responsibilities

-   FreeRADIUS: authenticate users, return authorization attributes,
    process accounting.
-   MikroTik: enforce network access and speed/session policy.
-   FastAPI: manage subscriber, package, entitlement, and network
    business state.
-   Celery: provision changes, process usage, expire subscriptions, and
    retry failures.
-   PostgreSQL: store authoritative business and network records.

### 9.2 RADIUS data

Start with the standard FreeRADIUS SQL model:

-   `radcheck`
-   `radreply`
-   `radgroupcheck`
-   `radgroupreply`
-   `radusergroup`
-   `radacct`
-   `radpostauth`
-   `nas`

Review the selected FreeRADIUS version's schema and SQL queries before
adding custom columns or changing standard tables.

Associate each NAS with a tenant. Validate NAS identity and shared
secret. Do not trust a tenant ID supplied in a RADIUS attribute from an
untrusted NAS.

Use globally unique internal RADIUS usernames or an unambiguous
namespace. Maintain a mapping to tenant, customer, and network account.

FreeRADIUS must have a restricted database role. It must not have
unrestricted access to financial, identity, or unrelated tenant data.

### 9.3 Authentication and authorization

Expected flow:

1.  Customer device connects to a MikroTik hotspot or PPPoE service.
2.  MikroTik sends a RADIUS Access-Request.
3.  FreeRADIUS validates the NAS and subscriber.
4.  FreeRADIUS checks current authorization and subscription
    entitlement.
5.  FreeRADIUS returns Access-Accept with permitted attributes or
    Access-Reject.
6.  MikroTik enforces the response.

Authorization must not rely on stale package data. Define a low-latency
entitlement lookup strategy with explicit cache invalidation and bounded
staleness. A suspended or expired account must not remain authorized
indefinitely because of cache state.

Do not call FastAPI synchronously for every authentication request.

### 9.4 Initial attributes

Support and test relevant attributes, including:

-   `User-Name`
-   Appropriate password/authentication attributes for the selected
    method
-   `Framed-IP-Address` where applicable
-   `Session-Timeout`
-   `Idle-Timeout`
-   `Acct-Session-Id`
-   `Acct-Input-Octets` and gigawords
-   `Acct-Output-Octets` and gigawords
-   MikroTik-specific rate-limit attributes where appropriate

Verify attribute direction and byte-counter semantics against the actual
MikroTik and FreeRADIUS configuration. Do not assume upload/download
labels without integration testing.

### 9.5 Accounting

Process:

-   Accounting-Start.
-   Interim-Update.
-   Accounting-Stop.

Accounting packets can be retransmitted, delayed, duplicated, or arrive
out of order. Make ingestion idempotent using NAS identity, accounting
session ID, and appropriate event identity. Reconcile counter resets and
gigawords correctly.

Use `radacct` as the RADIUS accounting record source. Build normalized
application session and usage views for business reporting. For high
volume, plan partitioning and archival based on measured load.

### 9.6 Disconnect and CoA

When an entitlement is suspended or expires:

1.  Update authoritative entitlement state.
2.  Ensure new authentication is rejected.
3.  Queue a Disconnect-Request or CoA if supported and configured.
4.  Record request, response, and retry state.
5.  Confirm termination through accounting where possible.
6.  Expose unresolved provisioning status to operators.

Do not report a session disconnected merely because a request was sent.
Distinguish requested, acknowledged, and confirmed outcomes.

------------------------------------------------------------------------

## 10. MikroTik integration

Build a vendor adapter interface so business services do not depend
directly on RouterOS-specific code.

Initial adapter responsibilities:

-   Router registration and identity verification.
-   Connectivity and health checks.
-   Configuration validation/assistance.
-   Hotspot and PPPoE integration support.
-   RADIUS configuration checks.
-   Session inspection where appropriate.
-   CoA/Disconnect support verification.
-   Router metrics and incident collection.

Use secure RouterOS API access. Prefer private management networks,
VPNs, or secure outbound management patterns. Do not expose router
administrative interfaces indiscriminately to the public internet.

Store router credentials encrypted or in a secrets manager. Never return
credentials through APIs or logs. Use least-privilege router accounts
and rotate credentials.

Do not automatically push configuration to a production router without
an explicit operator action, a reviewed configuration plan, and a safe
rollback strategy.

------------------------------------------------------------------------

## 11. Captive portal

Build a lightweight, mobile-first captive portal.

Required customer journey:

1.  Customer joins a Wi-Fi network.
2.  MikroTik redirects the customer to the tenant-branded portal.
3.  Portal displays available packages and terms.
4.  Customer selects a package and enters a supported phone number or
    voucher.
5.  Portal initiates a payment intent through FastAPI.
6.  Customer completes M-Pesa authorization.
7.  Verified callback is processed.
8.  Subscription entitlement is activated.
9.  Network authorization becomes available.
10. Customer completes hotspot login and receives access.

The exact MikroTik external captive-portal handoff and login mechanism
must be tested on supported RouterOS versions. Do not assume that a
payment callback alone logs a customer into the hotspot.

Portal requirements:

-   Fast loading on low-end phones.
-   Minimal JavaScript and image weight.
-   Tenant branding.
-   Accessible, clear package pricing.
-   Clear payment and failure states.
-   Retry without duplicate charges.
-   Voucher redemption.
-   Privacy notice and terms.
-   Customer support contact.
-   No exposure of internal API credentials.

------------------------------------------------------------------------

## 12. M-Pesa and payment processing

Create a provider abstraction. M-Pesa-specific code must not leak into
subscription or package business logic.

Support the planned Daraja capabilities as approved and available for
the merchant's account, including STK Push and relevant C2B flows.

### Payment processing rules

-   Create a payment intent before initiating the provider request.
-   Use a unique internal reference and idempotency key.
-   Validate callback authenticity according to provider capabilities
    and verify transaction details through the supported provider
    mechanism.
-   Do not treat a successful STK request as a successful payment.
-   Do not trust a browser redirect as proof of payment.
-   Persist callback payloads securely with appropriate access and
    retention controls.
-   Process callbacks idempotently.
-   Reconcile pending transactions.
-   Never activate a subscription twice for one payment allocation.
-   Keep payment success even if network provisioning fails.
-   Retry provisioning independently of payment processing.
-   Provide a manual, audited reconciliation workflow.

Use a transactional outbox: commit the verified payment state and the
event requesting subscription activation in one database transaction. A
worker publishes/processes the event reliably.

Define behavior for underpayment, overpayment, wrong phone number,
duplicate callback, late callback, timeout, reversal, refund, and
provider outage before production.

------------------------------------------------------------------------

## 13. Subscription and entitlement lifecycle

Build a central subscription state machine. All transitions must be
validated by domain services.

An entitlement should represent the actual network permissions granted,
including:

-   Start and expiry time.
-   Bandwidth profile.
-   Data allowance and consumed amount where applicable.
-   Session limit.
-   Network account.
-   Tenant and site restrictions if needed.
-   Entitlement status and version.

Do not rely only on a scheduled expiry job. RADIUS authorization must
also reject expired or suspended entitlements.

For data-based plans, account for cumulative usage and
duplicate/out-of-order accounting. Define how usage is aggregated and
when access is suspended after the data limit is reached.

For recurring plans, define renewal attempts, grace periods,
failed-payment behavior, and customer notifications. Do not silently
charge or renew without a documented customer and tenant policy.

------------------------------------------------------------------------

## 14. API conventions

Use versioned REST APIs under `/api/v1`.

Examples:

  Method     Endpoint                             Purpose
  ---------- ------------------------------------ ------------------------
  POST       `/api/v1/auth/login`                 Authenticate
  POST       `/api/v1/auth/refresh`               Refresh session
  POST       `/api/v1/tenants`                    Register tenant
  GET        `/api/v1/tenants/me`                 Current tenant context
  GET/POST   `/api/v1/customers`                  List/create customers
  GET/POST   `/api/v1/packages`                   List/create packages
  POST       `/api/v1/subscriptions`              Create subscription
  GET        `/api/v1/subscriptions/{id}`         Retrieve subscription
  POST       `/api/v1/payments/stk-push`          Initiate payment
  POST       `/api/v1/payments/callbacks/mpesa`   Provider callback
  GET/POST   `/api/v1/routers`                    List/register routers
  GET        `/api/v1/network/sessions`           List sessions
  GET        `/api/v1/reports/revenue`            Revenue reporting

Conventions:

-   Pydantic request/response validation.
-   Consistent error response format.
-   Pagination for collection endpoints.
-   Filtering and sorting with allowlists.
-   OpenAPI documentation.
-   Rate limiting for public and sensitive endpoints.
-   Idempotency keys for financial and provisioning requests.
-   Correlation/request IDs.
-   No secrets or sensitive personal data in logs.
-   Explicit permission requirements per endpoint.

Separate public captive-portal endpoints, authenticated customer
endpoints, ISP administration endpoints, platform administration
endpoints, and provider webhooks.

------------------------------------------------------------------------

## 15. Frontend applications

Use Turborepo with shared packages.

### Applications

1.  `platform-admin`: internal SaaS operations.
2.  `isp-dashboard`: ISP owner and staff workspace.
3.  `customer-portal`: customer account and subscription self-service.
4.  `captive-portal`: purchase and login experience.
5.  `agent-portal`: agent sales and commissions.

### ISP dashboard navigation

-   Dashboard.
-   Customers.
-   Internet Packages.
-   Bandwidth Profiles.
-   Subscriptions.
-   Network Sites.
-   Routers.
-   Access Points.
-   Hotspot.
-   Vouchers.
-   PPPoE.
-   Payments.
-   Reconciliation.
-   Invoices and Receipts.
-   Agents and Commissions.
-   Network Sessions.
-   Usage Reports.
-   Revenue Reports.
-   Notifications.
-   Users and Permissions.
-   Business Settings.

### UI principles

-   Professional, consistent SaaS interface.
-   Responsive layouts.
-   Accessible components.
-   Clear loading, empty, success, and error states.
-   Tables with search, filtering, sorting, and pagination.
-   Confirmations for destructive or financially significant actions.
-   No frontend-only security.
-   Avoid overcomplicated dashboards and decorative charts without
    useful data.
-   Reuse shared components and design tokens.

The captive portal must prioritize speed, clarity, mobile usability, and
low data consumption.

------------------------------------------------------------------------

## 16. Background jobs and reliability

Use Celery for asynchronous and scheduled workloads.

Initial task categories:

-   Payment callback processing.
-   Payment reconciliation.
-   Subscription activation.
-   Subscription expiry.
-   RADIUS authorization synchronization.
-   CoA/Disconnect requests.
-   Accounting aggregation.
-   Router health checks.
-   Notifications.
-   Invoice generation.
-   Recurring billing.

Every job must have:

-   Tenant context where applicable.
-   Correlation/event ID.
-   Idempotent behavior.
-   Bounded retries with backoff.
-   Failure logging.
-   Dead-letter or failed-job handling.
-   Operational visibility.

Do not place secrets or unnecessary personal data in queue payloads.
Prefer stable record IDs and retrieve authorized data within the worker.

Use an outbox/inbox or equivalent durable event-processing pattern for
critical payment and provisioning workflows. Redis/Celery delivery alone
must not be treated as the financial system of record.

------------------------------------------------------------------------

## 17. Security and privacy requirements

Implement security as part of each milestone.

-   TLS for all external interfaces.
-   Argon2id password hashing.
-   Secure, revocable refresh sessions.
-   CSRF protection where cookie-based authentication is used.
-   Strict CORS allowlists.
-   Rate limiting and abuse protection.
-   Input validation and output encoding.
-   SQLAlchemy parameterized queries.
-   Tenant isolation with RLS and service authorization.
-   Encrypted router and payment credentials.
-   Secrets managed outside source control.
-   Least-privilege database and service accounts.
-   Restricted RADIUS and router management network access.
-   Audit logs for financial and privileged actions.
-   Encrypted backups and tested restore procedures.
-   Dependency and container image scanning.
-   Data minimization, retention, and deletion policies.
-   Privacy notices and consent/communications preferences where
    required.

For Kenya, assess applicable Data Protection Act obligations and
Communications Authority licensing/authorization requirements for each
operator's business model. Do not make legal compliance claims without
review by qualified local advisers and the relevant authorities.

------------------------------------------------------------------------

## 18. Observability and operations

Use structured logs and metrics. Add Prometheus and Grafana when the
operational foundation is ready.

Monitor at least:

-   API latency and error rates.
-   Database connection and query performance.
-   Redis health and queue depth.
-   Celery task success/failure and age.
-   M-Pesa initiation and callback outcomes.
-   Payment reconciliation backlog.
-   RADIUS authentication accept/reject rates.
-   RADIUS accounting ingestion delay.
-   Router availability and last-seen time.
-   Disconnect/CoA outcomes.
-   Subscription provisioning backlog.

Provide health endpoints for application components. Do not expose
internal diagnostic information publicly.

------------------------------------------------------------------------

## 19. Testing strategy

A feature is not complete because it works in a developer's browser.

### Backend

-   Unit tests for domain services.
-   API integration tests.
-   Database migration tests.
-   Tenant isolation tests.
-   Permission tests.
-   Idempotency tests.
-   Payment callback tests.
-   State-transition tests.

### Frontend

-   Component tests for important shared UI.
-   Form validation tests.
-   Authentication and tenant navigation tests.
-   End-to-end tests for critical journeys.

### Network integration

Use a controlled lab with supported MikroTik hardware or a suitable test
environment and a dedicated FreeRADIUS instance.

Test:

-   Valid and invalid authentication.
-   Expired and suspended subscriptions.
-   Bandwidth attributes.
-   Session limits.
-   Accounting Start, Interim, and Stop.
-   Duplicate and out-of-order accounting.
-   Disconnect and CoA behavior.
-   NAS secret validation.
-   Router disconnection and recovery.

### Payment integration

Use provider sandbox/test credentials where available. Test:

-   Successful payment.
-   Failed payment.
-   Pending and delayed callback.
-   Duplicate callback.
-   Invalid callback.
-   Amount mismatch.
-   Unknown transaction.
-   Reconciliation.
-   Payment success with provisioning failure.
-   Retry without duplicate activation.

### Required failure scenarios

-   Router offline.
-   FreeRADIUS unavailable.
-   Redis unavailable.
-   Database unavailable.
-   Worker crash.
-   Duplicate event.
-   Delayed callback.
-   Stale entitlement cache.
-   Customer pays while network provisioning is unavailable.
-   Tenant user attempts to access another tenant's data.

------------------------------------------------------------------------

## 20. Delivery roadmap

Do not implement all phases in one large generation request.

### Milestone 1 --- Repository and infrastructure foundation

Deliver:

-   Monorepo initialized.
-   Next.js application initialized.
-   FastAPI application initialized.
-   PostgreSQL and Redis configured.
-   Docker Compose starts the stack.
-   Environment configuration and `.env.example`.
-   Health checks.
-   Basic CI checks.
-   README with local setup instructions.

Acceptance criteria:

-   A developer can clone the repository, configure environment
    variables, and start the development stack using documented
    commands.
-   Frontend can call backend health endpoint.
-   No secrets are committed.

### Milestone 2 --- Database and multi-tenancy

Deliver:

-   SQLAlchemy base and session management.
-   Alembic migrations.
-   Tenant, user, membership, role, permission, and audit models.
-   RLS policies.
-   Transaction-scoped tenant context.
-   Tenant isolation tests.

Acceptance criteria:

-   Tenant-owned data is inaccessible across tenants.
-   Pooled connections do not retain previous tenant context.
-   Migrations can be applied to a clean database.

### Milestone 3 --- Authentication and authorization

Deliver:

-   Registration/invitation flow.
-   Login and logout.
-   Password hashing.
-   Access and refresh token/session handling.
-   Membership selection and authorization.
-   Role/permission enforcement.
-   Basic frontend auth screens.

Acceptance criteria:

-   Users can belong to permitted tenants.
-   API endpoints enforce permissions.
-   Refresh sessions can be revoked.
-   Authentication tests pass.

### Milestone 4 --- Platform and ISP onboarding

Deliver:

-   Platform admin tenant management.
-   ISP registration and profile.
-   Tenant settings.
-   SaaS plan records and tenant subscription status.
-   ISP dashboard shell and navigation.
-   Audit events.

Acceptance criteria:

-   Platform administrator can create/manage a tenant.
-   ISP users can access only their tenant.
-   Tenant status and SaaS access rules are enforced.

### Milestone 5 --- Customers and internet packages

Deliver:

-   Customer management.
-   Customer network accounts.
-   Network sites.
-   Bandwidth profiles.
-   Internet package management.
-   Package validation and snapshot rules.

Acceptance criteria:

-   ISP can create customers, sites, profiles, and packages.
-   Tenant constraints prevent cross-tenant references.
-   Package changes do not mutate existing subscription snapshots.

### Milestone 6 --- Network and router management

Deliver:

-   Router registration.
-   NAS identity and tenant mapping.
-   Secure credential storage.
-   MikroTik adapter foundation.
-   Connectivity and configuration checks.
-   Network site association.

Acceptance criteria:

-   Router is associated with exactly the correct tenant.
-   Router credentials are never exposed in API responses or logs.
-   Router status is not shown as online without a successful health
    signal.

### Milestone 7 --- FreeRADIUS integration

Deliver:

-   FreeRADIUS deployment configuration.
-   Restricted SQL access.
-   NAS registration.
-   Subscriber authentication.
-   Authorization policy lookup.
-   Accounting ingestion.
-   Session mapping.
-   RADIUS integration tests.

Acceptance criteria:

-   Valid active subscriber can authenticate.
-   Expired/suspended subscriber is rejected.
-   Accounting records are safely processed.
-   Cross-tenant NAS/accounting isolation is tested.

### Milestone 8 --- Captive portal and vouchers

Deliver:

-   Tenant-branded captive portal.
-   Package display.
-   Voucher batch creation.
-   Voucher redemption.
-   Hotspot login handoff.
-   Customer-friendly error and retry states.

Acceptance criteria:

-   Portal works on mobile devices.
-   Voucher can be redeemed according to its rules.
-   Router login handoff is tested on the supported MikroTik setup.

### Milestone 9 --- M-Pesa

Deliver:

-   Daraja provider adapter.
-   Payment intent.
-   STK Push initiation.
-   Callback handling.
-   Callback validation.
-   Payment ledger and allocation.
-   Reconciliation.
-   Outbox event for activation.

Acceptance criteria:

-   Successful verified payment is recorded once.
-   Duplicate callback does not duplicate payment or activation.
-   Failed or pending payment does not grant access.
-   Provisioning failure does not lose the successful payment.

### Milestone 10 --- Subscription automation

Deliver:

-   Subscription state machine.
-   Entitlement generation.
-   Activation and expiry jobs.
-   RADIUS authorization synchronization.
-   Disconnect/CoA workflow.
-   Retry and failure visibility.

Acceptance criteria:

-   Only valid entitlements authorize network access.
-   Expired/suspended users cannot authenticate.
-   Failed provisioning is retried and visible.
-   Disconnect status is represented accurately.

### Milestone 11 --- Reporting and operational features

Deliver:

-   Payment and revenue reports.
-   Session and usage reports.
-   Router health views.
-   Notifications.
-   Customer self-service.
-   Audit search.

### Milestone 12 --- PPPoE and expanded ISP management

Deliver:

-   PPPoE subscriber lifecycle.
-   Monthly subscriptions.
-   Recurring billing rules.
-   Usage and session management.
-   Suspension/reactivation.
-   Agent and commission management.
-   Advanced analytics.

------------------------------------------------------------------------

## 21. Definition of Done

Every feature must meet the following requirements before it is marked
complete:

1.  Database changes are represented by reviewed Alembic migrations.
2.  Backend business logic is implemented in the appropriate domain
    service.
3.  API request and response schemas are validated.
4.  Permissions and tenant isolation are enforced.
5.  Frontend states and error handling are implemented where applicable.
6.  Automated tests cover normal and important failure paths.
7.  Linting, type checking, and relevant tests pass.
8.  Audit logging is present for sensitive actions.
9.  Documentation is updated.
10. Known limitations are stated honestly.

For payment and network functionality, integration tests are mandatory
before production readiness.

------------------------------------------------------------------------

## 22. Antigravity working protocol

Follow this protocol for every task.

### Before implementation

1.  Read this file and the repository README.
2.  Inspect existing code and current git status.
3.  Identify the current milestone.
4.  Check whether the requested work is already implemented.
5.  Provide a short implementation plan.
6.  List expected files and migrations.
7.  Identify security, tenant, payment, and network implications.

### During implementation

-   Make small, coherent changes.
-   Preserve existing working behavior.
-   Do not rewrite unrelated modules.
-   Do not invent fields or business rules without documenting
    assumptions.
-   Do not use mock data as if it were production integration.
-   Keep secrets out of source code.
-   Add tests with the implementation.
-   Use migrations rather than manual database changes.
-   Do not weaken RLS or permissions to make a test pass.
-   Do not add a new framework or dependency without explaining why.

### After implementation

Report:

1.  What was implemented.
2.  Files created or modified.
3.  Database migrations added.
4.  Tests and commands executed.
5.  Test results.
6.  Any known limitations or assumptions.
7.  Security considerations.
8.  Recommended next task.

Do not proceed to the next milestone automatically unless explicitly
instructed.

### Git discipline

-   Use feature branches.
-   Keep commits focused.
-   Do not force-push or rewrite shared history.
-   Do not commit `.env` files, secrets, generated credentials, or
    production data.
-   Include migration files and relevant tests in commits.
-   Keep the main branch deployable.

------------------------------------------------------------------------

## 23. First instruction to Antigravity

Start with **Milestone 1 only: Repository and Infrastructure
Foundation**.

Do not implement customer management, payments, FreeRADIUS, MikroTik
provisioning, or the full database schema in this first task.

First inspect the workspace and report:

-   Existing files and applications.
-   Existing runtime/tool versions.
-   Whether a repository already exists.
-   Any conflicts with this architecture.
-   The proposed initial file tree.
-   The exact implementation steps.

After that review, implement Milestone 1.

The first milestone is complete only when:

-   Next.js starts successfully.
-   FastAPI starts successfully.
-   PostgreSQL starts successfully.
-   Redis starts successfully.
-   Docker Compose starts the required services.
-   Next.js can reach the FastAPI health endpoint.
-   Environment variables are documented in `.env.example`.
-   Basic tests and health checks pass.
-   A developer setup guide is available.

Stop after Milestone 1 and provide an implementation report. Wait for
approval before starting Milestone 2.

------------------------------------------------------------------------

## 24. External technical references

Use official documentation as the primary reference and verify
version-specific behavior before implementation.

-   Next.js: https://nextjs.org/docs
-   FastAPI: https://fastapi.tiangolo.com/
-   PostgreSQL: https://www.postgresql.org/docs/
-   SQLAlchemy: https://docs.sqlalchemy.org/
-   Alembic: https://alembic.sqlalchemy.org/
-   Redis: https://redis.io/docs/
-   Celery: https://docs.celeryq.dev/
-   FreeRADIUS: https://www.freeradius.org/documentation/
-   MikroTik RouterOS: https://help.mikrotik.com/docs/
-   Safaricom Daraja: https://developer.safaricom.co.ke/
-   Docker Compose: https://docs.docker.com/compose/
-   Tailwind CSS: https://tailwindcss.com/docs
-   shadcn/ui: https://ui.shadcn.com/docs

------------------------------------------------------------------------

## 25. Final product directive

Build WiFiFlow as a reliable ISP operations platform, not merely a
payment page connected to a MikroTik router.

The initial commercial release must make it easy for a small operator to
sell internet packages and collect M-Pesa payments. The same
architecture must provide a credible path to PPPoE, residential ISP
billing, multiple sites, agents, network intelligence, and larger ISP
operations.

Prioritize correctness, tenant isolation, payment integrity, network
reliability, and maintainability over rapid generation of superficial
features.

**The immediate task is Milestone 1. Inspect first, implement only the
approved scope, test it, document it, and stop for review.**
