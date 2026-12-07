import { platReq } from "./transport";

export const m0Api = {
  listShops: () => platReq<{ items: any[] }>("GET", "/m0/shops"),
  createShop: (data: {
    shop_code: string;
    name: string;
    platform: string;
    currency: string;
    credential_mask?: string;
    is_mock: boolean;
  }) => platReq<any>("POST", "/m0/shops", { data }),
  syncShop: (shopId: string) => platReq<any>("POST", `/m0/shops/${shopId}/sync`),
  listFxRates: () => platReq<{ items: any[] }>("GET", "/m0/fx-rates"),
  listProducts: () => platReq<{ items: any[] }>("GET", "/m0/products"),
  upsertProduct: (data: any) => platReq<any>("POST", "/m0/products", { data }),
  getLedger: () =>
    platReq<{ orders: any[]; quotes: any[]; cost_requests: any[] }>("GET", "/m0/ledger"),
  proposeCost: (data: { sku: string; new_cost_usd: number; reason: string }) =>
    platReq<any>("POST", "/m0/cost-requests", { data }),
  decideCost: (reqId: string, decision: "APPROVED" | "REJECTED") =>
    platReq<any>("POST", `/m0/cost-requests/${reqId}/decide`, { data: { decision } }),
  listInventory: () => platReq<{ items: any[] }>("GET", "/m0/inventory"),
  submitStocktake: (data: {
    warehouse_code: string;
    sku: string;
    counted_qty: number;
    reason: string;
  }) => platReq<any>("POST", "/m0/inventory/stocktake", { data }),
  importOrdersCsv: (csv_text: string, filename = "", source_type = "auto") =>
    platReq<any>("POST", "/m0/orders/import-csv", { data: { csv_text, filename, source_type } }),
};
