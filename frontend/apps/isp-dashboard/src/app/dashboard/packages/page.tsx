"use client";

import { Package } from "lucide-react";

import { ModuleScaffold } from "@/components/layout/module-placeholder";

export default function PackagesPage() {
  return (
    <ModuleScaffold
      title="Packages & Vouchers"
      description="Configure bandwidth profiles, internet packages, and prepaid voucher batches."
      milestone="M12.4"
      requiredAnyPermissions={[
        "packages.read",
        "packages.manage",
        "vouchers.read",
        "vouchers.manage",
      ]}
      icon={<Package className="h-5 w-5" aria-hidden="true" />}
      details="Bandwidth profiles, internet packages, snapshots, and voucher batch management will connect to /api/v1/internet-packages and /api/v1/vouchers in M12.4."
    />
  );
}
