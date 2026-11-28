"use client";

import type { ReactNode } from "react";

import { EmptyState, PageHeader, PermissionGate, StatusBadge } from "@/components/ui";

export interface ModuleScaffoldProps {
  title: string;
  description: string;
  milestone: string;
  requiredAnyPermissions?: string[];
  icon?: ReactNode;
  details: string;
}

export function ModuleScaffold({
  title,
  description,
  milestone,
  requiredAnyPermissions,
  icon,
  details,
}: ModuleScaffoldProps) {
  return (
    <PermissionGate anyOf={requiredAnyPermissions} showForbidden>
      <div className="space-y-6">
        <PageHeader
          eyebrow={milestone}
          title={title}
          description={description}
          actions={<StatusBadge label={`Scheduled: ${milestone}`} tone="info" />}
        />
        <EmptyState
          icon={icon}
          title={`${title} workspace ready for integration`}
          description={details}
        />
      </div>
    </PermissionGate>
  );
}
