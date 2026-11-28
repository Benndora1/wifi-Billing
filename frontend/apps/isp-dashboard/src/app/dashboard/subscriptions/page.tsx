"use client";

import { Repeat } from "lucide-react";

import { ModuleScaffold } from "@/components/layout/module-placeholder";

export default function SubscriptionsPage() {
  return (
    <ModuleScaffold
      title="Subscriptions"
      description="Monitor active, suspended, and expired subscriber plans and provisioning jobs."
      milestone="M12.5"
      requiredAnyPermissions={["subscriptions.read", "subscriptions.manage"]}
      icon={<Repeat className="h-5 w-5" aria-hidden="true" />}
      details="Subscription lifecycle controls, provisioning job retries, and disconnect attempts will connect to /api/v1/subscriptions in M12.5."
    />
  );
}
