import { homeApi } from "./platform/home";
import { m0Api } from "./platform/m0";
import { m1Api } from "./platform/m1";
import { m2M3Api } from "./platform/m2_m3";
import { m4Api } from "./platform/m4";
import { m5M6Api } from "./platform/m5_m6";
import { m8Api } from "./platform/m8";
export { homeApi, m0Api, m1Api, m2M3Api, m4Api, m5M6Api, m8Api };
export const platformApi = { ...homeApi, ...m0Api, ...m1Api, ...m2M3Api, ...m4Api, ...m5M6Api, ...m8Api };
