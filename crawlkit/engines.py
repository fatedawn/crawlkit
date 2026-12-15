# -*- coding: utf-8 -*-
"""抓取引擎：把「取一个 URL 的 JSON」这件事抽象出来。

两个后端：
- BskEngine  在已登录的真实浏览器里执行 fetch()。TLS 指纹、cookie、CF clearance
              全是真的，是穿过 Cloudflare 的可靠通道。代价是每 12 次左右要回
              一个 HTML 页刷新 clearance，且每次调用有进程开销。
- HttpEngine 直接 urllib。快、无依赖，适合不需要登录态和 CF 的站。

引擎只负责「取数据」，不认识业务；业务在 collector.py。
"""
from __future__ import annotations

import json
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")


class EngineError(RuntimeError):
    pass


def _log(msg: str) -> None:
    print(msg, file=sys.stderr, flush=True)


class BskEngine:
    """通过 bsk CLI 在已登录浏览器里发请求。

    调用姿势（踩过的坑，别改）：
      1. cooperate sync 拿 context_id + 顶层 observation_id；
      2. evaluate 必须同时带 --context 与 --observation，且 observation 只能用一次；
      3. 页面 frame 一变 context 立即失效 —— sync 必须每次重做，不能缓存。
    """

    def __init__(self, base_url: str, session: str | None = None, scope: str = "crawlkit",
                 binary: str = "bsk", cf_every: int = 12, cf_url: str = "/latest",
                 min_interval: float = 1.6, retry: int = 2, retry_wait: float = 2.5,
                 state_file: Path | None = None, own_scope: bool = True):
        self.base_url = base_url.rstrip("/")
        self.session = session or None
        self.scope = scope
        self.binary = binary
        self.cf_every = max(1, int(cf_every))
        self.cf_url = cf_url or "/latest"
        self.min_interval = float(min_interval)
        self.retry = int(retry)
        self.retry_wait = float(retry_wait)
        # 会话状态按 scope 分开存：多个站点/多个源并发时不能共用一个文件，
        # 否则后写的覆盖先写的，下次启动接管到别人的会话。
        self.state_file = state_file or (
            Path(__file__).resolve().parent.parent / "data" / f".bsk_session_{scope}")
        # own_scope=True 时只复用/接管自己 scope 的会话，不去抢别的进程正在用的 tab。
        # 这条是踩出来的：crawlkit 曾无条件接管「唯一一个会话」，
        # 而那个会话正卡在 VOXI 结账页（用户在用），结果每抓一次就失败一次。
        self.own_scope = bool(own_scope)
        self._req_count = 0
        self._last_call = 0.0

    # ---------- 进程层 ----------
    def _raw(self, args: list[str], timeout: int = 90) -> tuple[str, str, int]:
        try:
            p = subprocess.run([self.binary] + args, capture_output=True, text=True,
                               encoding="utf-8", errors="replace", timeout=timeout)
        except FileNotFoundError:
            raise EngineError("找不到 bsk 命令，先确认 `bsk --version` 能跑")
        except subprocess.TimeoutExpired:
            raise EngineError(f"bsk 调用超时 ({timeout}s): {' '.join(args[:2])}")
        return p.stdout or "", p.stderr or "", p.returncode

    def _json(self, args: list[str], timeout: int = 90) -> object:
        out, err, rc = self._raw(args, timeout)
        for cand in (out, out + err):
            cand = cand.strip()
            if not cand:
                continue
            try:
                return json.loads(cand)
            except Exception:
                continue
        raise EngineError(f"bsk 输出不是 JSON (rc={rc})\n"
                          f"stdout={out[:300]}\nstderr={err[:300]}")

    # ---------- 会话 ----------
    def _live_sessions(self) -> list[dict]:
        try:
            data = self._json(["session", "list", "--json"])
        except EngineError:
            return []
        return data if isinstance(data, list) else []

    def _remember(self, sid: str) -> None:
        try:
            self.state_file.parent.mkdir(parents=True, exist_ok=True)
            self.state_file.write_text(sid, encoding="utf-8")
        except OSError:
            pass

    @staticmethod
    def _scope_of(sess: dict) -> str:
        """从 bsk session list 的条目里取 scope。

        bsk 把 scope 放在 controller.project（界面显示用）里；
        取不到时返回空串，当作「不是我的」——宁可新开一个窗口，
        也不去抢别人的 tab。
        """
        c = sess.get("controller") or {}
        return str(c.get("project") or sess.get("scope") or "")

    def _recall(self) -> str | None:
        try:
            sid = self.state_file.read_text(encoding="utf-8").strip()
            return sid or None
        except OSError:
            return None

    def ensure(self) -> str:
        """保证有一个可用会话，返回 session id。优先复用，其次现开。

        复用规则（顺序即优先级）：
        1. 显式传入的 session
        2. 上次记下的、且仍活着的 session
        3. 自己 scope 下唯一的活会话（上一进程留下的，接管它）
        4. 都没有 → 新开一个

        关键：绝不接管「别的 scope」的会话。别的进程可能正用着那个 tab
        （比如用户在结账页），接管过来会把别人的页面导航走、也会因为
        页面 frame 忙而 sync 失败。
        """
        live = self._live_sessions()
        ids = {s.get("session_id") for s in live}
        for cand in (self.session, self._recall()):
            if cand and cand in ids:
                self.session = cand
                self._remember(cand)
                return cand

        mine = [s for s in live if self._scope_of(s) == self.scope] if self.own_scope else live
        if len(mine) == 1:
            self.session = mine[0]["session_id"]
            self._remember(self.session)
            _log(f"[bsk] 接管本 scope({self.scope}) 的会话 {self.session}")
            return self.session

        _log(f"[bsk] 启动会话 {self.base_url}{self.cf_url}（scope={self.scope}）")
        try:
            self._json(["open", self.base_url + self.cf_url, "--scope", self.scope,
                        "--no-focus", "--json", "--timeout-ms", "25000"], timeout=150)
        except EngineError as e:
            raise EngineError(f"无法打开浏览器会话，确认 Edge 开着且 BrowserSkill 扩展连着：{e}")
        live = self._live_sessions()
        if not live:
            raise EngineError("bsk open 后仍无活跃会话")
        newest = max(live, key=lambda s: s.get("created_at_ms") or 0)
        self.session = newest["session_id"]
        self._remember(self.session)
        return self.session

    # ---------- 执行 ----------
    def sync(self, tries: int = 4) -> tuple[str, str]:
        last = ""
        for i in range(tries):
            try:
                d = self._json(["cooperate", "sync", "--session", self.ensure(), "--json"])
                if isinstance(d, dict):
                    ctx = d.get("context_id")
                    obs = d.get("observation_id") or (d.get("observation") or {}).get("observation_id")
                    if ctx and obs:
                        return ctx, obs
                    # bsk 0.7：busy frame 会要求先 cooperate wait 再 sync，
                    # 直接重试 sync 永远等不到恢复。检测到该提示就先 wait。
                    hint = str(d.get("hint") or "")
                    if "cooperate wait" in hint or "busy frame" in hint or \
                       d.get("reason") == "cooperation_sync_required":
                        last = f"busy frame ({d.get('message', '')[:80]})"
                        self._cooperate_wait()
                        continue
                    last = f"sync 缺字段: {list(d.keys())}"
            except EngineError as e:
                last = str(e)
            time.sleep(1.0)
        raise EngineError(f"cooperate sync 失败: {last}")

    def _cooperate_wait(self, wait_s: float = 8.0) -> None:
        """busy frame 时先等它恢复。cooperate wait 是只读的，不会误动作。"""
        try:
            self._json(["cooperate", "wait", "--session", self.ensure(), "--json"],
                       timeout=int(wait_s) + 10)
        except EngineError:
            pass
        time.sleep(2.0)


    def _drop_session(self) -> None:
        """关掉当前会话并清除记忆，让下次 ensure 新开一个。

        场景：evaluate 反复遇到 busy frame（页面 frame 卡死不响应），
        cooperate wait 也等不到恢复。知乎这种页挂久了 tab 状态会烂，
        与其一直耗在坏 tab 上，不如关掉重开 —— cookie 在 profile 里，
        登录态不丢（微博、知乎都验证过）。
        """
        sid = self.session
        if sid:
            try:
                self._json(["close", "--session", sid], timeout=30)
            except Exception:
                pass
        self.session = None
        try:
            self.state_file.unlink(missing_ok=True)
        except OSError:
            pass

    def evaluate(self, js: str, tries: int = 6, timeout: int = 60):
        last = ""
        busy_streak = 0
        for attempt in range(tries):
            try:
                ctx, obs = self.sync()
                d = self._json(["evaluate", js, "--session", self.session,
                                "--context", ctx, "--observation", obs,
                                "--json", "--timeout", f"{timeout}s"], timeout=timeout + 30)
                if isinstance(d, dict) and d.get("ok"):
                    return d.get("value")
                last = str((d or {}).get("message") or (d or {}).get("code") or d)
            except EngineError as e:
                last = str(e)
            # 连续多次 busy/不响应：tab 已烂，重开会话换一个干净的，
            # 而不是在坏 tab 上反复等。
            if "busy" in last.lower() or "not responding" in last.lower() or \
               "frame changed" in last.lower():
                busy_streak += 1
                if busy_streak >= 3 and self.own_scope:
                    _log(f"[bsk] 会话 {self.session} 连续 busy，关掉重开")
                    self._drop_session()
                    self.ensure()
                    busy_streak = 0
                    continue
            # sync 与 evaluate 之间页面还在动就会 "frame changed" / "observation changed"，
            # 退避得给够，1.0s 太短（实测 6.7% 失败率都来自这里）
            time.sleep(1.5 + attempt * 0.8)
        raise EngineError(f"evaluate 失败: {last}")

    # ---------- Cloudflare ----------
    def goto(self, path: str) -> None:
        """把当前 tab 导航到某个地址（同 tab，不新开窗口）。

        页面内 fetch 受同源策略限制：跨域站点（比如在 duckduckgo.com 上
        请求 html.duckduckgo.com）会直接 Failed to fetch。要读别的站的
        HTML，只能先导航过去再读 DOM。
        """
        url = path if path.startswith("http") else self.base_url + path
        ctx, obs = self.sync()
        self._json(["navigate", url, "--session", self.ensure(), "--context", ctx,
                    "--observation", obs, "--json"], timeout=90)

    def html(self, timeout: int = 45) -> str:
        v = self.evaluate("document.documentElement.outerHTML", timeout=timeout)
        return v if isinstance(v, str) else ""

    def refresh(self) -> None:
        """回一个 HTML 页让 CF 重新下发 clearance。

        坑：navigate 也是 shared-tab 动作，必须带 sync 出来的 context + observation，
        否则 bsk 直接 permission_denied —— 这一步漏了，403 永远修不好。
        """
        try:
            ctx, obs = self.sync()
            self._json(["navigate", self.base_url + self.cf_url,
                        "--session", self.ensure(), "--context", ctx,
                        "--observation", obs, "--json"], timeout=90)
        except EngineError as e:
            _log(f"[cf] 刷新 clearance 失败（继续）: {e}")
            return
        # 挑战页要等 CF 的 JS 跑完，title 从 "Just a moment..." 变掉才算过。
        # 后台 tab（--no-focus）会被 Chrome 节流计时器，挑战能拖到 20 秒以上，
        # 所以轮询给到 16 轮而不是 8 轮 —— 少等这一下，后面全是 403 重试。
        for i in range(16):
            time.sleep(1.3)
            try:
                t = self.evaluate("document.title", tries=1)
            except EngineError:
                continue
            # 第 0 轮不看结果：页面可能还没开始渲染，title 本来就是空的
            if i >= 1 and (not t or "just a moment" not in str(t).lower()):
                return
        _log("[cf] 挑战页仍未通过，继续尝试下一步")

    def _pace(self) -> None:
        wait = self.min_interval - (time.time() - self._last_call)
        if wait > 0:
            time.sleep(wait)
        self._last_call = time.time()

    def _bump(self) -> None:
        self._req_count += 1
        if self.cf_every and self._req_count % self.cf_every == 0:
            _log(f"[cf] 已 {self._req_count} 次请求，回刷新 clearance")
            self.refresh()

    def _on_origin(self) -> bool:
        """当前 tab 还在本站吗。

        共享 tab 是双刃剑：省掉开窗开销，但任何一次导航（比如网页检索跳到
        Bing）都会让后面的相对路径 fetch 打到别的域，表现为整齐的 404。
        查不到就当作在本站，别因为一次 evaluate 失败乱导航。
        """
        try:
            href = self.evaluate("location.href", tries=2, timeout=20)
        except EngineError:
            return True
        if not isinstance(href, str):
            return True
        return urllib.parse.urlparse(self.base_url).netloc in href

    def _goto_origin(self) -> None:
        """把 tab 拉回 base_url（跨域导航之后的自愈动作）。"""
        try:
            ctx, obs = self.sync()
            self._json(["navigate", self.base_url + self.cf_url, "--session", self.ensure(),
                        "--context", ctx, "--observation", obs, "--json"], timeout=90)
            time.sleep(1.0)
        except EngineError as e:
            _log(f"[bsk] 回站失败（继续）: {e}")

    def fetch_json(self, path: str):
        """GET path 并解析 JSON。403 / 挑战页自动刷新，429 长退避。"""
        self._pace()
        js = ("fetch(%s).then(async r=>({s:r.status,"
              "b:r.status===200?await r.json():await r.text()}))" % json.dumps(path))
        last = ""
        tries = self.retry + 1
        for attempt in range(tries):
            v = self.evaluate(js)
            status = (v or {}).get("s") if isinstance(v, dict) else None
            if status == 200 and isinstance(v, dict) and "b" in v:
                self._bump()
                return v["b"]
            if status == 429:
                wait = 15 * (attempt + 1)
                _log(f"[cf] {path} 429 限速，退避 {wait}s（{attempt + 1}/{tries}）")
                time.sleep(wait)
                continue
            body = str((v or {}).get("b") or (v or ""))[:120]
            last = f"status={status} {body}"
            _log(f"[cf] {path} {last} → 刷新 clearance 后重试（{attempt + 1}/{tries}）")
            if not self._on_origin():
                _log(f"[bsk] tab 不在 {self.base_url}（被别的检索导航走了）→ 先回站")
                self._goto_origin()
            self.refresh()
            time.sleep(self.retry_wait)
        raise EngineError(f"{path} 抓取失败: {last}")

    def fetch_many(self, paths: list[str], inner: int = 4, timeout: int = 120) -> list[dict]:
        """一次 evaluate 并发取多条 JSON，返回与 paths 等长的 [{s,b}]。

        为什么要有这个：单条要一次 sync + 一次 evaluate，实测 17 秒/条；
        把 8 条塞进一个 Promise.all，摊掉的正是 bsk 的进程启动与 observation
        排他开销。页面内并发上限用 inner 控制 —— 别开太大，L 站会按突发流量判可疑。
        """
        if not paths:
            return []
        self._pace()
        js = ("(async()=>{const P=%s,C=%d,out=[];"
              "for(let i=0;i<P.length;i+=C){const c=P.slice(i,i+C);"
              "out.push(...await Promise.all(c.map(p=>fetch(p)"
              ".then(async r=>({s:r.status,b:r.status===200?await r.json():null}))"
              ".catch(e=>({s:-1,b:null})))));}"
              "return out;})()" % (json.dumps(paths), max(1, int(inner))))
        last = ""
        for attempt in range(self.retry + 1):
            try:
                res = self.evaluate(js, timeout=timeout)
            except EngineError as e:
                last = str(e)
                _log(f"[cf] 批量取 {len(paths)} 条失败（{attempt + 1}/{self.retry + 1}）: {last}")
                time.sleep(self.retry_wait)
                continue
            if not isinstance(res, list) or len(res) != len(paths):
                last = f"返回长度异常: {type(res).__name__} {len(res) if isinstance(res, list) else '-'}"
                _log(f"[cf] {last}")
                time.sleep(self.retry_wait)
                continue
            got = sum(1 for v in res if isinstance(v, dict) and v.get("s") == 200)
            if got == 0:
                # 整批 403：多半是 clearance 掉了，刷新后重来
                last = f"整批失败 status={[(v or {}).get('s') if isinstance(v, dict) else v for v in res][:4]}"
                _log(f"[cf] 批量 {len(paths)} 条 {last} → 刷新 clearance")
                self.refresh()
                time.sleep(self.retry_wait)
                continue
            for _ in range(got):
                self._req_count += 1
            # 批量不能逐条判 refresh：那样每批 8 条都会撞一次 12 的倍数，
            # 等于每批都付一次 10 秒的挑战页等待（实测把速度拖到 31 秒/条）。
            if self.cf_every and self._req_count >= self.cf_every:
                _log(f"[cf] 累计 {self._req_count} 条请求，回刷新 clearance")
                self._req_count = 0
                self.refresh()
            return res
        raise EngineError(f"批量取 {len(paths)} 条失败: {last}")


