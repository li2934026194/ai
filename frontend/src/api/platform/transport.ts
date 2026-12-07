import axios from "axios";
import { getApiActorState, httpClient, M7ApiError, type ApiEnvelope } from "@/api/client";

export async function platReq<T>(
  method: "GET" | "POST" | "PUT" | "PATCH" | "DELETE",
  path: string,
  options?: { data?: unknown; params?: Record<string, string | number | undefined> }
): Promise<T> {
  const { orgId } = getApiActorState();
  const url = `/api/v1/orgs/${encodeURIComponent(orgId)}${path}`;
  try {
    const resp = await httpClient.request<ApiEnvelope<T>>({
      method,
      url,
      data: options?.data,
      params: options?.params,
    });
    const body = resp.data;
    if (body && body.code && body.code !== "OK") {
      throw new M7ApiError(body.code, body.message, resp.status, body.data);
    }
    return body.data;
  } catch (err) {
    if (err instanceof M7ApiError) throw err;
    if (axios.isAxiosError(err) && err.response) {
      const payload = err.response.data as Partial<ApiEnvelope> | undefined;
      throw new M7ApiError(
        payload?.code || `HTTP-${err.response.status}`,
        payload?.message || err.message,
        err.response.status,
        payload?.data ?? null
      );
    }
    throw new M7ApiError("NETWORK_ERROR", (err as Error)?.message || "网络请求失败", 0);
  }
}
