"use client";

import { BarChart3 } from "lucide-react";

import { ModuleScaffold } from "@/components/layout/module-placeholder";

export default function ReportsPage() {
  return (
    <ModuleScaffold
      title="Reports & Analytics"
      description="Track subscriber growth, M-Pesa revenue trends, and operational SLA summaries."
      milestone="M12.3"
      requiredAnyPermissions={["ops.read", "payments.read", "tenants.read"]}
      icon={<BarChart3 className="h-5 w-5" aria-hidden="true" />}
      details="Executive summaries and time-series charts will integrate with existing operational summary APIs in M12.3 and dedicated analytics aggregation endpoints once authorized."
    />
  );
}
