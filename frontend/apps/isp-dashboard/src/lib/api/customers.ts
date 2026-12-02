import type {
  Customer,
  CustomerContact,
  CustomerContactCreatePayload,
  CustomerCreatePayload,
  NetworkAccount,
  NetworkAccountCreatePayload,
  RadiusAccountSyncPayload,
  RadiusAccountSyncResult,
} from "@wiflow/types";

import { apiRequest, type ApiResult } from "@/lib/api-client";

export function listCustomers(): Promise<ApiResult<Customer[]>> {
  return apiRequest<Customer[]>("/api/v1/customers");
}

export function createCustomer(payload: CustomerCreatePayload): Promise<ApiResult<Customer>> {
  return apiRequest<Customer>("/api/v1/customers", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function listCustomerContacts(customerId: string): Promise<ApiResult<CustomerContact[]>> {
  return apiRequest<CustomerContact[]>(`/api/v1/customers/${customerId}/contacts`);
}

export function addCustomerContact(
  customerId: string,
  payload: CustomerContactCreatePayload
): Promise<ApiResult<CustomerContact>> {
  return apiRequest<CustomerContact>(`/api/v1/customers/${customerId}/contacts`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function listCustomerNetworkAccounts(
  customerId: string
): Promise<ApiResult<NetworkAccount[]>> {
  return apiRequest<NetworkAccount[]>(`/api/v1/customers/${customerId}/network-accounts`);
}

export function createCustomerNetworkAccount(
  customerId: string,
  payload: NetworkAccountCreatePayload
): Promise<ApiResult<NetworkAccount>> {
  return apiRequest<NetworkAccount>(`/api/v1/customers/${customerId}/network-accounts`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function syncRadiusAccount(
  accountId: string,
  payload: RadiusAccountSyncPayload
): Promise<ApiResult<RadiusAccountSyncResult>> {
  return apiRequest<RadiusAccountSyncResult>(`/api/v1/radius/accounts/${accountId}/sync`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}
