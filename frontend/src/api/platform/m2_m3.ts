import { platReq } from "./transport";

export const m2M3Api = {
  getM2Overview: (params?: { include_mock?: boolean; shop_id?: string }) =>
    platReq<any>("GET", "/m2/overview", {
      params: params
        ? {
            include_mock: params.include_mock === undefined ? undefined : String(params.include_mock),
            shop_id: params.shop_id || undefined,
          }
        : undefined,
    }),
  getDesignerLayout: () =>
    platReq<{ draft_layout: any[]; published_layout: any[] | null; version: number }>(
      "GET",
      "/m2/designer/layout"
    ),
  saveDesignerLayout: (
    cards: Array<{ card_id: string; title: string; metric_key: string }>,
    version: number
  ) => platReq<{ version: number; draft_layout: any[] }>("PUT", "/m2/designer/layout", { data: { cards, version } }),
  publishDesignerLayout: () =>
    platReq<{ version: number; published_layout: any[] }>("POST", "/m2/designer/publish"),
  getDesignerCards: () =>
    platReq<{ cards: Array<{ card_id: string; title: string; metric_key: string; value: number }> }>(
      "GET",
      "/m2/designer/cards"
    ),
  listAds: () => platReq<{ items: any[] }>("GET", "/m2/ads"),
  createAd: (data: {
    sku: string;
    platform: string;
    campaign_name: string;
    daily_budget_usd: number;
  }) => platReq<any>("POST", "/m2/ads", { data }),
  adjustAd: (campaignId: string, daily_budget_usd: number, status: "ACTIVE" | "PAUSED") =>
    platReq<any>("POST", `/m2/ads/${campaignId}/adjust`, {
      data: { daily_budget_usd, status },
    }),
  listCompetitors: () => platReq<{ items: any[] }>("GET", "/m3/competitors"),
  createCompetitor: (data: {
    sku: string;
    competitor_brand: string;
    asin_or_ref: string;
    price_usd: number;
    rating: number;
    bsr_rank: number;
  }) => platReq<any>("POST", "/m3/competitors", { data }),
  updateCompetitor: (
    watchId: string,
    data: { price_usd: number; rating: number; bsr_rank: number; negative_topics?: string[] }
  ) => platReq<any>("PATCH", `/m3/competitors/${watchId}`, { data }),
  askBiAssistant: (question: string, include_mock = false) =>
    platReq<{
      answer: string;
      lineage_sources: string[];
      metrics: any;
      open_alerts_count: number;
      pending_applies_count: number;
    }>("POST", "/m3/ask", { data: { question, include_mock } }),
};
