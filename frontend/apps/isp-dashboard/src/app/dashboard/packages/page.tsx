"use client";

import type {
  BandwidthProfile,
  InternetPackage,
  PackageSnapshot,
  VoucherBatch,
  VoucherSummary,
} from "@wiflow/types";
import { Copy, Download, Plus, RefreshCw, Ticket } from "lucide-react";
import { useCallback, useEffect, useMemo, useState } from "react";

import {
  ConfirmDialog,
  DataTable,
  ErrorBanner,
  Modal,
  PageHeader,
  PermissionGate,
  SearchFilterBar,
  StatusBadge,
  ViewModeToggle,
  toneForStatus,
  type DataTableColumn,
  type ViewMode,
} from "@/components/ui";
import { useAuth } from "@/context/auth-context";
import {
  createBandwidthProfile,
  createInternetPackage,
  createPackageSnapshot,
  listBandwidthProfiles,
  listInternetPackages,
  updateBandwidthProfile,
  updateInternetPackage,
} from "@/lib/api/packages";
import {
  createVoucherBatch,
  listBatchVouchers,
  listVoucherBatches,
  revokeVoucher,
} from "@/lib/api/vouchers";

import { PackageCardGrid } from "./PackageCardGrid";
import {
  EditPackageModal,
  SnapshotInspectorModal,
} from "./PackageEditSnapshotModals";

type CatalogTab = "packages" | "bandwidth" | "vouchers";

function formatRate(kbps: number): string {
  if (kbps >= 1000) {
    const mbps = kbps / 1000;
    return `${Number.isInteger(mbps) ? mbps : mbps.toFixed(1)} Mbps`;
  }
  return `${kbps} Kbps`;
}

function formatValidity(minutes: number | null): string {
  if (minutes === null) return "—";
  if (minutes % 1440 === 0) return `${minutes / 1440}d`;
  if (minutes % 60 === 0) return `${minutes / 60}h`;
  return `${minutes}m`;
}

