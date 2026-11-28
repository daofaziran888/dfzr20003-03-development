# 非遗手工艺传承工作台

手工艺传承人、学徒和技艺保护专员共同管理技艺图谱、传承档案与作品认证，确保每一项非遗技艺有完整的师徒传承与作品记录。

这是一个前后端分离的管理平台：前端 Vue 3 + Vite + TypeScript，后端 FastAPI（Python）。
两边各自独立启动，前端 dev server 已关掉自动打开页面，启动后按终端打印的地址手工打开。

## 目录结构

```text
.
├── frontend/                 Vue 3 + Vite + TypeScript 前端
│   ├── src/views/WorkbenchView.vue|tsx  全部模块共享工作台
│   ├── src/data/modules.ts              18个业务模块配置
│   ├── src/api/              统一请求封装
│   └── vite.config.ts        dev server 配置（open: false）
├── backend/                  FastAPI（Python） 后端
│   ├── app/routers/resource.py  通用查询/导出/登记/动作接口
│   ├── app/services/<key>.py    每个模块独立领域逻辑
│   ├── app/services/base.py     共享服务骨架
│   └── app/store.py          内存数据仓库与示例数据
├── .gitignore
└── docker-compose.yml
```

## 启动

### 后端

```bash
cd backend
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
./run.sh
```

健康检查：`curl http://127.0.0.1:8000/api/health`

### 前端

```bash
cd frontend
npm ci
npm run dev
```

前端默认监听 `http://127.0.0.1:5173/`，dev server 不会自动打开浏览器，
需要自己访问。`/api` 由 vite 代理到后端 `http://127.0.0.1:8000`。

## 业务模块

| 模块 | 目录 | 业务对象 | 主要字段 |
| --- | --- | --- | --- |
| 技艺分类 | `craft_category` | 技艺门类 | 门类名称、所属级别、申报批次 |
| 传承人档案 | `artisan` | 传承人 | 姓名、技艺方向、传承谱系 |
| 学徒培养 | `apprentice` | 学徒 | 学徒姓名、拜师日期、学习阶段 |
| 技艺图谱 | `skill_card` | 技艺卡片 | 技艺名称、工艺流程、核心原料 |
| 原材料管理 | `raw_material` | 原料批次 | 原料名称、产地来源、采购日期 |
| 工具器械 | `tooling` | 工具 | 工具名称、制作材质、维护周期 |
| 传习所管理 | `workshop` | 传习所 | 场所名称、所在地区、容纳人数 |
| 培训方案 | `training_plan` | 培训计划 | 课程名称、授课师傅、培训周期 |
| 作品创作 | `creation_work` | 作品 | 作品名称、所用技艺、创作周期 |
| 作品认证 | `authentication` | 认证（版本化证书） | 认证类型、评审专家、认证日期、证书版本、当前在用版本 |
| 参展出借 | `loan_contract` | 出借合同 | 办理编号、借展展览、锁定证书编号、暂停回执编号 |
| 暂停回执 | `suspension_receipt` | 认证暂停回执 | 回执编号、异议事由、暂停状态、替代证书编号 |
| 展览策划 | `exhibition` | 展览活动 | 展览主题、展出地点、展期起止 |
| 资助经费 | `grant_fund` | 经费申请 | 申请项目、资助来源、获批金额 |
| 田野调查 | `field_survey` | 调查记录 | 调查地点、调查日期、访谈对象 |
| 数字化采集 | `digitization` | 数字资源 | 资源类型、采集设备、分辨率规格 |
| 出版成果 | `publication` | 出版物 | 出版物名称、编著者、出版社 |
| 知识产权 | `ip_right` | 权属登记 | 权利类型、权利人、登记日期 |
| 传承评估 | `evaluation` | 评估报告 | 评估对象、评估周期、评分结果 |
| 濒危抢救 | `emer_rescue` | 抢救项目 | 濒危等级、抢救方案、实施团队 |

## 约定

- 全部模块共享`frontend/src/views/WorkbenchView.vue|tsx`和一套资源路由。
- 每个模块仍保留独立`backend/app/services/<模块>.py`；纯前端保留
  `frontend/src/domain/<模块>.ts`，用于承载真实业务差异并维持36题位容量。
- 列表接口统一返回 `{ items, total, page, size }`，动作接口统一返回 `{ ok, message }`。
- 状态流转只允许在 `app/services` 里改，路由层不做业务判断。

## 签发异议与参展出借

作品认证在「签发 / 撤回」之外新增**签发异议处理**，并支撑作品创作页办理参展出借：

- 认证状态：`草稿 → 待确认 → 已确认（已签发）→ 已暂停 / 更正中 → 已确认（换发）/ 已退回`，
  另有 `已撤回`。「提出异议」只对已签发证书生效，并出具一张**认证暂停回执**（`suspension_receipt`）。
- 馆方送来的展签更正件以新版本登记（`报送更正`），状态停在 `更正中`；
  **没有评审盖章结论的更正件不能作为已签发证书**，`出具更正结论` 必须填写结论。
- 同一作品 + 同一认证类型在同一时点只有一个 `current` 版本可用于新出借；
  盖章换发后旧版本让位、暂停回执解除并记录替代证书编号。
- 出借合同（`loan_contract`）流程：`已受理（办理编号，未签约）→ 已签约 → 已交付 → 已完结`，
  另可 `退回受理单`。签约时调用 `GET /api/lending/works/{id}/signability`
  核对暂停回执与当前证书，通过后把证书编号/版本快照锁进合同。
- 暂停、更正中（异议路径）、已退回、已撤回均不可新出借签约；
  已交付合同按当时版本留痕，证书后续暂停/换发/撤回/退回更正件都不改变历史合同，
  可凭旧证书号通过 `GET /api/lending/loans/{id}/verification` 核验。
- 签约、版本切换等写操作在 `store.lock` 下串行执行，并发异议与并发签约不会产生矛盾快照。
- 演示数据：`POST /api/cross/authentication/seed-objection-demo`
  生成「异议暂停 → 更正件 → 盖章结论 → 新证书」完整链路（幂等）。

领域：应用开发
子方向：web前端