class HttpEngine:
    """纯 HTTP 后端。带最小间隔与重试，够用来抓公开的 Discourse/API。"""

    def __init__(self, base_url: str, ua: str = UA, min_interval: float = 1.0,
                 retry: int = 2, retry_wait: float = 2.0, timeout: int = 40):
        self.base_url = base_url.rstrip("/")
        self.ua = ua
        self.min_interval = float(min_interval)
        self.retry = int(retry)
        self.retry_wait = float(retry_wait)
        self.timeout = int(timeout)
        self._last_call = 0.0
        self._req_count = 0

    def refresh(self) -> None:
        return None

    def ensure(self):
        """接口对齐用：纯 HTTP 没有会话要建立，直接返回自己。"""
        return self

    def _pace(self) -> None:
        wait = self.min_interval - (time.time() - self._last_call)
        if wait > 0:
            time.sleep(wait)
        self._last_call = time.time()

    def fetch_json(self, path: str):
        url = path if path.startswith("http") else self.base_url + path
        last = ""
        for attempt in range(self.retry + 1):
            self._pace()
            req = urllib.request.Request(url, headers={
                "User-Agent": self.ua,
                "Accept": "application/json",
            })
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as r:
                    self._req_count += 1
                    return json.load(r)
            except Exception as e:
                last = str(e)
                _log(f"[http] {url} 失败: {e} 重试 {attempt + 1}/{self.retry}")
                time.sleep(self.retry_wait)
        raise EngineError(f"{url} 抓取失败: {last}")

    def fetch_many(self, paths: list[str], inner: int = 4, timeout: int = 120) -> list[dict]:
        """HTTP 后端没有页面内并发，串行取即可 —— 但接口要和 bsk 对齐，
        否则 collector 在 engine: http 的站上会 AttributeError。"""
        out = []
        for p in paths:
            try:
                out.append({"s": 200, "b": self.fetch_json(p)})
            except EngineError:
                out.append({"s": -1, "b": None})
        return out