export default function PackagesPage() {
  const { workspace, hasPermission } = useAuth();
  const canReadPackages = hasPermission("packages.read");
  const canManagePackages = hasPermission("packages.manage");
  const canReadVouchers = hasPermission("vouchers.read");
  const canManageVouchers = hasPermission("vouchers.manage");

  const defaultTab: CatalogTab = canReadPackages ? "packages" : "vouchers";
  const [activeTab, setActiveTab] = useState<CatalogTab>(defaultTab);

  // Catalog data
  const [profiles, setProfiles] = useState<BandwidthProfile[]>([]);
  const [packages, setPackages] = useState<InternetPackage[]>([]);
  const [batches, setBatches] = useState<VoucherBatch[]>([]);
  const [loading, setLoading] = useState(canReadPackages || canReadVouchers);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  // Filters & view mode
  const [pkgSearch, setPkgSearch] = useState("");
  const [pkgTypeFilter, setPkgTypeFilter] = useState("ALL");
  const [pkgStatusFilter, setPkgStatusFilter] = useState("ALL");
  const [pkgViewMode, setPkgViewMode] = useState<ViewMode>("table");
  const [editingPackage, setEditingPackage] = useState<InternetPackage | null>(null);
  const [activeSnapshot, setActiveSnapshot] = useState<PackageSnapshot | null>(null);

  // Create Bandwidth Profile modal
  const [bwOpen, setBwOpen] = useState(false);
  const [bwName, setBwName] = useState("");
  const [bwCode, setBwCode] = useState("");
  const [bwDown, setBwDown] = useState("10000");
  const [bwUp, setBwUp] = useState("5000");
  const [bwError, setBwError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  // Create Internet Package modal
  const [pkgOpen, setPkgOpen] = useState(false);
  const [pkgName, setPkgName] = useState("");
  const [pkgCode, setPkgCode] = useState("");
  const [pkgProfileId, setPkgProfileId] = useState("");
  const [pkgType, setPkgType] = useState<"TIME_BASED" | "DATA_BASED" | "RECURRING" | "UNLIMITED">(
    "TIME_BASED"
  );
  const [pkgPrice, setPkgPrice] = useState("100.00");
  const [pkgValidity, setPkgValidity] = useState("1440");
  const [pkgDataMb, setPkgDataMb] = useState("2048");
  const [pkgFup, setPkgFup] = useState("");
  const [pkgError, setPkgError] = useState<string | null>(null);

  // Create Voucher Batch modal + one-time printable codes modal (memory-only, never persisted)
  const [batchOpen, setBatchOpen] = useState(false);
  const [batchName, setBatchName] = useState("");
  const [batchPkgId, setBatchPkgId] = useState("");
  const [batchPrefix, setBatchPrefix] = useState("WIFI");
  const [batchQty, setBatchQty] = useState("20");
  const [batchError, setBatchError] = useState<string | null>(null);
  const [oneTimeCodes, setOneTimeCodes] = useState<{
    batchName: string;
    codes: string[];
  } | null>(null);
  const [copiedCodes, setCopiedCodes] = useState(false);

  // Batch voucher inspector
  const [selectedBatch, setSelectedBatch] = useState<VoucherBatch | null>(null);
  const [vouchers, setVouchers] = useState<VoucherSummary[]>([]);
  const [vouchersLoading, setVouchersLoading] = useState(false);
  const [vouchersError, setVouchersError] = useState<string | null>(null);
  const [voucherStatusFilter, setVoucherStatusFilter] = useState("ALL");
  const [voucherToRevoke, setVoucherToRevoke] = useState<VoucherSummary | null>(null);
  const [revokingVoucher, setRevokingVoucher] = useState(false);

  const loadAll = useCallback(async () => {
    setLoading(true);
    setError(null);
    const [bwRes, pkgRes, batchRes] = await Promise.all([
      canReadPackages ? listBandwidthProfiles() : Promise.resolve(null),
      canReadPackages ? listInternetPackages() : Promise.resolve(null),
      canReadVouchers ? listVoucherBatches() : Promise.resolve(null),
    ]);
    setLoading(false);

    const errors: string[] = [];
    if (bwRes) {
      if (bwRes.ok && bwRes.data) setProfiles(bwRes.data);
      else errors.push(bwRes.error || "Unable to load bandwidth profiles.");
    }
    if (pkgRes) {
      if (pkgRes.ok && pkgRes.data) setPackages(pkgRes.data);
      else errors.push(pkgRes.error || "Unable to load internet packages.");
    }
    if (batchRes) {
      if (batchRes.ok && batchRes.data) setBatches(batchRes.data);
      else errors.push(batchRes.error || "Unable to load voucher batches.");
    }
    if (errors.length > 0) setError(errors.join(" · "));
  }, [canReadPackages, canReadVouchers]);

  useEffect(() => {
    if (!canReadPackages && !canReadVouchers) return;
    let active = true;
    async function init() {
      const [bwRes, pkgRes, batchRes] = await Promise.all([
        canReadPackages ? listBandwidthProfiles() : Promise.resolve(null),
        canReadPackages ? listInternetPackages() : Promise.resolve(null),
        canReadVouchers ? listVoucherBatches() : Promise.resolve(null),
      ]);
      if (!active) return;
      setLoading(false);
      if (bwRes?.ok && bwRes.data) setProfiles(bwRes.data);
      if (pkgRes?.ok && pkgRes.data) setPackages(pkgRes.data);
      if (batchRes?.ok && batchRes.data) setBatches(batchRes.data);
      const firstErr =
        (bwRes && !bwRes.ok && bwRes.error) ||
        (pkgRes && !pkgRes.ok && pkgRes.error) ||
        (batchRes && !batchRes.ok && batchRes.error) ||
        null;
      if (firstErr) setError(firstErr);
    }
    void init();
    return () => {
      active = false;
    };
  }, [canReadPackages, canReadVouchers]);

  const profileById = useMemo(
    () => new Map(profiles.map((p) => [p.id, p])),
    [profiles]
  );
  const packageById = useMemo(
    () => new Map(packages.map((p) => [p.id, p])),
    [packages]
  );

  const filteredPackages = useMemo(() => {
    const q = pkgSearch.trim().toLowerCase();
    return packages.filter((p) => {
      if (pkgTypeFilter !== "ALL" && p.package_type !== pkgTypeFilter) return false;
      if (pkgStatusFilter !== "ALL" && p.status !== pkgStatusFilter) return false;
      if (!q) return true;
      return p.name.toLowerCase().includes(q) || p.code.toLowerCase().includes(q);
    });
  }, [packages, pkgSearch, pkgTypeFilter, pkgStatusFilter]);

  const filteredVouchers = useMemo(() => {
    if (voucherStatusFilter === "ALL") return vouchers;
    return vouchers.filter((v) => v.status === voucherStatusFilter);
  }, [vouchers, voucherStatusFilter]);

  async function handleCreateProfile(event: React.FormEvent) {
    event.preventDefault();
    setBwError(null);
    const down = Number(bwDown);
    const up = Number(bwUp);
    if (!Number.isInteger(down) || down <= 0 || !Number.isInteger(up) || up <= 0) {
      setBwError("Download and upload rates must be positive integers in Kbps.");
      return;
    }
    setSaving(true);
    const res = await createBandwidthProfile({
      name: bwName.trim(),
      code: bwCode.trim(),
      download_kbps: down,
      upload_kbps: up,
    });
    setSaving(false);
    if (!res.ok || !res.data) {
      setBwError(res.error || "Unable to create bandwidth profile.");
      return;
    }
    setBwOpen(false);
    setBwName("");
    setBwCode("");
    setNotice(`Bandwidth profile "${res.data.name}" created.`);
    await loadAll();
  }

  async function handleToggleProfileStatus(profile: BandwidthProfile) {
    const nextStatus = profile.status === "ACTIVE" ? "ARCHIVED" : "ACTIVE";
    const res = await updateBandwidthProfile(profile.id, { status: nextStatus });
    if (!res.ok) {
      setError(res.error || "Unable to update bandwidth profile.");
      return;
    }
    setNotice(`Profile "${profile.name}" marked ${nextStatus}.`);
    await loadAll();
  }

  async function handleCreatePackage(event: React.FormEvent) {
    event.preventDefault();
    setPkgError(null);
    if (!pkgProfileId) {
      setPkgError("Select a bandwidth profile.");
      return;
    }
    const isUnlimited = pkgType === "UNLIMITED";
    const validityNum =
      pkgType === "TIME_BASED" || pkgType === "RECURRING" ? Number(pkgValidity) : null;
    const dataNum = pkgType === "DATA_BASED" ? Number(pkgDataMb) : null;

    if (isUnlimited && !pkgFup.trim()) {
      setPkgError("Unlimited packages require an explicit Fair Usage Policy.");
      return;
    }

    setSaving(true);
    const res = await createInternetPackage({
      bandwidth_profile_id: pkgProfileId,
      name: pkgName.trim(),
      code: pkgCode.trim(),
      package_type: pkgType,
      price: Number(pkgPrice).toFixed(2),
      currency_code: workspace?.tenant.currency_code || "KES",
      validity_minutes: validityNum,
      data_allowance_mb: dataNum,
      is_unlimited: isUnlimited,
      fair_usage_policy: isUnlimited ? pkgFup.trim() : null,
      status: "ACTIVE",
    });
    setSaving(false);
    if (!res.ok || !res.data) {
      setPkgError(res.error || "Unable to create internet package.");
      return;
    }
    setPkgOpen(false);
    setPkgName("");
    setPkgCode("");
    setPkgFup("");
    setNotice(`Internet package "${res.data.name}" created.`);
    await loadAll();
  }

  async function handleTogglePackageStatus(pkg: InternetPackage) {
    const nextStatus = pkg.status === "ACTIVE" ? "ARCHIVED" : "ACTIVE";
    const res = await updateInternetPackage(pkg.id, { status: nextStatus });
    if (!res.ok) {
      setError(res.error || "Unable to update package status.");
      return;
    }
    setNotice(`Package "${pkg.name}" marked ${nextStatus}.`);
    await loadAll();
  }

  async function handleCreateBatch(event: React.FormEvent) {
    event.preventDefault();
    setBatchError(null);
    const qty = Number(batchQty);
    if (!batchPkgId) {
      setBatchError("Select an internet package.");
      return;
    }
    if (!Number.isInteger(qty) || qty < 1 || qty > 500) {
      setBatchError("Quantity must be between 1 and 500.");
      return;
    }
    setSaving(true);
    const res = await createVoucherBatch({
      internet_package_id: batchPkgId,
      name: batchName.trim(),
      code_prefix: batchPrefix.trim(),
      quantity: qty,
      code_length: 10,
    });
    setSaving(false);
    if (!res.ok || !res.data) {
      setBatchError(res.error || "Unable to generate voucher batch.");
      return;
    }
    setBatchOpen(false);
    setBatchName("");
    setCopiedCodes(false);
    // Display one-time printable codes strictly in ephemeral component state (never browser storage).
    setOneTimeCodes({
      batchName: res.data.batch.name,
      codes: res.data.printable_codes,
    });
    await loadAll();
  }

  async function inspectBatch(batch: VoucherBatch) {
    setSelectedBatch(batch);
    setVouchersLoading(true);
    setVouchersError(null);
    setVoucherStatusFilter("ALL");
    const res = await listBatchVouchers(batch.id);
    setVouchersLoading(false);
    if (!res.ok || !res.data) {
      setVouchersError(res.error || "Unable to load batch vouchers.");
      setVouchers([]);
      return;
    }
    setVouchers(res.data);
  }

  async function confirmRevokeVoucher() {
    if (!voucherToRevoke) return;
    setRevokingVoucher(true);
    const res = await revokeVoucher(voucherToRevoke.id);
    setRevokingVoucher(false);
    setVoucherToRevoke(null);
    if (!res.ok || !res.data) {
      setVouchersError(res.error || "Unable to revoke voucher.");
      return;
    }
    setVouchers((prev) => prev.map((v) => (v.id === res.data!.id ? res.data! : v)));
  }

  function downloadPrintableCsv() {
    if (!oneTimeCodes) return;
    const csv = ["code", ...oneTimeCodes.codes].join("\n");
    const blob = new Blob([csv], { type: "text/csv;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `${oneTimeCodes.batchName.toLowerCase().replace(/[^a-z0-9]+/g, "-")}-vouchers.csv`;
    a.click();
    URL.revokeObjectURL(url);
  }

  const packageColumns: DataTableColumn<InternetPackage>[] = [
    {
      key: "name",
      header: "Package",
      render: (p) => (
        <div>
          <p className="font-medium text-slate-900">{p.name}</p>
          <p className="font-mono text-xs text-slate-500">
            {p.code} · v{p.version}
          </p>
        </div>
      ),
    },
    {
      key: "type",
      header: "Type",
      render: (p) => <StatusBadge label={p.package_type} tone="info" />,
    },
    {
      key: "speed",
      header: "Bandwidth",
      render: (p) => {
        const bw = profileById.get(p.bandwidth_profile_id);
        return bw ? (
          <span className="text-xs font-medium text-slate-700">
            {formatRate(bw.download_kbps)} ↓ / {formatRate(bw.upload_kbps)} ↑
          </span>
        ) : (
          <span className="text-xs text-slate-400">—</span>
        );
      },
    },
    {
      key: "price",
      header: "Price",
      align: "right",
      render: (p) => (
        <span className="font-semibold text-slate-900">
          {p.currency_code} {p.price}
        </span>
      ),
    },
    {
      key: "allowance",
      header: "Validity / Cap",
      render: (p) => (
        <span className="text-xs text-slate-600">
          {formatValidity(p.validity_minutes)} ·{" "}
          {p.is_unlimited
            ? "Unlimited (FUP)"
            : p.data_allowance_mb
              ? `${p.data_allowance_mb} MB`
              : "Time only"}
        </span>
      ),
    },
    {
      key: "status",
      header: "Status",
      render: (p) => <StatusBadge label={p.status} tone={toneForStatus(p.status)} dot />,
    },
    {
      key: "actions",
      header: "Action",
      align: "right",
      render: (p) =>
        canManagePackages ? (
          <div className="flex items-center justify-end gap-1.5">
            <button
              type="button"
              onClick={() => setEditingPackage(p)}
              className="rounded-lg border border-border-strong bg-surface-card px-2.5 py-1 text-xs font-medium text-ink-primary hover:bg-surface-hover"
            >
              Edit
            </button>
            <button
              type="button"
              onClick={() => void handleCreateSnapshot(p)}
              className="rounded-lg border border-border-strong bg-surface-card px-2.5 py-1 text-xs font-medium text-ink-primary hover:bg-surface-hover"
            >
              Snapshot
            </button>
            <button
              type="button"
              onClick={() => void handleTogglePackageStatus(p)}
              className="rounded-lg border border-border-strong bg-surface-subtle px-2.5 py-1 text-xs font-medium text-ink-secondary hover:bg-surface-hover"
            >
              {p.status === "ACTIVE" ? "Archive" : "Activate"}
            </button>
          </div>
        ) : null,
    },
  ];

  async function handleCreateSnapshot(pkg: InternetPackage) {
    if (!canManagePackages) return;
    setError(null);
    const res = await createPackageSnapshot(pkg.id);
    if (!res.ok || !res.data) {
      setError(res.error || "Unable to create package snapshot.");
      return;
    }
    setActiveSnapshot(res.data);
    setNotice(`Created immutable snapshot v${res.data.package_version} for "${pkg.name}".`);
  }

  const profileColumns: DataTableColumn<BandwidthProfile>[] = [
    {
      key: "name",
      header: "Profile",
      render: (p) => (
        <div>
          <p className="font-medium text-slate-900">{p.name}</p>
          <p className="font-mono text-xs text-slate-500">{p.code}</p>
        </div>
      ),
    },
    {
      key: "down",
      header: "Download",
      align: "right",
      render: (p) => <span className="font-medium">{formatRate(p.download_kbps)}</span>,
    },
    {
      key: "up",
      header: "Upload",
      align: "right",
      render: (p) => <span className="font-medium">{formatRate(p.upload_kbps)}</span>,
    },
    {
      key: "priority",
      header: "Priority",
      align: "center",
      render: (p) => <span className="font-mono text-xs">{p.priority}</span>,
    },
    {
      key: "status",
      header: "Status",
      render: (p) => <StatusBadge label={p.status} tone={toneForStatus(p.status)} dot />,
    },
    {
      key: "actions",
      header: "Action",
      align: "right",
      render: (p) =>
        canManagePackages ? (
          <button
            type="button"
            onClick={() => void handleToggleProfileStatus(p)}
            className="rounded-lg border border-slate-300 bg-white px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50"
          >
            {p.status === "ACTIVE" ? "Archive" : "Activate"}
          </button>
        ) : null,
    },
  ];

  const batchColumns: DataTableColumn<VoucherBatch>[] = [
    {
      key: "name",
      header: "Voucher Batch",
      render: (b) => (
        <div>
          <p className="font-medium text-slate-900">{b.name}</p>
          <p className="font-mono text-xs text-slate-500">
            Prefix: {b.code_prefix || "(none)"} · Length {b.code_length}
          </p>
        </div>
      ),
    },
    {
      key: "package",
      header: "Internet Package",
      render: (b) => (
        <span className="text-xs font-medium text-slate-700">
          {packageById.get(b.internet_package_id)?.name || b.internet_package_id.slice(0, 8)}
        </span>
      ),
    },
    {
      key: "quantity",
      header: "Quantity",
      align: "right",
      render: (b) => <span className="font-semibold text-slate-900">{b.quantity}</span>,
    },
    {
      key: "status",
      header: "Status",
      render: (b) => <StatusBadge label={b.status} tone={toneForStatus(b.status)} dot />,
    },
    {
      key: "actions",
      header: "Vouchers",
      align: "right",
      render: (b) => (
        <button
          type="button"
          onClick={() => void inspectBatch(b)}
          className="rounded-lg border border-slate-300 bg-white px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50"
        >
          Inspect
        </button>
      ),
    },
  ];

  const voucherColumns: DataTableColumn<VoucherSummary>[] = [
    {
      key: "hint",
      header: "Masked Code",
      render: (v) => <span className="font-mono font-medium text-slate-900">{v.code_hint}</span>,
    },
    {
      key: "status",
      header: "Status",
      render: (v) => <StatusBadge label={v.status} tone={toneForStatus(v.status)} dot />,
    },
    {
      key: "redeemed",
      header: "Redeemed At",
      render: (v) => (
        <span className="text-xs text-slate-600">
          {v.redeemed_at ? new Date(v.redeemed_at).toLocaleString() : "—"}
        </span>
      ),
    },
    {
      key: "actions",
      header: "Action",
      align: "right",
      render: (v) =>
        canManageVouchers && v.status === "UNUSED" ? (
          <button
            type="button"
            onClick={() => setVoucherToRevoke(v)}
            className="rounded-lg border border-rose-200 px-2.5 py-1 text-xs font-medium text-rose-700 hover:bg-rose-50"
          >
            Revoke
          </button>
        ) : null,
    },
  ];

  return (
    <PermissionGate
      anyOf={["packages.read", "packages.manage", "vouchers.read", "vouchers.manage"]}
      showForbidden
    >
      <div className="space-y-6">
        <PageHeader
          eyebrow="Commercial Catalog"
          title="Packages, Bandwidth & Vouchers"
          description="Configure ISP rate limits, internet plans, and masked prepaid voucher batches."
          actions={
            <div className="flex flex-wrap items-center gap-2">
              <button
                type="button"
                onClick={() => void loadAll()}
                className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs font-medium text-slate-700 hover:bg-slate-50"
              >
                <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
                Refresh
              </button>
              {activeTab === "packages" && canManagePackages && (
                <button
                  type="button"
                  onClick={() => {
                    setPkgError(null);
                    if (!pkgProfileId && profiles[0]) setPkgProfileId(profiles[0].id);
                    setPkgOpen(true);
                  }}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-sky-600 px-3.5 py-2 text-xs font-medium text-white hover:bg-sky-700"
                >
                  <Plus className="h-3.5 w-3.5" aria-hidden="true" />
                  New Package
                </button>
              )}
              {activeTab === "bandwidth" && canManagePackages && (
                <button
                  type="button"
                  onClick={() => {
                    setBwError(null);
                    setBwOpen(true);
                  }}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-sky-600 px-3.5 py-2 text-xs font-medium text-white hover:bg-sky-700"
                >
                  <Plus className="h-3.5 w-3.5" aria-hidden="true" />
                  New Profile
                </button>
              )}
              {activeTab === "vouchers" && canManageVouchers && (
                <button
                  type="button"
                  onClick={() => {
                    setBatchError(null);
                    if (!batchPkgId && packages[0]) setBatchPkgId(packages[0].id);
                    setBatchOpen(true);
                  }}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-sky-600 px-3.5 py-2 text-xs font-medium text-white hover:bg-sky-700"
                >
                  <Ticket className="h-3.5 w-3.5" aria-hidden="true" />
                  Generate Batch
                </button>
              )}
            </div>
          }
        />

        {error && <ErrorBanner message={error} onRetry={() => void loadAll()} />}
        {notice && (
          <div
            role="status"
            className="rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-3 text-sm text-emerald-800"
          >
            {notice}
          </div>
        )}

        {/* Section Tabs */}
        <div role="tablist" aria-label="Catalog sections" className="flex gap-2 border-b border-slate-200">
          {canReadPackages && (
            <>
              <button
                type="button"
                role="tab"
                aria-selected={activeTab === "packages"}
                onClick={() => setActiveTab("packages")}
                className={`border-b-2 px-4 py-2.5 text-sm font-medium transition-colors ${
                  activeTab === "packages"
                    ? "border-sky-600 text-sky-700"
                    : "border-transparent text-slate-600 hover:text-slate-900"
                }`}
              >
                Internet Packages ({packages.length})
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={activeTab === "bandwidth"}
                onClick={() => setActiveTab("bandwidth")}
                className={`border-b-2 px-4 py-2.5 text-sm font-medium transition-colors ${
                  activeTab === "bandwidth"
                    ? "border-sky-600 text-sky-700"
                    : "border-transparent text-slate-600 hover:text-slate-900"
                }`}
              >
                Bandwidth Profiles ({profiles.length})
              </button>
            </>
          )}
          {canReadVouchers && (
            <button
              type="button"
              role="tab"
              aria-selected={activeTab === "vouchers"}
              onClick={() => setActiveTab("vouchers")}
              className={`border-b-2 px-4 py-2.5 text-sm font-medium transition-colors ${
                activeTab === "vouchers"
                  ? "border-sky-600 text-sky-700"
                  : "border-transparent text-slate-600 hover:text-slate-900"
              }`}
            >
              Voucher Batches ({batches.length})
            </button>
          )}
        </div>

        {/* Packages Tab */}
        {activeTab === "packages" && canReadPackages && (
          <div className="space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div className="min-w-0 flex-1">
                <SearchFilterBar
                  searchValue={pkgSearch}
                  onSearchChange={setPkgSearch}
                  searchPlaceholder="Search packages by name or code..."
                  filters={[
                    {
                      id: "pkg-type",
                      label: "Package type",
                      value: pkgTypeFilter,
                      onChange: setPkgTypeFilter,
                      options: [
                        { label: "All types", value: "ALL" },
                        { label: "Time-based", value: "TIME_BASED" },
                        { label: "Data-based", value: "DATA_BASED" },
                        { label: "Recurring", value: "RECURRING" },
                        { label: "Unlimited", value: "UNLIMITED" },
                      ],
                    },
                    {
                      id: "pkg-status",
                      label: "Package status",
                      value: pkgStatusFilter,
                      onChange: setPkgStatusFilter,
                      options: [
                        { label: "All statuses", value: "ALL" },
                        { label: "Active", value: "ACTIVE" },
                        { label: "Draft", value: "DRAFT" },
                        { label: "Archived", value: "ARCHIVED" },
                      ],
                    },
                  ]}
                  hasActiveFilters={Boolean(
                    pkgSearch || pkgTypeFilter !== "ALL" || pkgStatusFilter !== "ALL"
                  )}
                  onReset={() => {
                    setPkgSearch("");
                    setPkgTypeFilter("ALL");
                    setPkgStatusFilter("ALL");
                  }}
                />
              </div>
              <ViewModeToggle
                value={pkgViewMode}
                onChange={setPkgViewMode}
                label="Package display mode"
              />
            </div>

            {pkgViewMode === "cards" ? (
              <PackageCardGrid
                packages={filteredPackages}
                profileById={profileById}
                loading={loading}
                canManage={canManagePackages}
                onEdit={setEditingPackage}
                onCreateSnapshot={(p) => void handleCreateSnapshot(p)}
                onToggleStatus={(p) => void handleTogglePackageStatus(p)}
              />
            ) : (
              <DataTable
                columns={packageColumns}
                rows={filteredPackages}
                rowKey={(p) => p.id}
                loading={loading}
                emptyTitle="No internet packages"
                emptyDescription="Create a bandwidth profile and internet package to start selling Wi-Fi plans."
                caption="Internet packages"
              />
            )}
          </div>
        )}

        {/* Bandwidth Profiles Tab */}
        {activeTab === "bandwidth" && canReadPackages && (
          <DataTable
            columns={profileColumns}
            rows={profiles}
            rowKey={(p) => p.id}
            loading={loading}
            emptyTitle="No bandwidth profiles"
            emptyDescription="Define download and upload rate limits before creating internet packages."
            caption="Bandwidth profiles"
          />
        )}

        {/* Vouchers Tab */}
        {activeTab === "vouchers" && canReadVouchers && (
          <div className="space-y-6">
            <DataTable
              columns={batchColumns}
              rows={batches}
              rowKey={(b) => b.id}
              loading={loading}
              emptyTitle="No voucher batches"
              emptyDescription="Generate a prepaid hotspot voucher batch linked to an active internet package."
              caption="Voucher batches"
            />

            {selectedBatch && (
              <section className="space-y-3 rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
                <div className="flex flex-wrap items-center justify-between gap-3">
                  <div>
                    <h2 className="text-base font-semibold text-slate-900">
                      Vouchers in {selectedBatch.name}
                    </h2>
                    <p className="text-xs text-slate-500">
                      Raw voucher codes are hashed server-side and never retrievable after batch creation.
                    </p>
                  </div>
                  <select
                    aria-label="Filter vouchers by status"
                    value={voucherStatusFilter}
                    onChange={(e) => setVoucherStatusFilter(e.target.value)}
                    className="rounded-lg border border-slate-300 px-3 py-1.5 text-xs"
                  >
                    <option value="ALL">All statuses</option>
                    <option value="UNUSED">Unused</option>
                    <option value="REDEEMED">Redeemed</option>
                    <option value="EXPIRED">Expired</option>
                    <option value="REVOKED">Revoked</option>
                  </select>
                </div>

                <DataTable
                  columns={voucherColumns}
                  rows={filteredVouchers}
                  rowKey={(v) => v.id}
                  loading={vouchersLoading}
                  error={vouchersError}
                  onRetry={() => void inspectBatch(selectedBatch)}
                  emptyTitle="No matching vouchers"
                  emptyDescription="No vouchers in this batch match the selected status filter."
                  caption="Masked batch vouchers"
                />
              </section>
            )}
          </div>
        )}

        {/* Create Bandwidth Profile Modal */}
        <Modal
          open={bwOpen}
          title="New Bandwidth Profile"
          onClose={() => setBwOpen(false)}
          disabled={saving}
        >
          {bwError && <ErrorBanner message={bwError} className="mb-4" />}
          <form onSubmit={handleCreateProfile} className="space-y-4">
            <div className="grid gap-4 sm:grid-cols-2">
              <div>
                <label htmlFor="bw-name" className="block text-sm font-medium text-slate-700">
                  Name
                </label>
                <input
                  id="bw-name"
                  type="text"
                  required
                  value={bwName}
                  onChange={(e) => setBwName(e.target.value)}
                  placeholder="10 Mbps Home"
                  className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
                />
              </div>
              <div>
                <label htmlFor="bw-code" className="block text-sm font-medium text-slate-700">
                  Code
                </label>
                <input
                  id="bw-code"
                  type="text"
                  required
                  value={bwCode}
                  onChange={(e) => setBwCode(e.target.value)}
                  placeholder="BW_10M"
                  className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-2 font-mono text-sm"
                />
              </div>
            </div>
            <div className="grid gap-4 sm:grid-cols-2">
              <div>
                <label htmlFor="bw-down" className="block text-sm font-medium text-slate-700">
                  Download (Kbps)
                </label>
                <input
                  id="bw-down"
                  type="number"
                  min={1}
                  required
                  value={bwDown}
                  onChange={(e) => setBwDown(e.target.value)}
                  className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
                />
              </div>
              <div>
                <label htmlFor="bw-up" className="block text-sm font-medium text-slate-700">
                  Upload (Kbps)
                </label>
                <input
                  id="bw-up"
                  type="number"
                  min={1}
                  required
                  value={bwUp}
                  onChange={(e) => setBwUp(e.target.value)}
                  className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
                />
              </div>
            </div>
            <div className="flex justify-end gap-2 pt-2">
              <button
                type="button"
                onClick={() => setBwOpen(false)}
                className="rounded-lg border border-slate-300 px-3.5 py-2 text-sm font-medium text-slate-700"
              >
                Cancel
              </button>
              <button
                type="submit"
                disabled={saving}
                className="rounded-lg bg-sky-600 px-4 py-2 text-sm font-medium text-white hover:bg-sky-700 disabled:opacity-50"
              >
                {saving ? "Creating..." : "Create profile"}
              </button>
            </div>
          </form>
        </Modal>

        {/* Create Internet Package Modal */}
        <Modal
          open={pkgOpen}
          title="New Internet Package"
          onClose={() => setPkgOpen(false)}
          disabled={saving}
        >
          {pkgError && <ErrorBanner message={pkgError} className="mb-4" />}
          <form onSubmit={handleCreatePackage} className="space-y-4">
            <div className="grid gap-4 sm:grid-cols-2">
              <div>
                <label htmlFor="pkg-name" className="block text-sm font-medium text-slate-700">
                  Package name
                </label>
                <input
                  id="pkg-name"
                  type="text"
                  required
                  value={pkgName}
                  onChange={(e) => setPkgName(e.target.value)}
                  placeholder="24-Hour Hotspot Pass"
                  className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
                />
              </div>
              <div>
                <label htmlFor="pkg-code" className="block text-sm font-medium text-slate-700">
                  Code
                </label>
                <input
                  id="pkg-code"
                  type="text"
                  required
                  value={pkgCode}
                  onChange={(e) => setPkgCode(e.target.value)}
                  placeholder="PASS_24H"
                  className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-2 font-mono text-sm"
                />
              </div>
            </div>

            <div className="grid gap-4 sm:grid-cols-2">
              <div>
                <label htmlFor="pkg-profile" className="block text-sm font-medium text-slate-700">
                  Bandwidth profile
                </label>
                <select
                  id="pkg-profile"
                  required
                  value={pkgProfileId}
                  onChange={(e) => setPkgProfileId(e.target.value)}
                  className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
                >
                  <option value="">Select profile...</option>
                  {profiles
                    .filter((p) => p.status === "ACTIVE")
                    .map((p) => (
                      <option key={p.id} value={p.id}>
                        {p.name} ({formatRate(p.download_kbps)})
                      </option>
                    ))}
                </select>
              </div>
              <div>
                <label htmlFor="pkg-type" className="block text-sm font-medium text-slate-700">
                  Package type
                </label>
                <select
                  id="pkg-type"
                  value={pkgType}
                  onChange={(e) =>
                    setPkgType(
                      e.target.value as "TIME_BASED" | "DATA_BASED" | "RECURRING" | "UNLIMITED"
                    )
                  }
                  className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
                >
                  <option value="TIME_BASED">Time-based</option>
                  <option value="DATA_BASED">Data-based</option>
                  <option value="RECURRING">Recurring</option>
                  <option value="UNLIMITED">Unlimited</option>
                </select>
              </div>
            </div>

            <div className="grid gap-4 sm:grid-cols-2">
              <div>
                <label htmlFor="pkg-price" className="block text-sm font-medium text-slate-700">
                  Price ({workspace?.tenant.currency_code || "KES"})
                </label>
                <input
                  id="pkg-price"
                  type="number"
                  step="0.01"
                  min="0"
                  required
                  value={pkgPrice}
                  onChange={(e) => setPkgPrice(e.target.value)}
                  className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
                />
              </div>

              {(pkgType === "TIME_BASED" || pkgType === "RECURRING") && (
                <div>
                  <label
                    htmlFor="pkg-validity"
                    className="block text-sm font-medium text-slate-700"
                  >
                    Validity (minutes)
                  </label>
                  <input
                    id="pkg-validity"
                    type="number"
                    min={1}
                    required
                    value={pkgValidity}
                    onChange={(e) => setPkgValidity(e.target.value)}
                    className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
                  />
                </div>
              )}

              {pkgType === "DATA_BASED" && (
                <div>
                  <label htmlFor="pkg-data" className="block text-sm font-medium text-slate-700">
                    Data allowance (MB)
                  </label>
                  <input
                    id="pkg-data"
                    type="number"
                    min={1}
                    required
                    value={pkgDataMb}
                    onChange={(e) => setPkgDataMb(e.target.value)}
                    className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
                  />
                </div>
              )}
            </div>

            {pkgType === "UNLIMITED" && (
              <div>
                <label htmlFor="pkg-fup" className="block text-sm font-medium text-slate-700">
                  Fair Usage Policy (required for unlimited)
                </label>
                <textarea
                  id="pkg-fup"
                  rows={2}
                  required
                  value={pkgFup}
                  onChange={(e) => setPkgFup(e.target.value)}
                  className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
                />
              </div>
            )}

            <div className="flex justify-end gap-2 pt-2">
              <button
                type="button"
                onClick={() => setPkgOpen(false)}
                className="rounded-lg border border-slate-300 px-3.5 py-2 text-sm font-medium text-slate-700"
              >
                Cancel
              </button>
              <button
                type="submit"
                disabled={saving}
                className="rounded-lg bg-sky-600 px-4 py-2 text-sm font-medium text-white hover:bg-sky-700 disabled:opacity-50"
              >
                {saving ? "Creating..." : "Create package"}
              </button>
            </div>
          </form>
        </Modal>

        {/* Generate Voucher Batch Modal */}
        <Modal
          open={batchOpen}
          title="Generate Voucher Batch"
          description="Printable voucher codes are shown once upon creation and hashed immediately on the server."
          onClose={() => setBatchOpen(false)}
          disabled={saving}
        >
          {batchError && <ErrorBanner message={batchError} className="mb-4" />}
          <form onSubmit={handleCreateBatch} className="space-y-4">
            <div>
              <label htmlFor="batch-name" className="block text-sm font-medium text-slate-700">
                Batch name
              </label>
              <input
                id="batch-name"
                type="text"
                required
                value={batchName}
                onChange={(e) => setBatchName(e.target.value)}
                placeholder="November Kiosk Batch"
                className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
              />
            </div>

            <div>
              <label htmlFor="batch-pkg" className="block text-sm font-medium text-slate-700">
                Internet package
              </label>
              <select
                id="batch-pkg"
                required
                value={batchPkgId}
                onChange={(e) => setBatchPkgId(e.target.value)}
                className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
              >
                <option value="">Select active package...</option>
                {packages
                  .filter((p) => p.status === "ACTIVE")
                  .map((p) => (
                    <option key={p.id} value={p.id}>
                      {p.name} ({p.currency_code} {p.price})
                    </option>
                  ))}
              </select>
            </div>

            <div className="grid gap-4 sm:grid-cols-2">
              <div>
                <label htmlFor="batch-prefix" className="block text-sm font-medium text-slate-700">
                  Code prefix
                </label>
                <input
                  id="batch-prefix"
                  type="text"
                  maxLength={12}
                  value={batchPrefix}
                  onChange={(e) => setBatchPrefix(e.target.value)}
                  className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-2 font-mono text-sm"
                />
              </div>
              <div>
                <label htmlFor="batch-qty" className="block text-sm font-medium text-slate-700">
                  Quantity (1–500)
                </label>
                <input
                  id="batch-qty"
                  type="number"
                  min={1}
                  max={500}
                  required
                  value={batchQty}
                  onChange={(e) => setBatchQty(e.target.value)}
                  className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
                />
              </div>
            </div>

            <div className="flex justify-end gap-2 pt-2">
              <button
                type="button"
                onClick={() => setBatchOpen(false)}
                className="rounded-lg border border-slate-300 px-3.5 py-2 text-sm font-medium text-slate-700"
              >
                Cancel
              </button>
              <button
                type="submit"
                disabled={saving}
                className="rounded-lg bg-sky-600 px-4 py-2 text-sm font-medium text-white hover:bg-sky-700 disabled:opacity-50"
              >
                {saving ? "Generating..." : "Generate batch"}
              </button>
            </div>
          </form>
        </Modal>

        {/* One-Time Printable Voucher Codes Modal (ephemeral memory only) */}
        <Modal
          open={oneTimeCodes !== null}
          title={`One-Time Printable Codes — ${oneTimeCodes?.batchName || ""}`}
          description="Save or print these codes now. They are hashed on the server and will be cleared from memory when you close this dialog."
          onClose={() => setOneTimeCodes(null)}
        >
          {oneTimeCodes && (
            <div className="space-y-4">
              <div className="max-h-60 overflow-y-auto rounded-lg border border-slate-200 bg-slate-50 p-3 font-mono text-xs text-slate-800">
                {oneTimeCodes.codes.map((code) => (
                  <div key={code} className="py-0.5">
                    {code}
                  </div>
                ))}
              </div>
              <div className="flex flex-wrap items-center justify-end gap-2">
                <button
                  type="button"
                  onClick={() => {
                    void navigator.clipboard?.writeText(oneTimeCodes.codes.join("\n"));
                    setCopiedCodes(true);
                  }}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs font-medium text-slate-700 hover:bg-slate-50"
                >
                  <Copy className="h-3.5 w-3.5" aria-hidden="true" />
                  {copiedCodes ? "Copied" : "Copy codes"}
                </button>
                <button
                  type="button"
                  onClick={downloadPrintableCsv}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-sky-600 px-3.5 py-2 text-xs font-medium text-white hover:bg-sky-700"
                >
                  <Download className="h-3.5 w-3.5" aria-hidden="true" />
                  Download CSV
                </button>
              </div>
            </div>
          )}
        </Modal>

        <ConfirmDialog
          open={voucherToRevoke !== null}
          title="Revoke voucher?"
          description={`Voucher ${voucherToRevoke?.code_hint || ""} will be permanently disabled and cannot be redeemed.`}
          confirmLabel="Revoke voucher"
          variant="danger"
          loading={revokingVoucher}
          onConfirm={() => void confirmRevokeVoucher()}
          onCancel={() => setVoucherToRevoke(null)}
        />

        <EditPackageModal
          key={editingPackage?.id || "none"}
          pkg={editingPackage}
          profiles={profiles}
          onClose={() => setEditingPackage(null)}
          onUpdated={(updated) => {
            setPackages((prev) =>
              prev.map((item) => (item.id === updated.id ? updated : item))
            );
            setNotice(`Updated package "${updated.name}" (v${updated.version}).`);
          }}
        />

        <SnapshotInspectorModal
          snapshot={activeSnapshot}
          onClose={() => setActiveSnapshot(null)}
        />
      </div>
    </PermissionGate>
  );
}
