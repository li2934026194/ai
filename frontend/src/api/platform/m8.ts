import { platReq } from "./transport";
import { httpClient, type ApiEnvelope } from "@/api/client";

export const m8Api = {
  authLogin: async (org_id: string, user_id: string, password: string) => {
    const resp = await httpClient.post<ApiEnvelope<any>>("/api/v1/auth/login", {
      org_id,
      user_id,
      password,
    });
    const result = resp.data.data;
    sessionStorage.setItem("crosspilot_access_token", result.access_token);
    return result;
  },
  listUsers: () => platReq<{ items: any[] }>("GET", "/m8/users"),
  createUser: (data: {
    user_id: string;
    display_name: string;
    role_code: string;
    email: string;
    password?: string;
    allowed_shop_ids?: string[];
  }) => platReq<any>("POST", "/m8/users", { data }),
  updateUser: (
    userId: string,
    role_code: string,
    is_active: boolean,
    allowed_shop_ids?: string[]
  ) =>
    platReq<any>("PUT", `/m8/users/${userId}`, {
      data: { role_code, is_active, allowed_shop_ids },
    }),
  listRoles: () => platReq<{ items: any[] }>("GET", "/m8/roles"),
  listPolicies: () => platReq<{ items: any[] }>("GET", "/m8/policies"),
  togglePolicy: (policyId: string, is_enabled: boolean, enforce_sod: boolean) =>
    platReq<any>("POST", `/m8/policies/${policyId}/toggle`, {
      data: { is_enabled, enforce_sod },
    }),
  listAudits: (module?: string) =>
    platReq<{ items: any[] }>("GET", "/m8/audits", { params: { module } }),
};
