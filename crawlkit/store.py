# -*- coding: utf-8 -*-
"""SQLite 存储：增量落库，重复跑不重复抓。

两张表：
- topics   每条帖子一行（含正文），主键 (site, id)，重复抓覆盖更新
- entities 从正文里抠出来的实体（key / 兑换码 / 仓库 / 域名），
           主键 (site, kind, norm, topic_id)，同一帖同一值只存一次
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

SCHEMA = """
CREATE TABLE IF NOT EXISTS topics (
    site        TEXT NOT NULL,
    id          INTEGER NOT NULL,
    title       TEXT,
    created_at  TEXT,
    views       INTEGER,
    replies     INTEGER,
    likes       INTEGER,
    cat         TEXT,
    slug        TEXT,
    tags        TEXT,
    body        TEXT,
    body_len    INTEGER,
    fetched_at  TEXT,
    PRIMARY KEY (site, id)
);

CREATE TABLE IF NOT EXISTS entities (
    site        TEXT NOT NULL,
    kind        TEXT NOT NULL,
    value       TEXT NOT NULL,
    norm        TEXT NOT NULL,
    topic_id    INTEGER,
    topic_title TEXT,
    seen_at     TEXT,
    PRIMARY KEY (site, kind, norm, topic_id)
);

-- 仓库的"官方档案"：从 GitHub API 补来的描述/热度/活跃度。
-- 和 entities 分开存：一个仓库可能被多个帖子提到，档案只有一份。
CREATE TABLE IF NOT EXISTS repo_meta (
    site        TEXT NOT NULL,
    repo        TEXT NOT NULL,
    full_name   TEXT,
    description TEXT,
    stars       INTEGER,
    forks       INTEGER,
    language    TEXT,
    pushed_at   TEXT,
    created_at  TEXT,
    archived    INTEGER,
    homepage    TEXT,
    topics      TEXT,
    license     TEXT,
    err         TEXT,
    fetched_at  TEXT,
    PRIMARY KEY (site, repo)
);

CREATE INDEX IF NOT EXISTS idx_entities_kind ON entities (site, kind);
CREATE INDEX IF NOT EXISTS idx_topics_created ON topics (site, created_at);

-- 检索结果单独存：它可能来自 GitHub / 搜索引擎，没有 topic id，
-- 也可能被多次检索重复命中，所以主键是 (site, provider, url)。
CREATE TABLE IF NOT EXISTS hits (
    site        TEXT NOT NULL,
    provider    TEXT NOT NULL,
    url         TEXT NOT NULL,
    title       TEXT,
    snippet     TEXT,
    created_at  TEXT,
    query       TEXT,
    meta        TEXT,
    fetched_at  TEXT,
    PRIMARY KEY (site, provider, url)
);

