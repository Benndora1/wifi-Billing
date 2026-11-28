"use client";

import { CreditCard } from "lucide-react";

import { ModuleScaffold } from "@/components/layout/module-placeholder";

export default function PaymentsPage() {
  return (
    <ModuleScaffold
      title="Payments & M-Pesa"
      description="Inspect Safaricom M-Pesa transactions, gateway accounts, allocations, and refunds."
      milestone="M12.5"
      requiredAnyPermissions={["payments.read", "payments.manage"]}
      icon={<CreditCard className="h-5 w-5" aria-hidden="true" />}
      details="M-Pesa payment ledger, STK push initiation, allocations, and manual reconciliation will connect to /api/v1/payments in M12.5."
    />
  );
}
