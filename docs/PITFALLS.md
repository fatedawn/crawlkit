# 踩坑清单

每一条都是实际卡住过的，按「症状 → 真因 → 解法」写。

---

## 1. `permission_denied` / `observation_required`

**症状**：`bsk navigate` 或 `evaluate` 直接被拒。
**真因**：`navigate` / `evaluate` 都是 shared-tab 动作，必须带 `cooperate sync` 当场签发的 `context_id` + `observation_id`。
**解法**：每个动作前先 `sync()`，不要复用上一次的 pair。`BskEngine` 里所有动作都走这条路。

---

## 2. observation 只能用一次

**症状**：`The strict observation changed before this action`，重试几次偶发成功。
**真因**：页面 frame 一变，签发的 observation 立即失效。轮播、懒加载、广告位都会触发。
**解法**：不缓存 observation；失败退避给到 1.5s 起、每次 +0.8s（1.0s 太短，实测失败大多出在这里）。`evaluate` 默认重试 6 次。

---

## 3. 共享 tab 被导航走后，整齐的 404

**症状**：跑完网页检索，再跑 Discourse 检索，`/search.json` 一律 404。
**真因**：`auth` 通道复用同一个浏览器 tab。网页检索 `goto` 到 Bing 之后，相对路径 `fetch("/search.json")` 是相对**当前页面**的，于是打到了 `bing.com/search.json`。
**解法**：`fetch_json` 非 200 时先查 `location.href` 是否还在本站域内，不在就先导航回 `base_url + cf_url` 再重试。见 `_on_origin()` / `_goto_origin()`。

---

## 4. CF 挑战在后台 tab 会被节流

**症状**：`Just a moment...` 连续 403，refresh 三轮都过不去。
**真因**：`--no-focus` 打开的 tab 在后台，Chrome 会节流计时器，CF 的 JS 挑战能拖到 20 秒以上；原来只等 8×1.3s≈10s，永远差一点。
**解法**：轮询放宽到 16 轮（≈21s）。仍然不行就说明会话本身脏了——换新会话。

---

## 5. 脏会话：`data/.bsk_session` 里的 id 还在，但那个 tab 已经废了

**症状**：同一个 id，昨天能跑，今天全 403。
**真因**：`.bsk_session` 只存 session id，不校验对应 tab 是否还停在目标站、clearance 是否还有效。
**解法**：`rm data/.bsk_session`，让 `ensure()` 开新会话。**这是排查顺序里的第二步**，比读日志快。

---

## 6. 页面内 fetch 跨域必失败

**症状**：`TypeError: Failed to fetch`，被 catch 成 `ERR:...`。
**真因**：同源策略。在 `duckduckgo.com` 里 fetch `html.duckduckgo.com` 也一样被拒。
**解法**：要读别的站的 HTML 只能先 `goto` 过去再读 `document.documentElement.outerHTML`。网页检索的 auth 分支因此走「导航」而不是「页面内 fetch」。

---

## 7. DDG 匿名 202

**症状**：`web(anon) HTTP 202`。
**真因**：DDG 对脚本流量的反爬，返回一个空壳页而不是结果。
**解法**：没有绕的价值。`--mode auth` 走 Bing；Bing 在真实浏览器里 HTML 就有结果。

---

## 8. Bing 结果是 `ck/a` 跳转壳

**症状**：解析出来的 url 全是 `https://www.bing.com/ck/a?...`。
**真因**：两层。① 真地址在 `u=a1<base64url>` 参数里；② HTML 里 `&` 被转义成 `&amp;`，不还原就取不到 `u`。
**解法**：先 `href.replace("&amp;", "&")`，再解析 `u`，`a1` 前缀后面 base64url 解码。

---

## 9. Discourse `tags` 有两种形态

**症状**：`tags` 字段偶尔把整条帖子撑爆或抛异常。
**真因**：不同端点返回 `["a","b"]` 或 `[{"id":1,"name":"a"}]`。
**解法**：`_tags()` 同时吃两种。

---

## 10. `/search.json` 的 `page` 参数无效

**症状**：翻页翻出来的结果和第一页一模一样。
**真因**：Discourse 的搜索端点不接受 `page`，服务端忽略。
**解法**：只取首页；要更多结果换关键词。别浪费时间做分页循环。

---

## 11. 分类 id 混淆

**症状**：按分类抓取时 404。
**真因**：把 `topic_count`（134020、291920、20923）当成 category id 拼 URL。
**解法**：真实 id 是另一组：`develop 4 / gossip 11 / resource 14 / news 34 / welfare 36 / credit 106`。

---

## 12. `html_to_text` 剥标签导致链接丢失

**症状**：26 个仓库被统计成 12 个。
**真因**：直接 `re.sub(r"<[^>]+>", "", html)` 会把 `<a href="...">` 整个吃掉。
**解法**：先把 `<a href>` 换成 ` [url] `、`<img src>` 换成 ` [img:url] `，再剥剩下的标签。

---

## 13. `[img:URL]` 污染域名统计

**症状**：图床、头像 CDN 的域名混进「公益站」列表。
**真因**：`html_to_text` 保留了图片地址，域名规则会把它们也抓出来。
**解法**：`extract` 前先 `IMG_MARK.sub(" ", text)` 剔除。

---

## 14. `ignore` 列表形同摆设

**症状**：写了 `ignore: [github.com/sponsors]`，`sponsors/foo` 照样进库。
**真因**：比较对象是「模板产出」（`sponsors/foo`）或「原始匹配」（`https://github.com/sponsors/foo`），而 ignore 里写的是裸域名，字面前缀永远对不上。
**解法**：两边都归一化（剥 scheme、剥 `www.`、去尾斜杠），并且对原始匹配和模板产出各判一次。

---

## 15. `HttpEngine` 缺 `fetch_many` 会让 http 站崩掉

**症状**：`AttributeError: 'HttpEngine' object has no attribute 'fetch_many'`。
**真因**：`collector` 只按登录态引擎的接口写，匿名引擎少实现一个方法。
**解法**：`HttpEngine.fetch_many()` 串行逐条取，返回结构与 bsk 对齐（`{"s":200,"b":...}`）。

---

## 16. `engine_opts` 拼错键名被静默忽略

**症状**：改了 `cf_every` 没生效，查半天。
**真因**：未知键被 `**kwargs` 吞掉。
**解法**：`build_engine()` 校验键名，拼错直接 `SystemExit` 并列出可用键。故意做成硬失败。

---

## 17. GitHub 匿名额度是按出口 IP 共享的

**症状**：`403 rate limit exceeded`，明明自己没请求几次。
**真因**：匿名 60 次/小时（搜索 10 次/分钟）按 IP 计，机房出口被同 IP 的所有人一起吃。
**解法**：`export GITHUB_TOKEN=...`；或 enrich 走 `ungh.cc`（免鉴权），只有拿不到时才回落到官方 API。

---

## 18. ungh 拿不到 star，HTML 兜底也拿不到

**症状**：`repo_meta` 里 star 为 0 或空。
**真因**：`ungh.cc` 对部分仓库无数据；GitHub 新版仓库页把 star 塞在 React JSON 里，`<meta description>` 里没有。
**解法**：接受三级降级的结果差异，报告里对拿不到元数据的仓库标注「未取到」，而不是显示 0 star 误导读者。
