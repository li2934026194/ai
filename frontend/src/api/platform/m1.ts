import { platReq } from "./transport";

export const m1Api = {
  listFaqs: () => platReq<{ items: any[] }>("GET", "/m1/faqs"),
  upsertFaq: (data: {
    sku: string;
    pain_points: string[];
    faq_pairs: Array<{ q: string; a: string }>;
  }) => platReq<any>("POST", "/m1/faqs", { data }),
  listSessions: (params?: { is_mock?: boolean; status?: string }) =>
    platReq<{ items: any[] }>("GET", "/m1/sessions", {
      params: params
        ? {
            is_mock: params.is_mock === undefined ? undefined : String(params.is_mock),
            status: params.status,
          }
        : undefined,
    }),
  replySession: (sessionId: string, reply: string) =>
    platReq<any>("POST", `/m1/sessions/${sessionId}/reply`, { data: { reply } }),
  simulateInquiry: (sku: string, question: string) =>
    platReq<{
      session_id: string;
      suggested_reply: string;
      matched_q?: string;
      confidence?: number;
      handoff_required?: boolean;
    }>("POST", "/m1/simulator/ask", {
      data: { sku, question },
    }),
  listAftersales: (status?: string) =>
    platReq<{ items: any[] }>("GET", "/m1/aftersales", {
      params: status ? { status } : undefined,
    }),
  createAftersales: (data: {
    sku: string;
    order_ref: string;
    platform: string;
    issue_type: string;
    refund_usd: number;
    evidence_note: string;
  }) => platReq<any>("POST", "/m1/aftersales", { data }),
  decideAftersales: (ticketId: string, decision: "APPROVED" | "REJECTED", note: string) =>
    platReq<any>("POST", `/m1/aftersales/${ticketId}/decide`, { data: { decision, note } }),
};
