"use client";

import { Radio } from "lucide-react";

import { ModuleScaffold } from "@/components/layout/module-placeholder";

export default function NetworkPage() {
  return (
    <ModuleScaffold
      title="Network & Routers"
      description="Monitor MikroTik RouterOS devices, network sites, and active FreeRADIUS sessions."
      milestone="M12.6"
      requiredAnyPermissions={[
        "network.routers.read",
        "network.routers.manage",
        "ops.read",
      ]}
      icon={<Radio className="h-5 w-5" aria-hidden="true" />}
      details="Router fleet health, live diagnostics, network sites, and FreeRADIUS session monitoring will connect to /api/v1/routers, /api/v1/ops/network/*, and /api/v1/network/sessions in M12.6."
    />
  );
}
