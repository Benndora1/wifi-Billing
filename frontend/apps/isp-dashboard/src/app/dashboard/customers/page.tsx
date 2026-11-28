"use client";

import { Users } from "lucide-react";

import { ModuleScaffold } from "@/components/layout/module-placeholder";

export default function CustomersPage() {
  return (
    <ModuleScaffold
      title="Customers"
      description="Manage ISP subscribers, contact details, and PPPoE/Hotspot network accounts."
      milestone="M12.4"
      requiredAnyPermissions={["customers.read", "customers.manage"]}
      icon={<Users className="h-5 w-5" aria-hidden="true" />}
      details="Customer directory, contacts, and network account provisioning will connect to /api/v1/customers in M12.4."
    />
  );
}
