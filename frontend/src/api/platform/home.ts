import { platReq } from "./transport";

export const homeApi = {
  getHomeWorkbench: () =>
    platReq<{
      kpis: {
        active_skus: number;
        connected_shops: number;
        gmv_usd: number;
        open_alerts: number;
        pending_replenish: number;
        pending_aftersales: number;
      };
      todos: Array<{ id: string; module: string; title: string; desc: string; route: string }>;
    }>("GET", "/home/workbench"),
};
