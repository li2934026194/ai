from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth_rbac import ROLE_PERMISSIONS, hash_password
from app.modules.m8_org.models import M8ApprovalPolicy, M8RoleDefinition, M8UserAccount


async def seed_m8_org_data(session: AsyncSession, org_id: str) -> None:
    # 4. M8 组织与权限种子（9角色 / 演示账号 / 审批流规则）
    role_meta = [
        ("approver", "主管 / 审批人", "M0-M8 跨模块审批、选品过会、补货/售后/内容终审"),
        ("creator", "内容创作 / 审核人员", "M7 文案/主图/短视频/A+ 创作、合规模拟与导出"),
        ("manager", "大屏浏览者 / 管理者", "全平台组织管理、店铺授权与全局经营大盘"),
        ("planner", "驾驶舱设计者 / 业务运营", "M0/M1/M2/M5/M6 日常运营、需求预测与补货草拟"),
        ("selector", "选品研究员", "M4 新品导入、5 维评分测算与提交过会"),
        ("bi_analyst", "数据分析 / BI 人员", "M2 BI 财务广告与 M3 竞品舆情监控分析"),
        ("warehouse", "采购 / 仓库 / 物流人员", "M0 仓储盘点与 M6 采购单收货质检"),
        ("cs", "客服", "M1 买家咨询回复与售后退款建单"),
        ("mock_buyer", "测试买家", "M1 买家咨询模拟器联调验证"),
    ]
    for rcode, rname, rdesc in role_meta:
        if not await session.get(M8RoleDefinition, rcode):
            session.add(
                M8RoleDefinition(
                    role_code=rcode,
                    display_name=rname,
                    description=rdesc,
                    permissions_json=sorted(ROLE_PERMISSIONS.get(rcode, set())),
                )
            )

    user_seeds = [
        ("usr_approver", "陈主管", "approver", "chen@crosspilot.ai"),
        ("usr_creator", "林设计", "creator", "lin@crosspilot.ai"),
        ("usr_manager", "王总监", "manager", "wang@crosspilot.ai"),
        ("usr_planner", "张运营", "planner", "zhang@crosspilot.ai"),
        ("usr_selector", "吴选品", "selector", "wu@crosspilot.ai"),
        ("usr_analyst", "周分析", "bi_analyst", "zhou@crosspilot.ai"),
        ("usr_warehouse", "赵仓管", "warehouse", "zhao@crosspilot.ai"),
        ("usr_cs", "李客服", "cs", "li@crosspilot.ai"),
        ("usr_buyer", "测试买家", "mock_buyer", "buyer@crosspilot.ai"),
    ]
    default_pw_hash = hash_password("crosspilot123")
    for uid, uname, urole, uemail in user_seeds:
        full_uid = f"{uid}_{org_id}" if org_id != "org_demo" else uid
        existing_u = await session.get(M8UserAccount, full_uid)
        if not existing_u:
            session.add(
                M8UserAccount(
                    user_id=full_uid,
                    org_id=org_id,
                    display_name=uname,
                    role_code=urole,
                    email=uemail,
                    password_hash=default_pw_hash,
                    allowed_shop_ids_json=[],
                    is_active=True,
                )
            )
        elif not existing_u.password_hash:
            existing_u.password_hash = default_pw_hash

    policy_seeds = [
        ("pol_m4_sel", "M4", "新品选品过会审批", "预估毛利率 >= 18% 且综合分 >= 75", "SUPERVISOR", True),
        ("pol_m0_cost", "M0", "商品采购成本调价审批", "调价幅度 > 5% 须财务或主管复核", "FINANCE", True),
        ("pol_m6_rep", "M6", "补货采购申请审批", "单批采购金额 >= ¥5,000 须主管审批", "SUPERVISOR", True),
        ("pol_m7_pub", "M7", "上架内容交付审批", "5 项合规门禁全绿 + 提交人与审批人分离", "SUPERVISOR", True),
        ("pol_m1_ref", "M1", "售后退款工单审批", "退款金额 > $15 须客服主管/财务复核", "FINANCE", True),
    ]
    for pid, mod, pname, rule, approle, sod in policy_seeds:
        full_pid = f"{pid}_{org_id}"
        if not await session.get(M8ApprovalPolicy, full_pid):
            session.add(
                M8ApprovalPolicy(
                    policy_id=full_pid,
                    org_id=org_id,
                    module=mod,
                    name=pname,
                    threshold_rule=rule,
                    approver_role=approle,
                    enforce_sod=sod,
                    is_enabled=True,
                )
            )

