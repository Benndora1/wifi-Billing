import type {
  BandwidthProfile,
  BandwidthProfileCreatePayload,
  BandwidthProfileUpdatePayload,
  InternetPackage,
  InternetPackageCreatePayload,
  InternetPackageUpdatePayload,
  PackageSnapshot,
} from "@wiflow/types";

import { apiRequest, type ApiResult } from "@/lib/api-client";

export function listBandwidthProfiles(): Promise<ApiResult<BandwidthProfile[]>> {
  return apiRequest<BandwidthProfile[]>("/api/v1/bandwidth-profiles");
}

export function createBandwidthProfile(
  payload: BandwidthProfileCreatePayload
): Promise<ApiResult<BandwidthProfile>> {
  return apiRequest<BandwidthProfile>("/api/v1/bandwidth-profiles", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function updateBandwidthProfile(
  profileId: string,
  payload: BandwidthProfileUpdatePayload
): Promise<ApiResult<BandwidthProfile>> {
  return apiRequest<BandwidthProfile>(`/api/v1/bandwidth-profiles/${profileId}`, {
    method: "PATCH",
    body: JSON.stringify(payload),
  });
}

export function listInternetPackages(): Promise<ApiResult<InternetPackage[]>> {
  return apiRequest<InternetPackage[]>("/api/v1/internet-packages");
}

export function createInternetPackage(
  payload: InternetPackageCreatePayload
): Promise<ApiResult<InternetPackage>> {
  return apiRequest<InternetPackage>("/api/v1/internet-packages", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function updateInternetPackage(
  packageId: string,
  payload: InternetPackageUpdatePayload
): Promise<ApiResult<InternetPackage>> {
  return apiRequest<InternetPackage>(`/api/v1/internet-packages/${packageId}`, {
    method: "PATCH",
    body: JSON.stringify(payload),
  });
}

export function createPackageSnapshot(
  packageId: string
): Promise<ApiResult<PackageSnapshot>> {
  return apiRequest<PackageSnapshot>(`/api/v1/internet-packages/${packageId}/snapshots`, {
    method: "POST",
  });
}

export function getPackageSnapshot(
  snapshotId: string
): Promise<ApiResult<PackageSnapshot>> {
  return apiRequest<PackageSnapshot>(`/api/v1/internet-packages/snapshots/${snapshotId}`);
}