_BSK_OPTS = {"session", "scope", "binary", "cf_every", "cf_url",
             "min_interval", "retry", "retry_wait", "state_file"}
_HTTP_OPTS = {"ua", "min_interval", "retry", "retry_wait", "timeout"}

# 对外把「登录态 / 匿名」讲成人话，内部还是这两个后端。
MODE_ALIAS = {"auth": "bsk", "anon": "http", "auto": "auto",
              "bsk": "bsk", "http": "http", "": "auto"}


def probe_anon(base_url: str, path: str = "/latest.json", timeout: float = 8.0) -> tuple[bool, str]:
    """匿名探一次：能不能不经浏览器、不带 cookie 拿到 JSON。

    只做一次短超时的 GET，不重试不睡眠 —— 这是 auto 模式的判据，
    失败就升登录态，不要在这里烧时间。返回 (是否可用, 说明)。
    """
    url = base_url.rstrip("/") + (path if path.startswith("/") else "/" + path)
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            head = r.read(2048)
            ctype = (r.headers.get("Content-Type") or "").lower()
            low = head[:400].lower()
            if r.status != 200:
                return False, f"HTTP {r.status}"
            if b"just a moment" in low or b"<html" in low[:80]:
                return False, "被挑战页拦截（需要登录态）"
            if "json" not in ctype and not head.lstrip().startswith(b"{"):
                return False, f"不是 JSON（{ctype or '无 Content-Type'}）"
            return True, "200 JSON"
    except urllib.error.HTTPError as e:
        return False, f"HTTP {e.code}"
    except Exception as e:  # 超时 / DNS / TLS 都归到这里，反正匿名不可用
        return False, f"{type(e).__name__}: {e}"


