import { platReq } from "./transport";

export const m4Api = {
  listCandidates: () => platReq<{ items: any[] }>("GET", "/m4/candidates"),
  importCandidate: (data: {
    sku: string;
    name: string;
    category: string;
    source_channel: string;
    source_nature?: string;
    fulfillment_mode?: string;
    ip_risk_note?: string;
    target_price_usd: number;
    est_cost_rmb: number;
    est_shipping_rmb: number;
  }) => platReq<any>("POST", "/m4/candidates", { data }),
  importCandidatesCsv: (csv_text: string, filename = "", source_nature = "internal_live") =>
    platReq<any>("POST", "/m4/candidates/import-csv", {
      data: { csv_text, filename, source_nature },
    }),
  evaluateCandidate: (candidateId: string, data: any) =>
    platReq<any>("POST", `/m4/candidates/${candidateId}/evaluate`, { data }),
  decideCandidate: (
    candidateId: string,
    decision: "APPROVED" | "REJECTED",
    note: string,
    trigger_m7_draft = false
  ) =>
    platReq<any>("POST", `/m4/candidates/${candidateId}/decide`, {
      data: { decision, note, trigger_m7_draft },
    }),
};