CREATE INDEX IF NOT EXISTS idx_hits_provider ON hits (site, provider);
"""


class Store:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.path))
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    def close(self) -> None:
        try:
            self.conn.commit()
            self.conn.close()
        except Exception:
            pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    # ---------- topics ----------
    def upsert_topic(self, rec: dict) -> None:
        self.conn.execute(
            """INSERT INTO topics
               (site,id,title,created_at,views,replies,likes,cat,slug,tags,body,body_len,fetched_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(site,id) DO UPDATE SET
                 title=COALESCE(excluded.title, topics.title),
                 created_at=COALESCE(excluded.created_at, topics.created_at),
                 views=COALESCE(excluded.views, topics.views),
                 replies=COALESCE(excluded.replies, topics.replies),
                 likes=COALESCE(excluded.likes, topics.likes),
                 cat=COALESCE(excluded.cat, topics.cat),
                 slug=COALESCE(excluded.slug, topics.slug),
                 tags=COALESCE(excluded.tags, topics.tags),
                 body=COALESCE(excluded.body, topics.body),
                 body_len=COALESCE(excluded.body_len, topics.body_len),
                 fetched_at=excluded.fetched_at""",
            (rec.get("site"), rec.get("id"), rec.get("title"), rec.get("created_at"),
             rec.get("views"), rec.get("replies"), rec.get("likes"), rec.get("cat"),
             rec.get("slug"), rec.get("tags"), rec.get("body"), rec.get("body_len"),
             rec.get("fetched_at")))

    def has_body(self, site: str, tid: int) -> bool:
        cur = self.conn.execute(
            "SELECT body_len FROM topics WHERE site=? AND id=? AND body_len>0", (site, tid))
        return cur.fetchone() is not None

    def topics(self, site: str, days: int | None = None, with_body_only: bool = False) -> list[sqlite3.Row]:
        sql = "SELECT * FROM topics WHERE site=?"
        args: list = [site]
        if with_body_only:
            sql += " AND body_len>0"
        if days:
            sql += " AND created_at >= datetime('now', ?)"
            args.append(f"-{int(days)} days")
        sql += " ORDER BY created_at DESC"
        return list(self.conn.execute(sql, args))

    def pending_detail(self, site: str, days: int | None = None, limit: int | None = None) -> list[int]:
        rows = self.topics(site, days)
        out = [r["id"] for r in rows if not (r["body_len"] or 0)]
        return out[:limit] if limit else out

    # ---------- entities ----------
    def upsert_entity(self, site: str, kind: str, value: str, norm: str,
                      topic_id: int, topic_title: str, seen_at: str) -> None:
        self.conn.execute(
            """INSERT INTO entities (site,kind,value,norm,topic_id,topic_title,seen_at)
               VALUES (?,?,?,?,?,?,?)
               ON CONFLICT(site,kind,norm,topic_id) DO UPDATE SET
                 value=excluded.value, seen_at=excluded.seen_at""",
            (site, kind, value, norm, topic_id, topic_title, seen_at))

    def entities(self, site: str, kind: str | None = None) -> list[sqlite3.Row]:
        if kind:
            return list(self.conn.execute(
                "SELECT * FROM entities WHERE site=? AND kind=? ORDER BY topic_id DESC",
                (site, kind)))
        return list(self.conn.execute(
            "SELECT * FROM entities WHERE site=? ORDER BY kind, topic_id DESC", (site,)))

    def clear_entities(self, site: str) -> None:
        self.conn.execute("DELETE FROM entities WHERE site=?", (site,))

    # ---------- repo_meta ----------
    def upsert_repo_meta(self, site: str, rec: dict) -> None:
        self.conn.execute(
            """INSERT INTO repo_meta
               (site,repo,full_name,description,stars,forks,language,pushed_at,
                created_at,archived,homepage,topics,license,err,fetched_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(site,repo) DO UPDATE SET
                 full_name=excluded.full_name, description=excluded.description,
                 stars=excluded.stars, forks=excluded.forks, language=excluded.language,
                 pushed_at=excluded.pushed_at, created_at=excluded.created_at,
                 archived=excluded.archived, homepage=excluded.homepage,
                 topics=excluded.topics, license=excluded.license,
                 err=excluded.err, fetched_at=excluded.fetched_at""",
            (site, rec.get("repo"), rec.get("full_name"), rec.get("description"),
             rec.get("stars"), rec.get("forks"), rec.get("language"), rec.get("pushed_at"),
             rec.get("created_at"), rec.get("archived"), rec.get("homepage"),
             rec.get("topics"), rec.get("license"), rec.get("err"), rec.get("fetched_at")))

    def repo_meta_map(self, site: str) -> dict[str, sqlite3.Row]:
        return {r["repo"]: r for r in
                self.conn.execute("SELECT * FROM repo_meta WHERE site=?", (site,))}

    def known_repos(self, site: str) -> list[str]:
        """已抓过档案的仓库名（小写），用来跳过重复请求、省 GitHub 限额。"""
        return [r["repo"] for r in
                self.conn.execute("SELECT repo FROM repo_meta WHERE site=?", (site,))]

    def commit(self) -> None:
        self.conn.commit()

    # ---------- hits（检索结果） ----------
    def upsert_hit(self, site: str, hit: dict, query: str = "") -> None:
        self.conn.execute(
            """INSERT INTO hits (site,provider,url,title,snippet,created_at,query,meta,fetched_at)
               VALUES (?,?,?,?,?,?,?,?,?)
               ON CONFLICT(site,provider,url) DO UPDATE SET
                 title=excluded.title, snippet=excluded.snippet,
                 created_at=COALESCE(excluded.created_at, hits.created_at),
                 query=excluded.query, meta=excluded.meta, fetched_at=excluded.fetched_at""",
            (site, hit.get("provider") or "web", hit.get("url") or "",
             hit.get("title"), hit.get("snippet"), hit.get("created_at"), query,
             json.dumps(hit.get("meta") or {}, ensure_ascii=False), _now()))

    def hits(self, site: str, provider: str | None = None) -> list[sqlite3.Row]:
        if provider:
            return list(self.conn.execute(
                "SELECT * FROM hits WHERE site=? AND provider=? ORDER BY fetched_at DESC",
                (site, provider)))
        return list(self.conn.execute(
            "SELECT * FROM hits WHERE site=? ORDER BY fetched_at DESC", (site,)))

    def export(self, site: str) -> dict:
        """把整站数据导成一个 dict，供 export 子命令 / 交接时核对。"""
        def rows(sql, args):
            return [dict(r) for r in self.conn.execute(sql, args)]
        return {
            "site": site,
            "exported_at": _now(),
            "topics": rows("SELECT * FROM topics WHERE site=? ORDER BY created_at DESC", (site,)),
            "entities": rows("SELECT * FROM entities WHERE site=? ORDER BY kind, topic_id DESC", (site,)),
            "repo_meta": rows("SELECT * FROM repo_meta WHERE site=?", (site,)),
            "hits": rows("SELECT * FROM hits WHERE site=? ORDER BY fetched_at DESC", (site,)),
        }

    # ---------- 统计 ----------
    def stats(self, site: str) -> dict:
        t = self.conn.execute(
            "SELECT COUNT(*) n, SUM(body_len>0) with_body, MAX(created_at) newest "
            "FROM topics WHERE site=?", (site,)).fetchone()
        kinds = self.conn.execute(
            "SELECT kind, COUNT(*) n, COUNT(DISTINCT norm) uniq "
            "FROM entities WHERE site=? GROUP BY kind ORDER BY n DESC", (site,)).fetchall()
        return {
            "topics": t["n"] or 0,
            "with_body": t["with_body"] or 0,
            "newest": t["newest"],
            "entities": {k["kind"]: {"rows": k["n"], "uniq": k["uniq"]} for k in kinds},
        }
