"use client";

import type { Customer, CustomerContact, NetworkAccount } from "@wiflow/types";
import { Plus, RefreshCw, UserPlus, Wifi } from "lucide-react";
import { useCallback, useEffect, useMemo, useState } from "react";

import {
  DataTable,
  ErrorBanner,
  Modal,
  PageHeader,
  PermissionGate,
  SearchFilterBar,
  StatusBadge,
  toneForStatus,
  type DataTableColumn,
} from "@/components/ui";
import { useAuth } from "@/context/auth-context";
import {
  addCustomerContact,
  createCustomer,
  createCustomerNetworkAccount,
  listCustomerContacts,
  listCustomerNetworkAccounts,
  listCustomers,
} from "@/lib/api/customers";

import { RadiusAccountSyncModal } from "./RadiusAccountSyncModal";

const PAGE_SIZE = 10;
const E164_RE = /^\+[1-9]\d{6,14}$/;
const USERNAME_RE = /^[a-zA-Z0-9._@-]+$/;

export default function CustomersPage() {
  const { hasPermission } = useAuth();
  const canRead = hasPermission("customers.read");
  const canManage = hasPermission("customers.manage");

  const [customers, setCustomers] = useState<Customer[]>([]);
  const [loading, setLoading] = useState(canRead);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const [search, setSearch] = useState("");
  const [typeFilter, setTypeFilter] = useState("ALL");
  const [statusFilter, setStatusFilter] = useState("ALL");
  const [page, setPage] = useState(1);

  // Create customer modal state
  const [createOpen, setCreateOpen] = useState(false);
  const [fullName, setFullName] = useState("");
  const [customerCode, setCustomerCode] = useState("");
  const [phone, setPhone] = useState("");
  const [email, setEmail] = useState("");
  const [customerType, setCustomerType] = useState<"REGISTERED" | "GUEST">("REGISTERED");
  const [notes, setNotes] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);

  // Detail modal state (contacts + network accounts)
  const [selectedCustomer, setSelectedCustomer] = useState<Customer | null>(null);
  const [contacts, setContacts] = useState<CustomerContact[]>([]);
  const [accounts, setAccounts] = useState<NetworkAccount[]>([]);
  const [detailLoading, setDetailLoading] = useState(false);
  const [detailError, setDetailError] = useState<string | null>(null);

  // Sub-forms inside detail modal
  const [contactType, setContactType] = useState<"PHONE" | "EMAIL" | "WHATSAPP" | "OTHER">("PHONE");
  const [contactValue, setContactValue] = useState("");
  const [accountType, setAccountType] = useState<"HOTSPOT" | "PPPOE">("HOTSPOT");
  const [accountUsername, setAccountUsername] = useState("");
  const [submittingDetail, setSubmittingDetail] = useState(false);
  const [syncAccount, setSyncAccount] = useState<NetworkAccount | null>(null);

  const loadCustomers = useCallback(async () => {
    if (!canRead) return;
    setLoading(true);
    setError(null);
    const res = await listCustomers();
    setLoading(false);
    if (!res.ok || !res.data) {
      setError(res.error || "Unable to load customers.");
      return;
    }
    setCustomers(res.data);
  }, [canRead]);

  useEffect(() => {
    if (!canRead) return;
    let active = true;
    async function init() {
      const res = await listCustomers();
      if (!active) return;
      setLoading(false);
      if (!res.ok || !res.data) {
        setError(res.error || "Unable to load customers.");
        return;
      }
      setCustomers(res.data);
    }
    void init();
    return () => {
      active = false;
    };
  }, [canRead]);

  const openCustomerDetail = useCallback(async (customer: Customer) => {
    setSelectedCustomer(customer);
    setDetailLoading(true);
    setDetailError(null);
    setContacts([]);
    setAccounts([]);

    const [contactsRes, accountsRes] = await Promise.all([
      listCustomerContacts(customer.id),
      listCustomerNetworkAccounts(customer.id),
    ]);
    setDetailLoading(false);

    if (!contactsRes.ok || !accountsRes.ok) {
      setDetailError(
        contactsRes.error || accountsRes.error || "Unable to load customer records."
      );
    }
    if (contactsRes.ok && contactsRes.data) setContacts(contactsRes.data);
    if (accountsRes.ok && accountsRes.data) setAccounts(accountsRes.data);
  }, []);

  async function handleCreateCustomer(event: React.FormEvent) {
    event.preventDefault();
    setFormError(null);

    const cleanName = fullName.trim();
    if (cleanName.length < 2) {
      setFormError("Full name must be at least 2 characters.");
      return;
    }
    const cleanPhone = phone.trim();
    if (cleanPhone && !E164_RE.test(cleanPhone)) {
      setFormError("Phone number must be in E.164 format (e.g. +254712345678).");
      return;
    }

    setSubmitting(true);
    const res = await createCustomer({
      full_name: cleanName,
      customer_code: customerCode.trim() || null,
      primary_phone_e164: cleanPhone || null,
      email: email.trim() || null,
      customer_type: customerType,
      notes: notes.trim() || null,
    });
    setSubmitting(false);

    if (!res.ok || !res.data) {
      setFormError(res.error || "Unable to create customer.");
      return;
    }

    setCreateOpen(false);
    setFullName("");
    setCustomerCode("");
    setPhone("");
    setEmail("");
    setNotes("");
    setNotice(`Customer "${res.data.full_name}" created.`);
    await loadCustomers();
  }

  async function handleAddContact(event: React.FormEvent) {
    event.preventDefault();
    if (!selectedCustomer) return;
    setDetailError(null);
    const cleanVal = contactValue.trim();
    if (cleanVal.length < 3) {
      setDetailError("Contact value must be at least 3 characters.");
      return;
    }
    setSubmittingDetail(true);
    const res = await addCustomerContact(selectedCustomer.id, {
      contact_type: contactType,
      value: cleanVal,
      is_primary: contacts.length === 0,
    });
    setSubmittingDetail(false);
    if (!res.ok || !res.data) {
      setDetailError(res.error || "Unable to add contact.");
      return;
    }
    setContactValue("");
    setContacts((prev) => [...prev, res.data!]);
  }

  async function handleAddAccount(event: React.FormEvent) {
    event.preventDefault();
    if (!selectedCustomer) return;
    setDetailError(null);
    const cleanUser = accountUsername.trim();
    if (cleanUser.length < 3 || !USERNAME_RE.test(cleanUser)) {
      setDetailError(
        "Username must be at least 3 characters (letters, numbers, ., _, @, -)."
      );
      return;
    }
    setSubmittingDetail(true);
    const res = await createCustomerNetworkAccount(selectedCustomer.id, {
      account_type: accountType,
      username: cleanUser,
    });
    setSubmittingDetail(false);
    if (!res.ok || !res.data) {
      setDetailError(res.error || "Unable to create network account.");
      return;
    }
    setAccountUsername("");
    setAccounts((prev) => [...prev, res.data!]);
  }

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    return customers.filter((c) => {
      if (typeFilter !== "ALL" && c.customer_type !== typeFilter) return false;
      if (statusFilter !== "ALL" && c.status !== statusFilter) return false;
      if (!q) return true;
      return (
        c.full_name.toLowerCase().includes(q) ||
        (c.customer_code || "").toLowerCase().includes(q) ||
        (c.primary_phone_e164 || "").toLowerCase().includes(q) ||
        (c.email || "").toLowerCase().includes(q)
      );
    });
  }, [customers, search, typeFilter, statusFilter]);

  const pagedRows = useMemo(() => {
    const start = (page - 1) * PAGE_SIZE;
    return filtered.slice(start, start + PAGE_SIZE);
  }, [filtered, page]);

  const columns: DataTableColumn<Customer>[] = [
    {
      key: "customer",
      header: "Customer",
      render: (c) => (
        <div>
          <p className="font-medium text-slate-900">{c.full_name}</p>
          <p className="font-mono text-xs text-slate-500">
            {c.customer_code || c.id.slice(0, 8)}
          </p>
        </div>
      ),
    },
    {
      key: "contact",
      header: "Primary Contact",
      render: (c) => (
        <div className="text-xs text-slate-600">
          <p>{c.primary_phone_e164 || "—"}</p>
          {c.email && <p className="text-slate-500">{c.email}</p>}
        </div>
      ),
    },
    {
      key: "type",
      header: "Type",
      render: (c) => <StatusBadge label={c.customer_type} tone="neutral" />,
    },
    {
      key: "status",
      header: "Status",
      render: (c) => <StatusBadge label={c.status} tone={toneForStatus(c.status)} dot />,
    },
    {
      key: "created",
      header: "Created",
      render: (c) => (
        <span className="text-xs text-slate-500">
          {new Date(c.created_at).toLocaleDateString()}
        </span>
      ),
    },
    {
      key: "actions",
      header: "Details",
      align: "right",
      render: (c) => (
        <button
          type="button"
          onClick={() => void openCustomerDetail(c)}
          className="rounded-lg border border-slate-300 bg-white px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50"
        >
          Inspect
        </button>
      ),
    },
  ];

  return (
    <PermissionGate anyOf={["customers.read", "customers.manage"]} showForbidden>
      <div className="space-y-6">
        <PageHeader
          eyebrow="Subscriber Directory"
          title="Customers"
          description="Manage ISP subscribers, verified contact channels, and PPPoE/Hotspot network accounts."
          actions={
            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={() => void loadCustomers()}
                className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs font-medium text-slate-700 hover:bg-slate-50"
              >
                <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
                Refresh
              </button>
              {canManage && (
                <button
                  type="button"
                  onClick={() => {
                    setFormError(null);
                    setCreateOpen(true);
                  }}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-sky-600 px-3.5 py-2 text-xs font-medium text-white hover:bg-sky-700"
                >
                  <UserPlus className="h-3.5 w-3.5" aria-hidden="true" />
                  New Customer
                </button>
              )}
            </div>
          }
        />

        {notice && (
          <div
            role="status"
            className="rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-3 text-sm text-emerald-800"
          >
            {notice}
          </div>
        )}

        <SearchFilterBar
          searchValue={search}
          onSearchChange={(val) => {
            setSearch(val);
            setPage(1);
          }}
          searchPlaceholder="Search by name, code, phone, or email..."
          filters={[
            {
              id: "type",
              label: "Filter by customer type",
              value: typeFilter,
              onChange: (val) => {
                setTypeFilter(val);
                setPage(1);
              },
              options: [
                { label: "All types", value: "ALL" },
                { label: "Registered", value: "REGISTERED" },
                { label: "Guest", value: "GUEST" },
              ],
            },
            {
              id: "status",
              label: "Filter by status",
              value: statusFilter,
              onChange: (val) => {
                setStatusFilter(val);
                setPage(1);
              },
              options: [
                { label: "All statuses", value: "ALL" },
                { label: "Active", value: "ACTIVE" },
                { label: "Suspended", value: "SUSPENDED" },
              ],
            },
          ]}
          hasActiveFilters={Boolean(search || typeFilter !== "ALL" || statusFilter !== "ALL")}
          onReset={() => {
            setSearch("");
            setTypeFilter("ALL");
            setStatusFilter("ALL");
            setPage(1);
          }}
        />

        <DataTable
          columns={columns}
          rows={pagedRows}
          rowKey={(c) => c.id}
          loading={loading}
          error={error}
          onRetry={() => void loadCustomers()}
          emptyTitle="No customers found"
          emptyDescription={
            customers.length === 0
              ? "No subscribers have been onboarded for this tenant yet."
              : "No customers match your current search or filter criteria."
          }
          pagination={{
            page,
            pageSize: PAGE_SIZE,
            totalItems: filtered.length,
            onPageChange: setPage,
          }}
          caption="ISP customers"
        />

        {/* Create Customer Modal */}
        <Modal
          open={createOpen}
          title="Create Customer"
          description="Register a new ISP subscriber inside the active tenant workspace."
          onClose={() => setCreateOpen(false)}
          disabled={submitting}
        >
          {formError && <ErrorBanner message={formError} className="mb-4" />}
          <form onSubmit={handleCreateCustomer} className="space-y-4">
            <div>
              <label htmlFor="cust-name" className="block text-sm font-medium text-slate-700">
                Full name
              </label>
              <input
                id="cust-name"
                type="text"
                required
                minLength={2}
                value={fullName}
                onChange={(e) => setFullName(e.target.value)}
                className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
              />
            </div>

            <div className="grid gap-4 sm:grid-cols-2">
              <div>
                <label htmlFor="cust-phone" className="block text-sm font-medium text-slate-700">
                  Phone (E.164)
                </label>
                <input
                  id="cust-phone"
                  type="text"
                  placeholder="+254712345678"
                  value={phone}
                  onChange={(e) => setPhone(e.target.value)}
                  className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
                />
              </div>

              <div>
                <label htmlFor="cust-email" className="block text-sm font-medium text-slate-700">
                  Email
                </label>
                <input
                  id="cust-email"
                  type="email"
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                  className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
                />
              </div>
            </div>

            <div className="grid gap-4 sm:grid-cols-2">
              <div>
                <label htmlFor="cust-code" className="block text-sm font-medium text-slate-700">
                  Customer code (optional)
                </label>
                <input
                  id="cust-code"
                  type="text"
                  placeholder="CUST-001"
                  value={customerCode}
                  onChange={(e) => setCustomerCode(e.target.value)}
                  className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
                />
              </div>

              <div>
                <label htmlFor="cust-type" className="block text-sm font-medium text-slate-700">
                  Customer type
                </label>
                <select
                  id="cust-type"
                  value={customerType}
                  onChange={(e) =>
                    setCustomerType(e.target.value as "REGISTERED" | "GUEST")
                  }
                  className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
                >
                  <option value="REGISTERED">Registered</option>
                  <option value="GUEST">Guest</option>
                </select>
              </div>
            </div>

            <div>
              <label htmlFor="cust-notes" className="block text-sm font-medium text-slate-700">
                Notes (optional)
              </label>
              <textarea
                id="cust-notes"
                rows={2}
                value={notes}
                onChange={(e) => setNotes(e.target.value)}
                className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
              />
            </div>

            <div className="flex justify-end gap-2 pt-2">
              <button
                type="button"
                disabled={submitting}
                onClick={() => setCreateOpen(false)}
                className="rounded-lg border border-slate-300 px-3.5 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50"
              >
                Cancel
              </button>
              <button
                type="submit"
                disabled={submitting}
                className="rounded-lg bg-sky-600 px-4 py-2 text-sm font-medium text-white hover:bg-sky-700 disabled:opacity-50"
              >
                {submitting ? "Creating..." : "Create customer"}
              </button>
            </div>
          </form>
        </Modal>

        {/* Customer Detail Modal (Contacts & Network Accounts) */}
        <Modal
          open={selectedCustomer !== null}
          title={selectedCustomer?.full_name || "Customer details"}
          description={
            selectedCustomer
              ? `${selectedCustomer.customer_type} · ${selectedCustomer.primary_phone_e164 || "No phone"}`
              : undefined
          }
          onClose={() => setSelectedCustomer(null)}
          maxWidthClass="max-w-2xl"
        >
          {detailError && <ErrorBanner message={detailError} className="mb-4" />}

          {detailLoading ? (
            <p className="py-6 text-center text-sm text-ink-muted">
              Loading customer contacts and network accounts...
            </p>
          ) : (
            <div className="space-y-6">
              {/* Read-only Customer Profile Summary */}
              {selectedCustomer && (
                <section
                  aria-label="Customer profile summary"
                  className="rounded-xl border border-border-subtle bg-surface-subtle p-3.5 text-xs"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="font-semibold text-ink-primary">
                      Profile (Read-Only)
                    </span>
                    <StatusBadge
                      label={selectedCustomer.status}
                      tone={toneForStatus(selectedCustomer.status)}
                      dot
                    />
                  </div>
                  <dl className="mt-2.5 grid gap-2 sm:grid-cols-2">
                    <div>
                      <dt className="text-ink-muted">Customer Code</dt>
                      <dd className="font-mono text-ink-primary">
                        {selectedCustomer.customer_code || "—"}
                      </dd>
                    </div>
                    <div>
                      <dt className="text-ink-muted">Email</dt>
                      <dd className="text-ink-primary">
                        {selectedCustomer.email || "—"}
                      </dd>
                    </div>
                    <div>
                      <dt className="text-ink-muted">Primary Phone</dt>
                      <dd className="font-mono text-ink-primary">
                        {selectedCustomer.primary_phone_e164 || "—"}
                      </dd>
                    </div>
                    <div>
                      <dt className="text-ink-muted">Registered</dt>
                      <dd className="text-ink-secondary">
                        {new Date(selectedCustomer.created_at).toLocaleDateString()}
                      </dd>
                    </div>
                  </dl>
                  {selectedCustomer.notes && (
                    <p className="mt-2 border-t border-border-subtle pt-2 text-ink-secondary">
                      {selectedCustomer.notes}
                    </p>
                  )}
                </section>
              )}

              {/* Network Accounts */}
              <section className="space-y-3">
                <div className="flex items-center gap-2">
                  <Wifi className="h-4 w-4 text-brand-600 dark:text-brand-500" aria-hidden="true" />
                  <h3 className="text-sm font-semibold text-ink-primary">
                    Network Accounts ({accounts.length})
                  </h3>
                </div>

                {accounts.length === 0 ? (
                  <p className="text-xs text-ink-muted">No PPPoE or Hotspot accounts assigned.</p>
                ) : (
                  <div className="divide-y divide-border-subtle rounded-lg border border-border-subtle bg-surface-card">
                    {accounts.map((acc) => (
                      <div
                        key={acc.id}
                        className="flex flex-wrap items-center justify-between gap-2 px-3 py-2 text-sm"
                      >
                        <div>
                          <p className="font-mono font-medium text-ink-primary">{acc.username}</p>
                          <p className="text-xs text-ink-muted">{acc.account_type}</p>
                        </div>
                        <div className="flex items-center gap-2">
                          <StatusBadge
                            label={acc.status}
                            tone={toneForStatus(acc.status)}
                            dot
                          />
                          {canManage && (
                            <button
                              type="button"
                              onClick={() => setSyncAccount(acc)}
                              className="inline-flex items-center gap-1 rounded-lg border border-border-strong bg-surface-subtle px-2.5 py-1 text-xs font-medium text-ink-primary hover:bg-surface-hover"
                            >
                              <RefreshCw className="h-3 w-3" aria-hidden="true" />
                              Sync RADIUS
                            </button>
                          )}
                        </div>
                      </div>
                    ))}
                  </div>
                )}

                {canManage && (
                  <form onSubmit={handleAddAccount} className="flex flex-wrap gap-2">
                    <select
                      aria-label="Account type"
                      value={accountType}
                      onChange={(e) => setAccountType(e.target.value as "HOTSPOT" | "PPPOE")}
                      className="rounded-lg border border-slate-300 px-2.5 py-1.5 text-xs"
                    >
                      <option value="HOTSPOT">Hotspot</option>
                      <option value="PPPOE">PPPoE</option>
                    </select>
                    <input
                      type="text"
                      aria-label="Network account username"
                      placeholder="username (e.g. amina.home)"
                      value={accountUsername}
                      onChange={(e) => setAccountUsername(e.target.value)}
                      className="min-w-[180px] flex-1 rounded-lg border border-slate-300 px-3 py-1.5 text-xs"
                    />
                    <button
                      type="submit"
                      disabled={submittingDetail}
                      className="inline-flex items-center gap-1 rounded-lg bg-sky-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-sky-700 disabled:opacity-50"
                    >
                      <Plus className="h-3.5 w-3.5" aria-hidden="true" />
                      Add account
                    </button>
                  </form>
                )}
              </section>

              {/* Contacts */}
              <section className="space-y-3 border-t border-slate-100 pt-4">
                <h3 className="text-sm font-semibold text-slate-900">
                  Contacts ({contacts.length})
                </h3>

                {contacts.length === 0 ? (
                  <p className="text-xs text-slate-500">No additional contact entries.</p>
                ) : (
                  <div className="divide-y divide-slate-100 rounded-lg border border-slate-200">
                    {contacts.map((ct) => (
                      <div
                        key={ct.id}
                        className="flex items-center justify-between px-3 py-2 text-xs"
                      >
                        <span className="font-medium text-slate-800">{ct.value}</span>
                        <div className="flex items-center gap-2">
                          <StatusBadge label={ct.contact_type} tone="neutral" />
                          {ct.is_primary && <StatusBadge label="Primary" tone="info" />}
                        </div>
                      </div>
                    ))}
                  </div>
                )}

                {canManage && (
                  <form onSubmit={handleAddContact} className="flex flex-wrap gap-2">
                    <select
                      aria-label="Contact type"
                      value={contactType}
                      onChange={(e) =>
                        setContactType(
                          e.target.value as "PHONE" | "EMAIL" | "WHATSAPP" | "OTHER"
                        )
                      }
                      className="rounded-lg border border-slate-300 px-2.5 py-1.5 text-xs"
                    >
                      <option value="PHONE">Phone</option>
                      <option value="WHATSAPP">WhatsApp</option>
                      <option value="EMAIL">Email</option>
                      <option value="OTHER">Other</option>
                    </select>
                    <input
                      type="text"
                      aria-label="Contact value"
                      placeholder="Contact value"
                      value={contactValue}
                      onChange={(e) => setContactValue(e.target.value)}
                      className="min-w-[180px] flex-1 rounded-lg border border-slate-300 px-3 py-1.5 text-xs"
                    />
                    <button
                      type="submit"
                      disabled={submittingDetail}
                      className="inline-flex items-center gap-1 rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50"
                    >
                      <Plus className="h-3.5 w-3.5" aria-hidden="true" />
                      Add contact
                    </button>
                  </form>
                )}
              </section>
            </div>
          )}
        </Modal>

        <RadiusAccountSyncModal
          account={syncAccount}
          onClose={() => setSyncAccount(null)}
          onSynced={(res) => {
            setNotice(
              `Synced RADIUS account ${res.username} (${res.check_attributes_count} check / ${res.reply_attributes_count} reply attributes).`
            );
          }}
        />
      </div>
    </PermissionGate>
  );
}