class AutoEngine:
    """先匿名试一次，不行再起浏览器。对外接口与两个引擎一致。

    为什么不让用户自己选：同一个站，今天 open、明天上 CF 是常态；
    而「能匿名就别开浏览器」省掉的是每条约 1.2s 的进程开销。
    """

    def __init__(self, prof: dict):
        self.prof = prof
        self.base_url = prof["base_url"]
        self.probe_path = str(prof.get("probe_path") or "/latest.json")
        self.anon_timeout = float(prof.get("probe_timeout") or 8)
        self._engine = None
        self.mode = None          # 实际选中的 "anon" / "auth"

    def ensure(self):
        if self._engine is not None:
            return self
        ok, why = probe_anon(self.base_url, self.probe_path, self.anon_timeout)
        if ok:
            _log(f"[engine] 匿名通道可用（{why}），不开浏览器")
            self.mode = "anon"
            self._engine = build_engine(self.prof, mode="http")
        else:
            _log(f"[engine] 匿名不可用（{why}）→ 升登录态")
            self.mode = "auth"
            self._engine = build_engine(self.prof, mode="bsk")
            try:
                self._engine.ensure()
            except EngineError as e:
                raise EngineError(
                    f"匿名与登录态都不可用。匿名: {why}；登录态: {e}\n"
                    f"检查：Edge 是否开着、BrowserSkill 扩展是否连着、目标站是否已登录")
        return self

    # ---- 委托 ----
    def fetch_json(self, path: str):
        self.ensure()
        return self._engine.fetch_json(path)

    def fetch_many(self, paths: list[str], inner: int = 4, timeout: int = 120):
        self.ensure()
        fn = getattr(self._engine, "fetch_many", None)
        if fn is None:                      # HttpEngine 没有批量，退化成串行
            return [{"s": 200, "b": self._engine.fetch_json(p)} for p in paths]
        return fn(paths, inner=inner, timeout=timeout)

    def refresh(self):
        if self._engine is None:
            return None
        return self._engine.refresh()

    def evaluate(self, js: str, tries: int = 4, timeout: int = 60):
        """只有登录态后端支持页面内执行；匿名态调用会明确报错。"""
        self.ensure()
        fn = getattr(self._engine, "evaluate", None)
        if fn is None:
            raise EngineError("当前是匿名通道，不支持页面内执行（用 --mode auth）")
        return fn(js, tries=tries, timeout=timeout)

    def goto(self, path: str) -> None:
        self.ensure()
        fn = getattr(self._engine, "goto", None)
        if fn is None:
            raise EngineError("当前是匿名通道，不支持导航（用 --mode auth）")
        return fn(path)

    def html(self, timeout: int = 45) -> str:
        self.ensure()
        fn = getattr(self._engine, "html", None)
        if fn is None:
            raise EngineError("当前是匿名通道，不支持读 DOM（用 --mode auth）")
        return fn(timeout=timeout)


