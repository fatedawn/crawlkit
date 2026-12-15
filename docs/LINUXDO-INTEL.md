# linux.do 一手情报（来自 L 站抓取 + 人工实测）

> 来源：2026-12-10 用 crawlkit/bsk 抓 L 站 167 帖全文后的实测整理（原笔记归档于本机
> Obsidian：`D:\Note\02-资料笔记\LINUXDO-白嫖情报与开源项目-2026-12-10.md`）。
> 本文件是仓库内的**可持续维护版**：域名/识别方法可长期参考，具体 key 是时效数据、
> 几小时就被吊销，不写死进抽取规则。
>
> 抓取方法可复现：`crawlkit run -s linuxdo --days 3 --max-topics 150`（详见 linuxdo-intel 技能）。

## 一、识别方法（写进 extract 规则的部分）

- **免费 key 常见形态**：`sk-proj-*`（OpenAI 项目 key）、`sk-*` 通用、`Bearer <30+字符>`。
  帖子里常把 key 做一层 **base64** 再贴（`base64_scan: true` 已开）。
- **CDK 领取链接**：`https://cdk.linux.do/receive/<uuid>`（需 L 站登录、先到先得）。
- **公益站**：帖里「公益」两字后面跟的域名，多半就是公益站地址（extract 有 `charity` 规则）。
- **找免费资源的关键词**：api key / 免费额度 / 兑换码 / 送 key / 公益 / 白嫖 /
  github 开源 / 自荐（linuxdo.yaml 的 search 兜底已内置）。

## 二、公益站生态（本次实测，仍要复查存活）

| 站点 | 特征 |
|---|---|
| `zz.7myz.cn` | L 站登录送 5 额度，可用 GPT-6.2 Astra |
| `l0veyou.com` | gpt-image2 永久 0 LDC 不限次；muse-spark-1.3 百万上下文 |
| `grok-heavy.878.indevs.in` | fable5 分组（opus5），注册码在帖 |
| `plan.pmcat.top` | 胖猫 PM-Plan |
| `api.luminaai.dpdns.org` | 0910 |
| `ace.godsagent.com` | godsagent-ace |
| `api.681346.xyz` | 免注册直连，quick 号池 |
| `hub.oaifree.com` + `s2api.top` | 每日 Astra 额度 |
| `coarena.ai` | DeepSeek V4.1 Flash 免费用（时点性，复查） |

## 三、官方额度（最稳）

- Dahl Inference：注册送 1 亿 token，不绑卡
- Google AI Studio 免费层（gemini-3.8-flash 等）
- NVIDIA NIM：免费调 MiniMax-M3.1 / GLM-5.3-Flash
- Cloudflare Workers AI：每天 1 万 Neurons
- 更多见本机笔记归档。

## 四、开源项目（热度 Top，被多帖引用过）

- `lucaslus/LinDo`（L 站安卓/PC 客户端）
- `tianma-if/edgeever`（开源笔记，3.4k★）
- `chemmhi/FishAgent`（闲鱼智能管理）
- `ZiChuanLan/freebie-radar`（白嫖资源雷达，100+ 源）
- `q75511/infinall-proxy`（infinall.ai 反代成 OpenAI API）
- 抓取当下会拿到实时列表，本文件只作历史参考。

## 五、风险

共享 key 几小时被 revoke；公益站可能一天关站；「不降智分组」本身说明默认有降智；
CDK 一条只能领一次。面向用户时**实测命中的 key 再回报**，不要只看文本存在。
