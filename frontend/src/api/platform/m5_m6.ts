import { platReq } from "./transport";

export const m5M6Api = {
  getForecast: (sku: string, route_code?: string, objective_mode?: string) =>
    platReq<any>("GET", `/supply/forecast/${encodeURIComponent(sku)}`, {
      params: { route_code, objective_mode },
    }),
  runSandbox: (data: any) => platReq<any>("POST", "/supply/sandbox", { data }),
  listApplies: () => platReq<{ items: any[] }>("GET", "/supply/applies"),
  createApply: (data: {
    sku: string;
    route_code: string;
    objective_mode: string;
    qty_propose: number;
  }) => platReq<any>("POST", "/supply/applies", { data }),
  submitApply: (applyId: string) => platReq<any>("POST", `/supply/applies/${applyId}/submit`),
  approveApply: (applyId: string) => platReq<any>("POST", `/supply/applies/${applyId}/approve`),
  rejectApply: (applyId: string, reason: string) =>
    platReq<any>("POST", `/supply/applies/${applyId}/reject`, { data: { reason } }),
  listPos: () => platReq<{ items: any[] }>("GET", "/supply/pos"),
  shipPo: (poId: string) => platReq<any>("POST", `/supply/pos/${poId}/ship`),
  receivePo: (poId: string, receive_qty: number, defect_qty: number) =>
    platReq<any>("POST", `/supply/pos/${poId}/receive`, {
      data: { receive_qty, defect_qty },
    }),
  cancelPo: (poId: string, reason: string) =>
    platReq<any>("POST", `/supply/pos/${poId}/cancel`, { data: { reason } }),
  listAlerts: () => platReq<{ items: any[] }>("GET", "/supply/alerts"),
  scanAlerts: () => platReq<{ created: number }>("POST", "/supply/alerts/scan"),
  ackAlert: (alertId: string) => platReq<any>("POST", `/supply/alerts/${alertId}/ack`),
  importSalesCsv: (csv_text: string, filename = "") =>
    platReq<{ imported: number; errors: any[] }>("POST", "/supply/sales-history/import-csv", {
      data: { csv_text, filename },
    }),
  updateSkuSupplyParams: (
    sku: string,
    data: { moq: number; pack_size: number; lead_time_days: number }
  ) => platReq<any>("PATCH", `/supply/sku-params/${encodeURIComponent(sku)}`, { data }),
  listWeeklyReviews: () => platReq<{ items: any[] }>("GET", "/supply/weekly-reviews"),
  createWeeklyReview: (week_label: string, summary_text: string) =>
    platReq<any>("POST", "/supply/weekly-reviews", { data: { week_label, summary_text } }),
};