def build_engine(prof: dict, mode: str | None = None):
    """按 mode 或 profile 的 engine 字段建引擎。

    mode 取值（命令行 --mode 优先）：auth=登录态浏览器 / anon=纯 HTTP / auto=先探后选。
    engine_opts 里的键必须与目标引擎的参数名一致（拼错会直接报出来，
    比静默 TypeError 好排查）。cf: {...} 嵌套写法也支持。

    scope 缺省时按站点名派生（如 ck-weibo-hot）：每个站一个独立会话，
    互不导航、互不覆盖状态文件。
    """
    raw = (mode or prof.get("engine") or "auto").lower()
    kind = MODE_ALIAS.get(raw)
    if kind is None:
        raise SystemExit(f"未知引擎: {raw}（支持 auth / anon / auto，或 bsk / http）")
    if kind == "auto":
        return AutoEngine(prof)
    opts = dict(prof.get("engine_opts") or {})
    opts.update(dict(opts.pop("cf", None) or {}))
    allowed = _BSK_OPTS if kind == "bsk" else _HTTP_OPTS
    bad = set(opts) - allowed
    if bad:
        raise SystemExit(f"{prof.get('name')}: engine_opts 里有 {kind} 不认识的键 {sorted(bad)}，"
                         f"可用: {sorted(allowed)}")
    if kind == "bsk" and not opts.get("scope"):
        opts["scope"] = "ck-" + str(prof.get("name") or "site")[:20]
    engine = BskEngine(prof["base_url"], **opts) if kind == "bsk" else HttpEngine(prof["base_url"], **opts)
    engine.kind = "auth" if kind == "bsk" else "anon"
    return engine
